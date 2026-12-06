"""Testes bilaterais da superfície de aprovação (`henke/run_state.py::main` e CLI).

Prova mecânica de recusa fail-closed sob stdin ausente/EOF (`NUL`, pipe vazio,
resposta negativa) e emissão de token local vinculado sob `--yes` ou confirmação
explícita, com isolamento hermético fora de `%APPDATA%\\henke`.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from henke.run_state import main, verify_approval_token  # noqa: E402

CLI = ROOT / "henke" / "henke_cli.py"


class ApprovalInputTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.appdata_guard = self.root / "unused_appdata"
        self.appdata_guard.mkdir()
        self.secrets_dir = self.root / "isolated" / "secrets"
        self.cache_dir = self.root / "isolated" / "cache"
        self.tmp_dir = self.root / "tmp"
        for d in (self.secrets_dir, self.cache_dir, self.tmp_dir):
            d.mkdir(parents=True, exist_ok=True)

        self.env = dict(os.environ)
        for k in ("HENKE_STATE_DIR", "HENKE_MODE", "HENKE_CONFIG_DIR"):
            self.env.pop(k, None)
        self.env.update({
            "APPDATA": str(self.appdata_guard),
            "LOCALAPPDATA": str(self.appdata_guard),
            "XDG_CONFIG_HOME": str(self.appdata_guard),
            "HENKE_SECRET_DIR": str(self.secrets_dir),
            "HENKE_CACHE_DIR": str(self.cache_dir),
            "TEMP": str(self.tmp_dir),
            "TMP": str(self.tmp_dir),
        })
        self._env_patch = patch.dict(os.environ, self.env, clear=True)
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

        created = self.cli(
            "auto", "deploy fixture", "--repo", str(self.repo),
            "--driver", "echo", "--yes", input_text="",
        )
        self.assertEqual(created.returncode, 2, created.stdout + created.stderr)
        self.run_file = next((self.repo / ".henke" / "runs").glob("auto-*.json"))
        self.before = self.run_file.read_bytes()

    def cli(self, *args, input_text=None, stdin=None):
        return subprocess.run(
            [sys.executable, "-Es", str(CLI), *args],
            cwd=self.repo,
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            input=input_text,
            stdin=stdin,
        )

    def assert_refused(self, returncode: int, stdout_text: str, stderr_text: str):
        self.assertEqual(returncode, 2, stdout_text + stderr_text)
        self.assertNotIn("Traceback", stderr_text)
        self.assertEqual(self.run_file.read_bytes(), self.before)
        self.assertEqual(json.loads(self.before)["human_approval"], "pending")
        self.assertEqual(list(self.appdata_guard.iterdir()), [])

    def test_empty_pipe_requires_explicit_yes(self):
        result = self.cli("approve", str(self.run_file), input_text="")
        self.assert_refused(result.returncode, result.stdout, result.stderr)
        self.assertIn("aprovação não-interativa exige --yes", result.stderr)

    def test_direct_run_state_main_tty_eof_and_no_are_refused(self):
        fake_tty = io.StringIO("")
        fake_tty.isatty = lambda: True  # type: ignore[method-assign]
        out_eof, err_eof = io.StringIO(), io.StringIO()
        with (
            patch.object(sys, "stdin", fake_tty),
            patch("builtins.input", side_effect=EOFError),
            contextlib.redirect_stdout(out_eof),
            contextlib.redirect_stderr(err_eof),
        ):
            rc_eof = main(["approve", str(self.run_file)])
        self.assert_refused(rc_eof, out_eof.getvalue(), err_eof.getvalue())
        self.assertIn("Aprovação abortada pelo operador.", out_eof.getvalue())

        out_no, err_no = io.StringIO(), io.StringIO()
        with (
            patch.object(sys, "stdin", fake_tty),
            patch("builtins.input", return_value="no"),
            contextlib.redirect_stdout(out_no),
            contextlib.redirect_stderr(err_no),
        ):
            rc_no = main(["approve", str(self.run_file)])
        self.assert_refused(rc_no, out_no.getvalue(), err_no.getvalue())
        self.assertIn("Aprovação abortada pelo operador.", out_no.getvalue())

    @unittest.skipUnless(os.name == "nt", "NUL é dispositivo de caractere do Windows")
    def test_windows_nul_eof_is_refused_without_traceback(self):
        result = self.cli("approve", str(self.run_file), stdin=subprocess.DEVNULL)
        self.assert_refused(result.returncode, result.stdout, result.stderr)
        self.assertIn("Aprovação abortada pelo operador.", result.stdout)

    def test_explicit_yes_via_run_state_main_issues_bound_approval_without_appdata_leak(self):
        out_ok, err_ok = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_ok), contextlib.redirect_stderr(err_ok):
            rc = main(["approve", str(self.run_file), "--yes", "--approver", "operador"])
        self.assertEqual(rc, 0, out_ok.getvalue() + err_ok.getvalue())
        approved = json.loads(self.run_file.read_text(encoding="utf-8"))
        self.assertEqual(approved["human_approval"], "approved")
        self.assertEqual(approved["approved_by"], "operador")
        self.assertNotEqual(self.run_file.read_bytes(), self.before)
        valid, reason = verify_approval_token(approved, self.repo)
        self.assertTrue(valid, reason)
        self.assertEqual(list(self.appdata_guard.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
