"""E2 §2.4 / F-03 — custódia validada contra o repo AUDITADO, nunca contra o CWD.

Com CWD neutro, um `HENKE_CONFIG_DIR`/`HENKE_SECRET_DIR` apontando para DENTRO do
repositório auditado é recusado; fora dele, aceito.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from henke.rs_io import _config_dir, _inside_repo


class TestConfigDirRepo(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / "repo-auditado"
        self.repo.mkdir()
        self.neutral = self.base / "cwd-neutro"
        self.neutral.mkdir()
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        self.addCleanup(self._env.stop)
        for var in ("HENKE_CONFIG_DIR", "HENKE_SECRET_DIR", "HENKE_STATE_DIR"):
            os.environ.pop(var, None)
        self._prev = Path.cwd()
        os.chdir(self.neutral)
        self.addCleanup(os.chdir, self._prev)

    def test_inside_repo_relation(self) -> None:
        self.assertTrue(_inside_repo(self.repo, self.repo))
        self.assertTrue(_inside_repo(self.repo / "sub" / "dir", self.repo))
        self.assertFalse(_inside_repo(self.base / "irmao", self.repo))
        self.assertFalse(_inside_repo(self.base / "irmao", None))

    def test_config_dir_inside_repo_refused(self) -> None:
        with mock.patch.dict(os.environ, {"HENKE_CONFIG_DIR": str(self.repo / ".custodia")}):
            with self.assertRaises(ValueError) as ctx:
                _config_dir(self.repo)
            self.assertIn("fora do repositório auditado", str(ctx.exception))

    def test_config_dir_outside_repo_accepted(self) -> None:
        outside = self.base / "cfg-fora"
        with mock.patch.dict(os.environ, {"HENKE_CONFIG_DIR": str(outside)}):
            self.assertEqual(_config_dir(self.repo), outside)

    def test_secret_dir_inside_repo_refused(self) -> None:
        with mock.patch.dict(os.environ, {"HENKE_SECRET_DIR": str(self.repo / ".secrets")}):
            with self.assertRaises(ValueError) as ctx:
                _config_dir(self.repo)
            self.assertIn("repositório auditado", str(ctx.exception))

    def test_secret_dir_outside_repo_accepted(self) -> None:
        sec = self.base / "secrets"
        with mock.patch.dict(os.environ, {"HENKE_SECRET_DIR": str(sec)}):
            self.assertEqual(_config_dir(self.repo), sec.parent)

    def test_without_repo_root_cannot_see_audited_repo(self) -> None:
        # Limitação DECLARADA: sem repo_root e com CWD neutro (sem git), não há
        # como saber qual é o repo auditado. Com o repo explícito, recusa.
        cfg = self.repo / ".custodia"
        with mock.patch.dict(os.environ, {"HENKE_CONFIG_DIR": str(cfg)}):
            self.assertEqual(_config_dir(), cfg)
            with self.assertRaises(ValueError):
                _config_dir(self.repo)

    def test_relative_config_dir_refused(self) -> None:
        with mock.patch.dict(os.environ, {"HENKE_CONFIG_DIR": ".custodia"}):
            with self.assertRaises(ValueError):
                _config_dir(self.repo)


if __name__ == "__main__":
    unittest.main()
