"""PR13 megasprint §2/§6: verdicts require runtime module/path/content evidence."""
from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import venv

from henke.metricas.mutant_hunt import _collect_mutants, _diff_hunk_lines, extract_diff_lines, main, run_mutant_hunt
from henke.metricas.mutant_hunt import _attested_child_env, _prepare_stage, _run_attested_test


class TestMutantLoadEvidence(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        base = Path(self.directory.name).resolve()
        self.root = base / "work"
        self.root.mkdir()
        profile = base / "profile"
        profile.mkdir()
        env = dict(os.environ)
        for key in (
            "HENKE_STATE_DIR", "HENKE_MODE",
            "PYTHONDONTWRITEBYTECODE", "PYTHONOPTIMIZE", "PYTHONNOUSERSITE", "PYTHONISOLATED",
        ):
            env.pop(key, None)
        env.update({
            "APPDATA": str(profile / "appdata"),
            "LOCALAPPDATA": str(profile / "localappdata"),
            "XDG_CONFIG_HOME": str(profile / "xdg"),
            "HENKE_SECRET_DIR": str(profile / "secrets"),
            "HENKE_CONFIG_DIR": str(profile / "config"),
            "HENKE_CACHE_DIR": str(profile / "cache"),
        })
        self._env_patch = patch.dict(os.environ, env, clear=True)
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)
        self.target = self.root / "calc.py"
        self.source = "def value():\n    return 7\n"
        self.target.write_text(self.source, encoding="utf-8")

    def hunt(self, code, **kwargs):
        report = run_mutant_hunt(self.target, [sys.executable, "-c", code],
                                 cwd=self.root, **kwargs)
        self.assertEqual(self.target.read_text(encoding="utf-8"), self.source)
        return report

    def assert_load(self, report, module):
        self.assertEqual(report["original_sha256"],
                         hashlib.sha256(self.target.read_bytes()).hexdigest())
        entry = report["execution_evidence"][0]
        mutated = ast.unparse(ast.parse(self.source)).replace("return 7", "return None") + "\n"
        self.assertEqual(entry["sha256"], hashlib.sha256(mutated.encode()).hexdigest())
        load = entry["loads"][0]
        self.assertEqual(load["module"], module)
        self.assertEqual(load["original_path"], str(self.target.resolve()))
        self.assertEqual(Path(load["mutated_path"]).name, self.target.name)
        self.assertNotEqual(load["mutated_path"], load["original_path"])
        self.assertEqual(load["sha256"], entry["sha256"])

    def test_strong_assertion_kills_loaded_mutant_with_exact_receipt(self):
        report = self.hunt("import calc; assert calc.value() == 7")
        self.assertEqual((report["status"], report["killed"], report["survived"]), ("ok", 1, 0))
        self.assert_load(report, "calc")

    def test_unittest_discovery_loads_packaged_test_by_bare_name(self):
        package = self.root / "tests"
        package.mkdir()
        (package / "__init__.py").write_text("", encoding="utf-8")
        self.target = package / "test_wave9_core.py"
        self.source = (
            "import unittest\n"
            "def value():\n    return 7\n"
            "class Strong(unittest.TestCase):\n"
            "    def test_value(self):\n        self.assertEqual(value(), 7)\n"
        )
        self.target.write_text(self.source, encoding="utf-8")
        report = run_mutant_hunt(self.target, [sys.executable, "-m", "unittest", "discover",
                                 "-s", "tests", "-p", "test_wave9_core.py"], cwd=self.root)
        self.assertEqual((report["baseline_exit"], report["killed"], report["survived"]), (0, 1, 0))
        self.assert_load(report, "test_wave9_core")
        self.assertEqual(self.target.read_text(encoding="utf-8"), self.source)

    def test_package_import_keeps_original_file_for_relative_assets(self):
        package = self.root / "pkg"
        package.mkdir()
        (package / "__init__.py").write_text("", encoding="utf-8")
        (package / "asset.txt").write_text("asset", encoding="utf-8")
        self.target = package / "calc.py"
        self.source = (
            "from pathlib import Path\n"
            "assert Path(__file__).with_name('asset.txt').read_text() == 'asset'\n"
            "def value():\n    return 7\n"
        )
        self.target.write_text(self.source, encoding="utf-8")
        report = self.hunt("import pkg.calc; assert pkg.calc.value() == 7", diff_lines={4})
        self.assertEqual(report["killed"], 1, report)
        self.assert_load(report, "pkg.calc")

    def test_namespace_alias_is_matched_by_resolved_path(self):
        namespace = self.root / "namespace"
        namespace.mkdir()
        self.target = namespace / "calc.py"
        self.target.write_text(self.source, encoding="utf-8")
        report = self.hunt("import namespace.calc; assert namespace.calc.value() == 7")
        self.assertEqual(report["killed"], 1, report)
        self.assert_load(report, "namespace.calc")

    def test_homonymous_module_remains_untouched_and_unverified(self):
        namespace = self.root / "other"
        namespace.mkdir()
        (namespace / "calc.py").write_text("def value():\n    return 13\n", encoding="utf-8")
        report = self.hunt("import other.calc; assert other.calc.value() == 13")
        self.assertEqual((report["status"], report["killed"], report["survived"],
                          report["inconclusive"]), ("load_unverified", 0, 0, 1))
        self.assertEqual(report["execution_evidence"][0]["loads"], [])

    def test_unrelated_success_is_not_a_surviving_mutant(self):
        report = self.hunt("pass")
        self.assertEqual(report["inconclusive_mutants"], [
            {"line": 2, "mutation": "Return(expr -> None)", "status": "load_unverified"}])
        self.assertEqual(report["survivors"], [])
        self.assertEqual(report["killed"], 0)

    def test_unrelated_failure_is_not_a_kill(self):
        report = self.hunt("import sys; sys.exit(int('sitecustomize' in sys.modules))")
        self.assertEqual((report["baseline_exit"], report["status"], report["killed"]),
                         (0, "load_unverified", 0))
        self.assertEqual(report["execution_evidence"][0]["exit_code"], 1)

    def test_disabled_site_hook_cannot_produce_survivor(self):
        report = run_mutant_hunt(self.target, [sys.executable, "-S", "-c",
                                 "import calc; assert calc.value() == 7"], cwd=self.root)
        self.assertEqual((report["status"], report["survived"], report["inconclusive"]),
                         ("load_unverified", 0, 1))

    def test_loaded_mutant_timeout_remains_inconclusive(self):
        report = self.hunt("import calc,time; time.sleep(4 if calc.value() is None else 0)",
                           timeout_sec=1.5)
        self.assertEqual((report["killed"], report["survived"], report["inconclusive"]), (0, 0, 1))
        self.assertEqual(report["inconclusive_mutants"][0]["status"], "timeout")
        self.assert_load(report, "calc")

    def test_forged_receipt_with_wrong_hash_is_rejected(self):
        report = self.hunt(
            "import sys,json\n"
            "hook = sys.modules.get('sitecustomize')\n"
            "if hook:\n"
            "    src,orig,*rest = next(iter(hook._MUTANT_FILES.values()))\n"
            "    hook._P(hook._RECEIPT).write_text(json.dumps(dict(module='calc', "
            "original_path=orig, mutated_path=src, sha256='0'*64)) + '\\n')\n"
        )
        self.assertEqual((report["status"], report["survived"], report["killed"]),
                         ("load_unverified", 0, 0))

    def test_receipt_is_not_reused_for_the_next_mutant(self):
        self.source = "def value():\n    return True\n"
        self.target.write_text(self.source, encoding="utf-8")
        report = self.hunt(
            "from pathlib import Path\n"
            "p=Path('counter'); n=int(p.read_text()) if p.exists() else 0\n"
            "p.write_text(str(n+1))\n"
            "if n < 2: import calc\n"
        )
        self.assertEqual((report["total_mutants"], report["survived"], report["inconclusive"]),
                         (2, 1, 1))
        self.assertTrue(report["execution_evidence"][0]["loads"])
        self.assertEqual(report["execution_evidence"][1]["loads"], [])

    def test_loaded_but_unexercised_function_remains_a_survivor(self):
        report = self.hunt("import calc; assert calc.__name__ == 'calc'")
        self.assertEqual((report["status"], report["survived"], report["inconclusive"]), ("ok", 1, 0))
        self.assert_load(report, "calc")

    def test_operator_equivalent_for_tested_input_is_not_excluded(self):
        self.source = "def add(a,b):\n    return a + b\n"
        self.target.write_text(self.source, encoding="utf-8")
        report = self.hunt("import calc; assert calc.add(7, 0) == 7")
        self.assertEqual((report["total_mutants"], report["killed"], report["survived"]), (2, 1, 1))
        self.assertEqual(report["survivors"][0]["mutation"], "BinOp(+ -> -)")
        self.assertTrue(all(entry["loads"] for entry in report["execution_evidence"]))

    def test_direct_script_exec_has_main_receipt(self):
        self.source = "def value():\n    return 7\nassert value() == 7\n"
        self.target.write_text(self.source, encoding="utf-8")
        report = run_mutant_hunt(self.target, [sys.executable, str(self.target)],
                                 diff_lines={2}, cwd=self.root)
        self.assertEqual((report["baseline_exit"], report["killed"]), (0, 1))
        self.assert_load(report, "__main__")

    def test_single_target_cli_refuses_unverified_load(self):
        result = main(["--target", str(self.target), "--repo", str(self.root),
                       "--test-cmd", f'"{sys.executable}" -c pass', "--min-kill-rate", "80"])
        self.assertEqual(result, 2)

    def test_auto_diff_cli_refuses_unverified_load(self):
        result = subprocess.run(["git", "init", "-q", str(self.root)], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        for args in (["config", "user.email", "mutation@example.test"],
                     ["config", "user.name", "Mutation"],
                     ["-c", "core.hooksPath=", "commit", "--allow-empty", "-qm", "base"]):
            result = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        result = main(["--auto-diff", "--repo", str(self.root),
                       "--test-cmd", f'"{sys.executable}" -c pass', "--min-kill-rate", "80"])
        self.assertEqual(result, 2)

    def test_mutation_population_order_diff_and_limit_are_preserved(self):
        tree = ast.parse("def f(a,b):\n    return a+b\nflag=True\nif __name__ == '__main__':\n    pass\n")
        mutants = _collect_mutants(tree, None, 15)
        self.assertEqual([(line, description) for line, description, _ in mutants], [
            (2, "Return(expr -> None)"), (3, "Constant(True -> False)"), (2, "BinOp(+ -> -)")])
        self.assertEqual(_collect_mutants(tree, None, 1), mutants[:1])
        self.assertEqual(_collect_mutants(tree, {2}, 15), [mutants[0], mutants[2]])
        self.assertEqual(_collect_mutants(tree, None, 0), [])

    def test_none_returns_and_unsupported_operators_produce_no_mutants(self):
        tree = ast.parse("def f():\n    return None\ndef g():\n    return\nx=3/2\nx in [1]\n")
        self.assertEqual(_collect_mutants(tree, None, 15), [])

    def test_all_comparison_operators_keep_their_mutation(self):
        tree = ast.parse("x == y\nx != y\nx < y\nx >= y\nx > y\nx <= y\n")
        mutants = _collect_mutants(tree, None, 15)
        self.assertEqual([(line, description) for line, description, _ in mutants], [
            (1, "Compare(== -> !=)"), (2, "Compare(!= -> ==)"), (3, "Compare(< -> >=)"),
            (4, "Compare(>= -> <)"), (5, "Compare(> -> <=)"), (6, "Compare(<= -> >)")])
        self.assertEqual(_collect_mutants(ast.parse("mode == '__main__'"), None, 15), [])

    def test_diff_hunks_keep_added_ranges_and_deletion_anchor(self):
        output = "@@ -4,2 +10,3 @@ heading\n@@ -7 +21 @@\n@@ -1 +33,0 @@\n"
        self.assertEqual(_diff_hunk_lines(output), {10, 11, 12, 21, 33})
        self.assertIsNone(_diff_hunk_lines(""))

    def test_real_git_diff_reports_only_changed_source_line(self):
        for args in (["init", "-q"], ["config", "user.email", "mutation@example.test"],
                     ["config", "user.name", "Mutation"], ["add", "calc.py"],
                     ["-c", "core.hooksPath=", "commit", "-qm", "base"]):
            result = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.target.write_text("def value():\n    return 8\n", encoding="utf-8")
        self.assertEqual(extract_diff_lines(self.target), {2})

    def test_cli_keeps_required_threshold_and_target_validation(self):
        for arguments in ([], ["--min-kill-rate", "0"], ["--min-kill-rate", "80"],
                          ["--target", str(self.target), "--min-kill-rate", "80"]):
            with self.subTest(arguments=arguments):
                self.assertEqual(main(arguments), 2)

    def test_baseline_failure_and_zero_mutants_stay_nonverdicts(self):
        report = self.hunt("raise RuntimeError('baseline')")
        self.assertEqual((report["status"], report["killed"], report["execution_evidence"]),
                         ("baseline_broken", 0, []))
        report = self.hunt("pass", diff_lines={999})
        self.assertEqual((report["status"], report["total_mutants"], report["kill_rate"]),
                         ("no_mutants", 0, None))

    def test_correct_hash_json_forgery_without_import_cannot_kill(self):
        report = self.hunt(
            "import sys,json,hashlib\n"
            "hook=sys.modules.get('sitecustomize')\n"
            "if hook:\n"
            "    src,orig,*rest=next(iter(hook._MUTANT_FILES.values()))\n"
            "    payload=dict(module='calc',original_path=orig,mutated_path=src,"
            "sha256=hashlib.sha256(hook._P(src).read_bytes()).hexdigest())\n"
            "    hook._P(hook._RECEIPT).write_text(json.dumps(payload)+'\\n')\n"
            "    sys.exit(1)\n"
        )
        self.assertEqual((report["baseline_exit"], report["status"], report["killed"],
                          report["survived"]), (0, "load_unverified", 0, 0))
        self.assertEqual(report["execution_evidence"][0]["loads"], [])

    def test_forged_mac_without_session_key_cannot_kill(self):
        report = self.hunt(
            "import sys,json,hashlib\n"
            "hook=sys.modules.get('sitecustomize')\n"
            "if hook:\n"
            "    src,orig,*rest=next(iter(hook._MUTANT_FILES.values()))\n"
            "    payload=json.dumps(dict(kind='load',module='calc',original_path=orig,"
            "mutated_path=src,sha256=hashlib.sha256(hook._P(src).read_bytes()).hexdigest())).encode()\n"
            "    mac=hashlib.blake2b(payload,key=b'0'*32,digest_size=32).hexdigest()\n"
            "    hook._P(hook._RECEIPT).write_text(payload.hex()+'\\t'+mac+'\\n')\n"
            "    sys.exit(1)\n"
        )
        self.assertEqual((report["status"], report["killed"], report["survived"]),
                         ("load_unverified", 0, 0))

    def test_synthetic_audit_objects_and_code_are_not_execution_frames(self):
        report = self.hunt(
            "import sys\n"
            "sys.audit('henke.mutation.frame',object())\n"
            "sys.audit('henke.mutation.frame',compile('pass','calc.py','exec'))\n"
            "sys.audit('henke.mutation.frame',sys._getframe())\n"
        )
        self.assertEqual((report["baseline_exit"], report["status"], report["killed"]),
                         (0, "load_unverified", 0))

    def test_forged_frame_class_and_matching_filename_are_rejected(self):
        report = self.hunt(
            "import sys,types\nfrom pathlib import Path\n"
            "class FakeFrame:\n"
            "    __class__=types.FrameType\n"
            "sys.audit('henke.mutation.frame',FakeFrame())\n"
            "exec(compile('unrelated=7',str(Path('calc.py').resolve()),'exec'),{'__name__':'calc'})\n"
        )
        self.assertEqual((report["status"], report["killed"], report["survived"]),
                         ("load_unverified", 0, 0))

    def test_hostile_code_constants_cannot_run_callbacks_on_signer_thread(self):
        report = self.hunt(
            "from pathlib import Path\n"
            "class Hostile:\n"
            "    def __hash__(self):\n"
            "        Path('callback-ran').write_text('bad'); return 1\n"
            "    def __eq__(self,other):\n"
            "        Path('callback-ran').write_text('bad'); return True\n"
            "code=compile('pass',str(Path('calc.py').resolve()),'exec').replace(co_consts=(Hostile(),))\n"
            "exec(code,{'__name__':'calc'})\n"
        )
        self.assertEqual((report["status"], report["killed"]), ("load_unverified", 0))
        self.assertFalse((self.root / 'callback-ran').exists())

    def test_introspective_and_replacement_apis_are_inconclusive(self):
        operations = ("__import__('gc').get_objects()", "__import__('gc').get_referrers(object())",
                      "__import__('gc').get_referents(object())", "sys._current_frames()",
                      "sys.setprofile(None)", "sys.settrace(None)",
                      "sys.addaudithook(lambda event,args: None)")
        for operation in operations:
            with self.subTest(operation=operation):
                report = self.hunt("import sys\nif sys.modules.get('sitecustomize'): " + operation)
                self.assertEqual((report["status"], report["killed"], report["survived"]),
                                 ("load_unverified", 0, 0))

    def test_baseline_has_the_same_introspection_policy(self):
        report = self.hunt("import gc; gc.get_objects()")
        self.assertEqual((report["status"], report["killed"], report["execution_evidence"]),
                         ("baseline_unverified", 0, []))

    def test_unverified_runner_and_unknown_interpreter_flags_are_refused(self):
        commands = ([sys.executable, '-X', 'importtime', '-c', 'pass'],
                    [str(self.root / 'python.exe'), '-c', 'pass'], [])
        for command in commands:
            with self.subTest(command=command):
                report = run_mutant_hunt(self.target, command, cwd=self.root)
                self.assertEqual((report["status"], report["baseline_exit"], report["killed"]),
                                 ("runner_unverified", None, 0))

    def test_signal_handlers_never_receive_a_frame_holding_the_key(self):
        report = self.hunt(
            "import signal,_thread\n"
            "leaks=[]\n"
            "def handler(number,frame):\n"
            "    leaks.append(frame.f_locals.get('key'))\n"
            "original=signal.signal(signal.SIGINT,handler)\n"
            "for index in range(20): _thread.interrupt_main()\n"
            "import calc\n"
            "signal.signal(signal.SIGINT,original)\n"
            "assert not any(leaks)\n"
        )
        self.assertEqual((report["status"], report["survived"], report["inconclusive"]), ('ok', 1, 0))
        self.assert_load(report, 'calc')

    def test_python_entrypoints_and_supported_flags_match_native_payload(self):
        payload = (
            "import sys,json\n"
            "print(json.dumps(dict(argv=sys.argv,path0=sys.path[0],file=globals().get('__file__'),"
            "package=__package__,optimize=sys.flags.optimize,bytecode=sys.flags.dont_write_bytecode,"
            "user_site=sys.flags.no_user_site,isolated=sys.flags.isolated)))\n"
        )
        (self.root / 'runner.py').write_text(payload, encoding='utf-8')
        cases = (([], ['-c', payload]), (['-B'], ['-c', payload, 'arg']),
                 (['-O'], ['runner.py', 'arg']), (['-OO'], ['-m', 'runner', 'arg']),
                 (['-S'], ['-c', payload, 'arg']), (['-I'], ['-c', payload]),
                 (['-E', '-s'], ['-c', payload]))
        with tempfile.TemporaryDirectory() as directory:
            stage = Path(directory).resolve()
            _prepare_stage(stage, self.target)
            for flags, entrypoint in cases:
                command = [sys.executable, *flags, *entrypoint]
                native = subprocess.run(command, cwd=self.root, capture_output=True)
                native.stdout = native.stdout.decode('utf-8')
                rc, result, proof = _run_attested_test(command, 10, self.root, stage,
                    self.target, self.target, hashlib.sha256(self.target.read_bytes()).hexdigest(), None)
                self.assertEqual((rc, result.stdout, proof['complete']),
                                 (native.returncode, native.stdout, True), result.stderr)

    def test_session_key_file_is_removed_before_test_code_begins(self):
        report = self.hunt(
            "import sys\nfrom pathlib import Path\n"
            "frame=sys._getframe(); seen=0\n"
            "while frame:\n"
            "    config=frame.f_locals.get('configuration')\n"
            "    if type(config) is dict and 'key' in config:\n"
            "        assert not Path(config['key']).exists(); seen+=1\n"
            "    frame=frame.f_back\n"
            "assert seen>0\n"
            "import calc; assert calc.value()==7\n"
        )
        self.assertEqual((report['baseline_exit'], report['killed'], report['survived']), (0, 1, 0))

    def test_hash_and_json_monkeypatches_do_not_replace_native_signer(self):
        report = self.hunt(
            "import hashlib,json\nfrom pathlib import Path\n"
            "def hostile(*args,**kwargs):\n"
            "    Path('signer-callback-ran').write_text('bad'); raise AssertionError('callback')\n"
            "hashlib.blake2b=hostile\njson.encoder.encode_basestring_ascii=hostile\n"
            "import calc; assert calc.value()==7\n"
        )
        self.assertEqual((report['baseline_exit'], report['killed']), (0, 1))
        self.assertFalse((self.root / 'signer-callback-ran').exists())

    def test_queue_objects_cannot_execute_callbacks_with_live_key(self):
        report = self.hunt(
            "import sys\nfrom pathlib import Path\n"
            "class Hostile:\n"
            "    def __eq__(self,other):\n"
            "        Path('queue-equality-ran').write_text('bad'); return False\n"
            "    def __del__(self):\n"
            "        frame=sys._getframe().f_back\n"
            "        if frame and frame.f_locals.get('key'):\n"
            "            Path('queue-key-leaked').write_text('bad')\n"
            "if sys.modules.get('sitecustomize'):\n"
            "    frame=sys._getframe()\n"
            "    while frame:\n"
            "        put=frame.f_locals.get('put')\n"
            "        if getattr(put,'__name__',None)=='put': break\n"
            "        frame=frame.f_back\n"
            "    assert frame\n"
            "    put(Hostile()); put(object())\n"
            "    sys.exit(1)\n"
        )
        self.assertEqual((report['baseline_exit'], report['status'], report['killed']),
                         (0, 'load_unverified', 0))
        self.assertFalse((self.root / 'queue-equality-ran').exists())
        self.assertFalse((self.root / 'queue-key-leaked').exists())

    def test_abrupt_exit_never_turns_partial_receipt_into_a_kill(self):
        report = self.hunt(
            "import sys,os\nimport calc\n"
            "if sys.modules.get('sitecustomize'): os._exit(1)\n"
        )
        self.assertEqual((report['status'], report['killed'], report['survived']),
                         ('load_unverified', 0, 0))

    def test_coverage_process_start_and_pth_do_not_break_attestation_while_midtest_and_atexit_settrace_stay_blocked(self):
        with patch.dict(os.environ, {
            "COVERAGE_PROCESS_START": str(self.root / "henke.coveragerc"),
            "COVERAGE_FILE": str(self.root / ".coverage.parent"),
            "COV_CORE_SOURCE": str(self.root),
            "COV_CORE_CONFIG": str(self.root / "henke.coveragerc"),
            "coverage_lowercase_probe": "1",
            "cov_core_lowercase_probe": "1",
        }):
            child_env = _attested_child_env(self.root)
            self.assertIsInstance(child_env, dict)
            for stripped in (
                "COVERAGE_PROCESS_START", "COVERAGE_FILE", "COV_CORE_SOURCE",
                "COV_CORE_CONFIG", "coverage_lowercase_probe", "cov_core_lowercase_probe",
            ):
                self.assertNotIn(stripped, child_env)
            self.assertTrue(child_env.get("PATH"))
            inproc = self.hunt(
                "import os, calc\n"
                "assert 'COVERAGE_PROCESS_START' not in os.environ\n"
                "assert 'COV_CORE_SOURCE' not in os.environ\n"
                "assert calc.value() == 7\n"
            )
            self.assertEqual(
                (inproc["baseline_exit"], inproc["status"], inproc["killed"], inproc["survived"]),
                (0, "ok", 1, 0),
                inproc,
            )
            self.assert_load(inproc, "calc")

        venv_dir = Path(self.directory.name).resolve() / "cov_pth_venv"
        venv.EnvBuilder(system_site_packages=True, with_pip=False).create(str(venv_dir))
        venv_py = (
            venv_dir / "Scripts" / "python.exe"
            if os.name == "nt"
            else venv_dir / "bin" / "python"
        )
        purelib = Path(
            subprocess.check_output(
                [str(venv_py), "-Es", "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"],
                text=True,
                encoding="utf-8",
            ).strip()
        )
        cov_spec = importlib.util.find_spec("coverage")
        has_coverage = cov_spec is not None
        if cov_spec is not None and cov_spec.submodule_search_locations:
            cov_site = str(Path(list(cov_spec.submodule_search_locations)[0]).resolve().parent)
            (purelib / "aa_cov_site.pth").write_text(f"{cov_site}\n", encoding="utf-8")
        covrc = self.root / "henke.coveragerc"
        covdata = self.root / "henke_cov_data"
        covrc.write_text(
            f"[run]\nparallel = true\ndata_file = {covdata}\n",
            encoding="utf-8",
        )
        if has_coverage:
            (purelib / "zz_henke_subprocess_cov.pth").write_text(
                'import os; os.getenv("COVERAGE_PROCESS_START") and __import__("coverage").process_startup()\n',
                encoding="utf-8",
            )
        else:
            (purelib / "zz_henke_subprocess_cov.pth").write_text(
                'import os; os.getenv("COVERAGE_PROCESS_START") and __import__("atexit").register(__import__("sys").settrace, None)\n',
                encoding="utf-8",
            )

        repo_root = Path(__file__).resolve().parents[1]
        driver = self.root / "run_venv_probe.py"
        driver.write_text(
            "import json, sys\n"
            f"sys.path.insert(0, {str(repo_root)!r})\n"
            "from pathlib import Path\n"
            "from henke.metricas.mutant_hunt import run_mutant_hunt\n"
            f"target = Path({str(self.target)!r})\n"
            f"cwd = Path({str(self.root)!r})\n"
            "ok_rep = run_mutant_hunt(target, [sys.executable, '-c', 'import calc; assert calc.value() == 7'], cwd=cwd)\n"
            "atexit_block = run_mutant_hunt(target, [sys.executable, '-c', "
            "'import atexit, sys, calc; atexit.register(sys.settrace, None)'], cwd=cwd)\n"
            "base_block = run_mutant_hunt(target, [sys.executable, '-c', 'import sys; sys.settrace(None)'], cwd=cwd)\n"
            "mut_block = run_mutant_hunt(target, [sys.executable, '-c', "
            "\"import sys, calc\\nif sys.modules.get('sitecustomize'): sys.settrace(None)\\nassert calc.value() == 7\"], cwd=cwd)\n"
            "print(json.dumps({'ok': ok_rep, 'atexit_block': atexit_block, 'base_block': base_block, 'mut_block': mut_block}))\n",
            encoding="utf-8",
        )
        probe_env = dict(os.environ)
        probe_env["COVERAGE_PROCESS_START"] = str(covrc)
        probe_env["COV_CORE_SOURCE"] = str(self.root)
        probe_env["PYTHONDONTWRITEBYTECODE"] = "1"
        res = subprocess.run(
            [str(venv_py), str(driver)],
            cwd=str(self.root),
            env=probe_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        out = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertEqual(
            (out["ok"]["baseline_exit"], out["ok"]["status"], out["ok"]["killed"], out["ok"]["survived"]),
            (0, "ok", 1, 0),
            out["ok"],
        )
        self.assertEqual(
            (out["atexit_block"]["baseline_exit"], out["atexit_block"]["status"], out["atexit_block"]["killed"], out["atexit_block"]["survived"]),
            (89, "baseline_unverified", 0, 0),
            out["atexit_block"],
        )
        self.assertEqual(
            (out["base_block"]["baseline_exit"], out["base_block"]["status"], out["base_block"]["killed"]),
            (89, "baseline_unverified", 0),
            out["base_block"],
        )
        self.assertEqual(
            (out["mut_block"]["baseline_exit"], out["mut_block"]["status"], out["mut_block"]["killed"], out["mut_block"]["survived"]),
            (0, "load_unverified", 0, 0),
            out["mut_block"],
        )
        self.assertEqual(out["mut_block"]["execution_evidence"][0]["exit_code"], 89)


if __name__ == "__main__":
    unittest.main()
