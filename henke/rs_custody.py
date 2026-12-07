"""rs_custody.py — Custódia local fora do repo (~/.config/henke/): tokens, tips, manifestos e sidecars."""
from __future__ import annotations

from contextlib import suppress
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sys

from henke.rs_io import (
    _atomic_write_json,
    _config_dir,
    _file_lock,
    _now_iso,
    _repo_root_for_run,
    _safe_run_id,
    atomic_write_bytes,
)
from henke.state_paths import secret_dir, state_dir
from henke.winpath import resolve_filesystem_path

_EVIDENCE_MAX_BYTES = 64 * 1024 * 1024

_ANCHORED_FIELDS = (
    "mode", "mandatory_gates", "requires_human_auth",
    "gates_required", "driver", "spec_path", "ignored_start",
    "untracked_start", "ignored_start_hashes",
    "prompt", "route_snapshot", "scope_paths", "test_cmd",
    "flow",
)

_APPROVAL_VOCAB = frozenset({"pending", "approved", "not_required"})


def human_approval_of(run_data: dict) -> str:
    """Estado do eixo de aprovação humana da run."""
    if isinstance(run_data, dict):
        ha = run_data.get("human_approval")
        if isinstance(ha, str) and ha in _APPROVAL_VOCAB:
            return ha
        rs = run_data.get("review_status")
        if isinstance(rs, str) and rs in _APPROVAL_VOCAB:
            return rs
    return "not_required"


