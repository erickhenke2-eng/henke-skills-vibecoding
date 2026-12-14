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
from henke.state_paths import custody_dir, secret_dir, state_dir
from henke.winpath import resolve_filesystem_path

_EVIDENCE_MAX_BYTES = 64 * 1024 * 1024

_ANCHORED_FIELDS = (
    "mode", "mandatory_gates", "requires_human_auth",
    "gates_required", "driver", "spec_path", "ignored_start",
    "untracked_start", "ignored_start_hashes",
    "prompt", "route_snapshot", "scope_paths", "test_cmd",
    "flow",
)

# C-01 §3.3: campos de VEREDITO — ancorados em sidecar PRÓPRIO, evolutivo e
# reescrito atomicamente. Deliberadamente SEPARADO de `_ANCHORED_FIELDS`
# (snapshot de nascimento): outcome/human_approval/gates mudam ao longo da
# run, e `gates` continua mutável na run — quem congela é o sidecar.
_VERDICT_ANCHORED_FIELDS = ("outcome", "human_approval", "gates", "run_id")

_APPROVAL_VOCAB = frozenset({"pending", "approved", "not_required"})

# C-13: mensagem ÚNICA de divergência de custódia entre sessões.
_CUSTODY_MISMATCH_TEMPLATE = (
    "CUSTODY-LOCATION-MISMATCH: custódia desta run está em {recorded}, "
    "sessão atual usa {current}. Não é evidência de adulteração. "
    "Verifique HENKE_CONFIG_DIR/APPDATA."
)
_CUSTODY_MARKER_NAME = "custody.marker"

# Campos de custódia ancorados no sidecar de NASCIMENTO: removê-los da run
# para escapar do sidecar de veredito é adulteração, não migração.
_CUSTODY_ANCHORED_FIELDS = ("custody_location", "custody_identity")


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


# C-02 §2.7: níveis de revisão. `goldfish_certified` CONTINUA VÁLIDO na
# leitura — runs RC2 não quebram. O que muda é a ROTULAGEM: revisão
# registrada ≠ revisão aprovada ≠ independência com evidência externa.
_REVIEW_LEVELS = frozenset({"none", "recorded", "approved", "external-evidence"})


def review_level_of(run_data: dict) -> str:
    """Nível de revisão derivado — compatível com `goldfish_certified` legado."""
    if not isinstance(run_data, dict):
        return "none"
    rl = run_data.get("review_level")
    if isinstance(rl, str) and rl in _REVIEW_LEVELS:
        return rl
    rs = run_data.get("review_status")
    if isinstance(rs, str):
        if rs == "goldfish_certified":
            return "recorded"
        if rs in ("goldfish_unavailable", "not_required", "pending", "approved"):
            return "none"
    return "none"


def review_approved_of(run_data: dict) -> bool:
    """Eixo 5 — aprovação da revisão (campo PRÓPRIO, distinto do registro)."""
    if not isinstance(run_data, dict):
        return False
    return run_data.get("review_approved") is True


def _approval_purpose(data: dict) -> str:
    """RÓTULO honesto do que foi aprovado (derivado da run; NÃO é prova)."""
    bits: list[str] = []
    mode = str((data or {}).get("mode") or "").strip()
    if mode:
        bits.append(mode)
    archetype = str((data or {}).get("archetype") or "").strip()
    if archetype:
        bits.append(archetype)
    spec = str((data or {}).get("spec_path") or "").strip()
    if spec:
        bits.append(spec)
    driver = str((data or {}).get("driver") or "").strip()
    if driver:
        bits.append(f"driver={driver}")
    prompt = str((data or {}).get("prompt") or "").strip()
    if prompt:
        bits.append(f"prompt={prompt[:120]}")
    return " | ".join(bits) or "aprovação manual de run"


def _binding_token(binding: dict) -> str:
    """Endereço local do token de aprovação.

    Bindings LEGADOS (sem `approved_by`/`purpose`) mantêm o endereço
    histórico de 5 campos — é o que permite verificar runs RC2 já aprovadas
    cujo token local já existe. Bindings NOVOS endereçam o token pelo
    binding COMPLETO (`approved_by`/`purpose`/`spec_sha256`): a prova local
    não é transferível entre identidades.
    """
    payload = {
        "head": binding.get("head"),
        "scope_sha256": binding.get("scope_sha256"),
        "driver": binding.get("driver"),
        "run_id": binding.get("run_id"),
        "repo": binding.get("repo"),
    }
    if binding.get("approved_by") or binding.get("purpose"):
        payload["approved_by"] = binding.get("approved_by")
        payload["purpose"] = binding.get("purpose")
        payload["spec_sha256"] = binding.get("spec_sha256")
    canon = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


