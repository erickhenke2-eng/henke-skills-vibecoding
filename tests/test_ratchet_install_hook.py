"""Preservação de hooks e recusas de falhas durante o backup."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from henke import install_hook as installer


class TestHookBackups(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name).resolve()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True, capture_output=True)
        self.hooks = self.repo / ".git" / "hooks"
        self.target = self.hooks / "pre-commit"
        self.legacy = self.hooks / "pre-commit.legacy"
        self.target.write_text("#!/bin/sh\necho current\n", encoding="utf-8")

    def test_previous_legacy_archived_and_latest_hook_chained(self):
        self.legacy.write_text("older", encoding="utf-8")
        with mock.patch.object(installer.time, "time", return_value=12.5):
            ok, message = installer.install_hook(self.repo)
        self.assertTrue(ok, message)
        self.assertEqual((self.hooks / "pre-commit.legacy.12500").read_text(encoding="utf-8"), "older")
        self.assertEqual(self.legacy.read_text(encoding="utf-8"), "#!/bin/sh\necho current\n")
        self.assertIn(installer.HENKE_HOOK_MARKER, self.target.read_text(encoding="utf-8"))
        self.assertIn('sh "$LEGACY_HOOK" "$@"', self.target.read_text(encoding="utf-8"))

    def test_archive_failure_preserves_both_hooks_and_refuses_install(self):
        self.legacy.write_text("older", encoding="utf-8")
        before = (self.target.read_bytes(), self.legacy.read_bytes())
        with mock.patch.object(installer.os, "replace", side_effect=OSError("locked")):
            result = installer.install_hook(self.repo)
        self.assertEqual(result, (False, "Erro ao arquivar backup anterior do hook legado: locked"))
        self.assertEqual((self.target.read_bytes(), self.legacy.read_bytes()), before)

    def test_move_failure_preserves_current_hook(self):
        before = self.target.read_bytes()
        with mock.patch.object(installer.os, "replace", side_effect=OSError("locked")):
            result = installer.install_hook(self.repo)
        self.assertEqual(result, (False, "Erro ao criar backup do hook legado: locked"))
        self.assertEqual(self.target.read_bytes(), before)
        self.assertFalse(self.legacy.exists())

    def test_force_failure_does_not_overwrite_current_hook(self):
        before = self.target.read_bytes()
        with mock.patch.object(installer.os, "replace", side_effect=OSError("locked")):
            result = installer.install_hook(self.repo, force=True)
        self.assertEqual(result, (False, "Erro ao preservar hook existente (--force): locked"))
        self.assertEqual(self.target.read_bytes(), before)
        self.assertFalse(self.legacy.exists())

    def test_force_archives_current_and_preserves_legacy(self):
        self.legacy.write_text("older", encoding="utf-8")
        with mock.patch.object(installer.time, "time", return_value=12.5):
            ok, message = installer.install_hook(self.repo, force=True)
        self.assertTrue(ok, message)
        self.assertEqual(self.legacy.read_text(encoding="utf-8"), "older")
        self.assertEqual((self.hooks / "pre-commit.legacy.12500").read_text(encoding="utf-8"),
                         "#!/bin/sh\necho current\n")
        self.assertIn(installer.HENKE_HOOK_MARKER, self.target.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