def _binding_token(binding: dict) -> str:
    canon = json.dumps(
        {
            "head": binding.get("head"),
            "scope_sha256": binding.get("scope_sha256"),
            "driver": binding.get("driver"),
            "run_id": binding.get("run_id"),
            "repo": binding.get("repo"),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def manual_scope_sha256(
    *,
    mode: str,
    archetype: str,
    spec_path: str | None,
    spec_sha256: str | None,
    scope_paths: list[str] | None,
    mandatory_gates: list[str] | None,
    requires_human_auth: bool,
    prompt: str | None = None,
    driver: str | None = None,
    test_cmd: str | None = None,
) -> str:
    """SHA-256 canônico vinculando os parâmetros de escopo de uma run manual."""
    payload = json.dumps(
        {
            "flow": "manual",
            "mode": mode,
            "archetype": archetype,
            "spec_path": spec_path,
            "spec_sha256": spec_sha256,
            "scope_paths": scope_paths,
            "mandatory_gates": mandatory_gates,
            "requires_human_auth": bool(requires_human_auth),
            "prompt": prompt,
            "driver": driver,
            "test_cmd": test_cmd,
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _raw_path_err(raw_str: str) -> str | None:
    """Rejeita drive-relative, ADS (`:`), sufixos inválidos Win32 e nomes reservados."""
    from henke.winpath import is_reserved_component
    if os.name == "nt" and len(raw_str) >= 2 and raw_str[1] == ":":
        if len(raw_str) < 3 or raw_str[2] not in ("/", "\\"):
            return "OUTSIDE-REPO"
        tail = raw_str[3:]
    else:
        tail = raw_str
    if ":" in tail:
        return "OUTSIDE-REPO"
    for seg in tail.replace("\\", "/").split("/"):
        if seg in ("", ".", ".."):
            continue
        if seg.endswith((" ", ".")) or any(ord(c) < 0x20 for c in seg) or is_reserved_component(seg):
            return "OUTSIDE-REPO"
    return None


def _walk_reparse_err(base_lex: Path, segs: list[str] | tuple[str, ...]) -> str | None:
    """Detecta fuga intermediária por `..` ou reparse point/symlink ao longo de `segs`."""
    from henke.winpath import is_reparse_path, is_within
    cur = base_lex
    for seg in segs:
        if seg in ("", "."):
            continue
        cur = cur.parent if seg == ".." else (cur / seg)
        if not is_within(base_lex, cur):
            return "OUTSIDE-REPO"
        if seg == "..":
            continue
        try:
            os.lstat(cur)
        except FileNotFoundError:
            return None
        except OSError:
            return "REPARSE"
        if is_reparse_path(cur):
            return "REPARSE"
    return None


def confine_repo_path(
    repo_root: Path | None,
    target_path: str | Path,
    *,
    require_file: bool = True,
) -> tuple[Path | None, str | None]:
    """Resolve caminho confinado ao repo e livre de symlinks/junctions/ADS."""
    from henke.winpath import PathSafetyError, canonical_path, is_reparse_path, is_within
    try:
        raw_str = os.fspath(target_path)
    except TypeError:
        return None, "OUTSIDE-REPO"
    if not isinstance(raw_str, str):
        return None, "OUTSIDE-REPO"
    raw_err = _raw_path_err(raw_str)
    if raw_err:
        return None, raw_err
    base = Path(repo_root).resolve() if repo_root is not None else Path.cwd().resolve()
    try:
        base_lex = canonical_path(base, extended=False)
        cand_lex = canonical_path(raw_str, base=base_lex, extended=False)
    except (PathSafetyError, TypeError, ValueError):
        return None, "OUTSIDE-REPO"
    try:
        if is_reparse_path(base_lex):
            return None, "REPARSE"
    except OSError:
        return None, "REPARSE"
    if not (Path(raw_str).is_absolute() or raw_str.startswith(("/", "\\"))):
        raw_rep = _walk_reparse_err(base_lex, raw_str.replace("\\", "/").split("/"))
        if raw_rep:
            return None, raw_rep
    chain_rep = _walk_reparse_err(base_lex, cand_lex.parts[len(base_lex.parts):])
    if chain_rep:
        return None, chain_rep
    try:
        cand_res = cand_lex.resolve()
    except OSError:
        return None, "UNREADABLE"
    if not is_within(base_lex, cand_res):
        return None, "OUTSIDE-REPO"
    if require_file and not cand_res.is_file():
        return None, "MISSING"
    return cand_res, None


_CONFINE_SPEC_CODES = {
    "OUTSIDE-REPO": "SPEC-OUTSIDE-REPO",
    "REPARSE": "SPEC-SYMLINK",
    "UNREADABLE": "SPEC-UNREADABLE",
    "MISSING": "SPEC-MISSING",
}


def read_spec_digest_and_scope(
    repo_root: Path | None, spec_path: str | None
) -> tuple[str | None, list[str] | None, str | None]:
    """Lê a spec em buffer único e retorna (sha256, scope_paths, err_code)."""
    if not spec_path:
        return None, None, None
    spec_p, conf_err = confine_repo_path(repo_root, spec_path)
    if conf_err or spec_p is None:
        return None, None, _CONFINE_SPEC_CODES.get(conf_err or "MISSING", "SPEC-MISSING")
    try:
        raw_bytes = spec_p.read_bytes()
    except OSError:
        return None, None, "SPEC-UNREADABLE"
    try:
        import importlib.util as _ilu
        _mod_origin = globals().get("__file__") or getattr(globals().get("__spec__"), "origin", None)
        _sd_p = Path(str(_mod_origin)).resolve().with_name("spec_drift.py") if _mod_origin else None
        _sd_spec = _ilu.spec_from_file_location("henke_spec_drift", str(_sd_p)) if _sd_p else None
        _sd_mod = _ilu.module_from_spec(_sd_spec) if _sd_spec else None
        if _sd_mod is not None and _sd_spec is not None and _sd_spec.loader is not None:
            _sd_spec.loader.exec_module(_sd_mod)
        _decode = getattr(_sd_mod, "_decode_spec", None)
        _hash_fn = getattr(_sd_mod, "_hash_spec_text", None)
        _scope_fn = getattr(_sd_mod, "_parse_scope_text", None)
    except (ImportError, AttributeError, OSError):
        _decode = _hash_fn = _scope_fn = None
    try:
        text = _decode(raw_bytes) if callable(_decode) else raw_bytes.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        return None, None, "SPEC-UNREADABLE"
    sha = _hash_fn(text) if callable(_hash_fn) else hashlib.sha256(text.encode("utf-8")).hexdigest()
    scope = _scope_fn(text) if callable(_scope_fn) else []
    return sha, (scope or None), None


def write_approval_token(binding: dict, approver: str, run_path: Path) -> Path | None:
    """Grava o comprovante LOCAL de que um humano aprovou este binding nesta máquina."""
    try:
        d = _config_dir() / "approvals"
        d.mkdir(parents=True, exist_ok=True)
        token = _binding_token(binding)
        p = d / f"{token}.json"
        with _file_lock(p):
            _atomic_write_json(p, {
                "binding": {
                    "head": binding.get("head"),
                    "scope_sha256": binding.get("scope_sha256"),
                    "driver": binding.get("driver"),
                    "run_id": binding.get("run_id"),
                    "repo": binding.get("repo"),
                },
                "approved_by": approver,
                "approved_at": _now_iso(),
                "run_file": str(resolve_filesystem_path(run_path)),
            })
        return p
    except (OSError, ValueError):
        return None


_REPO_IDENTITY_CACHE: dict[str, str | None] = {}


def repo_identity(repo_root: Path | str | None) -> str | None:
    """Identidade de custódia por CONTEÚDO (root commit git ou CONFIG.json)."""
    if repo_root is None:
        return None
    try:
        root = resolve_filesystem_path(repo_root)
    except (OSError, TypeError, ValueError):
        return None
    _cache_key = os.path.normcase(str(root))
    if _cache_key in _REPO_IDENTITY_CACHE:
        return _REPO_IDENTITY_CACHE[_cache_key]

    def _compute() -> str | None:
        try:
            from henke.rs_git import _git_root_commit
        except ImportError:
            try:
                from rs_git import _git_root_commit  # type: ignore[no-redef]
            except ImportError:
                _git_root_commit = None  # type: ignore[assignment]
        if _git_root_commit is not None:
            rc = _git_root_commit(root)
            if rc:
                return f"git:{rc}"
        try:
            cfg = root / ".henke" / "CONFIG.json"
            if cfg.is_file():
                try:
                    _cfg_d = json.loads(cfg.read_text(encoding="utf-8"))
                    _nonce = _cfg_d.get("identidade_repo") if isinstance(_cfg_d, dict) else None
                    if isinstance(_nonce, str) and len(_nonce) >= 8:
                        return "cfg:" + _nonce
                except (ValueError, OSError):
                    pass
                return "cfg:" + hashlib.sha256(cfg.read_bytes()).hexdigest()
        except OSError:
            pass
        return None

    ident = _compute()
    if ident and ident.startswith("git:"):
        _REPO_IDENTITY_CACHE[_cache_key] = ident
    return ident


def _repo_anchor_key(repo_root: Path | str) -> str:
    ident = repo_identity(repo_root)
    if ident is not None:
        return hashlib.sha256(ident.encode("utf-8")).hexdigest()[:32]
    return _legacy_repo_key(repo_root)


def _legacy_repo_key_variants(repo_root: Path | str) -> list[str]:
    """Chaves legadas por caminho (caixa original, drive oposto no Windows e normcase)."""
    repo_r = resolve_filesystem_path(repo_root)
    raw = str(repo_r)
    candidates = [raw]
    if len(raw) >= 2 and raw[1] == ":" and raw[0].isalpha():
        alt = (raw[0].lower() if raw[0].isupper() else raw[0].upper()) + raw[1:]
        candidates.append(alt)
    candidates.append(os.path.normcase(raw))
    out: list[str] = []
    for text in candidates:
        h = hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]
        if h not in out:
            out.append(h)
    return out


def _legacy_repo_key(repo_root: Path | str) -> str:
    canon = os.path.normcase(str(resolve_filesystem_path(repo_root)))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:32]


def _canonical_state_dir_for(
    repo_root: Path | str | None,
    state_root: Path | str | None = None,
) -> Path | None:
    if state_root is not None:
        return resolve_filesystem_path(state_root)
    if repo_root is not None:
        return resolve_filesystem_path(state_dir(Path(repo_root)))
    return None


def _uses_default_state_dir(
    repo_root: Path | str,
    state_root: Path | str | None = None,
) -> bool:
    repo_r = resolve_filesystem_path(repo_root)
    sd_r = _canonical_state_dir_for(repo_r, state_root)
    default_r = resolve_filesystem_path(repo_r / ".henke")
    return os.path.normcase(str(sd_r)) == os.path.normcase(str(default_r))


def _composite_sidecar_key(
    repo_root: Path | str,
    state_root: Path | str | None = None,
) -> str:
    """Chave composta simétrica `(repo_anchor_key, canonical_state_dir_hash)`."""
    repo_r = resolve_filesystem_path(repo_root)
    sd_r = _canonical_state_dir_for(repo_r, state_root)
    sd_norm = os.path.normcase(str(sd_r))
    sd_hash = hashlib.sha256(sd_norm.encode("utf-8")).hexdigest()[:24]
    binding = json.dumps(
        [_repo_anchor_key(repo_r), sd_hash],
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(binding.encode("utf-8")).hexdigest()[:32]


def _same_repo_path(stored_repo: object, repo_r: Path) -> bool:
    if not isinstance(stored_repo, str) or not stored_repo.strip():
        return False
    try:
        return os.path.normcase(str(resolve_filesystem_path(stored_repo))) == os.path.normcase(str(repo_r))
    except (OSError, ValueError):
        return False


def _exec_tip_path(repo_root: Path | str, state_root: Path | None = None) -> Path:
    """Âncora LOCAL da ponta do exec_log chaveada por `(repo_anchor_key, state_dir)`."""
    return _config_dir() / "exec-tips" / f"{_composite_sidecar_key(repo_root, state_root)}.json"


def _exec_tip_path_legacy(repo_root: Path | str) -> Path:
    return _config_dir() / "exec-tips" / f"{_legacy_repo_key(repo_root)}.json"


def record_exec_tip(
    repo_root: Path | str,
    entry_hash: str,
    state_root: Path | None = None,
    *,
    unanchored_origin: bool | None = None,
) -> None:
    repo_r = resolve_filesystem_path(repo_root)
    sd_r = _canonical_state_dir_for(repo_r, state_root)
    uses_default = _uses_default_state_dir(repo_r, sd_r)
    primary = _exec_tip_path(repo_r, sd_r)
    legacy = _exec_tip_path_legacy(repo_r) if uses_default else primary
    with _file_lock(primary):
        if unanchored_origin is None:
            prior_unanchored = False
            if primary.is_file():
                try:
                    prev = json.loads(primary.read_text(encoding="utf-8"))
                    if isinstance(prev, dict) and prev.get("unanchored_origin") is True:
                        prior_unanchored = True
                except (OSError, ValueError):
                    pass
            effective_unanchored = prior_unanchored
        else:
            effective_unanchored = bool(unanchored_origin)
        payload = {
            "repo": str(repo_r),
            "repo_identity": repo_identity(repo_r),
            "state_dir": os.path.normcase(str(sd_r)),
            "tip": entry_hash,
            "unanchored_origin": effective_unanchored,
            "updated_at": _now_iso(),
        }
        _atomic_write_json(primary, payload)
        if legacy != primary:
            try:
                _atomic_write_json(legacy, payload)
            except OSError as exc:
                with suppress(OSError, ValueError):
                    print(f"AVISO: âncora legada de execução não atualizada: {exc}", file=sys.stderr)


def _load_exec_tip_record(
    repo_root: Path | str,
    state_root: Path | None = None,
) -> dict | None:
    repo_r = resolve_filesystem_path(repo_root)
    sd_r = _canonical_state_dir_for(repo_r, state_root)
    want_sd = os.path.normcase(str(sd_r)) if sd_r is not None else None
    cur_ident = repo_identity(repo_r)
    primary = _exec_tip_path(repo_r, sd_r)
    with _file_lock(primary):
        if primary.is_file():
            try:
                data = json.loads(primary.read_text(encoding="utf-8"))
                if (
                    isinstance(data, dict)
                    and (not data.get("state_dir") or str(data.get("state_dir")) == want_sd)
                    and (not data.get("repo") or _same_repo_path(data.get("repo"), repo_r))
                    and (not data.get("repo_identity") or not cur_ident or data.get("repo_identity") == cur_ident)
                ):
                    if data.get("tip"):
                        return data
            except (OSError, json.JSONDecodeError, AttributeError):
                return None
        if _uses_default_state_dir(repo_r, sd_r):
            legacy_candidates = [
                _config_dir() / "exec-tips" / f"{k}.json"
                for k in _legacy_repo_key_variants(repo_r)
            ] + [
                _config_dir() / "exec-tips" / f"{_repo_anchor_key(repo_r)}.json",
            ]
            for cand in legacy_candidates:
                if not cand.is_file():
                    continue
                try:
                    data = json.loads(cand.read_text(encoding="utf-8"))
                    if not isinstance(data, dict):
                        continue
                    if data.get("state_dir") and str(data.get("state_dir")) != want_sd:
                        continue
                    sc_ident = data.get("repo_identity")
                    if sc_ident and cur_ident and sc_ident != cur_ident:
                        continue
                    if not _same_repo_path(data.get("repo"), repo_r):
                        continue
                    if data.get("tip"):
                        return data
                except (OSError, json.JSONDecodeError, AttributeError):
                    continue
    return None


def load_exec_tip(
    repo_root: Path | str,
    state_root: Path | None = None,
) -> str | None:
    rec = _load_exec_tip_record(repo_root, state_root=state_root)
    return str(rec["tip"]) if isinstance(rec, dict) and rec.get("tip") else None


def is_exec_tip_unanchored(
    repo_root: Path | str,
    state_root: Path | None = None,
) -> bool:
    rec = _load_exec_tip_record(repo_root, state_root=state_root)
    return bool(isinstance(rec, dict) and rec.get("unanchored_origin") is True)


def verify_approval_token(run_data: dict, repo_root: Path | str | None = None) -> tuple[bool, str]:
    binding = run_data.get("approval_binding")
    if not isinstance(binding, dict):
        return True, ""
    if repo_root is not None:
        _b_repo = binding.get("repo")
        try:
            _mismatch = not _same_repo_path(_b_repo, resolve_filesystem_path(repo_root))
        except (OSError, ValueError):
            _mismatch = True
        if _mismatch:
            return False, (
                "APPROVAL-BINDING-REPO-MISMATCH: binding pertence a outro "
                "repositório — aprovação não é transferível"
            )
    _carrier = _safe_run_id(str(run_data.get("run_id") or ""))
    if binding.get("run_id") != _carrier or not _carrier:
        return False, (
            "APPROVAL-BINDING-RUN-MISMATCH: binding pertence a outra run — "
            "aprovação não é transferível"
        )
    token = _binding_token(binding)
    p = _config_dir() / "approvals" / f"{token}.json"
    with _file_lock(p):
        if not p.is_file():
            return False, (
                "APPROVAL-TOKEN-MISSING: nenhuma aprovação local para este binding — "
                "a run pode ter sido plantada/forjada; rode `henke approve` nesta máquina"
            )
        try:
            _raw = json.loads(p.read_text(encoding="utf-8"))
            stored = _raw.get("binding") if isinstance(_raw, dict) else None
            stored = stored if isinstance(stored, dict) else {}
        except (OSError, ValueError):
            return False, "APPROVAL-TOKEN-CORRUPT: token local ilegível"
    want = {
        "head": binding.get("head"),
        "scope_sha256": binding.get("scope_sha256"),
        "driver": binding.get("driver"),
        "run_id": binding.get("run_id"),
        "repo": binding.get("repo"),
    }
    if stored != want:
        return False, "APPROVAL-TOKEN-MISMATCH: token local pertence a outro binding"
    return True, ""


def _evidence_manifest_path(
    run_id: str,
    run_path: Path | None = None,
    repo_root: Path | str | None = None,
) -> Path:
    safe = _safe_run_id(run_id) or "run"
    if run_path is not None:
        rp = resolve_filesystem_path(run_path)
        if rp.parent.name == "runs" and len(rp.parents) >= 2:
            sd_r = rp.parent.parent
            rr = (
                resolve_filesystem_path(repo_root)
                if repo_root is not None
                else _repo_root_for_run(rp)
            )
            if rr is not None:
                tag = _composite_sidecar_key(rr, sd_r)[:16]
            else:
                tag = hashlib.sha256(os.path.normcase(str(sd_r)).encode("utf-8")).hexdigest()[:16]
        else:
            tag = hashlib.sha256(os.path.normcase(str(rp)).encode("utf-8")).hexdigest()[:16]
        safe = f"{tag}-{safe}"
    elif repo_root is not None:
        tag = _composite_sidecar_key(repo_root)[:16]
        safe = f"{tag}-{safe}"
    return _config_dir() / "evidence-manifest" / f"{safe}.json"


def _legacy_evidence_manifest_candidates(run_id: str, run_path: Path) -> list[Path]:
    safe = _safe_run_id(run_id) or "run"
    rp = resolve_filesystem_path(run_path)
    out: list[Path] = []
    if rp.parent.name == "runs" and len(rp.parents) >= 3 and rp.parent.parent.name == ".henke":
        repo = rp.parents[2]
        for k in _legacy_repo_key_variants(repo):
            p = _config_dir() / "evidence-manifest" / f"{k[:12]}-{safe}.json"
            if p not in out:
                out.append(p)
    return out


def _legacy_evidence_manifest_path(run_id: str, run_path: Path) -> Path | None:
    cands = _legacy_evidence_manifest_candidates(run_id, run_path)
    return cands[0] if cands else None


def _append_evidence_manifest(
    run_id: str,
    gate: str,
    evidence_file: str | None,
    evidence_sha256: str | None,
    command: str | None,
    exit_code: int,
    manual: bool,
    external: bool = False,
    run_path: Path | None = None,
    repo_root: Path | str | None = None,
) -> None:
    """Acrescenta o veredito ao manifesto LOCAL (~/.config/henke/evidence-manifest/) sob lock."""
    p = _evidence_manifest_path(run_id, run_path, repo_root=repo_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with _file_lock(p):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("run_id") != run_id:
                data = {"run_id": run_id, "entries": {}}
        except (OSError, ValueError):
            data = {"run_id": run_id, "entries": {}}
        entries = data.setdefault("entries", {})
        if not isinstance(entries, dict):
            entries = {}
            data["entries"] = entries
        entry: dict = {
            "exit_code": int(exit_code),
            "manual": bool(manual),
            "external": bool(external),
            "recorded_at": _now_iso(),
        }
        if not manual:
            entry["evidence_file"] = evidence_file
            entry["evidence_sha256"] = evidence_sha256
            entry["command"] = command
        entries[gate] = entry
        _atomic_write_json(p, data)


def _load_evidence_manifest(
    run_id: str,
    run_path: Path | None = None,
    repo_root: Path | str | None = None,
) -> dict | None:
    """Lê o manifesto LOCAL de evidência (None se ausente/inválido)."""
    p = _evidence_manifest_path(run_id, run_path, repo_root=repo_root)
    with _file_lock(p):
        candidates = [p]
        if not p.is_file() and run_path is not None:
            for leg in _legacy_evidence_manifest_candidates(run_id, run_path):
                if leg != p and leg not in candidates:
                    candidates.append(leg)
        for cand in candidates:
            if not cand.is_file():
                continue
            try:
                data = json.loads(cand.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict) or data.get("run_id") != run_id:
                continue
            entries = data.get("entries")
            if isinstance(entries, dict):
                return data
    return None


def _anchor_prefix_candidates(
    repo_root: Path | str,
    state_root: Path | str | None = None,
) -> list[str]:
    """Prefixos `<tag>` para localização de sidecars da âncora de um repo."""
    prefixes: list[str] = []
    try:
        comp = _composite_sidecar_key(repo_root, state_root)[:16]
        prefixes.append(comp)
        if _uses_default_state_dir(repo_root, state_root):
            repo_r = resolve_filesystem_path(repo_root)
            ident = repo_identity(repo_r)
            if ident is not None:
                prefixes.append(
                    hashlib.sha256(ident.encode("utf-8")).hexdigest()[:12]
                )
            for lk in _legacy_repo_key_variants(repo_r):
                prefixes.append(lk[:12])
    except (OSError, ValueError):
        pass
    out: list[str] = []
    for p in prefixes:
        if p not in out:
            out.append(p)
    return out


def _anchor_filename_candidates(
    safe: str,
    repo_root: Path | str | None,
    state_root: Path | str | None = None,
) -> list[str]:
    """Candidatos do sidecar: chave composta `(repo_anchor_key, state_dir)` primeiro,
    seguida de fallback legado estrito para `.henke` padrão (sem curinga `{safe}.json`)."""
    if repo_root is None:
        return [f"{safe}.json"]
    names = [f"{prefix}-{safe}.json" for prefix in _anchor_prefix_candidates(repo_root, state_root)]
    return names or [f"{_composite_sidecar_key(repo_root, state_root)[:16]}-{safe}.json"]


def _anchor_filename(
    safe: str,
    repo_root: Path | str | None,
    state_root: Path | str | None = None,
) -> str:
    return _anchor_filename_candidates(safe, repo_root, state_root)[0]


def _find_anchor_sidecar_path(
    run_id: str,
    repo_root: Path | str | None = None,
    state_root: Path | str | None = None,
) -> Path:
    safe = _safe_run_id(run_id) or "run"
    anchors_d = _config_dir() / "anchors"
    cands = _anchor_filename_candidates(safe, repo_root, state_root)
    for n in cands:
        cand = anchors_d / n
        if cand.is_file():
            return cand
    return anchors_d / cands[0]


def write_anchor_sidecar(
    run_id: str,
    spec_path: str | None,
    spec_sha256: str | None,
    head_start: str | None,
    repo_root: Path | str | None = None,
    fields: dict | None = None,
    state_root: Path | str | None = None,
    binding_scope_sha256: str | None = None,
) -> Path | None:
    """Cópia LOCAL das âncoras de nascimento da run chaveada por `(repo, state_dir)`."""
    safe = _safe_run_id(run_id)
    if not safe:
        return None
    try:
        d = _config_dir() / "anchors"
        d.mkdir(parents=True, exist_ok=True)
        repo_r = resolve_filesystem_path(repo_root) if repo_root is not None else None
        sd_r = _canonical_state_dir_for(repo_r, state_root)
        p = d / _anchor_filename(safe, repo_r, sd_r)
        eff_binding_sha = binding_scope_sha256
        if eff_binding_sha is None and isinstance(fields, dict):
            _b = fields.get("approval_binding")
            if isinstance(_b, dict):
                eff_binding_sha = _b.get("scope_sha256")
        payload = {
            "run_id": safe,
            "repo": str(repo_r) if repo_r is not None else None,
            "repo_identity": repo_identity(repo_r),
            "state_dir": os.path.normcase(str(sd_r)) if sd_r is not None else None,
            "spec_path": spec_path,
            "spec_sha256": spec_sha256,
            "head_start": head_start,
            "created_at": _now_iso(),
        }
        if eff_binding_sha is not None:
            payload["binding_scope_sha256"] = eff_binding_sha
        if isinstance(fields, dict):
            payload["fields"] = {
                k: fields.get(k) for k in _ANCHORED_FIELDS if k in fields
            }
        with _file_lock(p):
            _atomic_write_json(p, payload)
        return p
    except (OSError, ValueError):
        return None


def amend_anchor_fields(
    run_id: str,
    repo_root: Path | str | None,
    patch: dict,
    state_root: Path | str | None = None,
) -> bool:
    """Mescla chaves em `fields` do sidecar EXISTENTE sob `_file_lock`."""
    safe = _safe_run_id(run_id)
    if not safe or not isinstance(patch, dict):
        return False
    anchors_d = _config_dir() / "anchors"
    cands = _anchor_filename_candidates(safe, repo_root, state_root)
    primary = anchors_d / cands[0]
    with _file_lock(primary):
        p = next((anchors_d / n for n in cands if (anchors_d / n).is_file()), primary)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if not isinstance(data, dict) or not isinstance(data.get("fields"), dict):
            return False
        if p != primary and repo_root is not None:
            if not _same_repo_path(data.get("repo"), resolve_filesystem_path(repo_root)):
                return False
        data["fields"].update(patch)
        if repo_root is not None:
            repo_r = resolve_filesystem_path(repo_root)
            sd_r = _canonical_state_dir_for(repo_r, state_root)
            if sd_r is not None and not data.get("state_dir"):
                data["state_dir"] = os.path.normcase(str(sd_r))
        try:
            _atomic_write_json(primary, data)
            return True
        except (OSError, ValueError):
            return False


def amend_anchor_binding_scope(
    run_id: str,
    repo_root: Path | str | None,
    scope_sha256: str,
    state_root: Path | str | None = None,
) -> bool:
    """Atualiza `binding_scope_sha256` em sidecar EXISTENTE após revalidação."""
    safe = _safe_run_id(run_id)
    if not safe or not isinstance(scope_sha256, str) or not scope_sha256:
        return False
    anchors_d = _config_dir() / "anchors"
    cands = _anchor_filename_candidates(safe, repo_root, state_root)
    primary = anchors_d / cands[0]
    with _file_lock(primary):
        p = next((anchors_d / n for n in cands if (anchors_d / n).is_file()), primary)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if not isinstance(data, dict) or not isinstance(data.get("fields"), dict):
            return False
        if p != primary and repo_root is not None:
            if not _same_repo_path(data.get("repo"), resolve_filesystem_path(repo_root)):
                return False
        data["binding_scope_sha256"] = scope_sha256
        if repo_root is not None:
            repo_r = resolve_filesystem_path(repo_root)
            sd_r = _canonical_state_dir_for(repo_r, state_root)
            if sd_r is not None and not data.get("state_dir"):
                data["state_dir"] = os.path.normcase(str(sd_r))
        try:
            _atomic_write_json(p if p.is_file() else primary, data)
            return True
        except (OSError, ValueError):
            return False


def load_anchor_sidecar(
    run_id: str,
    repo_root: Path | str | None = None,
    state_root: Path | str | None = None,
) -> dict | None:
    """Lê o sidecar local de âncoras validando `(repo, repo_identity, state_dir)`."""
    safe = _safe_run_id(run_id)
    if not safe:
        return None
    anchors_d = _config_dir() / "anchors"
    repo_r = resolve_filesystem_path(repo_root) if repo_root is not None else None
    sd_r = _canonical_state_dir_for(repo_r, state_root)
    cands = _anchor_filename_candidates(safe, repo_r, sd_r)
    primary = anchors_d / cands[0]
    with _file_lock(primary):
        p: Path | None = None
        is_legacy_candidate = False
        if primary.is_file():
            p = primary
        elif repo_r is not None:
            if _uses_default_state_dir(repo_r, sd_r):
                for n in cands[1:]:
                    cand = anchors_d / n
                    if cand.is_file():
                        p = cand
                        is_legacy_candidate = True
                        break
        else:
            want_sd = os.path.normcase(str(sd_r)) if sd_r is not None else None
            for cand in sorted(anchors_d.glob(f"*-{safe}.json")) + [anchors_d / f"{safe}.json"]:
                if not cand.is_file():
                    continue
                if want_sd is not None:
                    try:
                        probe = json.loads(cand.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        continue
                    if isinstance(probe, dict) and probe.get("state_dir") == want_sd:
                        p = cand
                        break
                else:
                    p = cand
                    break
        if p is None:
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    if not isinstance(data, dict) or data.get("run_id") != safe:
        return None
    if sd_r is not None and data.get("state_dir"):
        if str(data.get("state_dir")) != os.path.normcase(str(sd_r)):
            return None
    if is_legacy_candidate and repo_r is not None and not _uses_default_state_dir(repo_r, sd_r):
        return None
    if repo_r is not None:
        if not _same_repo_path(data.get("repo"), repo_r):
            return None
        _sc_ident = data.get("repo_identity")
        if _sc_ident:
            if _sc_ident != repo_identity(repo_r):
                return None
    return data


# --- Custódia HMAC independente de transição exec_log v2 -> v3 ---

_V2_SEAL_SCHEMA = "henke.ledger_v2_seal.v1"


def _v2_seal_path(repo_root: Path | str, state_root: Path | str | None = None) -> Path:
    repo_r = resolve_filesystem_path(repo_root)
    sd_r = _canonical_state_dir_for(repo_r, state_root)
    return _config_dir() / "ledger-v2-seals" / f"{_composite_sidecar_key(repo_r, sd_r)}.json"


def _v2_seal_key_path(repo_root: Path | str, state_root: Path | str | None = None) -> Path:
    repo_r = resolve_filesystem_path(repo_root)
    sd_r = _canonical_state_dir_for(repo_r, state_root)
    comp = _composite_sidecar_key(repo_r, sd_r)
    return secret_dir(repo_r) / f"v2seal-{comp}.key"


def _v2_seal_canonical_bytes(payload: dict) -> bytes:
    body = {k: v for k, v in payload.items() if k != "hmac"}
    return json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _get_or_create_v2_hmac_key(repo_r: Path, sd_r: Path | None) -> bytes:
    key_p = _v2_seal_key_path(repo_r, sd_r)
    key_p.parent.mkdir(parents=True, exist_ok=True)
    with _file_lock(key_p):
        if key_p.is_file():
            raw = key_p.read_bytes().strip()
            if len(raw) >= 32:
                return raw
        raw = secrets.token_hex(32).encode("ascii")
        atomic_write_bytes(key_p, raw + b"\n")
        if os.name != "nt":
            with suppress(OSError):
                os.chmod(key_p, 0o600)
        return raw


def write_v2_seal(
    repo_root: Path | str,
    *,
    prefix_bytes: int,
    prefix_sha256: str,
    sealed_lines: int,
    sealed_tip: str,
    provenance: str,
    reason: str,
    state_root: Path | str | None = None,
    human_approved: bool = False,
    approver: str | None = None,
) -> Path:
    """Grava selo HMAC-SHA256 externo (chave em secret_dir) para prefixo histórico v2."""
    repo_r = resolve_filesystem_path(repo_root)
    sd_r = _canonical_state_dir_for(repo_r, state_root)
    if os.environ.get("HENKE_MODE", "").strip().upper() == "ANALISAR" and sd_r is not None:
        if sd_r == repo_r or repo_r in sd_r.parents:
            raise ValueError("ANALISAR não permite selar estado dentro do repositório auditado")
    if provenance not in ("anchored_exec_tip", "unanchored_exception_unverified"):
        raise ValueError(f"provenance inválida: {provenance!r}")
    is_certified = provenance == "anchored_exec_tip"
    key = _get_or_create_v2_hmac_key(repo_r, sd_r)
    payload: dict = {
        "schema": _V2_SEAL_SCHEMA,
        "repo": str(repo_r),
        "repo_identity": repo_identity(repo_r),
        "state_dir": os.path.normcase(str(sd_r)) if sd_r is not None else None,
        "prefix_bytes": int(prefix_bytes),
        "prefix_sha256": str(prefix_sha256),
        "sealed_lines": int(sealed_lines),
        "sealed_tip": str(sealed_tip),
        "provenance": provenance,
        "certified": is_certified,
        "unverified": not is_certified,
        "human_approved": bool(human_approved),
        "approver": approver,
        "reason": str(reason),
        "created_at": _now_iso(),
    }
    payload["hmac"] = hmac.new(key, _v2_seal_canonical_bytes(payload), hashlib.sha256).hexdigest()
    seal_p = _v2_seal_path(repo_r, sd_r)
    seal_p.parent.mkdir(parents=True, exist_ok=True)
    with _file_lock(seal_p):
        _atomic_write_json(seal_p, payload)
    return seal_p


def load_v2_seal(
    repo_root: Path | str | None,
    state_root: Path | str | None = None,
) -> dict | None:
    """Lê e verifica criptograficamente (HMAC-SHA256 + custódia separada) o selo v2."""
    if repo_root is None:
        return None
    try:
        repo_r = resolve_filesystem_path(repo_root)
        sd_r = _canonical_state_dir_for(repo_r, state_root)
    except (OSError, ValueError):
        return None
    seal_p = _v2_seal_path(repo_r, sd_r)
    key_p = _v2_seal_key_path(repo_r, sd_r)
    if not seal_p.is_file() or not key_p.is_file():
        return None
    try:
        with _file_lock(seal_p):
            data = json.loads(seal_p.read_text(encoding="utf-8"))
        key = key_p.read_bytes().strip()
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or len(key) < 32:
        return None
    if data.get("schema") != _V2_SEAL_SCHEMA:
        return None
    if not _same_repo_path(data.get("repo"), repo_r):
        return None
    want_sd = os.path.normcase(str(sd_r)) if sd_r is not None else None
    if data.get("state_dir") != want_sd:
        return None
    if data.get("repo_identity") != repo_identity(repo_r):
        return None
    pb = data.get("prefix_bytes")
    sl = data.get("sealed_lines")
    if isinstance(pb, bool) or not isinstance(pb, int) or pb <= 0:
        return None
    if isinstance(sl, bool) or not isinstance(sl, int) or sl <= 0:
        return None
    if not re.fullmatch(r"[0-9a-fA-F]{64}", str(data.get("prefix_sha256") or "")):
        return None
    if not re.fullmatch(r"[0-9a-fA-F]{64}", str(data.get("sealed_tip") or "")):
        return None
    prov = data.get("provenance")
    cert = data.get("certified")
    unver = data.get("unverified")
    if prov not in ("anchored_exec_tip", "unanchored_exception_unverified"):
        return None
    if not isinstance(cert, bool) or not isinstance(unver, bool):
        return None
    if cert != (prov == "anchored_exec_tip") or unver != (not cert):
        return None
    stored_hmac = str(data.get("hmac") or "")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", stored_hmac):
        return None
    expected_hmac = hmac.new(key, _v2_seal_canonical_bytes(data), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(stored_hmac.lower(), expected_hmac.lower()):
        return None
    return data


def remove_v2_seal(
    repo_root: Path | str,
    state_root: Path | str | None = None,
) -> bool:
    """Remove o selo externo v2 sob lock sem modificar nenhum arquivo do repositório."""
    repo_r = resolve_filesystem_path(repo_root)
    sd_r = _canonical_state_dir_for(repo_r, state_root)
    seal_p = _v2_seal_path(repo_r, sd_r)
    if not seal_p.is_file():
        return False
    with _file_lock(seal_p):
        try:
            existed = seal_p.is_file()
            seal_p.unlink(missing_ok=True)
            return existed
        except OSError:
            return False
