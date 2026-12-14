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
    _approval_purpose,
    _append_evidence_manifest,
    _same_repo_path,
    confine_repo_path,
    custody_identity,
    custody_location,
    load_anchor_sidecar,
    manual_scope_sha256,
    read_spec_digest_and_scope,
    review_level_of,
    write_anchor_sidecar,
    write_approval_token,
    write_custody_marker,
    write_verdict_sidecar,
)
from henke.rs_git import (
    _git_head,
    _git_ignored,
    _git_ignored_hashes,
    _git_untracked,
    _tracked_dirty_snapshot,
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


def _read_project_test_cmd(repo_root: Path) -> str | None:
    """Lê test_cmd explícito de .henke/PROJECT.json confinado ao repo, sem inventar."""
    proj, conf_err = confine_repo_path(repo_root, Path(".henke") / "PROJECT.json")
    if conf_err or proj is None:
        return None
    try:
        doc = json.loads(proj.read_text(encoding="utf-8"))
        val = doc.get("test_cmd") if isinstance(doc, dict) else None
        return val.strip() if isinstance(val, str) and val.strip() else None
    except (OSError, ValueError):
        return None


def _ensure_henke_runs_confined(repo_resolved: Path) -> None:
    for rel in (".henke", str(Path(".henke") / "runs")):
        _, err = confine_repo_path(repo_resolved, rel, require_file=False)
        if err:
            raise ValueError(f"CUSTODY-UNSAFE: '{rel}' é symlink/junction ou resolve fora do repo")


def init_run(
    repo_root: Path,
    run_id: str,
    mode: str = "EXECUTAR",
    archetype: str = "CARPINTEIRO",
    spec_path: str | None = None,
    requires_human_auth: bool = False,
    mandatory_gates: list[str] | None = None,
    *,
    scope_paths: list[str] | None = None,
    prompt: str | None = None,
    driver: str | None = None,
    test_cmd: str | None = None,
) -> Path:
    """Inicializa `<state_dir>/runs/<run_id>.json` com escrita atômica, confinamento e binding."""
    safe_id = _safe_run_id(run_id)
    if not safe_id:
        raise ValueError("run_id inválido")
    repo_r = resolve_filesystem_path(repo_root)
    sd = state_dir(repo_r)
    _assert_not_analisar_internal(repo_r, sd)
    local_mode = os.path.normcase(str(sd)) == os.path.normcase(str(repo_r / ".henke"))
    if local_mode:
        _ensure_henke_runs_confined(repo_r)
    raw_sd = (repo_r / ".henke") if local_mode else sd
    raw_run = raw_sd / "runs" / f"{safe_id}.json"
    run_path = _validate_run_target(raw_run, repo_root=repo_r)
    if run_path.is_file():
        raise FileExistsError(f"run já existe (não sobrescrevo silenciosamente): {run_path}")
    now = _now_iso()
    head_start = _git_head(repo_r)
    spec_sha256, parsed_scope, spec_err = read_spec_digest_and_scope(repo_r, spec_path)
    if spec_path and spec_err in ("SPEC-OUTSIDE-REPO", "SPEC-SYMLINK"):
        raise ValueError(
            f"SPEC-PATH-UNSAFE: '{spec_path}' ({spec_err}) — fora do repositório ou reparse point"
        )
    if spec_path and spec_err:
        print(
            f"AVISO: spec '{spec_path}' indisponível ({spec_err}) — "
            "spec_sha256 não ancorado.",
            file=sys.stderr,
        )
    resolved_scope: list[str] | None = None
    if scope_paths is not None:
        cleaned = [str(s).replace("\\", "/").strip() for s in scope_paths if str(s).strip()]
        resolved_scope = cleaned or None
    elif parsed_scope:
        resolved_scope = parsed_scope
    resolved_test_cmd = (
        test_cmd.strip()
        if isinstance(test_cmd, str) and test_cmd.strip()
        else _read_project_test_cmd(repo_r)
    )
    gates_list = list(mandatory_gates) if mandatory_gates is not None else None
    scope_fp = manual_scope_sha256(
        mode=mode,
        archetype=archetype,
        spec_path=spec_path,
        spec_sha256=spec_sha256,
        scope_paths=resolved_scope,
        mandatory_gates=gates_list,
        requires_human_auth=bool(requires_human_auth),
        prompt=prompt,
        driver=driver,
        test_cmd=resolved_test_cmd,
    )
    # C-13/F-03: a custódia local tem de estar FORA do repo auditado. Se a
    # configuração apontar para dentro, a run não nasce (fail-closed).
    custody_loc = custody_location(repo_r)
    custody_id = custody_identity(repo_r, sd)
    data: dict = {
        "version": 1,
        "run_id": safe_id,
        "flow": "manual",
        "repo_root": str(repo_r),
        "mode": mode,
        "archetype": archetype,
        "spec_path": spec_path,
        "spec_sha256": spec_sha256,
        "head_start": head_start,
        "ignored_start": (_ign_start := _git_ignored(repo_r)),
        "ignored_start_hashes": _git_ignored_hashes(repo_r, names=_ign_start),
        "untracked_start": _git_untracked(repo_r),
        "created_at": now,
        "updated_at": now,
        "requires_human_auth": bool(requires_human_auth),
        "human_approval": "pending" if requires_human_auth else "not_required",
        "review_status": "not_required",
        "review_level": "none",
        "custody_location": custody_loc,
        "custody_identity": custody_id,
        "gates": {},
        "scope_amendments": [],
        "approval_binding": {
            "head": head_start,
            "scope_sha256": scope_fp,
            "spec_sha256": spec_sha256,
            "driver": driver,
            "run_id": safe_id,
            "repo": str(repo_r),
            "dirty_start": _tracked_dirty_snapshot(repo_r),
            "bound_at": now,
        },
    }
    if resolved_scope is not None:
        data["scope_paths"] = resolved_scope
    if prompt is not None:
        data["prompt"] = prompt
    if driver is not None:
        data["driver"] = driver
    if resolved_test_cmd is not None:
        data["test_cmd"] = resolved_test_cmd
    if gates_list is not None:
        data["mandatory_gates"] = gates_list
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
        binding_scope_sha256=scope_fp,
    )
    write_custody_marker(repo_r, state_root=sd)
    write_verdict_sidecar(data, run_path=run_path, repo_root=repo_r, state_root=sd)
    return run_path


