"""E2 §3.3 / C-01 causa 1 — sidecar de VEREDITO separado do snapshot de nascimento.

O veredito (`outcome`, `human_approval`, `gates`) evolui durante a run: não pode
entrar em `_ANCHORED_FIELDS` (snapshot imutável de nascimento), mas a mutação
dele fora das transições sancionadas precisa ser DETECTÁVEL.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from henke.rs_custody import (
    _ANCHORED_FIELDS,
    _VERDICT_ANCHORED_FIELDS,
    load_verdict_sidecar,
    verdict_sidecar_divergence,
    write_verdict_sidecar,
)


class TestVerdictSidecar(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.env = mock.patch.dict(os.environ, {
            "HENKE_CONFIG_DIR": str(self.base / "cfg"),
            "HENKE_SECRET_DIR": str(self.base / "sec"),
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        os.environ.pop("HENKE_STATE_DIR", None)

    def _run(self, **over) -> dict:
        data = {
            "run_id": "run-x",
            "outcome": "verified",
            "human_approval": "approved",
            "gates": {"hazard_scan": {"exit_code": 0}},
        }
        data.update(over)
        return data

    def test_contract_fields_exactly_as_spec(self) -> None:
        self.assertEqual(
            _VERDICT_ANCHORED_FIELDS, ("outcome", "human_approval", "gates", "run_id")
        )

    def test_verdict_fields_are_not_in_birth_snapshot(self) -> None:
        # Mutáveis por natureza: no snapshot de nascimento quebrariam a verificação.
        for field in ("outcome", "human_approval", "gates"):
            self.assertNotIn(field, _ANCHORED_FIELDS)

    def test_write_and_load_roundtrip(self) -> None:
        run = self._run()
        path = write_verdict_sidecar(run, repo_root=self.repo)
        self.assertIsNotNone(path)
        sidecar = load_verdict_sidecar("run-x", repo_root=self.repo)
        self.assertIsInstance(sidecar, dict)
        self.assertEqual(sidecar["outcome"], "verified")
        self.assertEqual(sidecar["gates"], run["gates"])
        self.assertEqual(verdict_sidecar_divergence(run, sidecar), [])

    def test_outcome_mutation_is_detected(self) -> None:
        run = self._run()
        write_verdict_sidecar(run, repo_root=self.repo)
        sidecar = load_verdict_sidecar("run-x", repo_root=self.repo)
        mutated = dict(run, outcome="failed")
        self.assertEqual(verdict_sidecar_divergence(mutated, sidecar), ["outcome"])

    def test_human_approval_mutation_is_detected(self) -> None:
        run = self._run()
        write_verdict_sidecar(run, repo_root=self.repo)
        sidecar = load_verdict_sidecar("run-x", repo_root=self.repo)
        mutated = dict(run, human_approval="not_required")
        self.assertEqual(verdict_sidecar_divergence(mutated, sidecar), ["human_approval"])

    def test_gates_mutation_is_detected(self) -> None:
        run = self._run()
        write_verdict_sidecar(run, repo_root=self.repo)
        sidecar = load_verdict_sidecar("run-x", repo_root=self.repo)
        mutated = dict(run, gates={"hazard_scan": {"exit_code": 1}})
        self.assertEqual(verdict_sidecar_divergence(mutated, sidecar), ["gates"])

    def test_sidecar_evolves_with_sanctioned_transition(self) -> None:
        # `gates` é MUTÁVEL na run: a transição sancionada reescreve o sidecar.
        run = self._run()
        write_verdict_sidecar(run, repo_root=self.repo)
        run2 = self._run(gates={"hazard_scan": {"exit_code": 0}, "tests": {"exit_code": 0}})
        write_verdict_sidecar(run2, repo_root=self.repo)
        sidecar = load_verdict_sidecar("run-x", repo_root=self.repo)
        self.assertEqual(verdict_sidecar_divergence(run2, sidecar), [])

    def test_absent_sidecar_is_not_failure(self) -> None:
        # §1.2: run sem sidecar = unverified, NÃO failed. Sem sidecar não há
        # divergência a acusar (a ausência é tratada pelo chamador).
        self.assertIsNone(load_verdict_sidecar("run-inexistente", repo_root=self.repo))
        self.assertEqual(verdict_sidecar_divergence(self._run(), None), [])

    def test_sidecar_of_other_run_is_not_reused(self) -> None:
        write_verdict_sidecar(self._run(run_id="run-1"), repo_root=self.repo)
        self.assertIsNone(load_verdict_sidecar("run-2", repo_root=self.repo))


if __name__ == "__main__":
    unittest.main()
