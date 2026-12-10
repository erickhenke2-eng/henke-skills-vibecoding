"""E2 §2.4 / C-13 — âncora ausente NUNCA é recriada (nem procurada até o verde).

Proibições absolutas da spec: recriar silenciosamente âncora ausente; procurar
âncoras alternativas até obter verde; fallback legacy que "tenta tudo".
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from henke.rs_custody import (
    _find_anchor_sidecar_path,
    load_anchor_sidecar,
    load_exec_tip,
    load_verdict_sidecar,
)
from henke.rs_mutations import init_run
from henke.rs_verify import verify_run_file


class TestCustodyNeverRecreates(unittest.TestCase):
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

    def test_missing_anchor_is_reported_and_not_recreated(self) -> None:
        run_p = init_run(self.repo, "run-nunca-recria", mode="EXECUTAR",
                         mandatory_gates=["hazard_scan"])
        anchor_p = _find_anchor_sidecar_path(
            "run-nunca-recria", repo_root=self.repo, state_root=run_p.parent.parent)
        self.assertTrue(anchor_p.is_file(), anchor_p)
        anchor_p.unlink()
        # Leitura não recria.
        self.assertIsNone(load_anchor_sidecar(
            "run-nunca-recria", repo_root=self.repo, state_root=run_p.parent.parent))
        self.assertFalse(anchor_p.exists(), "âncora ausente foi RECRIADA na leitura")
        # Verificação acusa, não recria.
        ok, reasons = verify_run_file(run_p)
        self.assertFalse(ok)
        self.assertTrue(any("SIDECAR" in r or "ANCHOR" in r.upper() for r in reasons), reasons)
        self.assertFalse(anchor_p.exists(), "âncora ausente foi RECRIADA na verificação")

    def test_missing_verdict_sidecar_is_unverified_not_failed(self) -> None:
        # §1.2: run sem sidecar = unverified, não failed; e nada é criado.
        self.assertIsNone(load_verdict_sidecar("run-nunca-recria", repo_root=self.repo))
        self.assertFalse((self.base / "cfg" / "verdicts").exists())

    def test_missing_exec_tip_is_not_recreated(self) -> None:
        self.assertIsNone(load_exec_tip(self.repo))
        tips_d = self.base / "cfg" / "exec-tips"
        # O lock pode criar o DIRETÓRIO; o que nunca pode existir é a ÂNCORA.
        self.assertEqual(list(tips_d.glob("*.json")) if tips_d.is_dir() else [], [])


if __name__ == "__main__":
    unittest.main()