def _load_run(run_path: Path) -> dict:
    p = _validate_run_target(run_path)
    if not p.is_file():
        raise FileNotFoundError(f"Arquivo de run não encontrado: {p}")
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Conteúdo da run não é um objeto JSON")
    return data


def _norm_command(value: object) -> str:
    """Normaliza comando para comparação: colapsa espaços, tira aspas."""
    return " ".join(str(value or "").split())


def _verify_exec_log_link(
    state_root: Path,
    seq: int,
    *,
    run_id: str,
    gate: str,
    command: str,
    exit_code: int,
    evidence_sha256: str,
) -> None:
    """Confere os cinco campos de §2.14.2 na linha ``seq`` de ``exec_log.jsonl``.

    Fail-closed: divergência **ou ausência** de qualquer campo →
    ``GATE-EXEC-UNLINKED`` com o campo no motivo. Nunca aceito por omissão.

    Hash de stdout sozinho não distingue "este portão, nesta run" de "alguma
    execução que produziu bytes iguais" — daí os cinco.
    """
    log_p = state_root / "exec_log.jsonl"
    if not log_p.is_file():
        raise ValueError(
            f"GATE-EXEC-UNLINKED: exec_log.jsonl ausente em {state_root} — "
            "nenhuma execução para vincular"
        )
    lines = log_p.read_text(encoding="utf-8").splitlines()
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 0 or seq >= len(lines):
        raise ValueError(
            f"GATE-EXEC-UNLINKED: exec_log_seq {seq!r} fora do range "
            f"(0..{len(lines) - 1}) — linha inexistente"
        )
    try:
        rec = json.loads(lines[seq])
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"GATE-EXEC-UNLINKED: linha {seq} de exec_log.jsonl não é JSON válido ({exc})"
        ) from exc
    if not isinstance(rec, dict):
        raise ValueError(
            f"GATE-EXEC-UNLINKED: linha {seq} de exec_log.jsonl não é um objeto"
        )

    # Campos exigidos. `cmd`/`exit` são os nomes históricos — audit_ledger.py
    # (proibido) lê a cadeia prev_hash/entry_hash, então não são renomeados.
    checks = (
        ("run_id", rec.get("run_id"), run_id),
        ("gate", rec.get("gate"), gate),
        ("command", rec.get("command", rec.get("cmd")), _norm_command(command)),
        ("exit_code", rec.get("exit_code", rec.get("exit")), int(exit_code)),
        ("stdout_sha256", rec.get("stdout_sha256"), evidence_sha256),
    )
    for field, got, want in checks:
        if got is None:
            raise ValueError(
                f"GATE-EXEC-UNLINKED: campo '{field}' ausente na linha {seq} de "
                "exec_log.jsonl — ausência nunca é aceita por omissão"
            )
        got_n = _norm_command(got) if field == "command" else got
        if got_n != want:
            raise ValueError(
                f"GATE-EXEC-UNLINKED: campo '{field}' diverge — "
                f"exec_log={got!r} record_gate={want!r}"
            )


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
    exec_log_seq: int | None = None,
    waiver_evidence: dict | None = None,
    review_meta: dict | None = None,
) -> dict:
    """Registra o veredito de um portão na run e recalcula o outcome derivado.

    ``exec_log_seq`` (E2, §2.14.2): índice da linha de ``exec_log.jsonl`` que
    produziu esta evidência. Exigido quando ``command`` está presente. A linha
    precisa casar ``run_id``, ``gate``, ``command``, ``exit_code`` e
    ``stdout_sha256``; divergência ou ausência de qualquer um →
    ``GATE-EXEC-UNLINKED`` (fail-closed, nunca aceito por omissão).

    ``waiver_evidence`` (C-12, §2.8): bloco de EVIDÊNCIA da dispensa de
    dívida histórica. Sem ele, um ``exit 3`` de portão não-n/a-capable é
    ``blocked`` — o booleano ``historical_debt_waived`` não é prova.

    ``review_meta`` (C-02, §2.7): eixos extras da revisão Goldfish
    (quórum, evidência externa, aprovador).
    """
    has_cmd = bool(command and str(command).strip())
    has_ev = evidence_file is not None and str(evidence_file).strip() != ""
    if has_cmd != has_ev:
        raise ValueError(
            "evidência incompleta: informe command E evidence_file juntos "
            "(ou nenhum dos dois para atestação manual)"
        )
    if has_cmd and exec_log_seq is None:
        raise ValueError(
            "GATE-EXEC-UNLINKED: command exige exec_log_seq apontando para a "
            "linha de exec_log.jsonl que produziu a evidência — sem ela o "
            "vínculo não é verificável"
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
        # E2 §2.14.1: `manual=True` é proibido para portão obrigatório. Portão
        # obrigatório sempre tem execução efetiva — não existe "pulado".
        _mand = data.get("mandatory_gates") or data.get("gates_required")
        if manual and isinstance(_mand, list):
            _mand_stems = {Path(str(m)).stem for m in _mand}
            if gate_name in _mand or Path(str(gate_name)).stem in _mand_stems:
                raise ValueError(
                    f"GATE-MANUAL-NOT-EXECUTABLE: portão obrigatório '{gate_name}' "
                    "não aceita atestação manual — exige execução efetiva"
                )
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
            # E2 §2.14.2: confere os cinco campos na linha de exec_log.jsonl.
            # Depois do hash, para comparar stdout_sha256 com a evidência real.
            _verify_exec_log_link(
                raw_run_p.parent.parent,
                exec_log_seq,
                run_id=resolved_run_p.stem,
                gate=gate_name,
                command=str(command),
                exit_code=int(exit_code),
                evidence_sha256=evidence_sha,
            )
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
            entry["exec_log_seq"] = exec_log_seq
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
        if isinstance(waiver_evidence, dict) and waiver_evidence:
            entry["waiver_evidence"] = waiver_evidence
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
            _meta = review_meta if isinstance(review_meta, dict) else {}
            _certified = bool(int(exit_code) == 0 and evidence_sha is not None and not manual)
            _external_ev = bool(_meta.get("external_evidence"))
            if _certified:
                data["review_status"] = "goldfish_certified"
                data["review_level"] = "external-evidence" if _external_ev else "recorded"
            else:
                data["review_status"] = "goldfish_unavailable"
                data["review_level"] = "none"
            # Eixo 2 — independência DECLARADA (string; não é prova de independência).
            if _meta.get("agent_id"):
                data["review_agent_id"] = str(_meta.get("agent_id"))
            # Eixo 4 — quórum M/N explícito (nunca "len > 0").
            if _meta.get("quorum_required") is not None:
                data["quorum_required"] = int(_meta.get("quorum_required"))
                data["quorum_met"] = bool(_meta.get("quorum_met"))
            else:
                data["quorum_required"] = None
                data["quorum_met"] = None
            # Eixo 4 → eixo 5: sem quórum atingido NÃO há aprovação da revisão
            # (quórum declarado e não atingido nunca vira "aprovado").
            _quorum_ok = (
                data.get("quorum_required") is None
                or data.get("quorum_met") is True
            )
            # Eixo 5 — aprovação da revisão (campo PRÓPRIO, distinto do registro).
            data["review_approved"] = bool(
                _certified and _quorum_ok and _meta.get("review_approved", True)
            )
            data["approval_level"] = str(
                _meta.get("approval_level")
                or ("external-authority" if _external_ev else "local-cooperative")
            )
        derived, reasons = derive_run_outcome(data, repo_root=repo_r)
        data["outcome"] = derived
        data["reasons"] = reasons
        data["updated_at"] = _now_iso()
        _atomic_write_json(resolved_run_p, data)
        write_custody_marker(repo_r, state_root=resolved_run_p.parent.parent)
        write_verdict_sidecar(
            data, run_path=resolved_run_p, repo_root=repo_r,
            state_root=resolved_run_p.parent.parent,
        )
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
        write_verdict_sidecar(
            data, run_path=resolved_run_p, repo_root=repo_r,
            state_root=resolved_run_p.parent.parent,
        )
    return data


def _validate_approval_spec_and_binding(
    data: dict,
    run_path: Path,
    repo_root: Path,
    sidecar: dict,
    binding: dict,
    expected_spec_sha256: str | None,
) -> None:
    """Valida âncoras de sidecar, integridade da spec em disco e binding."""
    del run_path
    for top_field in ("spec_path", "spec_sha256", "head_start"):
        if top_field in sidecar and data.get(top_field) != sidecar[top_field]:
            raise ValueError(
                f"ANCHOR-DRIFT: '{top_field}' diverge do sidecar local — aprovação recusada"
            )
    anchored_spec_sha = sidecar.get("spec_sha256") or data.get("spec_sha256")
    if expected_spec_sha256 is not None and anchored_spec_sha != expected_spec_sha256:
        raise ValueError(
            "APPROVE-SPEC-MISMATCH: spec_sha256 da run diverge do esperado — aprovação recusada"
        )
    spec_rel = data.get("spec_path") or sidecar.get("spec_path")
    if spec_rel:
        if not anchored_spec_sha:
            raise ValueError(
                "APPROVE-SPEC-UNANCHORED: spec declarada sem spec_sha256 ancorado — aprovação recusada"
            )
        disk_sha, _, spec_err = read_spec_digest_and_scope(repo_root, str(spec_rel))
        if spec_err or disk_sha != anchored_spec_sha:
            raise ValueError(
                f"APPROVE-SPEC-DRIFT: spec '{spec_rel}' ausente ou modificada em disco ({spec_err or 'sha256 diverge'}) — aprovação recusada"
            )
    sc_binding_sha = sidecar.get("binding_scope_sha256")
    if sc_binding_sha and binding.get("scope_sha256") != sc_binding_sha:
        raise ValueError(
            "APPROVAL-BINDING-TAMPERED: scope_sha256 do binding diverge do sidecar local — aprovação recusada"
        )
    if data.get("flow") == "manual":
        exp_fp = manual_scope_sha256(
            mode=str(data.get("mode") or ""),
            archetype=str(data.get("archetype") or ""),
            spec_path=data.get("spec_path"),
            spec_sha256=data.get("spec_sha256"),
            scope_paths=data.get("scope_paths"),
            mandatory_gates=data.get("mandatory_gates"),
            requires_human_auth=bool(data.get("requires_human_auth")),
            prompt=data.get("prompt"),
            driver=data.get("driver"),
            test_cmd=data.get("test_cmd"),
        )
        if binding.get("scope_sha256") != exp_fp or binding.get("driver") != data.get("driver"):
            raise ValueError(
                "APPROVAL-BINDING-TAMPERED: approval_binding diverge dos parâmetros vinculados da run manual — aprovação recusada"
            )
        if (
            isinstance(data.get("human_approval"), str)
            and data.get("human_approval") != "approved"
            and binding.get("head") != sidecar.get("head_start")
        ):
            raise ValueError(
                "APPROVAL-BINDING-TAMPERED: binding.head diverge de head_start pré-aprovação — aprovação recusada"
            )


def approve_run(
    run_path: Path,
    approver: str = "human",
    expected: dict | None = None,
    expected_head: str | None = None,
    expected_spec_sha256: str | None = None,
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
        if not _same_repo_path(_b.get("repo"), resolve_filesystem_path(_rr)):
            raise ValueError(
                "APPROVAL-BINDING-REPO-MISMATCH: binding pertence a outro "
                "repositório — aprovação recusada"
            )
        _validate_approval_spec_and_binding(
            data, resolved_run_p, _rr, _sc or {}, _b, expected_spec_sha256,
        )
        _BINDING_KEYS = {
            "head", "scope_sha256", "spec_sha256", "driver", "run_id", "repo",
            "bound_at", "dirty_start", "approved_by", "purpose",
        }
        data["approval_binding"] = {k: v for k, v in _b.items() if k in _BINDING_KEYS}
        data["human_approval"] = "approved"
        data["approved_by"] = approver.strip() or "human"
        data["approved_at"] = _now_iso()
        # C-01 §3.4: o binding novo carrega a IDENTIDADE de quem aprovou e o
        # RÓTULO honesto do que foi aprovado (`purpose` é rótulo, não prova).
        if isinstance(data.get("approval_binding"), dict):
            data["approval_binding"]["approved_by"] = data["approved_by"]
            data["approval_binding"]["purpose"] = _approval_purpose(data)
            if data.get("spec_sha256") is not None:
                data["approval_binding"]["spec_sha256"] = data.get("spec_sha256")
        # C-02: aprovação humana da run com revisão registrada = revisão aprovada.
        if review_level_of(data) in ("recorded", "external-evidence"):
            data["review_level"] = "approved"
            data["review_approved"] = True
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
        write_custody_marker(_rr, state_root=resolved_run_p.parent.parent)
        write_verdict_sidecar(
            data, run_path=resolved_run_p, repo_root=_rr,
            state_root=resolved_run_p.parent.parent,
        )
    return data
