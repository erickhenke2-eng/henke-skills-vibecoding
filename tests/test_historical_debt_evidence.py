"""E2 §2.8 / §3.5 / C-12 — waiver de dívida histórica exige EVIDÊNCIA, não booleano.

`_exit_ok` centraliza a decisão dos cinco estados (§2.5) e `exit 2` (cobertura
incompleta) NUNCA vira dispensa.
"""
from __future__ import annotations

import hashlib
import unittest

from henke.rs_verify import (
    _NA_CAPABLE_GATES,
    _STAGED_DEBT_SCANNERS,
    _canonical_sha256,
    _exit_ok,
    _waiver_evidence_valid,
)


def _evidence(gate: str = "hazard_scan", **over) -> dict:
    findings = [{"rule": "X", "file": "a.py", "line": 1}]
    baseline = {"head": "a" * 40, "count": 1}
    proof = "git diff -- a.py (hunk inalterado desde HEAD)"
    ev = {
        "gate": gate,
        "staged_rc": 1,
        "findings": findings,
        "findings_count": len(findings),
        "findings_sha256": _canonical_sha256(findings),
        "baseline": baseline,
        "baseline_sha256": _canonical_sha256(baseline),
        "waiver_proof": proof,
        "waiver_proof_sha256": hashlib.sha256(proof.encode("utf-8")).hexdigest(),
        "head": "a" * 40,
    }
    ev.update(over)
    return ev


class TestWaiverEvidence(unittest.TestCase):
    def test_valid_evidence_accepted(self) -> None:
        self.assertIs(_waiver_evidence_valid("hazard_scan", {"waiver_evidence": _evidence()}), True)

    def test_gate_not_authorized(self) -> None:
        self.assertNotIn("bootstrap", _STAGED_DEBT_SCANNERS)
        ev = _evidence(gate="bootstrap")
        self.assertIs(_waiver_evidence_valid("bootstrap", {"waiver_evidence": ev}), False)

    def test_evidence_gate_must_match(self) -> None:
        ev = _evidence(gate="a11y_scan")
        self.assertIs(_waiver_evidence_valid("hazard_scan", {"waiver_evidence": ev}), False)

    def test_staged_rc_must_be_one(self) -> None:
        self.assertIs(_waiver_evidence_valid("hazard_scan", {"waiver_evidence": _evidence(staged_rc=0)}), False)

    def test_findings_count_must_match(self) -> None:
        self.assertIs(_waiver_evidence_valid("hazard_scan", {"waiver_evidence": _evidence(findings_count=2)}), False)

    def test_findings_sha_must_be_recomputable(self) -> None:
        self.assertIs(_waiver_evidence_valid("hazard_scan", {"waiver_evidence": _evidence(findings_sha256="0" * 64)}), False)

    def test_baseline_sha_must_be_recomputable(self) -> None:
        self.assertIs(_waiver_evidence_valid("hazard_scan", {"waiver_evidence": _evidence(baseline_sha256="0" * 64)}), False)

    def test_waiver_proof_required(self) -> None:
        self.assertIs(_waiver_evidence_valid("hazard_scan", {"waiver_evidence": _evidence(waiver_proof="")}), False)
        self.assertIs(_waiver_evidence_valid("hazard_scan", {"waiver_evidence": _evidence(waiver_proof_sha256="0" * 64)}), False)

    def test_head_required(self) -> None:
        self.assertIs(_waiver_evidence_valid("hazard_scan", {"waiver_evidence": _evidence(head="")}), False)

    def test_boolean_is_not_evidence(self) -> None:
        self.assertIs(_waiver_evidence_valid("hazard_scan", {"historical_debt_waived": True}), False)
        self.assertIs(_waiver_evidence_valid("hazard_scan", {"waiver_evidence": True}), False)

    def test_exit_zero_is_approval(self) -> None:
        self.assertIs(_exit_ok("hazard_scan", {"exit_code": 0}), True)

    def test_exit_one_is_failure(self) -> None:
        self.assertIs(_exit_ok("hazard_scan", {"exit_code": 1}), False)

    def test_exit_two_is_never_waived(self) -> None:
        # Cobertura incompleta ≠ dívida histórica: nem com waiver válido.
        info = {"exit_code": 2, "waiver_evidence": _evidence()}
        self.assertIs(_exit_ok("hazard_scan", info), False)
        self.assertIs(_waiver_evidence_valid("hazard_scan", info), True)

    def test_exit_three_na_capable_without_waiver(self) -> None:
        gate = sorted(_NA_CAPABLE_GATES)[0]
        self.assertIs(_exit_ok(gate, {"exit_code": 3}), True)

    def test_exit_three_non_na_without_waiver(self) -> None:
        self.assertNotIn("hazard_scan", _NA_CAPABLE_GATES)
        self.assertIs(_exit_ok("hazard_scan", {"exit_code": 3}), False)

    def test_exit_three_with_valid_waiver(self) -> None:
        self.assertIs(_exit_ok("hazard_scan", {"exit_code": 3, "waiver_evidence": _evidence()}), True)

    def test_canonical_sha_is_exact_digest(self) -> None:
        # Mata o mutante `return expr -> None`: o valor exato é verificado.
        import json
        payload = {"b": [1, 2], "a": "x"}
        want = hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False,
                       separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        self.assertEqual(_canonical_sha256(payload), want)
        self.assertIsInstance(_canonical_sha256(payload), str)

    def test_malformed_evidence_shapes_are_false(self) -> None:
        # Cada guarda estrutural devolve EXATAMENTE False (não outro falsy).
        self.assertIs(_waiver_evidence_valid("hazard_scan", None), False)  # type: ignore[arg-type]
        self.assertIs(_waiver_evidence_valid("hazard_scan", []), False)  # type: ignore[arg-type]
        self.assertIs(
            _waiver_evidence_valid("hazard_scan", {"waiver_evidence": _evidence(findings="x")}),
            False,
        )
        self.assertIs(
            _waiver_evidence_valid("hazard_scan", {"waiver_evidence": _evidence(findings_count=True)}),
            False,
        )
        self.assertIs(
            _waiver_evidence_valid("hazard_scan", {"waiver_evidence": _evidence(baseline=[])}),
            False,
        )

    def test_absent_or_boolean_exit_code_is_failure(self) -> None:
        self.assertIs(_exit_ok("hazard_scan", {}), False)
        self.assertIs(_exit_ok("hazard_scan", {"exit_code": True}), False)
        self.assertIs(_exit_ok("hazard_scan", None), False)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
