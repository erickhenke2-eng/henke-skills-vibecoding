"""rs_verify.py — Derivação mecânica de outcome e verificação retroativa de custódia."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat

from henke.rs_custody import (
    _ANCHORED_FIELDS,
    _EVIDENCE_MAX_BYTES,
    _VERDICT_ANCHORED_FIELDS,
    _load_evidence_manifest,
    _same_repo_path,
    confine_repo_path,
    custody_divergence,
    custody_location,
    human_approval_of,
    load_anchor_sidecar,
    load_verdict_sidecar,
    manual_scope_sha256,
    read_spec_digest_and_scope,
    review_approved_of,
    review_level_of,
    verdict_sidecar_divergence,
    verify_approval_token,
)
from henke.rs_io import _repo_root_for_run, _safe_run_id
from henke.winpath import is_reparse_path, resolve_filesystem_path

_NA_CAPABLE_GATES = frozenset({"a11y_scan", "mutant_hunt", "ui_craft_scan"})

# C-12 §2.8: portões cujo "exit 3" pode ser dispensa COM EVIDÊNCIA de dívida
# histórica. Espelha `cli_check._STAGED_DEBT_SCANNERS` (mesma lista, cópia
# local — `cli_check.py` está fora do escopo de escrita desta spec).
# `hazard_scan` NÃO entra em `_NA_CAPABLE_GATES`: aceitá-lo em qualquer
# circumstances converteria lacuna de cobertura em dispensa.
_STAGED_DEBT_SCANNERS = frozenset({
    "hazard_scan", "assertless_scan", "a11y_scan", "ui_craft_scan",
})

# Portões conhecidos: um "exit 3" nestes nomes exige n/a-capable OU evidência
# de dispensa. Nomes fora do conjunto (anotações manuais) não são portões.
_KNOWN_GATES = frozenset(_NA_CAPABLE_GATES | _STAGED_DEBT_SCANNERS)


def _canonical_sha256(payload: object) -> str:
    """SHA-256 canônico de um payload JSON (ordenação estável)."""
    return hashlib.sha256(
        json.dumps(
            payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _waiver_evidence_valid(
    gate: str,
    info: dict,
    repo_root: Path | str | None = None,
) -> bool:
    """C-12 §2.8: dispensa de dívida histórica SÓ com EVIDÊNCIA verificável.

    Exige: portão autorizado, `staged_rc == 1`, `findings_count` casando com
    `findings_sha256`, `baseline_sha256` e `findings_sha256` RECALCULÁVEIS,
    `head` casando com `git rev-parse` e `waiver_proof` existente com hash.
    Um booleano (`historical_debt_waived`) NÃO é evidência.
    """
    if gate not in _STAGED_DEBT_SCANNERS:
        return False
    if not isinstance(info, dict):
        return False
    ev = info.get("waiver_evidence")
    if not isinstance(ev, dict):
        return False
    if ev.get("gate") != gate:
        return False
    if ev.get("staged_rc") != 1:
        return False
    findings = ev.get("findings")
    if not isinstance(findings, list):
        return False
    findings_count = ev.get("findings_count")
    if isinstance(findings_count, bool) or not isinstance(findings_count, int):
        return False
    if findings_count != len(findings):
        return False
    baseline = ev.get("baseline")
    if not isinstance(baseline, dict):
        return False
    try:
        if _canonical_sha256(findings) != ev.get("findings_sha256"):
            return False
        if _canonical_sha256(baseline) != ev.get("baseline_sha256"):
            return False
    except (TypeError, ValueError):
        return False
    proof = ev.get("waiver_proof")
    if not isinstance(proof, str) or not proof.strip():
        return False
    if hashlib.sha256(proof.encode("utf-8")).hexdigest() != ev.get("waiver_proof_sha256"):
        return False
    head = ev.get("head")
    if not isinstance(head, str) or not head.strip():
        return False
    if repo_root is not None:
        try:
            from henke.rs_git import _git_head
            cur = _git_head(resolve_filesystem_path(repo_root))
        except (ImportError, OSError, TypeError, ValueError):
            return False
        if not cur or os.path.normcase(str(cur)) != os.path.normcase(str(head)):
            return False
    return True


def _exit_ok(
    gate: str,
    info: dict,
    repo_root: Path | str | None = None,
) -> bool:
    """Decisão ÚNICA sobre o exit code de um portão (§2.5 — cinco estados).

    | exit | leitura                                        | veredito |
    |------|------------------------------------------------|----------|
    | 0    | aprovado                                        | True     |
    | 2    | cobertura incompleta — NUNCA é dispensa         | False    |
    | 3    | n/a (portão n/a-capable) OU dispensa COM       | True     |
    |      | evidência de dívida histórica                  |          |
    | 1    | reprovado                                       | False    |
    """
    ec = info.get("exit_code") if isinstance(info, dict) else None
    if isinstance(ec, bool) or not isinstance(ec, int):
        return False
    if ec == 0:
        return True
    if ec == 2:
        return False
    if ec != 3:
        return False
    if gate in _NA_CAPABLE_GATES:
        return True
    return _waiver_evidence_valid(gate, info, repo_root=repo_root)


def derive_run_outcome(
    run_data: dict,
    repo_root: Path | None = None,
    state_root: Path | None = None,
) -> tuple[str, list[str]]:
    """Deriva mecanicamente ('verified' | 'failed' | 'blocked', reasons) a partir de run_data."""
    if not isinstance(run_data, dict):
        return "failed", ["INVALID-RUN-DATA: estrutura de run não é um objeto JSON"]

    root_dir = (
        resolve_filesystem_path(repo_root)
        if repo_root is not None
        else resolve_filesystem_path(Path.cwd())
    )
    reasons: list[str] = []

    amendments = run_data.get("scope_amendments", [])
    if not isinstance(amendments, list):
        return "failed", ["UNJUSTIFIED-SCOPE-AMENDMENT: scope_amendments deve ser uma lista"]
    for idx, item in enumerate(amendments):
        if not isinstance(item, dict):
            reasons.append(f"UNJUSTIFIED-SCOPE-AMENDMENT: item #{idx + 1} inválido")
            continue
        f_rel = str(item.get("file", "")).strip()
        rsn = str(item.get("reason", "")).strip()
        if not f_rel or len(rsn) < 5:
            reasons.append(
                f"UNJUSTIFIED-SCOPE-AMENDMENT: arquivo '{f_rel or '<vazio>'}' sem motivo válido (mínimo 5 caracteres)"
            )
    if reasons:
        return "failed", reasons

    spec_path_str = run_data.get("spec_path")
    if spec_path_str:
        _, spec_conf_err = confine_repo_path(root_dir, str(spec_path_str), require_file=True)
        if spec_conf_err:
            return "blocked", [
                f"INVALID-SPEC-PATH: spec declarada '{spec_path_str}' inválida/ausente ({spec_conf_err})"
            ]

    gates = run_data.get("gates", {})
    if not isinstance(gates, dict):
        return "blocked", ["NO-GATES-EXECUTED: 'gates' não é um objeto na run"]

    physical_gates: dict = {}
    manual_failures: list[str] = []
    for gate_name, gate_info in gates.items():
        if not isinstance(gate_info, dict):
            physical_gates[gate_name] = gate_info
            continue
        ec = gate_info.get("exit_code")
        has_triad = bool(
            gate_info.get("command")
            and gate_info.get("evidence_file")
            and gate_info.get("evidence_sha256")
        )
        if has_triad and gate_info.get("manual") is not True:
            physical_gates[gate_name] = gate_info
            continue
        # Ponto de decisão 1 (§2.5): atestação manual.
        if isinstance(ec, int) and not isinstance(ec, bool):
            if ec == 3 and gate_name not in _KNOWN_GATES:
                # Anotação manual "não aplicável": não é portão conhecido —
                # tolerada como antes (nenhum portão foi alegado).
                continue
            if not _exit_ok(gate_name, gate_info, repo_root=root_dir):
                manual_failures.append(
                    f"GATE-FAILED: {gate_name} (exit {ec} — atestação sem evidência física)"
                )
        else:
            manual_failures.append(
                f"GATE-FAILED: {gate_name} (exit_code de tipo inválido {ec!r})"
            )

    if not physical_gates:
        if manual_failures:
            return "failed", manual_failures
        if gates:
            return "blocked", [
                "NO-GATES-EXECUTED: apenas atestações manuais (manual: true) na run — "
                "nenhum portão físico registrado"
            ]
        return "blocked", ["NO-GATES-EXECUTED: nenhum portão registrado na run"]

    failed_gates: list[str] = list(manual_failures)
    blocked_gates: list[str] = []
    for gate_name, gate_info in physical_gates.items():
        if not isinstance(gate_info, dict):
            failed_gates.append(f"GATE-FAILED: {gate_name} (formato inválido)")
            continue
        # Ponto de decisão 2 (§2.5): portão físico.
        if _exit_ok(gate_name, gate_info, repo_root=root_dir):
            continue
        ec = gate_info.get("exit_code")
        if isinstance(ec, int) and not isinstance(ec, bool) and ec == 2:
            blocked_gates.append(
                f"GATE-COVERAGE-INCOMPLETE: {gate_name} (exit 2 — cobertura "
                "incompleta; nunca é dispensa)"
            )
            continue
        if isinstance(ec, int) and not isinstance(ec, bool) and ec == 3:
            blocked_gates.append(
                f"GATE-WAIVER-UNPROVEN: {gate_name} (exit 3 sem dispensa com "
                "evidência e sem n/a-capable — dívida histórica não comprovada)"
            )
            continue
        failed_gates.append(f"GATE-FAILED: {gate_name} (exit {ec})")
    if failed_gates:
        return "failed", failed_gates
    if blocked_gates:
        return "blocked", blocked_gates

    if run_data.get("driver") in ("echo", "stdin"):
        return "unverified", [
            f"SIMULATED-DRIVER: driver '{run_data.get('driver')}' não executa processo real — "
            "outcome máximo é 'unverified'"
        ]

    real_greens = [
        g for g, g_info in physical_gates.items()
        if isinstance(g_info, dict) and g_info.get("exit_code") == 0
    ]
    if not real_greens:
        return "blocked", [
            "ALL-GATES-N/A: todos os portões físicos reportaram não-aplicável "
            "(exit 3) — nenhuma verificação real executada"
        ]

    coverage_gates = {
        g: i for g, i in physical_gates.items()
        if isinstance(i, dict) and not i.get("external")
    }
    mandatory_gates = run_data.get("mandatory_gates") or run_data.get("gates_required")
    if mandatory_gates is not None and not isinstance(mandatory_gates, list):
        return "blocked", [
            f"MANDATORY-GATE-MISSING: 'mandatory_gates' malformado ({type(mandatory_gates).__name__}) — "
            "malformação endurece, nunca relaxa"
        ]
    _mode = str(run_data.get("mode", "")).strip().upper()
    if not mandatory_gates and _mode == "EXECUTAR":
        def _info_of(gate: str) -> dict | None:
            for g_name, g_info in coverage_gates.items():
                if (g_name == gate or Path(g_name).stem == gate) and isinstance(g_info, dict):
                    return g_info
            return None

        # Conjunto fundamental vem da matriz canônica por modo (fonte única):
        # MODE_GATE_KEYS nomeia chaves do registro e GATE_STEMS traduz cada uma
        # para o nome do portão no vocabulário da run.
        from henke.gate_registry import GATE_STEMS, MODE_GATE_KEYS
        _mode_gate_names = {
            GATE_STEMS[k]
            for k in MODE_GATE_KEYS.get(_mode, ())
            if k in GATE_STEMS
        }
        _core_gates = [
            g for g in ("hazard_scan", "assertless_scan") if g in _mode_gate_names
        ] or ["hazard_scan", "assertless_scan"]
        # Ponto de decisão 3 (§2.5): portões fundamentais em EXECUTAR.
        missing_core = [
            g for g in _core_gates
            if not _exit_ok(g, _info_of(g) or {}, repo_root=root_dir)
        ]
        a11y_info = _info_of("a11y_scan") or {}
        if not _exit_ok("a11y_scan", a11y_info, repo_root=root_dir):
            missing_core.append("a11y_scan")
        if missing_core:
            return "blocked", [
                "MANDATORY-GATE-MISSING: portões fundamentais ausentes ou não "
                f"verdes — exige hazard_scan==0, assertless_scan==0 e "
                f"a11y_scan∈{{0,3}}; faltando/falhos: {', '.join(missing_core)}"
            ]
        if run_data.get("spec_path"):
            spec_gates = ["spec_drift", "contract_closure"]
            missing_spec = [
                req for req in spec_gates
                if not any(
                    (g_name == req or Path(g_name).stem == req)
                    and isinstance(g_info, dict)
                    and _exit_ok(req, g_info, repo_root=root_dir)
                    for g_name, g_info in coverage_gates.items()
                )
            ]
            if missing_spec:
                return "blocked", [
                    f"MANDATORY-GATE-MISSING: portão obrigatório de spec '{req}' não executado com sucesso"
                    for req in missing_spec
                ]
    elif mandatory_gates and isinstance(mandatory_gates, list):
        missing_mandatory: list[str] = []
        for req in mandatory_gates:
            req_stem = Path(str(req)).stem
            found = any(
                (g_name == req or Path(g_name).stem == req_stem)
                and isinstance(g_info, dict)
                and _exit_ok(req_stem, g_info, repo_root=root_dir)
                for g_name, g_info in coverage_gates.items()
            )
            if not found:
                missing_mandatory.append(
                    f"MANDATORY-GATE-MISSING: portão obrigatório '{req}' não executado com sucesso"
                )
        if missing_mandatory:
            return "blocked", missing_mandatory

    # C-02 §2.7: risco ALTO exige revisão registrada E aprovada. Eixos
    # independentes: registrar revisão não é aprová-la.
    risk_level = str(run_data.get("risk_level") or "").strip().lower()
    if risk_level == "alto":
        _lvl = review_level_of(run_data)
        if _lvl not in ("recorded", "approved", "external-evidence") or not review_approved_of(run_data):
            return "blocked", [
                "REVIEW-REQUIRED: operação de risco alto exige revisão Goldfish "
                f"registrada E aprovada (review_level={_lvl!r}, "
                f"review_approved={review_approved_of(run_data)})"
            ]

    if run_data.get("requires_human_auth") is True and human_approval_of(run_data) != "approved":
        return "blocked", ["HUMAN-AUTH-REQUIRED: human_approval pendente de aprovação humana"]

    snap_err = _check_verified_snapshot(run_data, repo_root, state_root=state_root)
    if snap_err:
        return "failed", [snap_err]

    return "verified", []


def _is_hex64(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdefABCDEF" for c in value)


def _ledger_has_code_snapshot(repo_root: Path | None, state_root: Path | None) -> bool:
    candidates: list[Path] = []
    if state_root is not None:
        candidates.append(Path(state_root) / "LEDGER.json")
    if repo_root is not None:
        candidates.append(Path(repo_root) / ".henke" / "LEDGER.json")
    for lp in candidates:
        if is_reparse_path(lp) or not lp.is_file():
            continue
        try:
            entries = json.loads(lp.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        if isinstance(entries, list) and any(
            isinstance(e, dict) and _is_hex64(e.get("code_snapshot_sha256"))
            for e in entries
        ):
            return True
    return False


def _check_verified_snapshot(
    run_data: dict,
    repo_root: Path | None,
    state_root: Path | None = None,
) -> str | None:
    raw_repo = repo_root if repo_root is not None else (
        Path(run_data["repo_root"])
        if isinstance(run_data.get("repo_root"), str) and run_data["repo_root"].strip()
        else None
    )
    if "verified_snapshot_sha256" not in run_data:
        if _ledger_has_code_snapshot(raw_repo, state_root):
            return (
                "TOCTOU-REPO-DRIFT: LEDGER.json possui code_snapshot_sha256 "
                "mas a run não ancorou verified_snapshot_sha256"
            )
        return None
    expected = run_data.get("verified_snapshot_sha256")
    if not _is_hex64(expected):
        return "TOCTOU-REPO-DRIFT: verified_snapshot_sha256 inválido na run"
    if raw_repo is None:
        return "TOCTOU-REPO-DRIFT: repositório indisponível para verificar snapshot"
    from henke.rs_git import compute_repo_code_snapshot
    current = compute_repo_code_snapshot(raw_repo)
    if current is None:
        return "TOCTOU-REPO-DRIFT: não foi possível calcular snapshot atual do repositório"
    if current != expected:
        return (
            f"TOCTOU-REPO-DRIFT: código/testes modificados após check/exec "
            f"(esperado={expected[:12]}, atual={current[:12]})"
        )
    return None


def _verify_spec_and_manual_binding(
    data: dict,
    run_path: Path,
    repo_root: Path,
    sidecar: dict | None,
) -> str | None:
    """Valida âncora de binding no sidecar, spec em disco e vínculo manual."""
    if isinstance(sidecar, dict) and sidecar.get("binding_scope_sha256"):
        binding_sc = data.get("approval_binding")
        if not isinstance(binding_sc, dict):
            return "APPROVAL-BINDING-MISSING: approval_binding ausente em run vinculada"
        if binding_sc.get("scope_sha256") != sidecar["binding_scope_sha256"]:
            return "APPROVAL-BINDING-TAMPERED: scope_sha256 do binding diverge do sidecar local"

    spec_rel = data.get("spec_path") or (sidecar.get("spec_path") if isinstance(sidecar, dict) else None)
    exp_spec_sha = (sidecar.get("spec_sha256") if isinstance(sidecar, dict) else None) or data.get("spec_sha256")
    if spec_rel and isinstance(sidecar, dict):
        if not exp_spec_sha:
            return f"SPEC-UNANCHORED: especificação '{spec_rel}' declarada sem spec_sha256 ancorado"
        disk_sha, _, spec_err = read_spec_digest_and_scope(repo_root, str(spec_rel))
        if spec_err or disk_sha != exp_spec_sha:
            return (
                f"SPEC-MODIFIED: especificação '{spec_rel}' em disco "
                f"({spec_err or 'sha256 diverge'}) não confere com spec_sha256 ancorado"
            )

    if data.get("flow") != "manual":
        return None
    bm = data.get("approval_binding")
    if not isinstance(bm, dict):
        return "APPROVAL-BINDING-MISSING: run manual sem approval_binding"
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
    if (
        bm.get("scope_sha256") != exp_fp
        or bm.get("driver") != data.get("driver")
        or bm.get("run_id") != _safe_run_id(str(data.get("run_id") or run_path.stem))
        or not _same_repo_path(bm.get("repo"), resolve_filesystem_path(repo_root))
    ):
        return "APPROVAL-BINDING-TAMPERED: approval_binding diverge dos parâmetros vinculados da run manual"
    is_approved = bool(
        human_approval_of(data) == "approved"
        or data.get("approved_head")
        or data.get("approved_at")
    )
    expected_head = data.get("approved_head") if is_approved else data.get("head_start")
    if bm.get("head") != expected_head:
        label = "approved_head" if is_approved else "head_start"
        return f"APPROVAL-BINDING-TAMPERED: approval_binding.head diverge de {label}"
    return None


def verify_run_file(run_path: Path) -> tuple[bool, list[str]]:
    """Verifica um arquivo `<state_dir>/runs/<run_id>.json` contra adulteração, links e falhas."""
    raw_p = Path(run_path)
    for node in (raw_p, raw_p.parent, raw_p.parent.parent):
        if is_reparse_path(node):
            return False, [
                f"RUN-UNSAFE-PATH: symlink/junction recusado em '{node}'"
            ]
    try:
        st_run = raw_p.lstat()
    except FileNotFoundError:
        return False, [f"RUN-FILE-MISSING: arquivo não encontrado em '{resolve_filesystem_path(raw_p)}'"]
    except OSError as exc:
        return False, [f"RUN-FILE-MISSING: falha ao inspecionar '{raw_p}': {exc}"]
    if not stat.S_ISREG(st_run.st_mode):
        return False, [f"RUN-FILE-MISSING: não é arquivo regular em '{raw_p}'"]
    if st_run.st_nlink != 1:
        return False, [
            f"RUN-HARDLINK-FORBIDDEN: hardlink recusado em '{raw_p}' (st_nlink={st_run.st_nlink})"
        ]

    p = resolve_filesystem_path(raw_p)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        return False, [f"RUN-JSON-INVALID: {exc}"]

    if not isinstance(data, dict):
        return False, ["RUN-JSON-INVALID: raiz do JSON deve ser um objeto"]

    state_root = p.parent.parent if p.parent.name == "runs" and len(p.parents) >= 2 else None
    custody_repo = _repo_root_for_run(p)
    repo_root = custody_repo if custody_repo is not None else resolve_filesystem_path(Path.cwd())

    declared = data.get("outcome")
    derived, reasons = derive_run_outcome(data, repo_root=repo_root, state_root=state_root)

    _sc_run_id = _safe_run_id(str(data.get("run_id") or p.stem))
    # O repo auditado só é inferível do caminho quando o state_dir é o
    # padrão `<repo>/.henke`. Num state_dir EXTERNO, `p.parent.parent.parent`
    # é um diretório qualquer — usá-lo como "repo" faria a custódia ser
    # comparada contra o lugar errado (e estouraria o confinamento F-03).
    if custody_repo is not None:
        _sc_repo = custody_repo
    elif (
        state_root is not None
        and state_root.name == ".henke"
        and len(state_root.parents) >= 1
    ):
        _sc_repo = state_root.parent
    else:
        _sc_repo = None

    # C-13: a custódia pode ter mudado de lugar entre as sessões. Isso NÃO é
    # adulteração — é divergência de LOCAL, e precisa ser dita com nome.
    try:
        _custody_msg = custody_divergence(
            _sc_repo or repo_root, state_root=state_root,
        )
    except (OSError, TypeError, ValueError) as exc:
        _custody_msg = (
            "CUSTODY-LOCATION-UNKNOWN: não foi possível resolver a custódia "
            f"local desta sessão ({type(exc).__name__}: {exc})"
        )

    # C-01: sidecar de VEREDITO (separado do sidecar de nascimento). Ausente
    # em run RC3 => veredito 'unverified' (NUNCA 'failed'). Presente =>
    # divergência de outcome/human_approval/gates é adulteração mid-run.
    _is_rc3_run = isinstance(data.get("custody_location"), str) and bool(
        str(data.get("custody_location")).strip()
    )
    _verdict_sc = load_verdict_sidecar(
        _sc_run_id, repo_root=_sc_repo, state_root=state_root,
    ) if _sc_run_id else None
    _verdict_reason: str | None = None
    if _verdict_sc is None:
        if _is_rc3_run:
            _verdict_reason = (
                "VERDICT-SIDECAR-MISSING: run sem sidecar local de veredito — "
                "veredito 'unverified' (nunca 'failed'); a custódia local decide"
            )
    else:
        _verdict_drift = verdict_sidecar_divergence(data, _verdict_sc)
        if _verdict_drift:
            _verdict_reason = (
                "VERDICT-SIDECAR-TAMPERED: campo(s) de veredito divergem do "
                "sidecar local (adulteração mid-run): "
                + ", ".join(sorted(_verdict_drift))
            )

    try:
        _sc = load_anchor_sidecar(
            _sc_run_id, repo_root=_sc_repo, state_root=state_root,
        )
    except (OSError, TypeError, ValueError) as exc:
        # Custódia local inacessível (ex.: config apontando para dentro do
        # repo auditado) — fail-closed: âncora ausente, nunca verde.
        _sc = None
        _custody_msg = _custody_msg or (
            "CUSTODY-LOCATION-UNKNOWN: custódia local inacessível "
            f"({type(exc).__name__}: {exc})"
        )
    _sc_fields = (_sc or {}).get("fields")
    if not (isinstance(_sc_fields, dict) and _sc_fields):
        if any(k in data for k in _ANCHORED_FIELDS):
            try:
                _expected_loc = custody_location(_sc_repo or repo_root)
            except (OSError, TypeError, ValueError):
                _expected_loc = "<desconhecido>"
            # C-13: a divergência de custódia e a âncora ausente são DOIS
            # fatos. Ambos são reportados — a mensagem de custódia fica
            # intacta (não é evidência de adulteração) e a ausência da âncora
            # continua sendo dita com nome.
            _reasons: list[str] = []
            if _custody_msg:
                _reasons.append(_custody_msg)
            _reasons.append(
                "CUSTODY-ANCHOR-NOT-FOUND: âncora local de nascimento ausente "
                f"no diretório de custódia esperado '{_expected_loc}' "
                "(ANCHOR-SIDECAR-MISSING) — âncoras nunca são recriadas "
                "automaticamente"
            )
            return False, _reasons
    if isinstance(_sc_fields, dict) and _sc_fields:
        _tampered_fields = [
            k for k, v in _sc_fields.items()
            if type(data.get(k)) is not type(v) or data.get(k) != v
        ]
        if _tampered_fields:
            return False, [
                "SIDECAR-FIELD-TAMPERED: campo(s) de decisão divergem do "
                "sidecar de nascimento (adulteração mid-run): "
                + ", ".join(sorted(_tampered_fields))
            ]
    if isinstance(_sc, dict):
        for _af in ("spec_sha256", "head_start"):
            if _af in _sc and data.get(_af) != _sc[_af]:
                return False, [
                    f"SIDECAR-FIELD-TAMPERED: '{_af}' da run diverge do "
                    "sidecar de nascimento (âncora adulterada)"
                ]
        _bind_err = _verify_spec_and_manual_binding(data, p, repo_root, _sc)
        if _bind_err:
            return False, [_bind_err]
    elif data.get("flow") == "manual":
        _bind_err = _verify_spec_and_manual_binding(data, p, repo_root, None)
        if _bind_err:
            return False, [_bind_err]

    known = {"verified", "failed", "blocked", "unverified"}
    if declared is not None and not (isinstance(declared, str) and declared in known):
        return False, [
            f"OUTCOME-UNKNOWN: outcome declarado '{declared}' não "
            "pertence a verified|failed|blocked|unverified"
        ]
    if isinstance(declared, str) and declared in known and declared != derived:
        conflict_msg = (
            f"STATE-DERIVED-CONFLICT: outcome declarado '{declared}' "
            f"mas derivação mecânica resultou em '{derived}'"
        )
        return False, [conflict_msg] + reasons

    if derived != "verified":
        return False, ([_verdict_reason] if _verdict_reason else []) + reasons

    tampered: list[str] = []
    raw_run_id = str(data.get("run_id") or p.stem)
    run_id = _safe_run_id(raw_run_id)
    if run_id != raw_run_id:
        return False, [
            f"RUN-ID-INVALID: run_id '{raw_run_id}' contém caracteres "
            "que violam a forma segura ([A-Za-z0-9_-]) — confinamento de "
            "evidência não pode ser estabelecido"
        ]
    if run_id != p.stem:
        return False, [
            f"RUN-ID-MISMATCH: run_id declarado '{run_id}' diverge do "
            f"arquivo '{p.stem}' — custódia é chaveada pelo nome do arquivo"
        ]

    base_state = p.parent.parent
    _ev_parent = base_state / "evidence"
    evidence_root = resolve_filesystem_path(_ev_parent / run_id)
    try:
        _linked = (
            is_reparse_path(_ev_parent)
            or is_reparse_path(_ev_parent / run_id)
            or evidence_root.parent.parent != base_state
        )
        if _linked:
            tampered.append(
                "EVIDENCE-UNANCHORED: '.henke/evidence' é symlink/junction "
                "ou resolve fora do diretório de estado — custódia inválida"
            )
    except OSError:
        tampered.append("EVIDENCE-UNANCHORED: evidence não resolvível")

    manifest = _load_evidence_manifest(run_id, p, repo_root=custody_repo)
    m_entries = (manifest or {}).get("entries") or {}
    run_gates = {
        k: v for k, v in (data.get("gates") or {}).items()
        if isinstance(v, dict)
    }
    for g_name in sorted(set(m_entries) - set(run_gates)):
        tampered.append(
            f"EVIDENCE-ORPHANED: {g_name} — gravação consta no manifesto "
            "local mas o portão foi apagado da run (veredito deletado "
            "não é invisível)"
        )
    seen_evidence: dict[str, str] = {}
    for g_name, g_info in run_gates.items():
        m = m_entries.get(g_name)
        if not isinstance(m, dict):
            tampered.append(
                f"GATE-UNMANIFESTED: {g_name} — veredito não consta no "
                "manifesto local (plantado ou gravado fora de record_gate)"
            )
            continue
        m_exit, r_exit = m.get("exit_code"), g_info.get("exit_code")
        if not (type(m_exit) is type(r_exit) and m_exit == r_exit):
            tampered.append(
                f"GATE-VERDICT-TAMPERED: {g_name} — exit_code na run "
                f"({g_info.get('exit_code')}) diverge do manifesto local "
                f"({m.get('exit_code')})"
            )
            continue
        if m.get("command") is not None and m.get("command") != g_info.get("command"):
            tampered.append(
                f"GATE-COMMAND-TAMPERED: {g_name} — 'command' na run diverge "
                "do manifesto local"
            )
            continue
        if bool(m.get("manual")) != bool(g_info.get("manual")):
            tampered.append(
                f"GATE-MANUAL-FLIPPED: {g_name} — flag 'manual' diverge "
                "do manifesto local (físico↔manual não é flippável)"
            )
            continue
        if bool(m.get("external")) != bool(g_info.get("external")):
            tampered.append(
                f"GATE-EXTERNAL-FLIPPED: {g_name} — flag 'external' diverge "
                "do manifesto local (removê-la mintaria portão obrigatório)"
            )
            continue
        ev = g_info.get("evidence_file")
        sha = g_info.get("evidence_sha256")
        if m.get("manual"):
            if ev or sha:
                tampered.append(
                    f"EVIDENCE-IN-MANUAL: {g_name} — tríade em entrada "
                    "atestada manual (tríade física é domínio da pipeline)"
                )
            continue
        if not ev or not sha:
            tampered.append(
                f"EVIDENCE-MISSING: {g_name} — entrada física sem tríade "
                "na run (evidence_file/evidence_sha256 apagados)"
            )
            continue
        if m.get("evidence_sha256") != sha or str(m.get("evidence_file") or "") != str(ev):
            tampered.append(
                f"EVIDENCE-UNMANIFESTED: {g_name} — tríade não consta no "
                "manifesto local (run plantada/forjada ou gravada fora de record_gate)"
            )
            continue
        ev_path = Path(str(ev))
        if not ev_path.is_absolute():
            anchor_base = custody_repo if custody_repo is not None else p.parent.parent.parent
            ev_path = anchor_base / ev
        if is_reparse_path(ev_path):
            tampered.append(f"EVIDENCE-UNSAFE-LINK: {g_name} → '{ev}' é symlink/junction")
            continue
        try:
            resolved = resolve_filesystem_path(ev_path)
        except Exception:
            tampered.append(f"EVIDENCE-INVALID: {g_name} → '{ev}'")
            continue
        if not (resolved == evidence_root or evidence_root in resolved.parents):
            tampered.append(
                f"EVIDENCE-OUTSIDE-SCOPE: {g_name} → '{ev}' fora de evidence/{run_id}/"
            )
            continue
        prev = seen_evidence.get(str(resolved))
        if prev is not None:
            tampered.append(
                f"EVIDENCE-REUSED: {g_name} e {prev} apontam o mesmo arquivo '{ev}'"
            )
            continue
        seen_evidence[str(resolved)] = g_name
        if is_reparse_path(resolved) or not resolved.is_file():
            tampered.append(f"EVIDENCE-MISSING: {g_name} → '{ev}'")
            continue
        try:
            st_ev = resolved.lstat()
            if not stat.S_ISREG(st_ev.st_mode) or st_ev.st_nlink != 1:
                tampered.append(
                    f"EVIDENCE-HARDLINK-FORBIDDEN: {g_name} → '{ev}' não é arquivo regular único (st_nlink={st_ev.st_nlink})"
                )
                continue
            if st_ev.st_size > _EVIDENCE_MAX_BYTES:
                tampered.append(
                    f"EVIDENCE-OVERSIZE: {g_name} → '{ev}' excede "
                    f"{_EVIDENCE_MAX_BYTES} bytes"
                )
                continue
            h = hashlib.sha256()
            with open(resolved, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            actual = h.hexdigest()
        except OSError:
            tampered.append(f"EVIDENCE-MISSING: {g_name} → '{ev}' ilegível")
            continue
        if actual != sha:
            tampered.append(f"EVIDENCE-TAMPERED: {g_name} → sha diverge do gravado")
    if tampered:
        return False, tampered

    if (
        human_approval_of(data) == "approved"
        or data.get("approved_head")
        or data.get("approved_at")
    ):
        if not isinstance(data.get("approval_binding"), dict):
            return False, [
                "APPROVAL-BINDING-MISSING: run declara aprovação sem "
                "approval_binding — `henke approve` nunca rodou nesta máquina"
            ]
        ok_tok, tok_msg = verify_approval_token(data, repo_root=custody_repo)
        if not ok_tok:
            return False, [tok_msg]

    return True, []
