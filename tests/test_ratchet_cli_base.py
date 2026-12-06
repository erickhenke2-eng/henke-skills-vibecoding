"""Behavioral coverage for doctor and init decomposition in PR13."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from henke import cli_base


class CliBaseTests(unittest.TestCase):
    def setUp(self):
        self.sb = tempfile.TemporaryDirectory()
        self.addCleanup(self.sb.cleanup)
        prof = Path(self.sb.name).resolve()
        env = dict(os.environ)
        env.pop("HENKE_STATE_DIR", None)
        env.update({
            "HENKE_SECRET_DIR": str(prof / "secrets"),
            "HENKE_CONFIG_DIR": str(prof / "config"),
            "HENKE_CACHE_DIR": str(prof / "cache"),
        })
        self._env_patch = patch.dict(os.environ, env, clear=True)
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

    def test_doctor_reports_inventory_and_missing_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(cli_base._cmd_doctor(root, True), 0)
            report = json.loads(output.getvalue())
            self.assertEqual(report["status"], "ok")
            self.assertEqual(report["skills_count"], report["skills_expected"])
            with patch.dict(cli_base.GATE_MAP, {"missing-fixture": root / "absent"}), redirect_stdout(io.StringIO()) as output:
                self.assertEqual(cli_base._cmd_doctor(root, True), 1)
            report = json.loads(output.getvalue())
            self.assertEqual(report["status"], "degraded")
            self.assertIn("missing-fixture", report["missing_gates"])

    def test_inventory_failure_degrades_without_inventing_a_count(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            with patch.object(cli_base, "SUITE_ROOT", root), patch("henke.skills_manifest.inventory_diff", side_effect=RuntimeError("fixture")), redirect_stdout(io.StringIO()) as output:
                self.assertEqual(cli_base._cmd_doctor(root, True), 1)
            report = json.loads(output.getvalue())
            self.assertEqual(report["skills_expected"], -1)
            self.assertEqual(report["skills_missing"], ["<skills_manifest indisponível>"])

    def test_init_preserves_existing_policy_and_template_on_repetition(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cli_base._cmd_init(root), 0)
            policy = root / ".henke" / "POLICY.json"
            template = root / "docs" / "designs" / "TEMPLATE.md"
            policy.write_text('{"policy":"strict"}\n', encoding="utf-8")
            template.write_text("fixture template\n", encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cli_base._cmd_init(root), 0)
            self.assertEqual(policy.read_text(encoding="utf-8"), '{"policy":"strict"}\n')
            self.assertEqual(template.read_text(encoding="utf-8"), "fixture template\n")

    def test_init_recuses_git_failure_before_creating_resources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            with patch("henke.agent_bootstrap.ensure_local_git_excludes", side_effect=RuntimeError("fixture")), redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(cli_base._cmd_init(root), 1)
            self.assertIn("fixture", errors.getvalue())
            self.assertFalse((root / ".henke").exists())


if __name__ == "__main__":
    unittest.main()
