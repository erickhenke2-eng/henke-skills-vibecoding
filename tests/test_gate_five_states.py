"""E2 §2.5 — os CINCO estados de portão nunca colapsam.

1 aprovado (0) · 2 dívida histórica dispensada (3+waiver) · 3 não aplicável (3)
· 4 cobertura incompleta (2 → blocked) · 5 reprovado (1 → failed).
"""
from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from henke.rs_verify import _canonical_sha256, derive_run_outcome

EV = "sha-" + "0" * 60


def _gate(exit_code: int, **over) -> dict:
    info = {
        "exit_code": exit_code,
        "command": "python gate.py",
        "evidence_file": ".henke/evidence/gate.txt",
        "evidence_sha256": EV,
        "manual": False,
    }
    info.update(over)
    return info


def _run(gates: dict, **over) -> dict:
    # PLANEJAR por default: isola os cinco estados da regra de portões
    # fundamentais do EXECUTAR (exercitada em teste próprio abaixo).
    data = {"run_id": "run-x", "mode": "PLANEJAR", "gates": gates}
    data.update(over)
    return data


class TestGateFiveStates(unittest.TestCase):
    def test_state_1_approved(self) -> None:
        outcome, reasons = derive_run_outcome(_run({"hazard_scan": _gate(0)}))
        self.assertEqual(outcome, "verified", reasons)

    def test_state_2_waived_historical_debt(self) -> None:
        import hashlib
        findings = [{"rule": "X", "file": "a.py", "line": 1}]
        baseline = {"head": "a" * 40, "count": 1}
        proof = "hunk intacto desde HEAD"
        ev = {
            "gate": "hazard_scan", "staged_rc": 1,
            "findings": findings, "findings_count": len(findings),
            "findings_sha256": _canonical_sha256(findings),
            "baseline": baseline, "baseline_sha256": _canonical_sha256(baseline),
            "waiver_proof": proof,
            "waiver_proof_sha256": hashlib.sha256(proof.encode("utf-8")).hexdigest(),
            "head": "a" * 40,
        }
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
            subprocess.run(
                ["git", "-c", "user.name=T", "-c", "user.email=t@h",
                 "commit", "-q", "-m", "init"], cwd=repo, check=True)
            head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                                  capture_output=True, text=True).stdout.strip()
            ev["head"] = head
            outcome, reasons = derive_run_outcome(
                _run({"hazard_scan": _gate(3, waiver_evidence=ev),
                      # uma verificação real mantém a run fora de ALL-GATES-N/A
                      "tests": _gate(0)}), repo_root=repo)
        self.assertEqual(outcome, "verified", reasons)

    def test_waived_only_run_is_blocked_not_verified(self) -> None:
        # Portão dispensado não é verificação real: sem nenhum verde físico a
        # run é blocked (ALL-GATES-N/A), nunca verified.
        import hashlib
        findings: list = []
        baseline = {"head": "a" * 40}
        proof = "hunk intacto"
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
            subprocess.run(
                ["git", "-c", "user.name=T", "-c", "user.email=t@h",
                 "commit", "-q", "-m", "init"], cwd=repo, check=True)
            head = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=repo,
                capture_output=True, text=True, check=True,
            ).stdout.strip()
            ev = {
                "gate": "hazard_scan", "staged_rc": 1,
                "findings": findings, "findings_count": 0,
                "findings_sha256": _canonical_sha256(findings),
                "baseline": baseline, "baseline_sha256": _canonical_sha256(baseline),
                "waiver_proof": proof,
                "waiver_proof_sha256": hashlib.sha256(proof.encode("utf-8")).hexdigest(),
                "head": head,
            }
            outcome, reasons = derive_run_outcome(
                _run({"hazard_scan": _gate(3, waiver_evidence=ev)}), repo_root=repo)
        self.assertEqual(outcome, "blocked")
        self.assertTrue(any("ALL-GATES-N/A" in r for r in reasons), reasons)

    def test_state_3_not_applicable(self) -> None:
        outcome, reasons = derive_run_outcome(
            _run({"hazard_scan": _gate(0), "a11y_scan": _gate(3)}))
        self.assertEqual(outcome, "verified", reasons)

    def test_state_4_coverage_incomplete_blocks(self) -> None:
        outcome, reasons = derive_run_outcome(_run({"hazard_scan": _gate(2)}))
        self.assertEqual(outcome, "blocked")
        self.assertTrue(any("GATE-COVERAGE-INCOMPLETE" in r for r in reasons), reasons)

    def test_state_5_failed(self) -> None:
        outcome, reasons = derive_run_outcome(_run({"hazard_scan": _gate(1)}))
        self.assertEqual(outcome, "failed")
        self.assertTrue(any("GATE-FAILED" in r for r in reasons), reasons)

    def test_coverage_incomplete_is_not_dismissed(self) -> None:
        # Estado 4 nunca vira estado 2/3: exit 2 não é dispensa.
        outcome, _ = derive_run_outcome(_run({"hazard_scan": _gate(2)}))
        self.assertNotEqual(outcome, "verified")

    def test_exit_three_non_na_without_waiver_blocks(self) -> None:
        outcome, reasons = derive_run_outcome(
            _run({"hazard_scan": _gate(0), "assertless_scan": _gate(3)}))
        self.assertEqual(outcome, "blocked")
        self.assertTrue(any("GATE-WAIVER-UNPROVEN" in r for r in reasons), reasons)

    def test_no_gates_blocks(self) -> None:
        outcome, reasons = derive_run_outcome(_run({}))
        self.assertEqual(outcome, "blocked")
        self.assertTrue(any("NO-GATES-EXECUTED" in r for r in reasons), reasons)

    def test_all_na_blocks(self) -> None:
        outcome, reasons = derive_run_outcome(_run({"a11y_scan": _gate(3)}))
        self.assertEqual(outcome, "blocked")
        self.assertTrue(any("ALL-GATES-N/A" in r for r in reasons), reasons)

    def test_hazard_scan_is_not_na_capable(self) -> None:
        outcome, _ = derive_run_outcome(_run({"hazard_scan": _gate(3)}))
        self.assertNotEqual(outcome, "verified")

    def test_executar_without_mandatory_requires_core_gates(self) -> None:
        outcome, reasons = derive_run_outcome(
            _run({"hazard_scan": _gate(0)}, mode="EXECUTAR"))
        self.assertEqual(outcome, "blocked")
        self.assertTrue(any("MANDATORY-GATE-MISSING" in r for r in reasons), reasons)
        outcome, reasons = derive_run_outcome(_run({
            "hazard_scan": _gate(0),
            "assertless_scan": _gate(0),
            "a11y_scan": _gate(3),
        }, mode="EXECUTAR"))
        self.assertEqual(outcome, "verified", reasons)


if __name__ == "__main__":
    unittest.main()
