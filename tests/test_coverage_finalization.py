"""Shutdown coverage exports keep provenance and mutation guard enforcement."""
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
from coverage import CoverageData
from evals.coverage_ci import _export_fragment, combine, make_config


ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "evals/coverage_ci.py"


class CoverageFinalizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="coverage finalization ")
        cls.addClassCleanup(cls.directory.cleanup)
        cls.root = Path(cls.directory.name).resolve()
        environment = cls.root / "venv"
        venv.EnvBuilder(system_site_packages=True).create(environment)
        cls.executable = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        site = subprocess.run(
            [str(cls.executable), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
            check=True, capture_output=True, text=True,
        )
        (Path(site.stdout.strip()) / "henke_test_coverage_dependency.pth").write_text(
            str(Path(coverage.__file__).resolve().parents[1]) + "\n", encoding="utf-8")

    def fixture(self, name):
        root = self.root / name
        root.mkdir()
        project = root / "project"
        (project / "henke").mkdir(parents=True)
        (project / "henke/__init__.py").write_text("", encoding="utf-8")
        source = project / "henke/lifecycle.py"
        source.write_text("def early():\n    return 101\n\ndef late():\n    return 202\n", encoding="utf-8")
        out = root / "output"
        out.mkdir()
        shutil.copyfile(DRIVER, out / "collector_bootstrap.py")
        config = out / "henke.coveragerc"
        config.write_text(make_config(project / "henke", out / "fragment"), encoding="utf-8")
        profile = root / "profile"
        environment = dict(
            os.environ,
            APPDATA=str(profile / "appdata"),
            LOCALAPPDATA=str(profile / "localappdata"),
            XDG_CONFIG_HOME=str(profile / "xdg"),
            HENKE_SECRET_DIR=str(profile / "secrets"),
            HENKE_CONFIG_DIR=str(profile / "config"),
            HENKE_CACHE_DIR=str(profile / "cache"),
            PYTHONIOENCODING="utf-8",
        )
        for key in ("HENKE_MODE", "HENKE_STATE_DIR", "HENKE_COVERAGE_CONFIG",
                    "COVERAGE_PROCESS_START", "COVERAGE_PROCESS_CONFIG", "COVERAGE_CORE"):
            environment.pop(key, None)
        return project, out, config, environment, source

    def run_program(self, program, project, out, config, environment, *arguments):
        return subprocess.run(
            [str(self.executable), "-B", "-c", program, str(project), str(out), str(config), *arguments],
            cwd=project, env=environment, capture_output=True, text=True, encoding="utf-8", timeout=120,
        )

    def assert_coverage(self, project, out, source):
        combine(project, out)
        data = CoverageData(basename=str(out / "combined"))
        data.read()
        self.assertIn(5, data.lines(str(source.resolve())))
        decisions = json.loads((out / "proveniencia.json").read_text(encoding="utf-8"))
        self.assertTrue(decisions)
        statuses = {row["status"] for row in decisions}
        self.assertIn("canonical", statuses)
        self.assertLessEqual(statuses, {"canonical", "canonical_unexecuted"})
        return data

    def test_shutdown_preserves_callback_order_data_and_native_exit_codes(self):
        program = '''import atexit, json, os, runpy, sys
from pathlib import Path
project, output, config, case = sys.argv[1:]
sys.path.insert(0, project)
def record(name):
    with (Path(output) / 'callbacks.jsonl').open('a') as stream:
        stream.write(json.dumps(dict(name=name, tracing=sys.gettrace() is not None)) + '\\n')
def early():
    from henke.lifecycle import early
    assert early() == 101
    record('early')
def late():
    from henke.lifecycle import late
    assert late() == 202
    record('late')
    if case == 'exception': raise RuntimeError('expected finalizer failure')
atexit.register(early)
collector = runpy.run_path(str(Path(output) / 'collector_bootstrap.py'))
os.environ['HENKE_COVERAGE_CONFIG'] = config
collector['start_process']()
record('started')
atexit.register(late)
if case == 'mainfail': raise SystemExit(4)
'''
        for case in ("normal", "exception", "mainfail"):
            with self.subTest(case=case):
                project, out, config, environment, source = self.fixture(case)
                result = self.run_program(program, project, out, config, environment, case)
                self.assertEqual(result.returncode, 4 if case == "mainfail" else 0, result.stderr)
                callbacks = [json.loads(row) for row in (out / "callbacks.jsonl").read_text().splitlines()]
                self.assertEqual([row["name"] for row in callbacks], ["started", "late", "early"])
                self.assertTrue(all(row["tracing"] for row in callbacks))
                self.assertEqual("expected finalizer failure" in result.stderr, case == "exception")
                data = self.assert_coverage(project, out, source)
                # LIFO export precedes callbacks registered before collection.
                self.assertNotIn(2, data.lines(str(source.resolve())))

    def test_export_failure_is_visible_and_combine_refuses_invalid_fragment(self):
        project, out, config, environment, source = self.fixture("export-failure")
        program = '''import os, runpy, sys
from pathlib import Path
project, output, config = sys.argv[1:]
os.environ['HENKE_COVERAGE_CONFIG'] = config
collector = runpy.run_path(str(Path(output) / 'collector_bootstrap.py'))
collector['start_process']()
from henke.lifecycle import late
assert late() == 202
from coverage import Coverage
Path(Coverage.current()._data.data_filename()).mkdir()
'''
        result = self.run_program(program, project, out, config, environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Exception ignored in atexit callback", result.stderr)
        with self.assertRaises((OSError, ValueError)):
            combine(project, out)
        self.assertFalse((out / "combined").exists())

    def test_explicit_save_still_stops_tracing_and_exports_real_provenance(self):
        project, out, config, environment, source = self.fixture("explicit-save")
        program = '''import os, runpy, sys
from pathlib import Path
from coverage import Coverage
project, output, config = sys.argv[1:]
collector = runpy.run_path(str(Path(output) / 'collector_bootstrap.py'))
cov = Coverage(config_file=config)
observed = {}
sys.addaudithook(lambda event, args: collector['_observe_execution'](observed, event, args))
cov.start()
assert sys.gettrace() is not None
from henke.lifecycle import late
assert late() == 202
collector['_save_fragment'](cov, observed)
assert sys.gettrace() is None
'''
        result = self.run_program(program, project, out, config, environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_coverage(project, out, source)

    def test_mutation_guard_stays_active_in_test_program_finalizers(self):
        project, out, config, environment, source = self.fixture("guard-finalizer")
        shutil.copytree(ROOT / "henke", project / "henke", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        tests = project / "tests"
        tests.mkdir()
        (tests / "test_guard.py").write_text(
            "import sys, unittest\nfrom pathlib import Path\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "from henke.metricas.mutant_hunt import run_mutant_hunt\n"
            "class Guard(unittest.TestCase):\n"
            "    def test_finalizer_policy(self):\n"
            "        target = Path.cwd() / 'calc.py'\n"
            "        target.write_text('def value():\\n    return 7\\n', encoding='utf-8')\n"
            "        report = run_mutant_hunt(target, [sys.executable, '-c',\n"
            "            'import atexit, sys, calc; atexit.register(lambda: sys.settrace(None))'],\n"
            "            diff_lines={2}, cwd=Path.cwd())\n"
            "        self.assertEqual((report['status'], report['killed'], report['survived']),\n"
            "                         ('baseline_unverified', 0, 0))\n"
            "        self.assertEqual(report['execution_evidence'], [])\n", encoding="utf-8")
        program = '''import runpy, sys
from pathlib import Path
project, output, config, cli = sys.argv[1:]
collector = runpy.run_path(str(Path(output) / 'collector_bootstrap.py'))
raise SystemExit(collector['_run_suite'](Path(project), Path(output), Path(config), Path(cli)))
'''
        result = self.run_program(program, project, out, config, environment, str(ROOT / "henke/henke_cli.py"))
        suite_log = (out / "unittest-stderr.log").read_text(encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr + suite_log)
        self.assertIn("Ran 1 test", suite_log)
        ledger = json.loads((project / ".henke/LEDGER.json").read_text(encoding="utf-8"))
        self.assertEqual((ledger[0]["testes_descobertos"], ledger[0]["testes_passados"]), (1, 1))

    def test_explicit_export_preserves_active_tracer_and_real_provenance(self):
        project, out, config, environment, source = self.fixture("explicit-export")
        program = '''import runpy, sys
from pathlib import Path
from coverage import Coverage
project, output, config = sys.argv[1:]
collector = runpy.run_path(str(Path(output) / 'collector_bootstrap.py'))
cov = Coverage(config_file=config)
observed = {}
sys.addaudithook(lambda event, args: collector['_observe_execution'](observed, event, args))
cov.start()
from henke.lifecycle import late
assert late() == 202
collector[EXPORT_NAME](cov, observed)
assert sys.gettrace() is not None
cov.stop()
'''.replace("EXPORT_NAME", repr(_export_fragment.__name__))
        result = self.run_program(program, project, out, config, environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_coverage(project, out, source)


if __name__ == "__main__":
    unittest.main()
