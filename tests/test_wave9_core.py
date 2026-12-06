#!/usr/bin/env python3
"""Wave 9 — provas focadas P1/P2/P3/P4/P6 em repositórios temporários."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from henke.henke_router import route_request
from henke.install_skills import inventory
from henke.skills_manifest import SKILL_MANIFEST, expected_skill_count
from henke.spec_drift import compute_spec_hash

_REAL_SUBPROCESS_RUN = subprocess.run


class _HermeticEnvCase(unittest.TestCase):
    def setUp(self):
        self._env_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._env_tmp.cleanup)
        prof = Path(self._env_tmp.name).resolve()
        clean = dict(os.environ)
        for key in ("HENKE_STATE_DIR", "HENKE_MODE"):
            clean.pop(key, None)
        clean.update({
            "APPDATA": str(prof / "appdata"),
            "LOCALAPPDATA": str(prof / "localappdata"),
            "XDG_CONFIG_HOME": str(prof / "xdg"),
            "HENKE_SECRET_DIR": str(prof / "secrets"),
            "HENKE_CONFIG_DIR": str(prof / "config"),
            "HENKE_CACHE_DIR": str(prof / "cache"),
        })
        from unittest.mock import patch
        self._env_patch = patch.dict(os.environ, clean, clear=True)
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)


def run_cmd(args, cwd=None, env=None):
    return subprocess.run(args, cwd=str(cwd or ROOT), capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=90, env=env)


def git(repo: Path, *args: str):
    res = run_cmd(["git", *args], cwd=repo)
    if res.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} falhou: {res.stderr}")
    return res.stdout.strip()


class TempRepo:
    def __enter__(self):
        from unittest.mock import patch
        self.tmp = tempfile.TemporaryDirectory()
        self.profile_tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name).resolve()
        prof = Path(self.profile_tmp.name).resolve()
        clean_env = dict(os.environ)
        for key in ("HENKE_STATE_DIR", "HENKE_MODE"):
            clean_env.pop(key, None)
        clean_env.update({
            "APPDATA": str(prof / "appdata"),
            "LOCALAPPDATA": str(prof / "localappdata"),
            "XDG_CONFIG_HOME": str(prof / "xdg"),
            "HENKE_SECRET_DIR": str(prof / "secrets"),
            "HENKE_CONFIG_DIR": str(prof / "config"),
            "HENKE_CACHE_DIR": str(prof / "cache"),
        })
        self._env_patch = patch.dict(os.environ, clean_env, clear=True)
        self._env_patch.start()
        git(self.path, "init", "-q")
        git(self.path, "config", "user.email", "wave9@example.test")
        git(self.path, "config", "user.name", "Wave9")
        (self.path / ".gitignore").write_text(".henke/gate-baseline.json\n", encoding="utf-8")
        (self.path / "src").mkdir()
        (self.path / "src" / "allowed.txt").write_text("base\n", encoding="utf-8")
        (self.path / "docs" / "designs").mkdir(parents=True)
        spec = self.path / "docs" / "designs" / "wave9.md"
        spec.write_text(
            "# Spec\n\n## 4. Escopo Declarado\n- src/allowed.txt\n",
            encoding="utf-8")
        self.spec = spec
        git(self.path, "add", ".")
        git(self.path, "commit", "-qm", "base")
        self.head = git(self.path, "rev-parse", "HEAD")
        return self

    def __exit__(self, *exc):
        self._env_patch.stop()
        self.profile_tmp.cleanup()
        self.tmp.cleanup()
        return False


class TestRatchetCoverageFragments(_HermeticEnvCase):
    def test_mixed_process_fragments_quarantine_entire_source(self):
        from coverage import CoverageData
        from evals.coverage_ci import combine

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            canonical = root / "repo" / "henke" / "module.py"
            fixture = root / "fixture" / "henke" / "module.py"
            for path in (canonical, fixture):
                path.parent.mkdir(parents=True)
                path.write_text("def value():\n    return 42\n", encoding="utf-8")
            config = root / "child.ini"
            config.write_text(f"[run]\nparallel = true\ndata_file = {root / 'fragment'}\n"
                              "include = */henke/module.py\n", encoding="utf-8")
            program = ("import os,runpy,sys\nfrom evals.coverage_ci import start_process\n"
                       "os.environ['HENKE_COVERAGE_CONFIG']=sys.argv[1]\nstart_process()\n"
                       "f=runpy.run_path(sys.argv[2])['value']\n"
                       "if sys.argv[3]=='bad': f.__code__=f.__code__.replace(co_consts=(None,99))\n"
                       "print(f())\n")
            environment = dict(os.environ, PYTHONPATH=str(ROOT))
            environment.pop("HENKE_COVERAGE_CONFIG", None)
            environment.pop("COVERAGE_PROCESS_START", None)
            for mode, expected in (("good", "42"), ("bad", "99")):
                result = run_cmd([sys.executable, "-c", program, str(config), str(fixture), mode],
                                 cwd=root, env=environment)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), expected)
            combine(root / "repo", root)
            decisions = json.loads((root / "proveniencia.json").read_text(encoding="utf-8"))
            self.assertEqual({item["status"] for item in decisions},
                             {"matching_copy", "runtime_code_mismatch"})
            mismatch = next(item for item in decisions if item["status"] == "runtime_code_mismatch")
            self.assertEqual(mismatch["quarantined_targets"], [str(canonical)])
            data = CoverageData(basename=str(root / "combined"))
            data.read()
            self.assertFalse(data.lines(str(canonical)))

    def test_function_construction_and_same_code_assignment(self):
        import runpy
        import types
        from evals.coverage_ci import _fragment_hash, _observe_execution, digest

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory).resolve() / "henke" / "module.py"
            source.parent.mkdir()
            source.write_text("def value():\n    return 42\n", encoding="utf-8")
            namespace = runpy.run_path(str(source))
            function = namespace["value"]
            key = os.path.normcase(str(source.resolve()))
            observed = {key: {digest(source)}}
            _observe_execution(observed, "object.__setattr__", (function, "__code__", function.__code__))
            _observe_execution(observed, "function.__new__", (function.__code__,))
            self.assertEqual(_fragment_hash(source, observed), digest(source))
            changed = function.__code__.replace(co_consts=(None, 99))
            _observe_execution(observed, "function.__new__", (changed,))
            self.assertEqual(types.FunctionType(changed, namespace)(), 99)
            self.assertIn("runtime_code_mismatches", _fragment_hash(source, observed))

    def test_generated_code_replacement_marks_original_source(self):
        import runpy
        import types
        from evals.coverage_ci import _fragment_hash, _observe_code_assignment, digest

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory).resolve() / "henke" / "module.py"
            source.parent.mkdir()
            source.write_text("def value():\n    return 42\n", encoding="utf-8")
            namespace = runpy.run_path(str(source))
            function = namespace["value"]
            generated = compile("def replacement():\n    return 99\n", "<generated>", "exec")
            replacement = next(value for value in generated.co_consts if isinstance(value, types.CodeType))
            observed = {os.path.normcase(str(source.resolve())): {digest(source)}}
            _observe_code_assignment(observed, (function, "__code__", replacement))
            result = _fragment_hash(source, observed)
            self.assertEqual(result["runtime_code_mismatches"][0]["source_sha256"], digest(source))

    def test_runtime_code_replacement_cannot_donate_source_coverage(self):
        from coverage import CoverageData
        from evals.coverage_ci import combine

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            canonical = root / "repo" / "henke" / "module.py"
            fixture = root / "fixture" / "henke" / "module.py"
            for path in (canonical, fixture):
                path.parent.mkdir(parents=True)
                path.write_text("def value():\n    return 42\n", encoding="utf-8")
            (fixture.parent / "__init__.py").write_text("", encoding="utf-8")
            config = root / "child.ini"
            config.write_text(f"[run]\nparallel = true\ndata_file = {root / 'fragment'}\n"
                              "include = */henke/module.py\n", encoding="utf-8")
            program = ("import os,sys; from evals.coverage_ci import start_process; "
                       "os.environ['HENKE_COVERAGE_CONFIG']=sys.argv[1]; start_process(); "
                       "sys.path.insert(0,sys.argv[2]); import henke.module as m; "
                       "m.value.__code__=m.value.__code__.replace(co_consts=(None,99)); print(m.value())")
            environment = dict(os.environ, PYTHONPATH=str(ROOT))
            environment.pop("HENKE_COVERAGE_CONFIG", None)
            environment.pop("COVERAGE_PROCESS_START", None)
            result = run_cmd([sys.executable, "-c", program, str(config), str(fixture.parent.parent)],
                             cwd=root, env=environment)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "99")
            combine(canonical.parent.parent, root)
            decisions = json.loads((root / "proveniencia.json").read_text(encoding="utf-8"))
            self.assertIn("runtime_code_mismatch", [item["status"] for item in decisions])
            data = CoverageData(basename=str(root / "combined"))
            data.read()
            self.assertNotIn(2, data.lines(str(canonical)) or [])

    def test_henke_and_evals_keep_distinct_hash_attribution(self):
        from coverage import CoverageData
        from evals.coverage_ci import combine

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            paths = []
            for package, value in (("henke", 42), ("evals", 7)):
                source = root / "repo" / package / "module.py"
                copy = root / "fixture" / package / "module.py"
                source.parent.mkdir(parents=True)
                copy.parent.mkdir(parents=True)
                source.write_text(f"VALUE = {value}\n", encoding="utf-8")
                copy.write_bytes(source.read_bytes())
                paths.append(copy)
            config = root / "child.ini"
            config.write_text(f"[run]\nparallel = true\ndata_file = {root / 'fragment'}\n"
                              "include = */henke/module.py, */evals/module.py\n", encoding="utf-8")
            program = ("import os,runpy,sys,json; from evals.coverage_ci import start_process; "
                       "os.environ['HENKE_COVERAGE_CONFIG']=sys.argv[1]; start_process(); "
                       "print(json.dumps([runpy.run_path(p)['VALUE'] for p in sys.argv[2:]])); "
                       "[os.unlink(p) for p in sys.argv[2:]]")
            environment = dict(os.environ, PYTHONPATH=str(ROOT))
            environment.pop("HENKE_COVERAGE_CONFIG", None)
            environment.pop("COVERAGE_PROCESS_START", None)
            result = run_cmd([sys.executable, "-c", program, str(config), *map(str, paths)],
                             cwd=root, env=environment)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), [42, 7])
            combine(root / "repo", root)
            data = CoverageData(basename=str(root / "combined"))
            data.read()
            for package in ("henke", "evals"):
                self.assertEqual(data.lines(str(root / "repo" / package / "module.py")), [1])
            decisions = json.loads((root / "proveniencia.json").read_text(encoding="utf-8"))
            self.assertEqual([entry["status"] for entry in decisions], ["matching_copy", "matching_copy"])

    def test_stale_bytecode_cannot_donate_coverage_to_matching_source(self):
        import py_compile
        from coverage import CoverageData
        from evals.coverage_ci import combine, digest

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            canonical = root / "repo" / "henke" / "module.py"
            fixture = root / "fixture" / "henke" / "module.py"
            for path in (canonical, fixture):
                path.parent.mkdir(parents=True)
            canonical.write_text("VALUE = 42\n", encoding="utf-8")
            fixture.write_text("VALUE = 99\n", encoding="utf-8")
            (fixture.parent / "__init__.py").write_text("", encoding="utf-8")
            before = fixture.stat()
            py_compile.compile(str(fixture), doraise=True,
                               invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
            fixture.write_bytes(canonical.read_bytes())
            os.utime(fixture, ns=(before.st_atime_ns, before.st_mtime_ns))
            config = root / "child.ini"
            config.write_text(f"[run]\nparallel = true\ndata_file = {root / 'fragment'}\n"
                              "include = */henke/module.py\n", encoding="utf-8")
            program = ("import os,sys; from evals.coverage_ci import start_process; "
                       "os.environ['HENKE_COVERAGE_CONFIG']=sys.argv[1]; start_process(); "
                       "sys.path.insert(0,sys.argv[2]); import henke.module; print(henke.module.VALUE)")
            environment = dict(os.environ, PYTHONPATH=str(ROOT))
            environment.pop("HENKE_COVERAGE_CONFIG", None)
            environment.pop("COVERAGE_PROCESS_START", None)
            result = run_cmd([sys.executable, "-c", program, str(config), str(fixture.parent.parent)],
                             cwd=root, env=environment)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "99")
            self.assertEqual(fixture.read_bytes(), canonical.read_bytes())
            combine(canonical.parent.parent, root)
            decisions = json.loads((root / "proveniencia.json").read_text(encoding="utf-8"))
            mismatch = next(item for item in decisions if item["status"] == "runtime_code_mismatch")
            self.assertIsNone(mismatch["target"])
            self.assertIsNone(mismatch["sha256"])
            self.assertEqual(mismatch["runtime_code_mismatches"][0]["source_sha256"], digest(canonical))
            data = CoverageData(basename=str(root / "combined"))
            data.read()
            self.assertNotIn(1, data.lines(str(canonical)) or [])

    def test_malformed_runtime_receipt_is_rejected(self):
        from evals.coverage_ci import _measurement_target

        for value in ({}, {"runtime_code_mismatches": []},
                      {"runtime_code_mismatches": [{"source_sha256": "fake", "code_sha256": "fake"}]}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _measurement_target(Path("fixture.py"), ROOT / "henke", value, [1])

    def test_sidecar_fragment_is_read_without_modifying_input(self):
        from coverage import CoverageData
        from evals.coverage_ci import combine, digest

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source = root / "henke" / "module.py"
            source.parent.mkdir()
            source.write_text("value = 42\n", encoding="utf-8")
            fragment = root / "fragment.valid"
            data = CoverageData(basename=str(fragment))
            data.add_lines({str(source): [1]})
            data.write()
            sidecar = Path(str(fragment) + ".sources.json")
            sidecar.write_text(json.dumps({str(source): digest(source)}), encoding="utf-8")
            before = fragment.read_bytes(), sidecar.read_bytes()
            combine(root, root)
            self.assertEqual((fragment.read_bytes(), sidecar.read_bytes()), before)
            result = CoverageData(basename=str(root / "combined"))
            result.read()
            self.assertEqual(result.lines(str(source)), [1])
            fragment.write_bytes(b"")
            with self.assertRaisesRegex(ValueError, "fragmento ilegível"):
                combine(root, root)
            self.assertEqual(fragment.read_bytes(), b"")

    def test_empty_orphan_records_name_without_mutating_input(self):
        from coverage import CoverageData
        from evals.coverage_ci import combine

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            fragment = root / "fragment.empty"
            CoverageData(basename=str(fragment)).add_lines({})
            before = fragment.read_bytes()
            combine(root, root)
            self.assertEqual(fragment.read_bytes(), before)
            self.assertEqual(json.loads((root / "proveniencia.json").read_text(encoding="utf-8")), [{
                "fragment": fragment.name, "status": "empty_without_provenance",
                "path": None, "sha256": None, "target": None,
            }])

    def test_zero_byte_orphan_is_rejected_without_initializing_it(self):
        from coverage import CoverageData
        from evals.coverage_ci import _merge_fragment

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            fragment = root / "fragment.zero"
            fragment.write_bytes(b"")
            with self.assertRaisesRegex(ValueError, "fragmento ilegível"):
                list(_merge_fragment(fragment, root, CoverageData()))
            self.assertEqual(fragment.read_bytes(), b"")

    def test_missing_provenance_allows_only_stable_empty_fragment(self):
        from coverage import CoverageData
        from evals.coverage_ci import _merge_fragment

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            combined = CoverageData(basename=str(root / "combined"))
            empty = root / "fragment.empty"
            CoverageData(basename=str(empty)).add_lines({})
            self.assertEqual(list(_merge_fragment(empty, root, combined)), [])
            populated = root / "fragment.populated"
            data = CoverageData(basename=str(populated))
            data.add_lines({str(root / "sample.py"): [1]})
            data.write()
            with self.assertRaises(FileNotFoundError):
                list(_merge_fragment(populated, root, combined))
            invalid = root / "fragment.invalid"
            invalid.write_bytes(b"not a coverage database")
            code = ("from pathlib import Path; from coverage import CoverageData; "
                    "from evals.coverage_ci import _merge_fragment; import sys; "
                    "p=Path(sys.argv[1]); list(_merge_fragment(p, p.parent, CoverageData()))")
            result = run_cmd([sys.executable, "-c", code, str(invalid)],
                             env=dict(os.environ, PYTHONPATH=str(ROOT)))
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_changed_empty_fragment_is_rejected(self):
        from unittest.mock import patch
        from coverage import CoverageData
        from evals.coverage_ci import _merge_fragment

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            empty = root / "fragment.empty"
            CoverageData(basename=str(empty)).add_lines({})
            original_read = CoverageData.read

            def change_after_read(data):
                original_read(data)
                empty.write_bytes(empty.read_bytes() + b"changed")

            with patch.object(CoverageData, "read", change_after_read):
                with self.assertRaisesRegex(ValueError, "fragmento.*alterado"):
                    list(_merge_fragment(empty, root, CoverageData(basename=str(root / "combined"))))


class TestRatchetAliasState(_HermeticEnvCase):
    @staticmethod
    def short_path(path: Path) -> Path:
        if os.name != "nt":
            return path
        import ctypes
        output = ctypes.create_unicode_buffer(32768)
        function = ctypes.windll.kernel32.GetShortPathNameW
        function.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint)
        function.restype = ctypes.c_uint
        if function(str(path), output, len(output)) and output.value:
            if os.path.normcase(output.value) != os.path.normcase(str(path)):
                return Path(output.value)
        # Fallback for NTFS volumes with NtfsDisable8dot3NameCreation=1: extended-length alias.
        raw = str(path)
        return Path(raw if raw.startswith("\\\\?\\") else "\\\\?\\" + raw)

    def test_state_alias_rejects_event_hardlink(self):
        from contextlib import redirect_stderr, redirect_stdout
        from unittest.mock import patch
        from henke.cli_exec import _cmd_exec, _inspect_implicit_state

        with tempfile.TemporaryDirectory(prefix="henke alias state ") as directory, \
             tempfile.TemporaryDirectory(prefix="henke external ") as external:
            root = Path(directory).resolve()
            ext = Path(external).resolve()
            state = root / ".henke"
            state.mkdir()
            victim = ext / "victim"
            victim.write_bytes(b"fixture")
            os.link(victim, state / "events.jsonl")
            for alias in (self.short_path(root) / ".henke", self.short_path(state)):
                with self.subTest(alias=str(alias)), patch.dict(os.environ, {"HENKE_STATE_DIR": str(alias)}):
                    with self.assertRaisesRegex(ValueError, "hardlink"):
                        _inspect_implicit_state(root, ext / "LEDGER.json", ext / "exec_log.jsonl")
                    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as errors:
                        self.assertEqual(_cmd_exec(root, state / "LEDGER.json", state / "exec_log.jsonl",
                                                   [sys.executable, "-c", "print('fixture')"]), 2)
                    self.assertIn("hardlink", errors.getvalue())
                self.assertEqual(victim.read_bytes(), b"fixture")

    def test_state_alias_rejects_directory_link(self):
        from unittest.mock import patch
        from henke.cli_exec import _inspect_implicit_state

        with tempfile.TemporaryDirectory(prefix="henke alias state ") as directory, \
             tempfile.TemporaryDirectory(prefix="henke external ") as external:
            root = Path(directory).resolve()
            state = root / ".henke"
            outside = Path(external).resolve()
            if os.name == "nt":
                result = _REAL_SUBPROCESS_RUN(  # hazard-ok: SHELL-INJECTION — mklink /J fixo em tempdir
                    ["cmd.exe", "/d", "/c", "mklink", "/J", str(state), str(outside)],
                    capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            else:
                state.symlink_to(outside, target_is_directory=True)
            for alias in (state, self.short_path(root) / ".henke", self.short_path(state)):
                with self.subTest(alias=str(alias)), patch.dict(os.environ, {"HENKE_STATE_DIR": str(alias)}):
                    with self.assertRaisesRegex(ValueError, r"symlink/(?:reparse|junction)"):
                        _inspect_implicit_state(root, alias / "LEDGER.json", alias / "exec_log.jsonl")
            self.assertEqual(list(outside.iterdir()), [])


class TestWave9Router(unittest.TestCase):
    def test_compound_prototype_and_app_hardening_routing(self):
        compound = route_request("crie o plano, audite e integre")
        self.assertEqual(compound["mode"], "EXECUTAR")
        proto = route_request("prototipa a tela")
        self.assertEqual(proto["mode"], "EXECUTAR")
        generic = route_request("jornada do usuário do app")
        self.assertNotIn("henke-app-hardening", [s["name"] for s in generic["skills"]])
        specific = route_request("monta hardening defensivo para app desktop híbrido com backend de licença")
        self.assertEqual(specific["skills"][0]["name"], "henke-app-hardening")

    def test_layout_estoura_is_not_destructive(self):
        res = route_request("verifica onde o layout estoura")
        self.assertFalse(res["requires_human_auth"])
        destructive = route_request("estoura o banco de dados agora")
        self.assertTrue(destructive["requires_human_auth"])


class TestWave9Manifest(unittest.TestCase):
    def test_manifest_count_disk_and_install_inventory(self):
        self.assertEqual(expected_skill_count(), 61)
        disk = {p.parent.name for p in ROOT.glob("henke-*/SKILL.md")}
        self.assertEqual(disk, set(SKILL_MANIFEST))
        rels = {p.as_posix() for p in inventory(ROOT)}
        self.assertIn("henke/skills_manifest.py", rels)
        self.assertIn("henke-ui-desktop/SKILL.md", rels)
        self.assertIn("henke-ui-estresse/SKILL.md", rels)
        self.assertIn("henke-app-hardening/SKILL.md", rels)


class TestWave9CloseoutFixes(unittest.TestCase):
    def test_atomic_write_json_completes_short_os_writes(self):
        from unittest.mock import patch
        from henke.rs_io import _atomic_write_json

        real_write = os.write

        def short_write(fd, data):
            view = memoryview(data)
            if view.nbytes > 8:
                return real_write(fd, view[:8])
            return real_write(fd, view)

        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "state.json"
            payload = {"payload": "x" * 513}
            with patch("henke.rs_io.os.write", side_effect=short_write):
                _atomic_write_json(target, payload)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), payload)

    def test_bench_gates_reports_parallel_only_errors(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from evals.bench_wave7 import bench_gates

        names = ("hazard_scan", "assertless_scan", "a11y_scan")
        seq = [SimpleNamespace(name=n, output_error=False, exit_code=0) for n in names]
        par = [SimpleNamespace(name=n, output_error=(n == "hazard_scan"), exit_code=0) for n in names]
        with patch("henke.gate_parallel.run_gates_parallel", side_effect=[seq, par]):
            result = bench_gates(ROOT)
        self.assertIn("hazard_scan", result["gate_errors"])


class TestWave9ProtoSandbox(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "handle de diretório específico do Windows")
    def test_exec_journal_restores_bytes_and_continues_chain(self):
        from contextlib import ExitStack, redirect_stderr
        from unittest.mock import patch
        from henke.cli_exec import _pin_windows_state_dirs
        from henke.event_store import _tip_path_legacy, append_event, events_path, verify
        from henke.run_state import _atomic_write_json

        with TempRepo() as tr, tempfile.TemporaryDirectory() as profile:
            env = {"HENKE_STATE_DIR": "", "APPDATA": profile, "HENKE_SECRET_DIR": profile}
            with patch.dict(os.environ, env), ExitStack() as opened:
                state = tr.path / ".henke"
                _pin_windows_state_dirs(opened, tr.path, state / "LEDGER.json", state / "exec_log.jsonl")
                first = append_event(tr.path, "exec", {"n": 1}, pinned_parent=True)
                journal = events_path(tr.path)
                original = journal.read_bytes()
                with patch("henke.event_store._record_tip", side_effect=OSError("falha de âncora")):
                    with self.assertRaisesRegex(OSError, "falha de âncora"):
                        append_event(tr.path, "exec", {"n": 2}, pinned_parent=True)
                self.assertEqual(journal.read_bytes(), original)
                legacy_path = _tip_path_legacy(tr.path)

                def fail_legacy_write(path, payload):
                    if path == legacy_path:
                        raise OSError("falha na cópia legada")
                    _atomic_write_json(path, payload)

                with patch("henke.run_state._atomic_write_json", side_effect=fail_legacy_write):
                    with redirect_stderr(io.StringIO()) as notice:
                        last = append_event(tr.path, "exec", {"n": 3}, pinned_parent=True)
                self.assertIn("falha na cópia legada", notice.getvalue())
                self.assertEqual(last["prev_hash"], first["entry_hash"])
                self.assertEqual(verify(tr.path), [])

    def test_exec_external_journal_restores_bytes_after_anchor_failure(self):
        from unittest.mock import patch
        from henke.event_store import append_event, events_path, verify

        with TempRepo() as tr, tempfile.TemporaryDirectory() as external:
            ext = Path(external).resolve()
            env = {"HENKE_STATE_DIR": str(ext / "state"), "APPDATA": str(ext), "HENKE_SECRET_DIR": str(ext / "sec")}
            with patch.dict(os.environ, env):
                first = append_event(tr.path, "exec", {"n": 1})
                journal = events_path(tr.path)
                original = journal.read_bytes()
                with patch("henke.event_store._record_tip", side_effect=OSError("falha da âncora")):
                    with self.assertRaisesRegex(OSError, "falha da âncora"):
                        append_event(tr.path, "exec", {"n": 2})
                self.assertEqual(journal.read_bytes(), original)
                self.assertEqual(verify(tr.path), [])
                last = append_event(tr.path, "exec", {"n": 3})
                self.assertEqual(last["prev_hash"], first["entry_hash"])

    def test_exec_lock_uses_the_pinned_parent_without_resolving_target(self):
        from unittest.mock import patch
        from henke.rs_io import _file_lock

        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "exec_log.jsonl"
            lock = log.with_suffix(".jsonl.lock")
            with patch.object(Path, "resolve", side_effect=AssertionError("resolve inesperado")):
                with _file_lock(log, pinned_parent=True):
                    self.assertEqual(lock.read_text(encoding="utf-8").strip(), f"pid={os.getpid()}")
            self.assertFalse(lock.exists())
            lock.write_text(f"pid={os.getpid()}\n", encoding="utf-8")
            with patch.object(Path, "open", side_effect=PermissionError("leitura negada")):
                with self.assertRaisesRegex(PermissionError, "leitura negada"):
                    with _file_lock(log, timeout=0.1, pinned_parent=True):
                        self.fail("lock existente não deveria ser adquirido")
            self.assertEqual(lock.read_text(encoding="utf-8").strip(), f"pid={os.getpid()}")

    def test_exec_ledger_keeps_previous_bytes_if_replace_fails(self):
        from unittest.mock import patch
        from henke.cli_exec import _write_exec_ledger

        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "LEDGER.json"
            ledger.write_bytes(b"[]\n")
            with patch("henke.cli_exec.os.replace", side_effect=PermissionError("replace failed")):
                with self.assertRaises(PermissionError):
                    _write_exec_ledger(ledger, [{"test": 1}])
            self.assertEqual(ledger.read_bytes(), b"[]\n")
            self.assertEqual(list(ledger.parent.iterdir()), [ledger])
            _write_exec_ledger(ledger, [{"test": 1}])
            self.assertEqual(json.loads(ledger.read_text(encoding="utf-8")), [{"test": 1}])

    @unittest.skipUnless(os.name == "nt", "handle de diretório específico do Windows")
    def test_exec_pins_state_directory_for_persistence(self):
        from contextlib import ExitStack
        from unittest.mock import patch
        from henke.cli_exec import _pin_windows_state_dirs

        with TempRepo() as tr, patch.dict(os.environ, {"HENKE_STATE_DIR": ""}):
            state = tr.path / ".henke"
            log = state / "nested" / "exec_log.jsonl"
            renamed = state.with_name("state-moved")
            with ExitStack() as opened:
                _pin_windows_state_dirs(opened, tr.path, state / "LEDGER.json", log)
                log.write_text("work", encoding="utf-8")
                with self.assertRaises(PermissionError):
                    state.rename(renamed)
            state.rename(renamed)
            self.assertEqual((renamed / "nested" / log.name).read_text(encoding="utf-8"), "work")

    def test_exec_restores_log_after_sync_failure(self):
        from contextlib import redirect_stderr, redirect_stdout
        from unittest.mock import patch
        from henke.cli_exec import _cmd_exec

        with TempRepo() as tr, tempfile.TemporaryDirectory() as external:
            ext = Path(external).resolve()
            state = ext / "state"
            ledger, log = state / "LEDGER.json", state / "exec_log.jsonl"
            args = [sys.executable, "-c", "print('proof')"]
            env = {"HENKE_STATE_DIR": str(state), "HENKE_SECRET_DIR": str(ext)}
            with patch.dict(os.environ, env), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(_cmd_exec(tr.path, ledger, log, args), 0)
                original = log.read_bytes()
                real_sync = os.fsync
                first_sync = True

                def fail_first_sync(fd):
                    nonlocal first_sync
                    if first_sync:
                        first_sync = False
                        raise OSError("falha simulada de sincronização")
                    return real_sync(fd)

                with patch("henke.cli_exec.os.fsync", side_effect=fail_first_sync):
                    self.assertEqual(_cmd_exec(tr.path, ledger, log, args), 2)
                self.assertEqual(log.read_bytes(), original)
                self.assertEqual(_cmd_exec(tr.path, ledger, log, args), 0)
            last = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual(last["prev_hash"], json.loads(original)["entry_hash"])

    def test_exec_ledger_restores_bytes_and_absence_after_tip_failure(self):
        from contextlib import redirect_stderr, redirect_stdout
        from unittest.mock import patch
        from henke import rs_custody
        from henke.cli_exec import _cmd_exec

        with TempRepo() as tr, tempfile.TemporaryDirectory() as external:
            ext = str(Path(external).resolve())
            state = tr.path / ".henke"
            state.mkdir()
            ledger, log = state / "LEDGER.json", state / "exec_log.jsonl"
            (tr.path / "test_sample.py").write_text(
                "import unittest\n\nclass Sample(unittest.TestCase):\n"
                "    def test_one(self):\n        self.assertEqual(1 + 1, 2)\n",
                encoding="utf-8",
            )
            args = [sys.executable, "-m", "unittest", "discover"]
            env = {"HENKE_STATE_DIR": "", "HENKE_SECRET_DIR": ext, "APPDATA": ext}
            with patch.dict(os.environ, env), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as errors:
                def fail_tip(_repo, _tip):
                    self.assertEqual(json.loads(ledger.read_bytes())[-1]["testes_passados"], 1)
                    raise OSError("falha de âncora")

                with patch("henke.run_state.record_exec_tip", side_effect=fail_tip):
                    self.assertEqual(_cmd_exec(tr.path, ledger, log, args), 2)
                    self.assertFalse(ledger.exists())
                    original = b"[\r\n  {\"old\": 1}\r\n]\r\n"
                    ledger.write_bytes(original)
                    self.assertEqual(_cmd_exec(tr.path, ledger, log, args), 2)
                    self.assertEqual(ledger.read_bytes(), original)
                    self.assertEqual(log.read_bytes(), b"")

                legacy = rs_custody._exec_tip_path_legacy(tr.path)
                write_anchor = rs_custody._atomic_write_json

                def fail_legacy(path, payload):
                    if path == legacy:
                        raise OSError("falha na cópia legada de execução")
                    write_anchor(path, payload)

                with patch("henke.rs_custody._atomic_write_json", side_effect=fail_legacy):
                    self.assertEqual(_cmd_exec(tr.path, ledger, log, args), 0)
                first = json.loads(log.read_text(encoding="utf-8"))
                self.assertEqual(rs_custody.load_exec_tip(tr.path), first["entry_hash"])
                self.assertIn("falha na cópia legada de execução", errors.getvalue())

                real_print = print

                def fail_warning(*values, **kwargs):
                    if values and str(values[0]).startswith("AVISO: âncora legada de execução"):
                        raise OSError("stderr indisponível")
                    real_print(*values, **kwargs)

                with (patch("henke.rs_custody._atomic_write_json", side_effect=fail_legacy),
                      patch("builtins.print", side_effect=fail_warning)):
                    self.assertEqual(_cmd_exec(tr.path, ledger, log, args), 0)
                second = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
                self.assertEqual(second["prev_hash"], first["entry_hash"])
                self.assertEqual(_cmd_exec(tr.path, ledger, log, args), 0)
                last = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
                self.assertEqual(last["prev_hash"], second["entry_hash"])
                self.assertEqual(json.loads(legacy.read_text(encoding="utf-8"))["tip"], last["entry_hash"])

    @unittest.skipUnless(os.name == "nt", "grafia de caminho estendido do Windows")
    def test_exec_extended_state_path_uses_canonical_anchor(self):
        from contextlib import redirect_stderr, redirect_stdout
        from unittest.mock import patch
        from henke.cli_exec import _cmd_exec
        from henke.rs_custody import load_exec_tip
        from henke.winpath import canonical_path

        with TempRepo() as tr, tempfile.TemporaryDirectory() as profile:
            state = tr.path / ".henke"
            extended = canonical_path(state)
            env = {"HENKE_STATE_DIR": str(extended), "APPDATA": profile, "HENKE_SECRET_DIR": profile}
            args = [sys.executable, "-c", "print('proof')"]
            with patch.dict(os.environ, env), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(_cmd_exec(tr.path, extended / "LEDGER.json",
                                           extended / "exec_log.jsonl", args), 0, errors.getvalue())
                self.assertEqual(_cmd_exec(tr.path, state / "LEDGER.json",
                                           state / "exec_log.jsonl", args), 0, errors.getvalue())
                records = [json.loads(line) for line in (state / "exec_log.jsonl").read_text(encoding="utf-8").splitlines()]
                self.assertEqual(records[1]["prev_hash"], records[0]["entry_hash"])
                self.assertEqual(load_exec_tip(tr.path), records[1]["entry_hash"])

    def test_exec_guard_inspects_local_state_and_hardlinks(self):
        from unittest.mock import patch
        from henke.cli_exec import _inspect_implicit_state

        with TempRepo() as tr, tempfile.TemporaryDirectory() as external:
            state = tr.path / ".henke"
            ledger, log = state / "LEDGER.json", state / "exec_log.jsonl"
            with patch.dict(os.environ, {"HENKE_STATE_DIR": ""}):
                self.assertIsNone(_inspect_implicit_state(tr.path, ledger, log))
                state.mkdir()
                identity = _inspect_implicit_state(tr.path, ledger, log)
                self.assertEqual(len(identity), 2)
                victim = Path(external) / "victim"
                victim.write_bytes(b"")
                os.link(victim, log)
                with self.assertRaisesRegex(ValueError, "hardlink"):
                    _inspect_implicit_state(tr.path, ledger, log)
                self.assertEqual(victim.read_bytes(), b"")
                log.unlink()
                os.link(victim, ledger)
                with self.assertRaisesRegex(ValueError, "hardlink"):
                    _inspect_implicit_state(tr.path, ledger, log)

    @unittest.skipUnless(os.name == "nt", "múltiplas letras de unidade são específicas do Windows")
    def test_exec_guard_treats_a_different_drive_as_external(self):
        from unittest.mock import patch
        from henke.cli_exec import _inspect_implicit_state

        with TempRepo() as tr:
            drive = "C:" if tr.path.drive.upper() != "C:" else "D:"
            external = Path(drive + "\\henke-explicit-state")
            with patch.dict(os.environ, {"HENKE_STATE_DIR": str(external)}):
                self.assertIsNone(_inspect_implicit_state(
                    tr.path, external / "LEDGER.json", external / "exec_log.jsonl"))

    def test_exec_guard_blocks_direct_call_before_child(self):
        from contextlib import redirect_stderr
        from unittest.mock import patch
        from henke.cli_exec import _cmd_exec

        with TempRepo() as tr, tempfile.TemporaryDirectory() as external:
            state = tr.path / ".henke"
            state.mkdir()
            victim = Path(external) / "victim"
            victim.write_bytes(b"")
            os.link(victim, state / "exec_log.jsonl")
            marker = tr.path / "executed"
            code = f"from pathlib import Path; Path({str(marker)!r}).write_text('yes')"
            with patch.dict(os.environ, {"HENKE_STATE_DIR": "", "HENKE_SECRET_DIR": external}), \
                 redirect_stderr(io.StringIO()):
                result = _cmd_exec(tr.path, state / "LEDGER.json", state / "exec_log.jsonl",
                                   [sys.executable, "-c", code])
            self.assertEqual(result, 2)
            self.assertFalse(marker.exists())
            self.assertEqual(victim.read_bytes(), b"")

    def test_exec_guard_rejects_directory_swap_at_lock(self):
        from contextlib import contextmanager, redirect_stderr
        from unittest.mock import patch
        from henke.cli_exec import _cmd_exec

        with TempRepo() as tr, tempfile.TemporaryDirectory() as external:
            state = tr.path / ".henke"
            state.mkdir()
            marker = tr.path / "executed"
            code = f"from pathlib import Path; Path({str(marker)!r}).write_text('yes')"

            @contextmanager
            def swapped_lock(_path, **_options):
                state.rename(state.with_name(".henke-old"))
                state.mkdir()
                yield

            with patch.dict(os.environ, {"HENKE_STATE_DIR": "", "HENKE_SECRET_DIR": external}), \
                 patch("henke.cli_exec._file_lock", swapped_lock), redirect_stderr(io.StringIO()):
                result = _cmd_exec(tr.path, state / "LEDGER.json", state / "exec_log.jsonl",
                                   [sys.executable, "-c", code])
            self.assertEqual(result, 2)
            self.assertTrue(marker.exists())
            self.assertFalse((state / "exec_log.jsonl").exists())

    def test_exec_guard_rejects_directory_swap_after_child(self):
        from contextlib import redirect_stderr
        from unittest.mock import patch
        from henke.cli_exec import _cmd_exec

        with TempRepo() as tr, tempfile.TemporaryDirectory() as external:
            state = tr.path / ".henke"
            state.mkdir()
            marker = tr.path / "executed"
            code = (f"from pathlib import Path; s=Path({str(state)!r}); "
                    f"s.rename(s.with_name('.henke-old')); s.mkdir(); Path({str(marker)!r}).write_text('yes')")
            with patch.dict(os.environ, {"HENKE_STATE_DIR": "", "HENKE_SECRET_DIR": external}), \
                 redirect_stderr(io.StringIO()):
                result = _cmd_exec(tr.path, state / "LEDGER.json", state / "exec_log.jsonl",
                                   [sys.executable, "-c", code])
            self.assertEqual(result, 2)
            self.assertTrue(marker.exists())
            self.assertFalse((state / "exec_log.jsonl").exists())

    @unittest.skipUnless(os.name == "nt", "junction é específico do Windows")
    def test_exec_guard_rejects_junction_and_accepts_external_override(self):
        from unittest.mock import patch
        from henke.cli_exec import _inspect_implicit_state

        with TempRepo() as tr, tempfile.TemporaryDirectory() as external:
            outside = Path(external)
            junction = _REAL_SUBPROCESS_RUN(  # hazard-ok: SHELL-INJECTION — mklink /J usa argv fixo e destinos temporários
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(tr.path / ".henke"), str(outside)],
                capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace",
            )
            self.assertEqual(junction.returncode, 0, (junction.stdout or "") + (junction.stderr or ""))
            state = tr.path / ".henke"
            with patch.dict(os.environ, {"HENKE_STATE_DIR": ""}):
                with self.assertRaisesRegex(ValueError, "reparse"):
                    _inspect_implicit_state(tr.path, state / "LEDGER.json", state / "exec_log.jsonl")
            chosen = outside / "chosen"
            with patch.dict(os.environ, {"HENKE_STATE_DIR": str(chosen)}):
                self.assertIsNone(_inspect_implicit_state(
                    tr.path, chosen / "LEDGER.json", chosen / "exec_log.jsonl"))

    @unittest.skipUnless(os.name == "nt", "junction é específico do Windows")
    def test_exec_refuses_junction_in_default_state_directory(self):
        with TempRepo() as tr, tempfile.TemporaryDirectory() as external:
            outside = Path(external)
            ledger = outside / "LEDGER.json"
            ledger.write_bytes(b"[]\n")
            junction = _REAL_SUBPROCESS_RUN(  # hazard-ok: SHELL-INJECTION — mklink /J usa argv fixo e destinos temporários
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(tr.path / ".henke"), str(outside)],
                capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace",
            )
            self.assertEqual(junction.returncode, 0, (junction.stdout or "") + (junction.stderr or ""))
            (tr.path / "test_proof.py").write_text(
                "import unittest\n"
                "from pathlib import Path\n"
                "Path(__file__).with_name('executed').write_text('yes')\n"
                "class Proof(unittest.TestCase):\n"
                " def test_one(self): self.assertEqual(1, 1)\n", encoding="utf-8")
            env = dict(os.environ, HENKE_SECRET_DIR=str(outside / "secret"))
            env.pop("HENKE_STATE_DIR", None)
            for mode in ("EXECUTAR", "ANALISAR"):
                with self.subTest(mode=mode):
                    cli = [sys.executable, str(ROOT / "henke" / "henke_cli.py"),
                           "exec", "--repo", str(tr.path), "--mode", mode,
                           "--", sys.executable, "-m", "unittest", "discover",
                           "-s", str(tr.path), "-p", "test_proof.py"]
                    result = run_cmd(cli, cwd=tr.path, env=env)
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertIn("reparse", (result.stdout + result.stderr).lower())
                    self.assertEqual(ledger.read_bytes(), b"[]\n")
                    self.assertFalse((outside / "exec_log.jsonl").exists())
                    self.assertFalse((tr.path / "executed").exists())

    @unittest.skipUnless(os.name == "nt", "junction é específico do Windows")
    def test_exec_refuses_state_directory_swapped_by_child(self):
        with TempRepo() as tr, tempfile.TemporaryDirectory() as external:
            outside = Path(external)
            ledger = outside / "LEDGER.json"
            ledger.write_bytes(b"[]\n")
            state = tr.path / ".henke"
            state.mkdir()
            (tr.path / "test_proof.py").write_text(
                "import pathlib, subprocess, unittest\n"
                f"state = pathlib.Path({str(state)!r})\n"
                f"outside = pathlib.Path({str(outside)!r})\n"
                "state.rmdir()\n"
                "subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(state), str(outside)], "
                "check=True, capture_output=True)\n"
                "pathlib.Path(__file__).with_name('executed').write_text('yes')\n"
                "class Proof(unittest.TestCase):\n"
                " def test_one(self): self.assertEqual(1, 1)\n", encoding="utf-8")
            env = dict(os.environ, HENKE_SECRET_DIR=str(outside / "secret"))
            env.pop("HENKE_STATE_DIR", None)
            cli = [sys.executable, str(ROOT / "henke" / "henke_cli.py"),
                   "exec", "--repo", str(tr.path), "--mode", "EXECUTAR",
                   "--", sys.executable, "-m", "unittest", "discover",
                   "-s", str(tr.path), "-p", "test_proof.py"]
            result = run_cmd(cli, cwd=tr.path, env=env)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertIn("reparse", (result.stdout + result.stderr).lower())
            self.assertTrue((tr.path / "executed").exists())
            self.assertEqual(ledger.read_bytes(), b"[]\n")
            self.assertFalse((outside / "exec_log.jsonl").exists())

    def test_exec_refuses_hardlinked_default_state_files(self):
        for name in ("exec_log.jsonl", "LEDGER.json", "events.jsonl"):
            with self.subTest(name=name), TempRepo() as tr, tempfile.TemporaryDirectory() as external:
                outside = Path(external)
                victim = outside / "victim"
                original = b"[]\n" if name == "LEDGER.json" else b""
                victim.write_bytes(original)
                state = tr.path / ".henke"
                state.mkdir()
                os.link(victim, state / name)
                (tr.path / "test_proof.py").write_text(
                    "import unittest\nfrom pathlib import Path\n"
                    "Path(__file__).with_name('executed').write_text('yes')\n"
                    "class Proof(unittest.TestCase):\n"
                    " def test_one(self): self.assertEqual(1, 1)\n", encoding="utf-8")
                env = dict(os.environ, HENKE_SECRET_DIR=str(outside / "secret"))
                env.pop("HENKE_STATE_DIR", None)
                cli = [sys.executable, str(ROOT / "henke" / "henke_cli.py"),
                       "exec", "--repo", str(tr.path), "--mode", "EXECUTAR",
                       "--", sys.executable, "-m", "unittest", "discover",
                       "-s", str(tr.path), "-p", "test_proof.py"]
                result = run_cmd(cli, cwd=tr.path, env=env)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("hardlink", (result.stdout + result.stderr).lower())
                self.assertEqual(victim.read_bytes(), original)
                self.assertFalse((tr.path / "executed").exists())

    def test_exec_refuses_state_directory_replaced_by_child(self):
        with TempRepo() as tr, tempfile.TemporaryDirectory() as external:
            state = tr.path / ".henke"
            state.mkdir()
            (tr.path / "test_proof.py").write_text(
                "import pathlib, unittest\n"
                f"state = pathlib.Path({str(state)!r})\n"
                "state.rename(state.with_name('.henke-old'))\n"
                "state.mkdir()\n"
                "pathlib.Path(__file__).with_name('executed').write_text('yes')\n"
                "class Proof(unittest.TestCase):\n"
                " def test_one(self): self.assertEqual(1, 1)\n", encoding="utf-8")
            env = dict(os.environ, HENKE_SECRET_DIR=external)
            env.pop("HENKE_STATE_DIR", None)
            cli = [sys.executable, str(ROOT / "henke" / "henke_cli.py"),
                   "exec", "--repo", str(tr.path), "--mode", "EXECUTAR",
                   "--", sys.executable, "-m", "unittest", "discover",
                   "-s", str(tr.path), "-p", "test_proof.py"]
            result = run_cmd(cli, cwd=tr.path, env=env)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertIn("mudou", (result.stdout + result.stderr).lower())
            self.assertTrue((tr.path / "executed").exists())
            self.assertFalse((state / "exec_log.jsonl").exists())

    def test_exec_creates_missing_default_state(self):
        with TempRepo() as tr, tempfile.TemporaryDirectory() as external:
            ext = str(Path(external).resolve())
            (tr.path / "test_proof.py").write_text(
                "import unittest\nclass Proof(unittest.TestCase):\n"
                " def test_one(self): self.assertEqual(1, 1)\n", encoding="utf-8")
            env = dict(os.environ, HENKE_SECRET_DIR=ext)
            env.pop("HENKE_STATE_DIR", None)
            cli = [sys.executable, str(ROOT / "henke" / "henke_cli.py"),
                   "exec", "--repo", str(tr.path), "--mode", "EXECUTAR",
                   "--", sys.executable, "-m", "unittest", "discover",
                   "-s", str(tr.path), "-p", "test_proof.py"]
            result = run_cmd(cli, cwd=tr.path, env=env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((tr.path / ".henke" / "exec_log.jsonl").is_file())
            self.assertTrue((tr.path / ".henke" / "LEDGER.json").is_file())

    @unittest.skipUnless(os.name == "nt", "junction é específico do Windows")
    def test_exec_accepts_explicit_external_state_with_repo_junction(self):
        with TempRepo() as tr, tempfile.TemporaryDirectory() as external:
            root = Path(external).resolve()
            decoy, chosen = root / "decoy", root / "chosen"
            decoy.mkdir()
            junction = _REAL_SUBPROCESS_RUN(  # hazard-ok: SHELL-INJECTION — mklink /J usa argv fixo e destinos temporários
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(tr.path / ".henke"), str(decoy)],
                capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace",
            )
            self.assertEqual(junction.returncode, 0, (junction.stdout or "") + (junction.stderr or ""))
            (tr.path / "test_proof.py").write_text(
                "import unittest\nclass Proof(unittest.TestCase):\n"
                " def test_one(self): self.assertEqual(1, 1)\n", encoding="utf-8")
            env = dict(os.environ, HENKE_STATE_DIR=str(chosen), HENKE_SECRET_DIR=str(root / "secret"))
            cli = [sys.executable, str(ROOT / "henke" / "henke_cli.py"),
                   "exec", "--repo", str(tr.path), "--mode", "EXECUTAR",
                   "--", sys.executable, "-m", "unittest", "discover",
                   "-s", str(tr.path), "-p", "test_proof.py"]
            result = run_cmd(cli, cwd=tr.path, env=env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((chosen / "exec_log.jsonl").is_file())
            self.assertTrue((chosen / "LEDGER.json").is_file())
            self.assertFalse((decoy / "exec_log.jsonl").exists())

    def test_check_refuses_proto_by_default(self):
        from contextlib import redirect_stdout, redirect_stderr
        from henke.cli_check import _cmd_check

        with TempRepo() as tr:
            proto = tr.path / "__henke_proto__" / "demo.py"
            proto.parent.mkdir()
            proto.write_text("print('draft')\n", encoding="utf-8")
            output = io.StringIO()
            with redirect_stdout(output), redirect_stderr(io.StringIO()):
                result = _cmd_check(tr.path, spec_path=str(tr.spec), no_cache=True,
                                    expected_hash=compute_spec_hash(tr.spec))
            self.assertEqual(result, 1)
            self.assertIn("PROTO-SANDBOX-FORBIDDEN", output.getvalue())
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                allowed = _cmd_check(tr.path, spec_path=str(tr.spec), no_cache=True,
                                     expected_hash=compute_spec_hash(tr.spec), allow_proto=True)
            self.assertEqual(allowed, 0)

    def test_proto_requires_allow_but_staged_always_blocks(self):
        with TempRepo() as tr:
            proto = tr.path / "experiments" / "__henke_proto__" / "demo.py"
            proto.parent.mkdir(parents=True)
            proto.write_text("print('proto')\n", encoding="utf-8")
            sha = compute_spec_hash(tr.spec)
            base = [sys.executable, str(ROOT / "henke" / "spec_drift.py"),
                    "--repo", str(tr.path), "--spec", str(tr.spec),
                    "--expected-hash", sha, "--against", tr.head]
            denied = run_cmd(base)
            self.assertEqual(denied.returncode, 1, denied.stderr)
            self.assertIn("PROTO-SANDBOX-FORBIDDEN", denied.stderr)
            allowed = run_cmd(base + ["--allow-proto", "--json"])
            self.assertEqual(allowed.returncode, 0, allowed.stderr)
            payload = json.loads(allowed.stdout)
            self.assertEqual(payload["proto_sandbox_files"], ["experiments/__henke_proto__/demo.py"])
            git(tr.path, "add", "experiments/__henke_proto__/demo.py")
            staged = run_cmd(base + ["--staged-index", "--allow-proto"])
            self.assertEqual(staged.returncode, 1, staged.stderr)
            self.assertIn("PROTO-SANDBOX-STAGED", staged.stderr)
            command = [
                sys.executable, str(ROOT / "henke" / "henke_cli.py"),
                "check", "--repo", str(tr.path), "--staged", "--allow-proto",
            ]
            standard_index = git(tr.path, "rev-parse", "--path-format=absolute", "--git-path", "index")
            cli = run_cmd(command, env=dict(os.environ, GIT_INDEX_FILE=standard_index))
            self.assertEqual(cli.returncode, 1, cli.stderr)
            self.assertIn("PROTO-SANDBOX-STAGED", cli.stderr)

    def test_check_refuses_an_unverifiable_staged_index_configuration(self):
        with TempRepo() as tr:
            command = [
                sys.executable, str(ROOT / "henke" / "henke_cli.py"),
                "check", "--repo", str(tr.path), "--staged",
            ]
            canonical = Path(git(tr.path, "rev-parse", "--path-format=absolute", "--git-path", "index"))
            alternative = canonical.with_name("custom-index.lock")
            alternative.write_bytes(canonical.read_bytes())
            for index in (alternative, canonical.with_suffix(".lock")):
                with self.subTest(index=index.name):
                    cli = run_cmd(command, env=dict(os.environ, GIT_INDEX_FILE=str(index)))
                    self.assertEqual(cli.returncode, 1, cli.stdout + cli.stderr)
                    self.assertIn("STAGED-INDEX-UNSUPPORTED", cli.stderr)

    def test_staged_hazard_scan_uses_manifest_from_the_same_snapshot(self):
        with TempRepo() as tr:
            fixture = tr.path / "src" / "fixture.py"
            fixture.write_text("answer = 42\n", encoding="utf-8")
            with tr.spec.open("a", encoding="utf-8") as spec:
                spec.write("- src/fixture.py\n")
                spec.write("- evals/hazard_fixtures_manifest.json\n")
            manifest = tr.path / "evals" / "hazard_fixtures_manifest.json"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(json.dumps({
                "exemptions": [{
                    "file": "src/fixture.py",
                    "rule": "SHELL-INJECTION",
                    "reason": "isolated fixture for staged snapshot regression",
                }],
            }), encoding="utf-8")
            git(tr.path, "add", "docs/designs/wave9.md", "src/fixture.py",
                "evals/hazard_fixtures_manifest.json")
            git(tr.path, "commit", "-qm", "Add staged hazard fixture baseline")

            fixture.write_text(
                "import subprocess\n"
                "subprocess.run([\"echo\", value], shell=True)\n",
                encoding="utf-8",
            )
            git(tr.path, "add", "src/fixture.py")

            import henke.cli_check as cli_check
            from contextlib import nullcontext, redirect_stderr, redirect_stdout
            from unittest.mock import patch

            def check(*, suite_root=None):
                stdout, stderr = io.StringIO(), io.StringIO()
                patcher = (patch.object(cli_check, "SUITE_ROOT", suite_root)
                           if suite_root is not None else nullcontext())
                with patcher, redirect_stdout(stdout), redirect_stderr(stderr):
                    code = cli_check._cmd_check(
                        tr.path,
                        spec_path="docs/designs/wave9.md",
                        full=True,
                        no_cache=True,
                        staged=True,
                        expected_hash=compute_spec_hash(tr.spec),
                    )
                return code, stdout.getvalue() + stderr.getvalue()

            # An external repository's otherwise regular manifest is ignored.
            external_code, external_output = check()
            self.assertEqual(external_code, 1, external_output)
            self.assertIn("SHELL-INJECTION", external_output)

            # In the Henke suite, a regular staged blob supplies its own
            # exemptions even though the scan root is the temporary snapshot.
            suite_code, suite_output = check(suite_root=tr.path)
            self.assertEqual(suite_code, 0, suite_output)
            self.assertIn("[PASS] hazard_scan (exit 0)", suite_output)

            # A symlink mode in the index must not become trusted just because
            # ZIP extraction materializes it as a regular file on Windows.
            blob = subprocess.run(
                ["git", "hash-object", "-w", "--stdin"],
                cwd=tr.path,
                input=manifest.read_bytes(),
                capture_output=True,
                check=True,
            ).stdout.decode("ascii").strip()
            git(tr.path, "update-index", "--add", "--cacheinfo",
                f"120000,{blob},evals/hazard_fixtures_manifest.json")
            self.assertTrue(git(tr.path, "ls-files", "--stage",
                                "--", "evals/hazard_fixtures_manifest.json").startswith("120000 "))
            symlink_code, symlink_output = check(suite_root=tr.path)
            self.assertEqual(symlink_code, 1, symlink_output)
            self.assertIn("SHELL-INJECTION", symlink_output)

    def test_commit_all_checks_proto_scanners_and_spec_against_proposed_index(self):
        # Wave 9 §2 P6 e §3.4: todos os portões usam os dados propostos pelo Git.
        with TempRepo() as tr:
            proto = tr.path / "__henke_proto__" / "draft.md"
            proto.parent.mkdir()
            proto.write_text("draft\n", encoding="utf-8")
            css = tr.path / "src" / "styles.css"
            css.write_text("button { color: black; }\n", encoding="utf-8")
            (tr.path / "src" / "app.py").write_text("answer = 42\n", encoding="utf-8")
            outside = tr.path / "src" / "outside.txt"
            outside.write_text("base\n", encoding="utf-8")
            with tr.spec.open("a", encoding="utf-8") as spec:
                spec.write("- src/styles.css\n")
            git(tr.path, "add", ".")
            git(tr.path, "commit", "-qm", "Track test inputs")

            script = ROOT / "henke" / "henke_cli.py"
            hook = tr.path / ".git" / "hooks" / "pre-commit"
            command = [
                Path(sys.executable).as_posix(), script.as_posix(),
                "check", "--repo", ".", "--staged", "--no-cache", "--full",
                "--spec", tr.spec.relative_to(tr.path).as_posix(),
                "--expected-hash", compute_spec_hash(tr.spec),
            ]
            hook.write_bytes(("#!/bin/sh\nexec " + shlex.join(command) + "\n").encode("utf-8"))
            hook.chmod(0o755)

            commit = ["git", "commit", "--all", "-m", "Update tracked files"]
            for path, content, marker in (
                (proto, "edited draft\n", "PROTO-SANDBOX-STAGED"),
                (css, "button { transition: all 200ms; }\n", "UI-TRANSITION-ALL"),
                (outside, "outside scope\n", "fora do escopo declarado"),
            ):
                with self.subTest(path=path.name):
                    original = path.read_bytes()
                    path.write_text(content, encoding="utf-8")
                    blocked = run_cmd(commit, cwd=tr.path)
                    self.assertEqual(blocked.returncode, 1, blocked.stdout + blocked.stderr)
                    self.assertIn(marker, blocked.stdout + blocked.stderr)
                    path.write_bytes(original)

            css.write_text("button { color: blue; }\n", encoding="utf-8")
            allowed = run_cmd(commit, cwd=tr.path)
            self.assertEqual(allowed.returncode, 0, allowed.stdout + allowed.stderr)
            self.assertIn("[PASS] spec_drift", allowed.stdout + allowed.stderr)
            self.assertEqual(git(tr.path, "show", "HEAD:src/styles.css"), "button { color: blue; }")


class TestWave9BaselineMetaconfig(unittest.TestCase):
    def test_metaconfig_interfaces_run_and_detect_undeclared(self):
        """Spec metaconfig-custodia-run §3: executor e portão preservam recusa."""
        from unittest.mock import patch
        from henke.henke_gates import run_gates
        from henke.metricas.metaconfig_diff import check_metaconfig
        from henke.run_state import init_run

        with TempRepo() as tr, tempfile.TemporaryDirectory() as external:
            with patch.dict(os.environ, {"APPDATA": external, "XDG_CONFIG_HOME": external,
                                         "HENKE_SECRET_DIR": external}):
                init_run(tr.path, "interfaces", spec_path=str(tr.spec),
                         mandatory_gates=["henke/metricas/metaconfig_diff.py"])
                (tr.path / "package.json").write_text("{}", encoding="utf-8")
                findings, required = check_metaconfig(tr.path, tr.head, tr.spec,
                                                       compute_spec_hash(tr.spec), "interfaces")
                self.assertTrue(required)
                self.assertTrue(any("package.json" in item for item in findings))
                result = run_gates(str(tr.path), ["metaconfig"], run_id="interfaces")
                self.assertFalse(result["all_green"])
                self.assertEqual(result["verdicts"][0]["exit"], 1)

    @unittest.skipUnless(os.name == "nt", "junction é específica do Windows")
    def test_metaconfig_rejects_ignored_file_under_junction(self):
        """Spec metaconfig-custodia-run §3: diretório vinculado não herda custódia."""
        with TempRepo() as tr, tempfile.TemporaryDirectory() as external:
            outside = Path(external)
            ignore = tr.path / ".gitignore"
            ignore.write_text(ignore.read_text(encoding="utf-8") + "config/.env.local\n", encoding="utf-8")
            git(tr.path, "add", ".gitignore")
            git(tr.path, "commit", "-qm", "ignore local config")
            head = git(tr.path, "rev-parse", "HEAD")
            directory = tr.path / "config"
            directory.mkdir()
            (directory / ".env.local").write_text("same", encoding="utf-8")
            env = dict(os.environ, APPDATA=external, XDG_CONFIG_HOME=external, HENKE_SECRET_DIR=external)
            cli = [sys.executable, str(ROOT / "henke/henke_cli.py")]
            init = run_cmd(cli + ["run", "init", "--repo", str(tr.path), "--run-id", "junction-test", "--spec", str(tr.spec)], env=env)
            self.assertEqual(init.returncode, 0, init.stdout + init.stderr)
            (outside / ".env.local").write_text("same", encoding="utf-8")
            directory.rename(tr.path / "old-config")
            junction = _REAL_SUBPROCESS_RUN(  # hazard-ok: SHELL-INJECTION — mklink /J usa argv fixo e diretórios temporários
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(directory), str(outside)],
                capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace")
            self.assertEqual(junction.returncode, 0, (junction.stdout or "") + (junction.stderr or ""))
            cmd = [sys.executable, str(ROOT / "henke/metricas/metaconfig_diff.py"),
                   "--repo", str(tr.path), "--against", head, "--spec", str(tr.spec),
                   "--expected-hash", compute_spec_hash(tr.spec), "--run-id", "junction-test"]
            result = run_cmd(cmd, env=env)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertRegex(result.stdout, r"\[worktree:[AD]\] config/\.env\.local:")

    def test_metaconfig_anchor_rejects_changed_ignored_and_tampered_spec(self):
        """Spec metaconfig-custodia-run §§2–3: custódia e hash são obrigatórios."""
        with TempRepo() as tr, tempfile.TemporaryDirectory() as secret:
            ignore = tr.path / ".gitignore"
            ignore.write_text(ignore.read_text(encoding="utf-8") + ".henke/LEDGER.json\n.env.local\n", encoding="utf-8")
            git(tr.path, "add", ".gitignore")
            git(tr.path, "commit", "-qm", "ignore local ledger")
            head = git(tr.path, "rev-parse", "HEAD")
            ledger = tr.path / ".henke" / "LEDGER.json"
            ledger.parent.mkdir()
            ledger.write_text("old", encoding="utf-8")
            env = dict(os.environ, HENKE_SECRET_DIR=secret, APPDATA=secret,
                       XDG_CONFIG_HOME=secret)
            cli = [sys.executable, str(ROOT / "henke/henke_cli.py")]
            init = run_cmd(cli + ["run", "init", "--repo", str(tr.path), "--run-id", "meta-test", "--spec", str(tr.spec)], env=env)
            self.assertEqual(init.returncode, 0, init.stdout + init.stderr)
            cmd = [sys.executable, str(ROOT / "henke/metricas/metaconfig_diff.py"),
                   "--repo", str(tr.path), "--against", head, "--spec", str(tr.spec),
                   "--expected-hash", compute_spec_hash(tr.spec), "--run-id", "meta-test"]
            clean = run_cmd(cmd, env=env)
            self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
            ledger.write_text("new", encoding="utf-8")
            changed = run_cmd(cmd, env=env)
            self.assertEqual(changed.returncode, 1, changed.stdout + changed.stderr)
            self.assertIn("LEDGER.json", changed.stdout)
            ledger.unlink()
            removed = run_cmd(cmd, env=env)
            self.assertEqual(removed.returncode, 1, removed.stdout + removed.stderr)
            self.assertIn("LEDGER.json", removed.stdout)
            ledger.write_text("old", encoding="utf-8")
            hidden = tr.path / ".env.local"
            hidden.write_text("new", encoding="utf-8")
            new_ignored = run_cmd(cmd, env=env)
            self.assertEqual(new_ignored.returncode, 1, new_ignored.stdout + new_ignored.stderr)
            self.assertIn(".env.local", new_ignored.stdout)
            hidden.unlink()
            wrong_head = cmd.copy()
            wrong_head[wrong_head.index("--against") + 1] = tr.head
            bad_head = run_cmd(wrong_head, env=env)
            self.assertEqual(bad_head.returncode, 2, bad_head.stdout + bad_head.stderr)
            package = tr.path / "package.json"
            package.write_text("{}", encoding="utf-8")
            git(tr.path, "add", "package.json")
            staged = run_cmd(cmd, env=env)
            self.assertEqual(staged.returncode, 1, staged.stdout + staged.stderr)
            self.assertIn("staged:A", staged.stdout)
            git(tr.path, "reset", "-q", "HEAD", "--", "package.json")
            package.unlink()
            tr.spec.write_text(tr.spec.read_text(encoding="utf-8") + "\n- package.json\n", encoding="utf-8")
            altered = run_cmd(cmd, env=env)
            self.assertEqual(altered.returncode, 2, altered.stdout + altered.stderr)
            self.assertIn("hash", altered.stderr)
            missing = run_cmd(cmd[:-1] + ["absent"], env=env)
            self.assertEqual(missing.returncode, 2, missing.stdout + missing.stderr)
            with TempRepo() as other:
                alien = run_cmd([sys.executable, str(ROOT / "henke/metricas/metaconfig_diff.py"),
                                 "--repo", str(other.path), "--against", other.head,
                                 "--run-id", "meta-test"], env=env)
                self.assertEqual(alien.returncode, 2, alien.stdout + alien.stderr)

    def test_metaconfig_rejects_ignored_file_replaced_by_symlink(self):
        """Spec metaconfig-custodia-run §3: link não pode herdar hash confiável."""
        with TempRepo() as tr, tempfile.TemporaryDirectory() as secret:
            ignore = tr.path / ".gitignore"
            ignore.write_text(ignore.read_text(encoding="utf-8") + ".henke/LEDGER.json\n", encoding="utf-8")
            git(tr.path, "add", ".gitignore")
            git(tr.path, "commit", "-qm", "ignore ledger")
            head = git(tr.path, "rev-parse", "HEAD")
            ledger = tr.path / ".henke" / "LEDGER.json"
            ledger.parent.mkdir()
            ledger.write_text("same", encoding="utf-8")
            env = dict(os.environ, HENKE_SECRET_DIR=secret, APPDATA=secret,
                       XDG_CONFIG_HOME=secret)
            cli = [sys.executable, str(ROOT / "henke/henke_cli.py")]
            init = run_cmd(cli + ["run", "init", "--repo", str(tr.path), "--run-id", "link-test", "--spec", str(tr.spec)], env=env)
            self.assertEqual(init.returncode, 0, init.stdout + init.stderr)
            outside = Path(secret) / "copy.txt"
            outside.write_text("same", encoding="utf-8")
            ledger.unlink()
            try:
                os.symlink(outside, ledger)
            except OSError as exc:
                self.skipTest(f"symlink indisponível no Windows: {exc}")
            cmd = [sys.executable, str(ROOT / "henke/metricas/metaconfig_diff.py"),
                   "--repo", str(tr.path), "--against", head, "--spec", str(tr.spec),
                   "--expected-hash", compute_spec_hash(tr.spec), "--run-id", "link-test"]
            result = run_cmd(cmd, env=env)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn("LEDGER.json", result.stdout)

    def test_metaconfig_gate_receives_bound_spec(self):
        """Spec metaconfig-custodia-run §2: a run deve fornecer a spec ancorada."""
        from henke.henke_gates import _default_gate_args

        with TempRepo() as tr:
            digest = compute_spec_hash(tr.spec)
            args = _default_gate_args("metaconfig", tr.path, spec_path=tr.spec,
                                      spec_hash=digest, head_start=tr.head)
            self.assertIsNotNone(args)
            self.assertIn("--spec", args)
            self.assertEqual(args[args.index("--spec") + 1], str(tr.spec))
            self.assertIn("--expected-hash", args)
            self.assertEqual(args[args.index("--expected-hash") + 1], digest)

    def test_init_captures_synchronized_entrypoints_in_clean_repo(self):
        from henke.agent_bootstrap import ENTRYPOINTS

        with TempRepo() as tr, tempfile.TemporaryDirectory() as external_state:
            git(tr.path, "rm", ".gitignore")
            with tr.spec.open("a", encoding="utf-8") as spec:
                for path in (*ENTRYPOINTS, ".henke/POLICY.json", "docs/designs/TEMPLATE.md"):
                    spec.write(f"- {path}\n")
            git(tr.path, "add", str(tr.spec))
            git(tr.path, "commit", "-qm", "repo without local ignore rules")
            self.assertEqual(git(tr.path, "status", "--porcelain"), "")
            exclude = tr.path / ".git/info/exclude"
            original_rules = b"# Custom rule \xff\r\n/my-private-cache"
            exclude.write_bytes(original_rules)
            env = dict(os.environ, HENKE_SECRET_DIR=external_state)
            cli = [sys.executable, str(ROOT / "henke/henke_cli.py")]
            init = run_cmd([
                *cli, "init", "--repo", str(tr.path),
            ], env=env)
            self.assertEqual(init.returncode, 0, init.stdout + init.stderr)
            self.assertFalse((tr.path / ".gitignore").exists())
            self.assertEqual(exclude.read_bytes(), original_rules +
                             b"\n/.henke/gate-baseline.json\n/.henke/session_ack.json\n")

            baseline = json.loads((tr.path / ".henke/gate-baseline.json").read_bytes())
            self.assertLessEqual(set(ENTRYPOINTS), set(baseline["dirty"]))
            ack = run_cmd([*cli, "ack", "--repo", str(tr.path), "--agent", "wave9", "--mode", "EXECUTAR"], env=env)
            self.assertEqual(ack.returncode, 0, ack.stdout + ack.stderr)
            self.assertTrue((tr.path / ".henke/session_ack.json").is_file())
            self.assertEqual(
                git(tr.path, "check-ignore", "--", ".henke/gate-baseline.json", ".henke/session_ack.json"),
                ".henke/gate-baseline.json\n.henke/session_ack.json",
            )
            drift = run_cmd([
                sys.executable, str(ROOT / "henke/spec_drift.py"), "--repo", str(tr.path),
                "--spec", str(tr.spec), "--expected-hash", compute_spec_hash(tr.spec),
            ], env=env)
            self.assertEqual(drift.returncode, 0, drift.stdout + drift.stderr)
            custody = run_cmd([
                sys.executable, str(ROOT / "henke/henke_gate.py"), "check", "--repo", str(tr.path),
            ], env=env)
            self.assertEqual(custody.returncode, 0, custody.stdout + custody.stderr)
            self.assertIn("PORTÃO APROVADO", custody.stdout)
            (tr.path / ".henke/ANOTACOES.md").write_text("anotações\n", encoding="utf-8")
            self.assertIn("?? .henke/ANOTACOES.md", git(tr.path, "status", "--porcelain", "-uall"))

    def test_setup_in_linked_worktree_keeps_rules_and_registers_ack_exclusion_once(self):
        with TempRepo() as tr, tempfile.TemporaryDirectory() as external_state:
            worktree = Path(external_state) / "worktree"
            git(tr.path, "worktree", "add", "--detach", str(worktree), "HEAD")
            env = dict(os.environ, HENKE_SECRET_DIR=str(Path(external_state) / "state"))
            cli = [sys.executable, str(ROOT / "henke/henke_cli.py")]
            ignore = worktree / ".gitignore"
            exclude = tr.path / ".git/info/exclude"
            original_ignore = ignore.read_bytes()
            original_rules = exclude.read_bytes()
            for _ in range(2):
                setup = run_cmd([*cli, "setup", str(worktree)], env=env)
                self.assertEqual(setup.returncode, 0, setup.stdout + setup.stderr)
            ack = run_cmd([*cli, "ack", "--repo", str(worktree), "--agent", "wave9", "--mode", "EXECUTAR"], env=env)
            self.assertEqual(ack.returncode, 0, ack.stdout + ack.stderr)
            self.assertEqual(ignore.read_bytes(), original_ignore)
            self.assertEqual(exclude.read_bytes(), original_rules + b"/.henke/session_ack.json\n")
            self.assertEqual(git(worktree, "check-ignore", "--", ".henke/session_ack.json"), ".henke/session_ack.json")

    def test_init_and_setup_refuse_tracked_state_or_an_effective_negation(self):
        for tracked in (True, False):
            with self.subTest(tracked=tracked), TempRepo() as tr:
                deny = tr.path / ".gitignore"
                deny.write_text("!/.henke/session_ack.json\n", encoding="utf-8")
                git(tr.path, "add", ".gitignore")
                ack = tr.path / ".henke/session_ack.json"
                if tracked:
                    ack.parent.mkdir()
                    ack.write_bytes(b"owner's data\n")
                    git(tr.path, "add", ".henke/session_ack.json")
                for args, code in ((["init", "--repo", str(tr.path)], 1), (["setup", str(tr.path)], 2)):
                    result = run_cmd([sys.executable, str(ROOT / "henke/henke_cli.py"), *args])
                    self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                    self.assertIn(".henke/session_ack.json", result.stderr)
                    self.assertIn("já rastreado" if tracked else "impedem a exclusão local", result.stderr)
                self.assertFalse((tr.path / ".henke/POLICY.json").exists())
                self.assertEqual(deny.read_text(encoding="utf-8"), "!/.henke/session_ack.json\n")
                if tracked:
                    self.assertEqual(ack.read_bytes(), b"owner's data\n")
                    self.assertEqual(git(tr.path, "ls-files", "--", ".henke/session_ack.json"), ".henke/session_ack.json")

    def test_init_supports_non_git_and_unborn_repositories(self):
        from unittest.mock import patch
        for use_git in (False, True):
            with self.subTest(use_git=use_git), tempfile.TemporaryDirectory() as directory, \
                 tempfile.TemporaryDirectory() as prof_dir:
                root = Path(directory).resolve()
                prof = Path(prof_dir).resolve()
                clean = dict(os.environ)
                clean.pop("HENKE_STATE_DIR", None)
                clean.update({"HENKE_SECRET_DIR": str(prof / "sec"), "HENKE_CONFIG_DIR": str(prof / "cfg"),
                              "APPDATA": str(prof / "app"), "XDG_CONFIG_HOME": str(prof / "xdg")})
                with patch.dict(os.environ, clean, clear=True):
                    if use_git:
                        git(root, "init", "-q")
                    init = run_cmd([sys.executable, str(ROOT / "henke/henke_cli.py"), "init", "--repo", str(root)])
                    self.assertEqual(init.returncode, 0, init.stdout + init.stderr)
                    self.assertTrue((root / ".henke/POLICY.json").is_file())
                    self.assertFalse((root / ".henke/gate-baseline.json").exists())

    def test_init_sync_failure_leaves_no_custody_baseline(self):
        with TempRepo() as tr, tempfile.TemporaryDirectory() as external_state:
            (tr.path / "AGENTS.md").write_text("<!-- HENKE:PROTOCOLO:BEGIN -->\n", encoding="utf-8")
            git(tr.path, "add", "AGENTS.md")
            git(tr.path, "commit", "-qm", "existing agent instructions")
            env = dict(os.environ, HENKE_SECRET_DIR=external_state)
            init = run_cmd([
                sys.executable, str(ROOT / "henke/henke_cli.py"), "init", "--repo", str(tr.path),
            ], env=env)
            self.assertEqual(init.returncode, 1, init.stdout + init.stderr)
            self.assertIn("falha ao sincronizar entrypoints", init.stderr)
            self.assertFalse((tr.path / ".henke/gate-baseline.json").exists())
            self.assertEqual(list(Path(external_state).iterdir()), [])

    def test_generated_baseline_ignored_but_tampered_anchor_fails(self):
        with TempRepo() as tr, tempfile.TemporaryDirectory() as external_state:
            env = dict(os.environ, HENKE_SECRET_DIR=external_state)
            # Segundo commit válido só para produzir uma âncora alternativa real.
            (tr.path / "src" / "allowed.txt").write_text("base2\n", encoding="utf-8")
            git(tr.path, "add", "src/allowed.txt")
            git(tr.path, "commit", "-qm", "second")
            current = git(tr.path, "rev-parse", "HEAD")
            custody_cli = [sys.executable, str(ROOT / "henke" / "henke_gate.py")]
            baseline = run_cmd(custody_cli + ["baseline"], cwd=tr.path, env=env)
            self.assertEqual(baseline.returncode, 0, baseline.stderr)
            (tr.path / "src" / "allowed.txt").write_text("alteração no escopo\n", encoding="utf-8")
            meta = [sys.executable, str(ROOT / "henke" / "metricas" / "metaconfig_diff.py"),
                    "--repo", str(tr.path), "--against", current]
            drift = [sys.executable, str(ROOT / "henke" / "spec_drift.py"),
                     "--repo", str(tr.path), "--spec", str(tr.spec),
                     "--expected-hash", compute_spec_hash(tr.spec)]
            closure = [
                sys.executable, str(ROOT / "henke" / "metricas" / "contract_closure.py"),
                "--repo", str(tr.path), "--spec", str(tr.spec),
                "--against", current, "--require-touched",
            ]
            custody = custody_cli + ["check", "--repo", str(tr.path), "--scope", "src/allowed.txt"]
            for gate in (drift, closure, meta, custody):
                clean = run_cmd(gate, env=env)
                self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
            bp = tr.path / ".henke" / "gate-baseline.json"
            data = json.loads(bp.read_bytes())
            reformatted = json.dumps(data, separators=(",", ":"))
            for submitted in (reformatted, json.dumps({**data, "head": tr.head})):
                bp.write_text(submitted, encoding="utf-8")
                for gate in (drift, closure, meta, custody):
                    dirty = run_cmd(gate, env=env)
                    self.assertEqual(dirty.returncode, 1, dirty.stdout + dirty.stderr)
                    self.assertIn("GATE-BASELINE-INVALID", dirty.stdout + dirty.stderr)

    def test_baseline_requires_explicit_recapture_for_a_legacy_file(self):
        with TempRepo() as tr, tempfile.TemporaryDirectory() as external_state:
            env = dict(os.environ, HENKE_SECRET_DIR=external_state)
            cli = [sys.executable, str(ROOT / "henke" / "henke_gate.py")]
            legacy = Path(external_state) / "legacy.json"
            created = run_cmd(cli + ["baseline", "--out", str(legacy)], cwd=tr.path, env=env)
            self.assertEqual(created.returncode, 0, created.stdout + created.stderr)
            baseline = tr.path / ".henke/gate-baseline.json"
            baseline.parent.mkdir()
            baseline.write_bytes(legacy.read_bytes())
            previous = baseline.read_bytes()

            rejected = run_cmd(cli + ["check"], cwd=tr.path, env=env)
            self.assertEqual(rejected.returncode, 1, rejected.stdout + rejected.stderr)
            self.assertIn("GATE-BASELINE-INVALID", rejected.stderr)
            no_force = run_cmd(cli + ["baseline"], cwd=tr.path, env=env)
            self.assertEqual(no_force.returncode, 1, no_force.stdout + no_force.stderr)
            self.assertEqual(baseline.read_bytes(), previous)

            migrated = run_cmd(cli + ["baseline", "--force"], cwd=tr.path, env=env)
            self.assertEqual(migrated.returncode, 0, migrated.stdout + migrated.stderr)
            self.assertTrue(json.loads(baseline.read_bytes())["forced_recapture"])
            valid = run_cmd(cli + ["check"], cwd=tr.path, env=env)
            self.assertEqual(valid.returncode, 0, valid.stdout + valid.stderr)


class TestWave9RecordRun(_HermeticEnvCase):
    def test_recorded_evidence_contains_the_exact_gate_output(self):
        from unittest.mock import patch
        from henke.cli_check import _record_check_evidence
        from henke.run_state import init_run

        with TempRepo() as tr, tempfile.TemporaryDirectory() as secret:
            with patch.dict(os.environ, {"HENKE_SECRET_DIR": secret}):
                run = init_run(tr.path, "proof", mode="EXECUTAR", archetype="CARPINTEIRO",
                               mandatory_gates=["hazard_scan"])
                _record_check_evidence(tr.path, run, [{
                    "gate": "hazard_scan", "command": "scan example", "exit_code": 0,
                    "cached": False, "raw_stdout": "result", "raw_stderr": "warning",
                }])
                evidence = list((tr.path / ".henke" / "evidence" / "proof").glob("*.check.out"))
                self.assertEqual(len(evidence), 1)
                self.assertEqual(evidence[0].read_text(encoding="utf-8"),
                                 "command: scan example\nexit_code: 0\ncached: False\n"
                                 "--- stdout ---\nresult\n--- stderr ---\nwarning\n")

    def test_bootstrap_gate_never_reuses_or_stores_cached_verdict(self):
        from contextlib import redirect_stdout
        from unittest.mock import patch
        from henke.cli_check import _cmd_gate
        from henke.gate_cache import compute_cache_key, get_cached_gate

        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as state:
            repo = Path(directory).resolve()
            script = repo / "gate.py"
            counter = Path(state) / "count.txt"
            script.write_text(
                "from pathlib import Path\n"
                f"p = Path({str(counter)!r})\n"
                "p.write_text(str(int(p.read_text()) + 1 if p.exists() else 1))\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"HENKE_STATE_DIR": state}), \
                 patch.dict("henke.cli_check.GATE_MAP", {"bootstrap": script, "hazard": script}), \
                 redirect_stdout(io.StringIO()):
                self.assertEqual(_cmd_gate("hazard", [], repo), 0)
                self.assertEqual(_cmd_gate("hazard", [], repo), 0)
                self.assertEqual(counter.read_text(), "1")
                self.assertEqual(_cmd_gate("bootstrap", [], repo), 0)
                self.assertEqual(_cmd_gate("bootstrap", [], repo), 0)
                self.assertEqual(counter.read_text(), "3")
                key = compute_cache_key("bootstrap", script, ["--repo", str(repo)], repo)
                self.assertIsNone(get_cached_gate(key, repo_root=repo))

    def test_run_path_requires_the_canonical_existing_file(self):
        from henke.cli_check import _validate_check_run_path

        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory).resolve()
            runs = repo / ".henke" / "runs"
            runs.mkdir(parents=True)
            valid = runs / "run.json"
            valid.write_text("{}", encoding="utf-8")
            _validate_check_run_path(repo, valid)
            for invalid in (runs / "missing.json", repo / "run.json"):
                with self.subTest(path=invalid), self.assertRaises(ValueError):
                    _validate_check_run_path(repo, invalid)

    def test_locked_index_must_still_match_the_captured_bytes(self):
        from henke.cli_check import _verify_native_index_lock

        with tempfile.TemporaryDirectory() as directory:
            lock = Path(directory) / "index.lock"
            lock.write_bytes(b"original")
            self.assertTrue(_verify_native_index_lock(lock, True, b"original"))
            lock.write_bytes(b"changed")
            self.assertIs(_verify_native_index_lock(lock, True, b"original"), False)
            lock.unlink()
            self.assertIs(_verify_native_index_lock(lock, True, b"original"), False)
            self.assertTrue(_verify_native_index_lock(lock, False, None))

    def test_check_record_run_writes_confined_physical_evidence(self):
        with TempRepo() as tr:
            (tr.path / "tests").mkdir()
            (tr.path / "tests" / "test_ok.py").write_text(
                "def f():\n    return 1\n\ndef test_ok():\n    assert f() == 1\n",
                encoding="utf-8")
            git(tr.path, "add", "tests/test_ok.py")
            git(tr.path, "commit", "-qm", "add test")
            cli = [sys.executable, str(ROOT / "henke" / "henke_cli.py")]
            created = run_cmd(cli + [
                "run", "init", "--repo", str(tr.path), "--run-id", "wave9run",
                "--spec", str(tr.spec), "--mandatory-gates", "hazard_scan", "spec_drift",
            ])
            self.assertEqual(created.returncode, 0, created.stdout + created.stderr)
            run_path = tr.path / ".henke" / "runs" / "wave9run.json"
            res = run_cmd(cli + ["check",
                "--repo", str(tr.path), "--record-run", "wave9run", "--full",
            ])
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertNotIn("falha ao gravar evidência", res.stderr)
            run_data = json.loads(run_path.read_text(encoding="utf-8"))
            self.assertEqual(run_data.get("outcome"), "verified", run_data.get("reasons"))
            verify = run_cmd(cli + [
                "run", "verify", "--run", str(run_path),
            ])
            self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
            physical = {k: v for k, v in run_data["gates"].items()
                        if isinstance(v, dict) and v.get("evidence_file")}
            self.assertTrue(physical, "nenhum portão com evidência física")
            for gate, info in physical.items():
                self.assertFalse(info.get("manual"), gate)
                self.assertIn("-Es", info.get("command", ""), gate)
                ev = Path(info["evidence_file"])
                self.assertTrue(ev.is_file(), gate)
                self.assertIn(f".henke{os.sep}evidence{os.sep}wave9run", str(ev), gate)
                text = ev.read_text(encoding="utf-8")
                self.assertIn("command: ", text)
                self.assertIn("exit_code: ", text)
                self.assertIn("cached: False", text)
                self.assertIn("--- stdout ---", text)
                self.assertIn("--- stderr ---", text)


class TestWave9MutationNamespace(_HermeticEnvCase):
    def test_namespace_import_mutates_only_the_target_module(self):
        from henke.metricas.mutant_hunt import run_mutant_hunt

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            namespace = root / "wave9_namespace"
            namespace.mkdir()
            target = namespace / "catalog.py"
            source = "def count():\n    return 7\n"
            target.write_text(source, encoding="utf-8")
            other = root / "other_namespace"
            other.mkdir()
            (other / "catalog.py").write_text("def count():\n    return 13\n", encoding="utf-8")

            for package, count, killed in (("wave9_namespace", 7, 1), ("other_namespace", 13, 0)):
                check = f"from {package}.catalog import count\nassert count() == {count}"
                report = run_mutant_hunt(target, [sys.executable, "-c", check], cwd=root)
                self.assertEqual(report["baseline_exit"], 0, report)
                self.assertEqual(report["total_mutants"], 1, report)
                self.assertEqual(report["killed"], killed, report)
            self.assertEqual(target.read_text(encoding="utf-8"), source)


class TestWave9UiCraftDispatch(unittest.TestCase):
    def test_henke_gates_gives_repo_arg_to_ui_craft(self):
        from henke.henke_gates import _default_gate_args
        self.assertEqual(_default_gate_args("ui-craft", ROOT), [str(ROOT)])


if __name__ == "__main__":
    import os  # noqa: PLC0415 - usado nos asserts de confinamento acima
    unittest.main()
