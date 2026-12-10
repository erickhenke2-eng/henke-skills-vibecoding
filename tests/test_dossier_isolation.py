"""E2 / F-08 — o dossiê físico da banca é isolado por repositório.

Dois repos com o mesmo `--out` não compartilham artefatos: o segundo é
RECUSADO sem sobrescrever o dossiê do primeiro.
"""
from __future__ import annotations

import argparse
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from henke.cli_banca import _repo_key, cmd_banca


class TestDossierIsolation(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {
            "HENKE_CONFIG_DIR": str(self.base / "cfg"),
            "HENKE_SECRET_DIR": str(self.base / "sec"),
            "HENKE_CACHE_DIR": str(self.base / "cache"),
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        os.environ.pop("HENKE_STATE_DIR", None)

    def _repo(self, name: str) -> Path:
        repo = self.base / name
        repo.mkdir()
        (repo / "app.py").write_text("def f():\n    return 1\n", encoding="utf-8")
        return repo

    def _dossier(self, repo: Path, out: Path) -> int:
        return cmd_banca(argparse.Namespace(banca_cmd="dossier", repo=repo, out=out))

    def test_second_repo_on_same_out_is_refused(self) -> None:
        repo_a = self._repo("repo-a")
        repo_b = self._repo("repo-b")
        out = self.base / "dossie-compartilhado"
        self.assertEqual(self._dossier(repo_a, out), 0)
        ledger = json.loads((out / "ledger.json").read_text(encoding="utf-8"))
        root_a = ledger["metadata"]["root"]
        # O segundo repo NÃO sobrescreve o dossiê do primeiro.
        self.assertEqual(self._dossier(repo_b, out), 2)
        ledger2 = json.loads((out / "ledger.json").read_text(encoding="utf-8"))
        self.assertEqual(ledger2["metadata"]["root"], root_a)

    def test_same_repo_on_same_out_is_allowed(self) -> None:
        repo = self._repo("repo-unico")
        out = self.base / "dossie-unico"
        self.assertEqual(self._dossier(repo, out), 0)
        self.assertEqual(self._dossier(repo, out), 0)

    def test_repo_key_is_stable_and_distinct(self) -> None:
        a = self._repo("repo-a")
        b = self._repo("repo-b")
        self.assertEqual(_repo_key(a), _repo_key(a))
        self.assertNotEqual(_repo_key(a), _repo_key(b))


if __name__ == "__main__":
    unittest.main()
