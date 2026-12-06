"""rs_mutations.py — Transações de estado de run: init_run, record_gate, amend_scope, approve_run."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import sys

from henke.rs_custody import (
    _ANCHORED_FIELDS,
    _append_evidence_manifest,
    load_anchor_sidecar,
    write_anchor_sidecar,
    write_approval_token,
)
from henke.rs_git import (
    _git_head,
    _git_ignored,
    _git_ignored_hashes,
    _git_untracked,
)
from henke.rs_io import (
    _atomic_write_json,
    _file_lock,
    _now_iso,
    _repo_root_for_run,
    _safe_run_id,
    atomic_write_bytes,
)
from henke.rs_verify import derive_run_outcome
from henke.state_paths import state_dir
from henke.winpath import (
    is_reparse_path,
    resolve_filesystem_path,
    safe_regular_file,
)


def _assert_not_analisar_internal(repo_root: Path | None, target_path: Path) -> None:
    if os.environ.get("HENKE_MODE", "").strip().upper() != "ANALISAR":
        return
    if repo_root is None:
        return
    repo_r = resolve_filesystem_path(repo_root)
    tgt_r = resolve_filesystem_path(target_path)
    if tgt_r == repo_r or repo_r in tgt_r.parents:
        raise ValueError(
            "modo ANALISAR não pode gravar artefatos de run dentro do repositório "
            "auditado; defina HENKE_STATE_DIR externo"
        )


def _validate_run_target(run_path: Path, repo_root: Path | None = None) -> Path:
    raw = Path(run_path)
    for node in (raw, raw.parent, raw.parent.parent):
        if is_reparse_path(node):
            raise ValueError(f"symlink/junction recusado em caminho de run: {node}")
    if repo_root is not None:
        repo_r = resolve_filesystem_path(repo_root)
        sd = state_dir(repo_r)
        local_mode = os.path.normcase(str(sd)) == os.path.normcase(str(repo_r / ".henke"))
        root_guard = repo_r if local_mode else sd
        safe_regular_file(raw, root_guard)
    else:
        try:
            st = raw.lstat()
        except FileNotFoundError:
            st = None
        if st is not None:
            if not stat.S_ISREG(st.st_mode):
                raise ValueError(f"tipo de arquivo inválido para run: {raw}")
            if st.st_nlink != 1:
                raise ValueError(f"hardlink recusado em arquivo de run: {raw}")
    return resolve_filesystem_path(raw)


def init_run(
    repo_root: Path,
    run_id: str,
    mode: str = "EXECUTAR",
    archetype: str = "CARPINTEIRO",
    spec_path: str | None = None,
    requires_human_auth: bool = False,
    mandatory_gates: list[str] | None = None,
) -> Path:
    """Inicializa `<state_dir>/runs/<run_id>.json` com escrita atômica e confinamento."""
    safe_id = _safe_run_id(run_id)
    if not safe_id:
        raise ValueError("run_id inválido")
    repo_r = resolve_filesystem_path(repo_root)
    sd = state_dir(repo_r)
    _assert_not_analisar_internal(repo_r, sd)
    local_mode = os.path.normcase(str(sd)) == os.path.normcase(str(repo_r / ".henke"))
    raw_sd = (repo_r / ".henke") if local_mode else sd
    raw_run = raw_sd / "runs" / f"{safe_id}.json"
    run_path = _validate_run_target(raw_run, repo_root=repo_r)
    if run_path.is_file():
        raise FileExistsError(f"run já existe (não sobrescrevo silenciosamente): {run_path}")
    now = _now_iso()
    head_start = _git_head(repo_r)
    spec_sha256 = None
    if spec_path:
        try:
            import importlib.util as _ilu
            _sd_p = Path(__file__).resolve().with_name("spec_drift.py")
            _spec = _ilu.spec_from_file_location("henke_spec_drift", str(_sd_p))
            _sd_mod = _ilu.module_from_spec(_spec) if _spec else None
            if _sd_mod is not None:
                _spec.loader.exec_module(_sd_mod)  # type: ignore[union-attr]
            compute_spec_hash = getattr(_sd_mod, "compute_spec_hash", None)
        except (ImportError, AttributeError, OSError) as _sd_exc:
            compute_spec_hash = None  # type: ignore[assignment]
            if spec_path:
                print(
                    f"AVISO: spec_drift indisponível ({_sd_exc}) — "
                    f"spec_sha256 não ancorado para '{spec_path}'.",
                    file=sys.stderr,
                )
        if compute_spec_hash is not None:  # type: ignore[truthy-function]
            try:
                _sp = Path(spec_path)
                _sp = _sp if _sp.is_absolute() else (repo_r / _sp)
                spec_sha256 = compute_spec_hash(resolve_filesystem_path(_sp))
            except (OSError, UnicodeDecodeError):
                spec_sha256 = None
    data: dict = {
        "version": 1,
        "run_id": safe_id,
        "repo_root": str(repo_r),
        "mode": mode,
        "archetype": archetype,
        "spec_path": spec_path,
        "spec_sha256": spec_sha256,
        "head_start": head_start,
        "ignored_start": _git_ignored(repo_r),
        "ignored_start_hashes": _git_ignored_hashes(repo_r),
        "untracked_start": _git_untracked(repo_r),
        "created_at": now,
        "updated_at": now,
        "requires_human_auth": bool(requires_human_auth),
        "human_approval": "pending" if requires_human_auth else "not_required",
        "review_status": "not_required",
        "gates": {},
        "scope_amendments": [],
    }
    if mandatory_gates is not None:
        data["mandatory_gates"] = list(mandatory_gates)
    derived, reasons = derive_run_outcome(data, repo_root=repo_r)
    data["outcome"] = derived
    data["reasons"] = reasons
    with _file_lock(run_path):
        _validate_run_target(raw_run, repo_root=repo_r)
        if run_path.is_file():
            raise FileExistsError(
                f"run já existe (não sobrescrevo silenciosamente): {run_path}"
            )
        _atomic_write_json(run_path, data)
    write_anchor_sidecar(
        safe_id,
        spec_path,
        spec_sha256,
        head_start,
        repo_root=repo_r,
        fields=data,
        state_root=sd,
    )
    return run_path


def _load_run(run_path: Path) -> dict:
    p = _validate_run_target(run_path)
    if not p.is_file():
        raise FileNotFoundError(f"Arquivo de run não encontrado: {p}")
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Conteúdo da run não é um objeto JSON")
    return data


def record_gate(
    run_path: Path,
    gate_name: str,
    exit_code: int,
    summary: str = "",
    *,
    command: str | None = None,
    evidence_file: str | Path | None = None,
    manual: bool = False,
    external: bool = False,
) -> dict:
    """Registra o veredito de um portão na run e recalcula o outcome derivado."""
    has_cmd = bool(command and str(command).strip())
    has_ev = evidence_file is not None and str(evidence_file).strip() != ""
    if has_cmd != has_ev:
        raise ValueError(
            "evidência incompleta: informe command E evidence_file juntos "
            "(ou nenhum dos dois para atestação manual)"
        )
    raw_run_p = Path(run_path)
    resolved_run_p = _validate_run_target(raw_run_p)
    repo_r = _repo_root_for_run(resolved_run_p)
    _assert_not_analisar_internal(repo_r, resolved_run_p)

    evidence_path: Path | None = None
    evidence_sha: str | None = None
    if has_cmd and has_ev:
        evidence_path = Path(str(evidence_file))
        if is_reparse_path(evidence_path):
            raise ValueError(f"evidence-file não pode ser symlink/junction: {evidence_path}")
        if not evidence_path.is_file():
            raise FileNotFoundError(f"evidence-file inexistente: {evidence_path}")
        st_ev_src = evidence_path.lstat()
        if not stat.S_ISREG(st_ev_src.st_mode) or st_ev_src.st_nlink != 1:
            raise ValueError(f"evidence-file deve ser regular sem hardlink: {evidence_path}")
        evidence_sha = None

    with _file_lock(resolved_run_p):
        data = _load_run(raw_run_p)
        gates = data.setdefault("gates", {})
        if not isinstance(gates, dict):
            gates = {}
            data["gates"] = gates
        if evidence_path is not None:
            run_id = resolved_run_p.stem
            state_root = raw_run_p.parent.parent
            ev_parent = state_root / "evidence"
            if is_reparse_path(state_root) or is_reparse_path(ev_parent):
                raise ValueError(f"diretório de evidência é symlink/junction: {ev_parent}")
            ev_run_dir = ev_parent / run_id
            if is_reparse_path(ev_run_dir):
                raise ValueError(f"diretório de evidência da run é symlink/junction: {ev_run_dir}")
            ev_root = resolve_filesystem_path(ev_run_dir)
            if ev_root.parent.parent != resolve_filesystem_path(state_root):
                raise ValueError(f"diretório de evidência escapa de state_dir: {ev_root}")
            try:
                resolved = resolve_filesystem_path(evidence_path)
            except Exception as exc:
                raise ValueError(f"evidence-file inválido: {exc}") from exc
            source_resolved = resolved
            if not (resolved == ev_root or ev_root in resolved.parents):
                ev_root.mkdir(parents=True, exist_ok=True)
                if is_reparse_path(ev_parent) or is_reparse_path(ev_root):
                    raise ValueError(f"diretório de evidência inseguro: {ev_root}")
                safe_gate = "".join(c if c.isalnum() or c in "._-" else "_" for c in gate_name)
                confined = resolve_filesystem_path(ev_root / f"{safe_gate}__{resolved.name}")
                if not (confined == ev_root or ev_root in confined.parents):
                    raise ValueError(f"evidence-file fora do confinamento: {evidence_path}")
                safe_regular_file(confined, resolve_filesystem_path(state_root))
                try:
                    ev_bytes = resolved.read_bytes()
                    atomic_write_bytes(confined, ev_bytes)
                    evidence_sha = hashlib.sha256(ev_bytes).hexdigest()
                except OSError as exc:
                    raise ValueError(f"falha ao confinar evidência: {exc}") from exc
                evidence_path = confined
            else:
                safe_regular_file(resolved, resolve_filesystem_path(state_root))
            for other, o_info in gates.items():
                if (
                    other != gate_name
                    and isinstance(o_info, dict)
                    and o_info.get("evidence_source")
                    and str(o_info["evidence_source"]) == str(source_resolved)
                ):
                    raise ValueError(
                        f"mesmo arquivo-fonte já registrado pelo portão '{other}'"
                    )
            if evidence_sha is None:
                evidence_sha = hashlib.sha256(evidence_path.read_bytes()).hexdigest()
        entry: dict = {
            "exit_code": int(exit_code),
            "summary": summary,
            "recorded_at": _now_iso(),
        }
        if external:
            entry["external"] = True
        if evidence_sha is not None:
            entry["command"] = str(command)
            entry["evidence_file"] = str(evidence_path)
            entry["evidence_sha256"] = evidence_sha
            entry["evidence_source"] = str(source_resolved)
        if manual:
            entry["manual"] = True
            existing = gates.get(gate_name)
            if isinstance(existing, dict) and existing.get("evidence_sha256"):
                raise ValueError(
                    f"portão '{gate_name}' já possui tríade física — "
                    "registro manual não pode sobrescrevê-la"
                )
        try:
            _append_evidence_manifest(
                resolved_run_p.stem,
                gate_name,
                str(evidence_path) if evidence_sha is not None else None,
                evidence_sha,
                str(command) if evidence_sha is not None else None,
                int(exit_code),
                manual,
                external,
                resolved_run_p,
                repo_root=repo_r,
            )
        except OSError as exc:
            raise ValueError(
                f"falha ao gravar manifesto de evidência local: {exc}"
            ) from exc
        gates[gate_name] = entry
        if Path(str(gate_name)).stem == "goldfish_review":
            if int(exit_code) == 0 and evidence_sha is not None and not manual:
                data["review_status"] = "goldfish_certified"
            else:
                data["review_status"] = "goldfish_unavailable"
        derived, reasons = derive_run_outcome(data, repo_root=repo_r)
        data["outcome"] = derived
        data["reasons"] = reasons
        data["updated_at"] = _now_iso()
        _atomic_write_json(resolved_run_p, data)
    return data


def amend_scope(run_path: Path, file_rel: str, reason: str) -> dict:
    """Adiciona uma emenda de escopo auditada à run e recalcula o outcome."""
    resolved_run_p = _validate_run_target(run_path)
    repo_r = _repo_root_for_run(resolved_run_p)
    _assert_not_analisar_internal(repo_r, resolved_run_p)
    with _file_lock(resolved_run_p):
        data = _load_run(run_path)
        amendments = data.setdefault("scope_amendments", [])
        if not isinstance(amendments, list):
            amendments = []
            data["scope_amendments"] = amendments
        amendments.append({
            "file": file_rel.replace("\\", "/").strip(),
            "reason": reason.strip(),
            "amended_at": _now_iso(),
        })
        derived, reasons = derive_run_outcome(data, repo_root=repo_r)
        data["outcome"] = derived
        data["reasons"] = reasons
        data["updated_at"] = _now_iso()
        _atomic_write_json(resolved_run_p, data)
    return data


def approve_run(
    run_path: Path,
    approver: str = "human",
    expected: dict | None = None,
    expected_head: str | None = None,
) -> dict:
    """Registra aprovação humana explícita para destravar runs com requires_human_auth."""
    resolved_run_p = _validate_run_target(run_path)
    _rr = _repo_root_for_run(resolved_run_p)
    _assert_not_analisar_internal(_rr, resolved_run_p)
    with _file_lock(resolved_run_p):
        data = _load_run(run_path)
        if expected is not None and data != expected:
            raise ValueError(
                "APPROVE-TOCTOU: a run mudou entre o resumo exibido e a "
                "gravação da aprovação — aprovação recusada"
            )
        if _rr is None:
            raise ValueError(
                "APPROVE-UNANCHORED: run fora de state_dir/runs/ não tem repo "
                "resolvível — recusado aprovar run sem custódia"
            )
        _sc = load_anchor_sidecar(
            _safe_run_id(resolved_run_p.stem),
            repo_root=_rr,
            state_root=resolved_run_p.parent.parent,
        )
        _sc_fields = (_sc or {}).get("fields") or {}
        if not _sc_fields:
            raise ValueError(
                "APPROVE-SIDECAR-MISSING: run sem sidecar local de âncora — "
                "aprovação recusada (init_run não rodou aqui?)"
            )
        _drift = [
            f for f in _ANCHORED_FIELDS
            if f in _sc_fields and (
                type(_sc_fields[f]) is not type(data.get(f))
                or _sc_fields[f] != data.get(f)
            )
        ]
        if _drift:
            raise ValueError(
                "ANCHOR-DRIFT: campos da run divergem do sidecar local "
                f"({', '.join(_drift)}) — aprovação recusada"
            )
        _b = data.get("approval_binding")
        if not isinstance(_b, dict):
            raise ValueError(
                "APPROVAL-BINDING-MISSING: run sem approval_binding — "
                "nada a vincular; aprovação recusada"
            )
        if _b.get("run_id") != _safe_run_id(resolved_run_p.stem):
            raise ValueError(
                "APPROVAL-BINDING-RUN-MISMATCH: binding não pertence a esta "
                "run — aprovação recusada"
            )
        if (
            not isinstance(_b.get("repo"), str)
            or not _b["repo"].strip()
            or os.path.normcase(str(resolve_filesystem_path(_rr)))
            != os.path.normcase(str(resolve_filesystem_path(_b["repo"])))
        ):
            raise ValueError(
                "APPROVAL-BINDING-REPO-MISMATCH: binding pertence a outro "
                "repositório — aprovação recusada"
            )
        _BINDING_KEYS = {
            "head", "scope_sha256", "driver", "run_id", "repo",
            "bound_at", "dirty_start",
        }
        data["approval_binding"] = {k: v for k, v in _b.items() if k in _BINDING_KEYS}
        data["human_approval"] = "approved"
        data["approved_by"] = approver.strip() or "human"
        data["approved_at"] = _now_iso()
        approved_head = _git_head(_rr)
        if expected_head is not None and approved_head != expected_head:
            raise ValueError(
                "APPROVE-HEAD-TOCTOU: HEAD mudou entre o resumo exibido e a "
                "aprovação — recusado; releia o resumo e tente de novo"
            )
        data["approved_head"] = approved_head
        if isinstance(data.get("approval_binding"), dict):
            data["approval_binding"]["head"] = approved_head
        derived, reasons = derive_run_outcome(data, repo_root=_rr)
        data["outcome"] = derived
        data["reasons"] = reasons
        data["updated_at"] = _now_iso()
        _atomic_write_json(resolved_run_p, data)
        if isinstance(data.get("approval_binding"), dict):
            if write_approval_token(
                data["approval_binding"], data["approved_by"], resolved_run_p
            ) is None:
                raise OSError("falha ao gravar o token de aprovação local")
    return data