# Campos canônicos do binding tal como são gravados/comparados no token
# local. LEGADO = 5 campos (runs RC2 já aprovadas). ESTENDIDO = + identidade
# (`approved_by`), rótulo (`purpose`) e digest da spec.
_APPROVAL_BINDING_LEGACY_FIELDS = (
    "head", "scope_sha256", "driver", "run_id", "repo",
)
_APPROVAL_BINDING_EXTENDED_FIELDS = _APPROVAL_BINDING_LEGACY_FIELDS + (
    "spec_sha256", "approved_by", "purpose",
)


def _binding_is_extended(binding: dict) -> bool:
    """Binding NOVO (com identidade/rótulo) ou LEGADO (5 campos)?"""
    if not isinstance(binding, dict):
        return False
    return bool(
        str(binding.get("approved_by") or "").strip()
        or str(binding.get("purpose") or "").strip()
    )


def _binding_fields(binding: dict) -> dict:
    """Projeção canônica do binding — a MESMA na escrita e na leitura.

    Escrita e verificação precisam concordar EXATAMENTE no conjunto de chaves:
    um `spec_sha256` ausente no token mas presente no `want` (ou vice-versa)
    seria divergência estrutural, não divergência de conteúdo.
    """
    fields = (
        _APPROVAL_BINDING_EXTENDED_FIELDS
        if _binding_is_extended(binding)
        else _APPROVAL_BINDING_LEGACY_FIELDS
    )
    return {k: binding.get(k) for k in fields}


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
        d = _config_dir(binding.get("repo")) / "approvals"
        d.mkdir(parents=True, exist_ok=True)
        token = _binding_token(binding)
        p = d / f"{token}.json"
        stored_binding = _binding_fields(binding)
        with _file_lock(p):
            _atomic_write_json(p, {
                "binding": stored_binding,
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


# ---------------------------------------------------------------------------
# C-13 — custódia: IDENTIDADE entre sessões (não é confineamento)
# ---------------------------------------------------------------------------

def custody_identity(
    repo_root: Path | str,
    state_root: Path | str | None = None,
) -> str:
    """SHA-256 canônico do par `(repo, state_dir)` — identidade de custódia."""
    repo_r = resolve_filesystem_path(repo_root)
    sd_r = _canonical_state_dir_for(repo_r, state_root)
    payload = json.dumps(
        [
            os.path.normcase(str(repo_r)),
            os.path.normcase(str(sd_r)) if sd_r is not None else None,
        ],
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def custody_location(repo_root: Path | str | None = None) -> str:
    """Caminho canônico do diretório de custódia local (`custody_dir`)."""
    return str(custody_dir(repo_root))


def _custody_dir_marker_path(repo_root: Path | str) -> Path:
    """Marcador de custódia no PRÓPRIO diretório de custódia (chave por caminho)."""
    repo_r = resolve_filesystem_path(repo_root)
    return _config_dir(repo_r) / "custody" / f"{_legacy_repo_key(repo_r)}.json"


def _custody_marker_payload(
    repo_root: Path | str,
    state_root: Path | str | None = None,
) -> dict:
    repo_r = resolve_filesystem_path(repo_root)
    sd_r = _canonical_state_dir_for(repo_r, state_root)
    return {
        "repo": str(repo_r),
        "repo_identity": repo_identity(repo_r),
        "state_dir": os.path.normcase(str(sd_r)) if sd_r is not None else None,
        "custody_location": custody_location(repo_r),
        "custody_identity": custody_identity(repo_r, sd_r),
        "updated_at": _now_iso(),
    }


def _custody_state_marker_path(state_root: Path | str) -> Path:
    """Marcador do eixo state_dir — DENTRO de `<state_dir>/runs/`.

    `.henke/runs/` já é ignorado pelo `.gitignore` e já é estado mutável
    declarado em `auto_audit._HENKE_MUTABLE`. Gravar o marcador no topo do
    state_dir (`<state_dir>/custody.json`) o tornaria um untracked dentro do
    repo auditado — quebrando `git status` limpo e o rework audit.

    O sufixo NÃO é `.json`: todo enumerador de runs (`cli_runs`,
    `cli_check`, `report_generator`, testes) faz `runs/*.json` e contaria o
    marcador como se fosse uma run. `custody.marker` é invisível a eles.
    """
    return Path(state_root) / "runs" / _CUSTODY_MARKER_NAME


def write_custody_marker(
    repo_root: Path | str,
    state_root: Path | str | None = None,
) -> Path | None:
    """Grava o PONTEIRO de custódia nos DOIS eixos (state_dir e config_dir).

    Não é âncora de evidência: é um ponteiro que permite dizer "a custódia
    desta run está em X, a sessão atual usa Y" em vez de acusar adulteração.
    Nunca é lido como prova de verde.
    """
    repo_r = resolve_filesystem_path(repo_root)
    sd_r = _canonical_state_dir_for(repo_r, state_root)
    if sd_r is None:
        return None
    if os.environ.get("HENKE_MODE", "").strip().upper() == "ANALISAR":
        if sd_r == repo_r or repo_r in sd_r.parents:
            return None
    payload = _custody_marker_payload(repo_r, sd_r)
    written: Path | None = None
    try:
        p = _custody_state_marker_path(sd_r)
        p.parent.mkdir(parents=True, exist_ok=True)
        with _file_lock(p):
            _atomic_write_json(p, payload)
        written = p
    except (OSError, ValueError):
        written = None
    try:
        p2 = _custody_dir_marker_path(repo_r)
        p2.parent.mkdir(parents=True, exist_ok=True)
        with _file_lock(p2):
            _atomic_write_json(p2, payload)
        if written is None:
            written = p2
    except (OSError, ValueError):
        pass
    return written


def read_custody_marker(state_root: Path | str | None) -> dict | None:
    """Lê o ponteiro de custódia gravado no `state_dir` (None se ausente)."""
    if state_root is None:
        return None
    try:
        p = _custody_state_marker_path(state_root)
        if not p.is_file():
            return None
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def custody_divergence(
    repo_root: Path | str,
    state_root: Path | str | None = None,
) -> str | None:
    """Mensagem `CUSTODY-LOCATION-MISMATCH` quando a sessão usa outra custódia.

    Devolve `None` quando não há divergência (ou quando nada é conhecido).
    Nunca recria âncora, nunca procura alternativa para obter verde.
    """
    repo_r = resolve_filesystem_path(repo_root)
    sd_r = _canonical_state_dir_for(repo_r, state_root)
    try:
        current_location = str(_config_dir(repo_r))
    except (OSError, ValueError):
        current_location = None

    marker = read_custody_marker(sd_r) if sd_r is not None else None
    recorded_location = marker.get("custody_location") if isinstance(marker, dict) else None
    recorded_state = marker.get("state_dir") if isinstance(marker, dict) else None
    if not recorded_location and not recorded_state:
        try:
            alt_p = _custody_dir_marker_path(repo_r)
            if alt_p.is_file():
                alt = json.loads(alt_p.read_text(encoding="utf-8"))
                if isinstance(alt, dict):
                    recorded_location = alt.get("custody_location")
                    recorded_state = alt.get("state_dir") or recorded_state
        except (OSError, ValueError):
            pass
    if isinstance(recorded_location, str) and recorded_location.strip() and current_location:
        if os.path.normcase(recorded_location) != os.path.normcase(current_location):
            return _CUSTODY_MISMATCH_TEMPLATE.format(
                recorded=recorded_location, current=current_location,
            )
    if isinstance(recorded_state, str) and recorded_state.strip() and sd_r is not None:
        current_state = os.path.normcase(str(sd_r))
        if os.path.normcase(recorded_state) != current_state:
            return _CUSTODY_MISMATCH_TEMPLATE.format(
                recorded=recorded_state, current=current_state,
            )
    return None


def _exec_tip_path(repo_root: Path | str, state_root: Path | None = None) -> Path:
    """Âncora LOCAL da ponta do exec_log chaveada por `(repo_anchor_key, state_dir)`."""
    return _config_dir(repo_root) / "exec-tips" / f"{_composite_sidecar_key(repo_root, state_root)}.json"


def _exec_tip_path_legacy(repo_root: Path | str) -> Path:
    return _config_dir(repo_root) / "exec-tips" / f"{_legacy_repo_key(repo_root)}.json"


def _legacy_tip_belongs_to_repo(cand: Path, repo_r: Path, want_sd: str | None) -> bool:
    if not cand.is_file():
        return False
    try:
        data = json.loads(cand.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return True
    if not isinstance(data, dict):
        return True
    if data.get("state_dir") and want_sd and str(data.get("state_dir")) != want_sd:
        return False
    if data.get("repo") and not _same_repo_path(data.get("repo"), repo_r):
        return False
    return True


def exec_tip_reset_paths(
    repo_root: Path | str,
    state_root: Path | None = None,
) -> list[Path]:
    """Retorna todas as âncoras exec-tips elegíveis para remoção em `henke ledger reset`."""
    repo_r = resolve_filesystem_path(repo_root)
    sd_r = _canonical_state_dir_for(repo_r, state_root)
    want_sd = os.path.normcase(str(sd_r)) if sd_r is not None else None
    primary = _exec_tip_path(repo_r, sd_r)
    paths: list[Path] = [primary]
    seen = {os.path.normcase(str(primary))}
    if _uses_default_state_dir(repo_r, sd_r):
        tips_dir = _config_dir(repo_r) / "exec-tips"
        cands = [_exec_tip_path_legacy(repo_r)]
        cands.extend(tips_dir / f"{k}.json" for k in _legacy_repo_key_variants(repo_r))
        cands.append(tips_dir / f"{_repo_anchor_key(repo_r)}.json")
        for cand in cands:
            key = os.path.normcase(str(cand))
            if key in seen:
                continue
            if _legacy_tip_belongs_to_repo(cand, repo_r, want_sd):
                seen.add(key)
                paths.append(cand)
    return paths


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
                _config_dir(repo_r) / "exec-tips" / f"{k}.json"
                for k in _legacy_repo_key_variants(repo_r)
            ] + [
                _config_dir(repo_r) / "exec-tips" / f"{_repo_anchor_key(repo_r)}.json",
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


def _approval_proof(
    run_data: dict,
    repo_root: Path | str | None = None,
) -> tuple[bool, str, str]:
    """Verifica o token local de aprovação.

    Devolve `(ok, motivo, tipo_de_prova)` onde `tipo_de_prova` ∈
    `{"none", "legacy-with-token-proof", "bound"}`.

    C-01 §3.4: `want` = {head, scope_sha256, driver, run_id, repo, spec_sha256,
    approved_by, purpose}. Bindings LEGADOS (sem `approved_by`/`purpose`) só
    são aceitos quando o token LOCAL registra um `approved_by` não-vazio —
    prova local de que um humano aprovou, ainda que o binding antigo não
    carregue a identidade. Sem identidade em binding NEM em token: recusa
    (`APPROVAL-BINDING-...`), nunca verde silencioso.
    """
    binding = run_data.get("approval_binding")
    if not isinstance(binding, dict):
        return True, "", "none"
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
            ), "none"
    _carrier = _safe_run_id(str(run_data.get("run_id") or ""))
    if binding.get("run_id") != _carrier or not _carrier:
        return False, (
            "APPROVAL-BINDING-RUN-MISMATCH: binding pertence a outra run — "
            "aprovação não é transferível"
        ), "none"
    token = _binding_token(binding)
    try:
        cfg_d = _config_dir(binding.get("repo") or repo_root)
    except (OSError, ValueError) as exc:
        return False, f"APPROVAL-TOKEN-MISSING: custódia local indisponível ({exc})", "none"
    p = cfg_d / "approvals" / f"{token}.json"
    with _file_lock(p):
        if not p.is_file():
            return False, (
                "APPROVAL-TOKEN-MISSING: nenhuma aprovação local para este binding — "
                "a run pode ter sido plantada/forjada; rode `henke approve` nesta máquina"
            ), "none"
        try:
            _raw = json.loads(p.read_text(encoding="utf-8"))
            stored = _raw.get("binding") if isinstance(_raw, dict) else None
            stored = stored if isinstance(stored, dict) else {}
        except (OSError, ValueError):
            return False, "APPROVAL-TOKEN-CORRUPT: token local ilegível", "none"
        token_approver = _raw.get("approved_by") if isinstance(_raw, dict) else None
    want = {
        "head": binding.get("head"),
        "scope_sha256": binding.get("scope_sha256"),
        "driver": binding.get("driver"),
        "run_id": binding.get("run_id"),
        "repo": binding.get("repo"),
    }
    has_identity = bool(str(binding.get("approved_by") or "").strip())
    has_purpose = bool(str(binding.get("purpose") or "").strip())
    if not has_identity and not has_purpose:
        # Binding legado: aceito SÓ com prova local de aprovador.
        if stored != want:
            return False, "APPROVAL-TOKEN-MISMATCH: token local pertence a outro binding", "none"
        if not (isinstance(token_approver, str) and token_approver.strip()):
            return False, (
                "APPROVAL-BINDING-IDENTITY-MISSING: binding legado sem 'approved_by' "
                "e token local sem aprovador registrado — aprovação sem identidade "
                "verificável; reemita a aprovação nesta máquina"
            ), "none"
        return True, "", "legacy-with-token-proof"
    want_full = _binding_fields(binding)
    if stored != want_full:
        return False, "APPROVAL-TOKEN-MISMATCH: token local pertence a outro binding", "none"
    if not has_identity:
        return False, (
            "APPROVAL-BINDING-IDENTITY-MISSING: binding sem 'approved_by' não-vazio — "
            "aprovação sem identidade verificável"
        ), "none"
    if not has_purpose:
        return False, (
            "APPROVAL-BINDING-PURPOSE-MISSING: binding sem 'purpose' — o rótulo do "
            "que foi aprovado é obrigatório no binding novo"
        ), "none"
    if not (isinstance(token_approver, str) and token_approver.strip()):
        return False, (
            "APPROVAL-BINDING-IDENTITY-MISSING: token local sem 'approved_by' — "
            "aprovação sem identidade verificável"
        ), "none"
    if token_approver.strip() != str(binding.get("approved_by")).strip():
        return False, (
            "APPROVAL-BINDING-IDENTITY-MISMATCH: 'approved_by' do token local "
            "diverge do binding da run"
        ), "none"
    return True, "", "bound"


def verify_approval_token(run_data: dict, repo_root: Path | str | None = None) -> tuple[bool, str]:
    """Verifica o comprovante LOCAL de aprovação (binding + token na máquina)."""
    ok, msg, _kind = _approval_proof(run_data, repo_root=repo_root)
    return ok, msg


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
    return _config_dir(repo_root) / "evidence-manifest" / f"{safe}.json"


def _legacy_evidence_manifest_candidates(run_id: str, run_path: Path) -> list[Path]:
    safe = _safe_run_id(run_id) or "run"
    rp = resolve_filesystem_path(run_path)
    out: list[Path] = []
    if rp.parent.name == "runs" and len(rp.parents) >= 3 and rp.parent.parent.name == ".henke":
        repo = rp.parents[2]
        for k in _legacy_repo_key_variants(repo):
            p = _config_dir(repo) / "evidence-manifest" / f"{k[:12]}-{safe}.json"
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
    anchors_d = _config_dir(repo_root) / "anchors"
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
        d = _config_dir(repo_root) / "anchors"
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
            anchored = {
                k: fields.get(k) for k in _ANCHORED_FIELDS if k in fields
            }
            for k in _CUSTODY_ANCHORED_FIELDS:
                if k in fields:
                    anchored[k] = fields.get(k)
            payload["fields"] = anchored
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
    anchors_d = _config_dir(repo_root) / "anchors"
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
    anchors_d = _config_dir(repo_root) / "anchors"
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
    anchors_d = _config_dir(repo_root) / "anchors"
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


# ---------------------------------------------------------------------------
# C-01 — sidecar de VEREDITO (separado, evolutivo, reescrito atomicamente)
# ---------------------------------------------------------------------------

def _verdict_sidecar_candidates(
    run_id: str,
    repo_root: Path | str | None = None,
    state_root: Path | str | None = None,
) -> list[Path]:
    safe = _safe_run_id(run_id) or "run"
    try:
        d = _config_dir(repo_root) / "verdicts"
    except (OSError, ValueError):
        return []
    names: list[str] = []
    if repo_root is not None:
        try:
            names.append(f"{_composite_sidecar_key(repo_root, state_root)[:16]}-{safe}.json")
        except (OSError, ValueError):
            pass
    names.append(f"{safe}.json")
    out: list[Path] = []
    for n in names:
        p = d / n
        if p not in out:
            out.append(p)
    return out


def _verdict_sidecar_path(
    run_id: str,
    repo_root: Path | str | None = None,
    state_root: Path | str | None = None,
) -> Path | None:
    cands = _verdict_sidecar_candidates(run_id, repo_root, state_root)
    return cands[0] if cands else None


def write_verdict_sidecar(
    run_data: dict,
    run_path: Path | None = None,
    repo_root: Path | str | None = None,
    state_root: Path | str | None = None,
) -> Path | None:
    """Sidecar local de VEREDITO — âncora de `outcome`/`human_approval`/`gates`.

    É SEPARADO do sidecar de nascimento (`fields`): o veredito evolui durante
    a run e é reescrito atomicamente a cada transição sancionada. `gates`
    continua mutável na run — quem congela o snapshot é este arquivo.
    """
    if not isinstance(run_data, dict):
        return None
    run_id = str(run_data.get("run_id") or (run_path.stem if run_path else ""))
    safe = _safe_run_id(run_id)
    if not safe:
        return None
    p = _verdict_sidecar_path(safe, repo_root, state_root)
    if p is None:
        return None
    gates = run_data.get("gates")
    payload = {
        "run_id": safe,
        "outcome": run_data.get("outcome"),
        "human_approval": human_approval_of(run_data),
        "gates": gates if isinstance(gates, dict) else {},
        "fields": list(_VERDICT_ANCHORED_FIELDS),
        "updated_at": _now_iso(),
    }
    if "verified_snapshot_sha256" in run_data:
        payload["verified_snapshot_sha256"] = run_data.get("verified_snapshot_sha256")
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with _file_lock(p):
            _atomic_write_json(p, payload)
        return p
    except (OSError, ValueError):
        return None


def load_verdict_sidecar(
    run_id: str,
    repo_root: Path | str | None = None,
    state_root: Path | str | None = None,
) -> dict | None:
    """Lê o sidecar local de veredito (None se ausente/inválido)."""
    safe = _safe_run_id(run_id)
    if not safe:
        return None
    for cand in _verdict_sidecar_candidates(safe, repo_root, state_root):
        if not cand.is_file():
            continue
        try:
            data = json.loads(cand.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("run_id") == safe:
            return data
    return None


def verdict_sidecar_divergence(run_data: dict, sidecar: dict | None) -> list[str]:
    """Campos de veredito que divergem do sidecar local (adulteração mid-run)."""
    if not isinstance(sidecar, dict):
        return []
    out: list[str] = []
    if sidecar.get("outcome") != run_data.get("outcome"):
        out.append("outcome")
    if sidecar.get("human_approval") != human_approval_of(run_data):
        out.append("human_approval")
    sc_gates = sidecar.get("gates")
    run_gates = run_data.get("gates")
    if not isinstance(sc_gates, dict) or not isinstance(run_gates, dict):
        if sc_gates != run_gates:
            out.append("gates")
    elif sc_gates != run_gates:
        out.append("gates")
    if _snapshot_sidecar_diverges(run_data, sidecar):
        out.append("verified_snapshot_sha256")
    return out


def _snapshot_sidecar_diverges(run_data: dict, sidecar: dict) -> bool:
    if "verified_snapshot_sha256" not in sidecar and "verified_snapshot_sha256" not in run_data:
        return False
    return sidecar.get("verified_snapshot_sha256") != run_data.get("verified_snapshot_sha256")


# --- Custódia HMAC independente de transição exec_log v2 -> v3 ---

_V2_SEAL_SCHEMA = "henke.ledger_v2_seal.v1"


def _v2_seal_path(repo_root: Path | str, state_root: Path | str | None = None) -> Path:
    repo_r = resolve_filesystem_path(repo_root)
    sd_r = _canonical_state_dir_for(repo_r, state_root)
    return _config_dir(repo_r) / "ledger-v2-seals" / f"{_composite_sidecar_key(repo_r, sd_r)}.json"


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
