"""E2 §2.4 / C-13 — custódia localizada: divergência entre sessões é REPORTADA.

`CUSTODY-LOCATION-MISMATCH` informa onde a custódia da run está e onde a sessão
atual procura. Não é evidência de adulteração e NUNCA recria âncora.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from henke.rs_custody import (
    custody_divergence,
    read_custody_marker,
    write_custody_marker,
)


class TestCustodyLocation(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.cfg = self.base / "cfg"
        self.env = mock.patch.dict(os.environ, {
            "HENKE_CONFIG_DIR": str(self.cfg),
            "HENKE_SECRET_DIR": str(self.base / "sec"),
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        os.environ.pop("HENKE_STATE_DIR", None)

    def test_marker_roundtrip_and_no_divergence(self) -> None:
        self.assertIsNotNone(write_custody_marker(self.repo))
        marker = read_custody_marker(self.repo / ".henke")
        self.assertIsInstance(marker, dict)
        self.assertEqual(marker["custody_location"], str(self.cfg))
        self.assertIsNone(custody_divergence(self.repo))

    def test_config_dir_divergence_is_reported(self) -> None:
        write_custody_marker(self.repo)
        other_cfg = self.base / "cfg-outra-sessao"
        with mock.patch.dict(os.environ, {"HENKE_CONFIG_DIR": str(other_cfg)}):
            msg = custody_divergence(self.repo)
        self.assertIsNotNone(msg)
        self.assertIn("CUSTODY-LOCATION-MISMATCH", msg)
        self.assertIn(str(self.cfg), msg)
        self.assertIn(str(other_cfg), msg)
        self.assertIn("Não é evidência de adulteração", msg)

    def test_state_dir_divergence_is_reported(self) -> None:
        write_custody_marker(self.repo)
        other_state = self.base / "state-outra-sessao"
        other_state.mkdir()
        with mock.patch.dict(os.environ, {"HENKE_STATE_DIR": str(other_state)}):
            msg = custody_divergence(self.repo)
        self.assertIsNotNone(msg)
        self.assertIn("CUSTODY-LOCATION-MISMATCH", msg)

    def test_divergence_does_not_create_anchor(self) -> None:
        write_custody_marker(self.repo)
        other_cfg = self.base / "cfg-outra-sessao"
        with mock.patch.dict(os.environ, {"HENKE_CONFIG_DIR": str(other_cfg)}):
            custody_divergence(self.repo)
            # Nunca recria a âncora na sessão que apenas OBSERVA.
            self.assertFalse((other_cfg / "custody").exists())

    def test_unknown_marker_is_silent(self) -> None:
        # Sem marcador não há alegação de divergência (nada é conhecido).
        self.assertIsNone(custody_divergence(self.repo))


if __name__ == "__main__":
    unittest.main()
