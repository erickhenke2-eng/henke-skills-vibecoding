"""Real coverage-driver custody, refusal and hook-cleanup regressions."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import venv

import coverage
from evals.coverage_ci import _run_suite


ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "evals" / "coverage_ci.py"
CLI = ROOT / "henke" / "henke_cli.py"


class GlobalCoverageCustodyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="global coverage custody ")
        cls.addClassCleanup(cls.directory.cleanup)
        cls.root = Path(cls.directory.name).resolve()
        environment = cls.root / "venv"
        venv.EnvBuilder(system_site_packages=True).create(environment)
        cls.executable = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        result = subprocess.run(
            [str(cls.executable), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
            check=True, capture_output=True, text=True,
        )
        cls.site = Path(result.stdout.strip())
        (cls.site / "henke_test_coverage_dependency.pth").write_text(
            str(Path(coverage.__file__).resolve().parents[1]) + "\n", encoding="utf-8")

    def setUp(self):
        self.case = self.root / self.id().rsplit(".", 1)[-1]
        self.case.mkdir()
        self.project = self.case / "project"
        self.tests = self.project / "tests"
        self.tests.mkdir(parents=True)
        for name in ("__init__", "metricas/__init__", "agent_bootstrap",
                     "skills_manifest", "metricas/ui_craft_scan"):
            path = self.project / "henke" / (name + ".py")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("VALUE = 42\n", encoding="utf-8")
        profile = self.case / "profile"
        self.environment = dict(
            os.environ,
            APPDATA=str(profile / "appdata"),
            LOCALAPPDATA=str(profile / "localappdata"),
            XDG_CONFIG_HOME=str(profile / "xdg"),
            HENKE_SECRET_DIR=str(profile / "secrets"),
            HENKE_CONFIG_DIR=str(profile / "config"),
            HENKE_CACHE_DIR=str(profile / "cache"),
            PYTHONIOENCODING="utf-8",
        )
        for name in ("HENKE_STATE_DIR", "HENKE_MODE",
                     "HENKE_COVERAGE_CONFIG", "COVERAGE_PROCESS_START", "COVERAGE_PROCESS_CONFIG"):
            self.environment.pop(name, None)
        self.environment["PYTHONPATH"] = str(Path(coverage.__file__).resolve().parents[1])

    def run_driver(self, body, *, override=None, driver=DRIVER, name="output", outer=False):
        (self.tests / "test_fixture.py").write_text(body, encoding="utf-8")
        out = self.case / name
        command = [str(self.executable), str(driver), "--repo", str(self.project), "--out", str(out)]
        if override is not None:
            command.extend(["--henke-cli", str(override)])
        if outer:
            command = [str(self.executable), "-Es", str(CLI), "exec", "--repo", str(self.project),
                       "--timeout", "180", "--", *command]
        hooks = set(self.site.glob("zz_henke_coverage_*.pth"))
        result = subprocess.run(command, cwd=self.project, env=self.environment,
                                capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(set(self.site.glob("zz_henke_coverage_*.pth")), hooks)
        return result, out

    def records(self):
        path = self.project / ".henke" / "exec_log.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def test_real_nested_exec_preserves_skip_and_auditable_custody(self):
        body = '''import os, subprocess, sys, unittest
from pathlib import Path
from henke import agent_bootstrap, skills_manifest
from henke.metricas import ui_craft_scan
class Fixture(unittest.TestCase):
    def test_modules_and_context(self):
        self.assertEqual(agent_bootstrap.VALUE + skills_manifest.VALUE + ui_craft_scan.VALUE, 126)
        self.assertTrue((Path.cwd() / 'tests/test_fixture.py').is_file())
        self.assertTrue(Path(os.environ['HENKE_COVERAGE_CONFIG']).is_file())
    def test_child(self):
        child = subprocess.run([sys.executable, '-Es', '-c', 'from henke.agent_bootstrap import VALUE; print(VALUE)'], capture_output=True)
        self.assertEqual((child.returncode, child.stdout.strip(), child.stderr), (0, b'42', b''))
    @unittest.skip('fixture platform skip stays a skip')
    def test_skip(self): self.fail('skip must remain effective')
'''
        result, out = self.run_driver(body, outer=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        records = self.records()
        self.assertEqual(len(records), 2)
        self.assertEqual(records[1]["evidence_reason"], "not_test_command")
        self.assertEqual((records[1]["testes_descobertos"], records[1]["testes_passados"]), (0, 0))
        self.assertEqual(records[1]["prev_hash"], records[0]["entry_hash"])
        self.assertEqual((records[0]["evidence_reason"], records[0]["exit"],
                          records[0]["testes_descobertos"], records[0]["testes_passados"]), ("ok", 0, 2, 2))
        self.assertEqual(records[0]["args"][1:],
                         ["-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-v"])
        self.assertEqual(Path(records[0]["cwd"]), self.project)
        self.assertEqual(records[0]["prev_hash"], "0" * 64)
        ledger = json.loads((self.project / ".henke/LEDGER.json").read_text(encoding="utf-8"))
        self.assertEqual(len(ledger), 1)
        self.assertEqual(ledger[0]["entry_hash"], records[0]["entry_hash"])
        audit = subprocess.run(
            [str(self.executable), "-Es", str(ROOT / "henke/audit_ledger.py"), "--ledger",
             str(self.project / ".henke/LEDGER.json"), "--require-exec-log"],
            cwd=self.project, env=self.environment, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(audit.returncode, 0, audit.stdout + audit.stderr)
        self.assertIn("Ran 3 tests", (out / "unittest-stderr.log").read_text(encoding="utf-8"))
        self.assertIn("skipped=1", (out / "unittest-stderr.log").read_text(encoding="utf-8"))
        self.assertIn("100.00% (mínimo 85%)", result.stdout)
        self.assertTrue((out / "coverage.json").is_file())
        self.assertGreaterEqual(len(list(out.glob("fragment.*.sources.json"))), 3)

    def test_failure_keeps_partial_real_counts_and_no_coverage_report(self):
        result, out = self.run_driver(
            "import unittest\nclass Fixture(unittest.TestCase):\n"
            "    def test_pass(self): self.assertEqual(2 + 2, 4)\n"
            "    def test_fail(self): self.assertEqual(2 + 2, 5)\n")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        record, = self.records()
        self.assertEqual((record["exit"], record["testes_descobertos"], record["testes_passados"]), (1, 2, 1))
        self.assertFalse((out / "coverage.json").exists())

    def test_zero_tests_is_nonverdict_without_ledger_or_report(self):
        result, out = self.run_driver("# No unittest cases in this fixture.\n")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        record, = self.records()
        self.assertEqual(record["evidence_reason"], "zero_tests_discovered")
        self.assertEqual((record["testes_descobertos"], record["testes_passados"]), (0, 0))
        ledger_file = self.project / ".henke/LEDGER.json"
        if record["exit"] == 0:
            self.assertFalse(ledger_file.exists())
        else:
            # Python 3.12+ unittest exits 5 on 0 tests; cli_exec records non-zero failure, never green.
            self.assertEqual(record["exit"], 5)
            ledger = json.loads(ledger_file.read_text(encoding="utf-8"))
            self.assertEqual((ledger[0]["exit"], ledger[0]["testes_descobertos"], ledger[0]["testes_passados"]), (5, 0, 0))
            audit = subprocess.run(
                [str(self.executable), "-Es", str(ROOT / "henke/audit_ledger.py"), "--ledger",
                 str(ledger_file), "--require-exec-log"],
                cwd=self.project, env=self.environment, capture_output=True, text=True, timeout=60,
            )
            self.assertNotEqual(audit.returncode, 0)
        self.assertFalse((out / "coverage.json").exists())

    def test_explicit_cli_pins_standalone_driver(self):
        standalone = self.case / "harness" / "coverage_ci.py"
        standalone.parent.mkdir()
        shutil.copyfile(DRIVER, standalone)
        result, out = self.run_driver(
            "import unittest\nclass Fixture(unittest.TestCase):\n"
            "    def test_value(self):\n"
            "        from henke import agent_bootstrap, skills_manifest\n"
            "        from henke.metricas import ui_craft_scan\n"
            "        self.assertEqual(agent_bootstrap.VALUE + skills_manifest.VALUE + ui_craft_scan.VALUE, 126)\n",
            override=CLI, driver=standalone)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.records()[0]["testes_passados"], 1)
        self.assertTrue((out / "coverage.json").is_file())

    def test_invalid_override_is_rejected_before_artifacts(self):
        for index, override in enumerate((Path("relative.py"), self.case / "missing.py", self.case)):
            with self.subTest(override=override):
                result, out = self.run_driver("raise AssertionError('must not execute')\n",
                                              override=override, name=f"invalid-{index}")
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("--henke-cli exige caminho absoluto", result.stderr)
                self.assertFalse(out.exists())
                self.assertFalse((self.project / ".henke").exists())

    def test_direct_runner_rejects_relative_cli_before_creating_artifacts(self):
        out = self.case / "uncreated-output"
        with self.assertRaisesRegex(ValueError, "--henke-cli exige caminho absoluto"):
            _run_suite(self.project, out, out / "config", Path("relative.py"))
        self.assertFalse(out.exists())
        self.assertFalse((self.project / ".henke").exists())

    def test_failing_cli_has_explicit_timeout_and_no_direct_fallback(self):
        override = self.case / "refusing_cli.py"
        arguments = self.case / "arguments.json"
        marker = self.case / "suite-executed"
        override.write_text(
            "import json, sys\nfrom pathlib import Path\n"
            f"Path({str(arguments)!r}).write_text(json.dumps(sys.argv), encoding='utf-8')\n"
            "raise SystemExit(2)\n", encoding="utf-8")
        result, out = self.run_driver(
            f"from pathlib import Path\nPath({str(marker)!r}).write_text('executed')\n",
            override=override)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        argv = json.loads(arguments.read_text(encoding="utf-8"))
        self.assertEqual(argv[1:7], ["exec", "--repo", str(self.project), "--timeout", "3300", "--"])
        self.assertEqual(argv[8:], ["-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-v"])
        self.assertFalse(marker.exists())
        self.assertFalse((self.project / ".henke/LEDGER.json").exists())
        self.assertFalse((out / "coverage.json").exists())

    def test_real_custody_refusal_has_no_direct_fallback(self):
        (self.project / ".henke").write_text("state is not a directory", encoding="utf-8")
        marker = self.case / "suite-executed"
        result, out = self.run_driver(
            f"from pathlib import Path\nPath({str(marker)!r}).write_text('executed')\n")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("STATE-PATH-UNSAFE", (out / "unittest-stderr.log").read_text(encoding="utf-8"))
        self.assertFalse(marker.exists())
        self.assertFalse((out / "coverage.json").exists())


if __name__ == "__main__":
    unittest.main()
