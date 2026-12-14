import ctypes
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from coverage import Coverage, CoverageData
from evals.coverage_ci import (
    _fragment_hash,
    _measurement_target,
    _observe_execution,
    attributable_source,
    combine,
    main,
    make_config,
)


class CoverageAttributionTests(unittest.TestCase):
    def test_removed_copy_keeps_its_measured_line_and_divergent_copy_does_not(self):
        with tempfile.TemporaryDirectory(prefix="coverage with spaces ") as directory:
            root = Path(directory)
            canonical = root / "repo" / "henke"
            canonical.mkdir(parents=True)
            source = canonical / "module.py"
            source.write_text("def unused():\n    return 2\n", encoding="utf-8")
            copy = root / "removed" / "henke" / "module.py"
            changed = root / "changed" / "henke" / "module.py"
            config_path = root / "child.ini"
            config_path.write_text(
                f"[run]\nparallel = true\ndata_file = {root / 'fragment'}\n"
                "include = */henke/module.py\n",
                encoding="utf-8",
            )
            driver_root = Path(__file__).resolve().parents[1]
            program = ("import os, runpy, sys; from evals.coverage_ci import start_process; "
                       "os.environ['HENKE_COVERAGE_CONFIG'] = sys.argv[2]; start_process(); start_process(); "
                       "runpy.run_path(sys.argv[1]); os.unlink(sys.argv[1])")
            env = dict(os.environ)
            env["PYTHONPATH"] = os.pathsep.join(filter(None, (env.get("PYTHONPATH"), str(driver_root))))
            env.pop("HENKE_COVERAGE_CONFIG", None)
            env.pop("COVERAGE_PROCESS_START", None)
            for fixture, contents in ((copy, source.read_bytes()), (changed, b"x = 5\ny = 6\n")):
                fixture.parent.mkdir(parents=True)
                fixture.write_bytes(contents)
                subprocess.run([sys.executable, "-c", program, str(fixture), str(config_path)],
                               check=True, env=env, cwd=root)
                self.assertFalse(fixture.exists())
            fragments = [file for file in root.glob("fragment.*") if file.suffix != ".json"]
            self.assertEqual(len(fragments), 2)
            combine(canonical.parent, root)
            combined = CoverageData(basename=str(root / "combined"))
            combined.read()
            self.assertEqual(combined.lines(str(source.resolve())), [1])
            with self.assertRaisesRegex(ValueError, "sem proveniência"):
                attributable_source(copy, canonical, None)
            config = root / "coverage.ini"
            config.write_text(make_config(canonical, root / "data"), encoding="utf-8")
            self.assertEqual(Coverage(config_file=str(config)).config.paths["source"],
                             [str(canonical), "*/henke", "*\\henke"])

    def test_cli_requires_repository_root(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch("sys.argv", ["coverage_ci", "--repo", str(root), "--out", str(root / "out")]):
                with self.assertRaises(SystemExit) as raised:
                    main()
            self.assertEqual(raised.exception.code, 2)
            self.assertFalse((root / "out").exists())

    def test_driver_combines_real_suite_and_reports_floors(self):
        with tempfile.TemporaryDirectory(prefix="coverage driver ") as directory:
            root = Path(directory).resolve()
            project = root / "project"
            names = ("agent_bootstrap", "skills_manifest", "metricas/ui_craft_scan")
            for name in ("__init__", "metricas/__init__", *names):
                module = project / "henke" / f"{name}.py"
                module.parent.mkdir(parents=True, exist_ok=True)
                module.write_text("VALUE = 42\n", encoding="utf-8")
            tests = project / "tests"
            tests.mkdir()
            (tests / "test_fixture.py").write_text(
                "import unittest\n"
                "from henke import agent_bootstrap, skills_manifest\n"
                "from henke.metricas import ui_craft_scan\n"
                "class Sample(unittest.TestCase):\n"
                "    def test_values(self):\n"
                "        self.assertEqual(agent_bootstrap.VALUE + skills_manifest.VALUE + ui_craft_scan.VALUE, 126)\n",
                encoding="utf-8",
            )
            driver_root = Path(__file__).resolve().parents[1]
            profile = root / "profile"
            profile.mkdir()
            env = dict(os.environ)
            env["PYTHONPATH"] = os.pathsep.join(filter(None, (env.get("PYTHONPATH"), str(driver_root))))
            for key in ("HENKE_STATE_DIR", "HENKE_MODE", "HENKE_COVERAGE_CONFIG",
                        "COVERAGE_PROCESS_START", "COVERAGE_PROCESS_CONFIG"):
                env.pop(key, None)
            env.update({
                "PYTHONIOENCODING": "utf-8",
                "APPDATA": str(profile / "appdata"),
                "LOCALAPPDATA": str(profile / "localappdata"),
                "XDG_CONFIG_HOME": str(profile / "xdg"),
                "HENKE_SECRET_DIR": str(profile / "secrets"),
                "HENKE_CONFIG_DIR": str(profile / "config"),
                "HENKE_CACHE_DIR": str(profile / "cache"),
            })
            if sys.prefix == sys.base_prefix:
                import venv
                import coverage
                venv.EnvBuilder(system_site_packages=True).create(root / "venv")
                executable = root / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
                env["PYTHONPATH"] += os.pathsep + str(Path(coverage.__file__).resolve().parents[1])
            else:
                executable = sys.executable
            entry = ("from evals import coverage_ci; "
                     "coverage_ci.__file__ = getattr(coverage_ci, '__file__', coverage_ci.__spec__.origin); "
                     "raise SystemExit(coverage_ci.main())")
            command = [str(executable), "-c", entry, "--repo", str(project), "--out"]
            out = root / "result"
            completed = subprocess.run(
                [*command, str(out)],
                cwd=project, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=90,
            )
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            self.assertIn("Ran 1 test", (out / "unittest-stderr.log").read_text(encoding="utf-8"))
            self.assertTrue((out / "coverage.json").is_file())
            self.assertIn("100.00% (mínimo 85%)", completed.stdout)
            self.assertNotIn("CoverageWarning:", (out / "unittest-stderr.log").read_text(encoding="utf-8"))
            for name, fixture, expect_report in (
                ("failed", "self.fail('fixture failure')", False),
                ("below-floor", "self.assertEqual(1, 1)", True),
            ):
                with self.subTest(name=name):
                    (tests / "test_fixture.py").write_text(
                        "import subprocess, sys, unittest\n"
                        "class Sample(unittest.TestCase):\n"
                        "    def test_value(self):\n"
                        "        child = subprocess.run([sys.executable, '-c', 'print(42)'], capture_output=True)\n"
                        "        self.assertEqual(child.stdout.strip(), b'42')\n"
                        "        self.assertEqual(child.stderr, b'')\n"
                        "        import henke.agent_bootstrap\n"
                        f"        {fixture}\n", encoding="utf-8")
                    target = root / name
                    result = subprocess.run(
                        [*command, str(target)],
                        cwd=project, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=90)
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertEqual((target / "coverage.json").is_file(), expect_report)

    def test_unobserved_source_has_no_hash_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            canonical = Path(directory)
            source = canonical / "module.py"
            source.write_text("value = 1\n", encoding="utf-8")
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            key = os.path.normcase(str(source.resolve()))
            self.assertEqual(_fragment_hash(source, {key: {digest}}), digest)
            self.assertIsNone(_fragment_hash(source, {}))

    def test_missing_fragments_and_unknown_source_root_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, "nenhum fragmento"):
                combine(root / "repo", root)
            with self.assertRaisesRegex(ValueError, "sem raiz atribuível"):
                attributable_source(root / "elsewhere" / "fixture.py", root / "henke", "hash")

    def test_shared_henke_ancestor_is_not_a_source_copy_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "henke"
            canonical = root / "repo" / "henke"
            canonical.mkdir(parents=True)
            source = canonical / "module.py"
            source.write_text("VALUE = 42\n", encoding="utf-8")
            source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
            for external in (root / "elsewhere" / "fixture.py", root / "module.py"):
                with self.subTest(external=external):
                    with self.assertRaisesRegex(ValueError, "sem raiz"):
                        attributable_source(external, canonical, source_hash)
            removed_copy = root / "removed" / "henke" / "module.py"
            self.assertEqual(attributable_source(removed_copy, canonical, source_hash),
                             (source, "matching_copy"))
            self.assertEqual(attributable_source(removed_copy, canonical, "different"),
                             (None, "fixture_with_different_content"))

    def test_changed_canonical_source_refuses_attribution(self):
        with tempfile.TemporaryDirectory() as directory:
            canonical = Path(directory)
            target = canonical / "core.py"
            target.write_text("value = 1", encoding="utf-8")
            self.assertEqual(attributable_source(target, canonical, hashlib.sha256(target.read_bytes()).hexdigest()),
                             (target, "canonical"))
            with self.assertRaisesRegex(ValueError, "canônica ausente"):
                attributable_source(target, canonical, "invalid")

    def test_short_alias_canonical_and_dual_key_post_removal_provenance(self):
        """Par bilateral RC-04 (PROTOCOLO.md §6/§10): canonical sob alias e
        proveniência pós-remoção de junction/alias preservam o hash exato."""
        with tempfile.TemporaryDirectory(prefix="coverage alias long ") as directory:
            real_root = Path(directory).resolve()
            canonical_real = real_root / "repo" / "henke"
            canonical_real.mkdir(parents=True)
            source = canonical_real / "core.py"
            source.write_text("VALUE = 7\n", encoding="utf-8")
            src_hash = hashlib.sha256(source.read_bytes()).hexdigest()

            alias_parent = real_root / "alias_hop"
            alias_parent.mkdir()
            alias_canonical = alias_parent / ".." / "repo" / "henke"
            self.assertEqual(attributable_source(source, alias_canonical, src_hash)[1], "canonical")
            self.assertEqual(_measurement_target(source, alias_canonical, None, [])[1], "canonical_unexecuted")

            if os.name == "nt":
                buf = ctypes.create_unicode_buffer(32768)
                if ctypes.windll.kernel32.GetShortPathNameW(str(real_root), buf, len(buf)) and buf.value:
                    short_canonical = Path(buf.value) / "repo" / "henke"
                    self.assertEqual(attributable_source(source, short_canonical, src_hash),
                                     (short_canonical / "core.py", "canonical"))

            real_copy_dir = real_root / "real_copy" / "henke"
            real_copy_dir.mkdir(parents=True)
            real_copy = real_copy_dir / "core.py"
            real_copy.write_bytes(source.read_bytes())

            link_parent = real_root / "linked_copy"
            if os.name == "nt":
                subprocess.run(  # hazard-ok: SHELL-INJECTION — mklink /J fixo em tempdir
                    ["cmd.exe", "/d", "/c", "mklink", "/J", str(link_parent), str(real_root / "real_copy")],
                    check=True, capture_output=True, text=True,
                )
            else:
                link_parent.symlink_to(real_root / "real_copy", target_is_directory=True)
            linked_file = link_parent / "henke" / "core.py"
            code = compile(linked_file.read_bytes(), str(linked_file), "exec")
            observed: dict = {}
            _observe_execution(observed, "exec", (code,))
            if os.name == "nt":
                os.rmdir(link_parent)
            else:
                link_parent.unlink()
            shutil.rmtree(real_root / "real_copy")
            # Even after both junction and real copy are gone, abspath key preserves provenance.
            self.assertEqual(_fragment_hash(linked_file, observed), src_hash)
            with self.assertRaisesRegex(ValueError, "sem proveniência"):
                attributable_source(linked_file, canonical_real, None)

    def test_m9b_global_and_critical_floors_bilateral(self):
        from evals.coverage_ci import CRITICAL_FLOORS, FLOORS, GLOBAL_FLOOR, _evaluate_floors

        expected_critical = {
            "henke/cli_check.py": 92,
            "henke/cli_exec.py": 92,
            "henke/rs_custody.py": 92,
            "henke/audit_ledger.py": 92,
            "henke/metricas/coverage_ledger.py": 92,
            "henke/auto_audit.py": 92,
            "henke/auto_gates.py": 92,
            "henke/spec_drift.py": 92,
        }
        self.assertEqual(GLOBAL_FLOOR, 85)
        self.assertEqual(CRITICAL_FLOORS, expected_critical)
        self.assertEqual(set(FLOORS.keys()), {
            "henke/agent_bootstrap.py",
            "henke/skills_manifest.py",
            "henke/metricas/ui_craft_scan.py",
        })

        base_ok = {name: {"summary": {"percent_covered": 85.0}} for name in FLOORS}
        self.assertEqual(_evaluate_floors(84.9, base_ok), 1)
        self.assertEqual(_evaluate_floors(85.0, base_ok), 0)

        for legacy in FLOORS:
            low = dict(base_ok)
            low[legacy] = {"summary": {"percent_covered": 84.9}}
            self.assertEqual(_evaluate_floors(90.0, low), 1, legacy)

        # repo=None enforces CRITICAL_FLOORS only for critical modules present in files
        for crit in expected_critical:
            low_c = dict(base_ok)
            low_c[crit] = {"summary": {"percent_covered": 91.9}}
            self.assertEqual(_evaluate_floors(90.0, low_c), 1, f"repo=None low {crit}")
            ok_c = dict(base_ok)
            ok_c[crit] = {"summary": {"percent_covered": 92.0}}
            self.assertEqual(_evaluate_floors(90.0, ok_c), 0, f"repo=None ok {crit}")

        # repo is not None enforces CRITICAL_FLOORS based on (repo / name).is_file()
        with tempfile.TemporaryDirectory(prefix="m9b_floors_") as td:
            repo = Path(td)
            non_disk = dict(base_ok)
            non_disk["henke/cli_check.py"] = {"summary": {"percent_covered": 91.9}}
            self.assertEqual(_evaluate_floors(90.0, non_disk, repo=repo), 0)

            crit_path = repo / "henke" / "cli_check.py"
            crit_path.parent.mkdir(parents=True, exist_ok=True)
            crit_path.write_text("X = 1\n", encoding="utf-8")
            self.assertEqual(_evaluate_floors(90.0, base_ok, repo=repo), 1)
            self.assertEqual(_evaluate_floors(90.0, non_disk, repo=repo), 1)
            ok_disk = dict(base_ok)
            ok_disk["henke/cli_check.py"] = {"summary": {"percent_covered": 92.0}}
            self.assertEqual(_evaluate_floors(90.0, ok_disk, repo=repo), 0)


if __name__ == "__main__":
    unittest.main()
