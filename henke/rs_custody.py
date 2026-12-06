"""rs_custody.py — Custódia local fora do repo (~/.config/henke/): tokens, tips, manifestos e sidecars."""
from __future__ import annotations

from contextlib import suppress
import hashlib
import json
import os
from pathlib import Path
import sys

from henke.rs_io import (
    _atomic_write_json,
    _config_dir,
    _file_lock,
    _now_iso,
    _repo_root_for_run,
    _safe_run_id,
)
from henke.state_paths import state_dir
from henke.winpath import resolve_filesystem_path

_EVIDENCE_MAX_BYTES = 64 * 1024 * 1024

_ANCHORED_FIELDS = (
    "mode", "mandatory_gates", "requires_human_auth",
    "gates_required", "driver", "spec_path", "ignored_start",
    "untracked_start", "ignored_start_hashes",
    "prompt", "route_snapshot",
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
) -> None:
    repo_r = resolve_filesystem_path(repo_root)
    sd_r = _canonical_state_dir_for(repo_r, state_root)
    uses_default = _uses_default_state_dir(repo_r, sd_r)
    payload = {
        "repo": str(repo_r),
        "repo_identity": repo_identity(repo_r),
        "state_dir": os.path.normcase(str(sd_r)),
        "tip": entry_hash,
        "updated_at": _now_iso(),
    }
    primary = _exec_tip_path(repo_r, sd_r)
    legacy = _exec_tip_path_legacy(repo_r) if uses_default else primary
    with _file_lock(primary):
        _atomic_write_json(primary, payload)
        if legacy != primary:
            try:
                _atomic_write_json(legacy, payload)
            except OSError as exc:
                with suppress(OSError, ValueError):
                    print(f"AVISO: âncora legada de execução não atualizada: {exc}", file=sys.stderr)


def load_exec_tip(
    repo_root: Path | str,
    state_root: Path | None = None,
) -> str | None:
    repo_r = resolve_filesystem_path(repo_root)
    sd_r = _canonical_state_dir_for(repo_r, state_root)
    primary = _exec_tip_path(repo_r, sd_r)
    with _file_lock(primary):
        if primary.is_file():
            try:
                data = json.loads(primary.read_text(encoding="utf-8"))
                tip = str(data.get("tip")) if isinstance(data, dict) and data.get("tip") else None
                if tip:
                    return tip
            except (OSError, json.JSONDecodeError, AttributeError):
                return None
        if _uses_default_state_dir(repo_r, sd_r):
            legacy_candidates = (
                _exec_tip_path_legacy(repo_r),
                _config_dir() / "exec-tips" / f"{_repo_anchor_key(repo_r)}.json",
            )
            for cand in legacy_candidates:
                if not cand.is_file():
                    continue
                try:
                    data = json.loads(cand.read_text(encoding="utf-8"))
                    if not isinstance(data, dict) or not _same_repo_path(data.get("repo"), repo_r):
                        continue
                    tip = str(data.get("tip")) if data.get("tip") else None
                    if tip:
                        return tip
                except (OSError, json.JSONDecodeError, AttributeError):
                    continue
    return None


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


def _legacy_evidence_manifest_path(run_id: str, run_path: Path) -> Path | None:
    safe = _safe_run_id(run_id) or "run"
    rp = resolve_filesystem_path(run_path)
    if rp.parent.name == "runs" and len(rp.parents) >= 3 and rp.parent.parent.name == ".henke":
        repo = rp.parents[2]
        tag = hashlib.sha256(str(repo).encode("utf-8")).hexdigest()[:12]
        return _config_dir() / "evidence-manifest" / f"{tag}-{safe}.json"
    return None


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
            leg = _legacy_evidence_manifest_path(run_id, run_path)
            if leg is not None and leg != p:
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


def _anchor_filename_candidates(
    safe: str,
    repo_root: Path | str | None,
    state_root: Path | str | None = None,
) -> list[str]:
    """Candidatos do sidecar: chave composta `(repo_anchor_key, state_dir)` primeiro,
    seguida de fallback legado apenas para `.henke` padrão."""
    names: list[str] = []
    if repo_root is not None:
        try:
            comp = _composite_sidecar_key(repo_root, state_root)[:16]
            names.append(f"{comp}-{safe}.json")
            if _uses_default_state_dir(repo_root, state_root):
                repo_r = resolve_filesystem_path(repo_root)
                ident = repo_identity(repo_r)
                if ident is not None:
                    names.append(
                        f"{hashlib.sha256(ident.encode('utf-8')).hexdigest()[:12]}-{safe}.json"
                    )
                names.append(
                    f"{hashlib.sha256(str(repo_r).encode('utf-8')).hexdigest()[:12]}-{safe}.json"
                )
        except (OSError, ValueError):
            pass
    names.append(f"{safe}.json")
    out: list[str] = []
    for n in names:
        if n not in out:
            out.append(n)
    return out


def _anchor_filename(
    safe: str,
    repo_root: Path | str | None,
    state_root: Path | str | None = None,
) -> str:
    return _anchor_filename_candidates(safe, repo_root, state_root)[0]


def write_anchor_sidecar(
    run_id: str,
    spec_path: str | None,
    spec_sha256: str | None,
    head_start: str | None,
    repo_root: Path | str | None = None,
    fields: dict | None = None,
    state_root: Path | str | None = None,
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
        try:
            _atomic_write_json(primary, data)
            return True
        except (OSError, ValueError):
            return False


def load_anchor_sidecar(
    run_id: str,
    repo_root: Path | str | None = None,
    state_root: Path | str | None = None,
) -> dict | None:
    """Lê o sidecar local de âncoras validando `(repo, state_dir)`."""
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
    if repo_r is not None:
        if is_legacy_candidate and not _same_repo_path(data.get("repo"), repo_r):
            return None
        _sc_ident = data.get("repo_identity")
        if _sc_ident:
            if _sc_ident != repo_identity(repo_r):
                return None
        else:
            _sc_repo = data.get("repo")
            if not _sc_repo:
                return None
            if not _same_repo_path(_sc_repo, repo_r):
                try:
                    _alt = repo_identity(Path(str(_sc_repo)))
                    if _alt is None or _alt != repo_identity(repo_r):
                        return None
                except (OSError, TypeError, ValueError):
                    return None
    return data
