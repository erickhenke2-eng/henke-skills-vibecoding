"""E2 §2.7 / C-02 — seis eixos da revisão, independentes e explícitos.

Eixos: registrada · independência DECLARADA · evidência externa (L2) ·
quórum M/N · aprovação da revisão · resultado mecânico dos portões.
Revisão registrada ≠ revisão aprovada; nome distinto ≠ independência.
"""
from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from henke.cli_exec import append_exec_log_entry
from henke.rs_custody import review_approved_of, review_level_of
from henke.rs_mutations import init_run, record_gate


class TestGoldfishSixAxes(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        (self.repo / ".git").mkdir()
        self.env = mock.patch.dict(os.environ, {
            "HENKE_CONFIG_DIR": str(self.base / "cfg"),
            "HENKE_SECRET_DIR": str(self.base / "sec"),
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        os.environ.pop("HENKE_STATE_DIR", None)
        self.run_p = init_run(self.repo, "run-goldfish", mode="EXECUTAR",
                              mandatory_gates=["hazard_scan"])
        self.ev = self.base / "goldfish.out"
        self.ev.write_bytes(b"review adversarial\n")

    def _record(self, exit_code: int = 0, **meta) -> dict:
        sha = hashlib.sha256(self.ev.read_bytes()).hexdigest()
        seq, _, _ = append_exec_log_entry(
            self.repo,
            cmd="goldfish review",
            cmd_tokens=["goldfish", "review"],
            argv_resolvido=["goldfish", "review"],
            exit_code=exit_code,
            stdout_sha256=sha,
            run_id=self.run_p.stem,
            gate="goldfish_review",
        )
        return record_gate(
            self.run_p, "goldfish_review", exit_code, "revisão",
            command="goldfish review", evidence_file=self.ev,
            exec_log_seq=seq, review_meta=meta,
        )

    def test_axis_1_registered(self) -> None:
        data = self._record()
        self.assertEqual(data["review_status"], "goldfish_certified")

    def test_axis_2_declared_independence_is_labelled(self) -> None:
        data = self._record(agent_id="revisor-ficticio")
        self.assertEqual(data["review_agent_id"], "revisor-ficticio")
        # É string DECLARADA: não existe prova de independência embutida.
        self.assertIsInstance(data["review_agent_id"], str)

    def test_axis_3_external_evidence_is_opt_in_level(self) -> None:
        local = self._record(agent_id="a")
        self.assertEqual(review_level_of(local), "recorded")
        external = self._record(agent_id="b", external_evidence=True)
        self.assertEqual(review_level_of(external), "external-evidence")

    def test_axis_4_quorum_is_explicit_m_n(self) -> None:
        data = self._record(quorum_required=2, quorum_met=True)
        self.assertEqual(data["quorum_required"], 2)
        self.assertIs(data["quorum_met"], True)
        no_claim = self._record()
        self.assertIsNone(no_claim["quorum_required"])

    def test_axis_4_unmet_quorum_blocks_approval(self) -> None:
        data = self._record(quorum_required=3, quorum_met=False)
        self.assertEqual(data["quorum_required"], 3)
        self.assertIs(data["quorum_met"], False)
        self.assertFalse(data["review_approved"])
        self.assertFalse(review_approved_of(data))

    def test_axis_5_approval_is_own_field(self) -> None:
        approved = self._record(quorum_required=2, quorum_met=True, review_approved=True)
        self.assertTrue(approved["review_approved"])
        not_approved = self._record(quorum_required=2, quorum_met=True, review_approved=False)
        self.assertFalse(not_approved["review_approved"])
        # Registro continua existindo mesmo sem aprovação.
        self.assertEqual(not_approved["review_status"], "goldfish_certified")

    def test_axis_6_mechanical_gate_failure_decertifies(self) -> None:
        data = self._record(exit_code=1)
        self.assertEqual(data["review_status"], "goldfish_unavailable")
        self.assertEqual(review_level_of(data), "none")
        self.assertFalse(data["review_approved"])

    def test_axes_do_not_collapse(self) -> None:
        # Registrada + NÃO aprovada: os eixos 1 e 5 são distintos.
        data = self._record(quorum_required=2, quorum_met=False)
        self.assertEqual(review_level_of(data), "recorded")
        self.assertFalse(review_approved_of(data))


if __name__ == "__main__":
    unittest.main()
