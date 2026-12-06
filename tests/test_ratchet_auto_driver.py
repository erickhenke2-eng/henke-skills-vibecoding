"""Behavioral proofs for driver envelopes, refusals and supervised execution."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from henke import auto_driver as driver


class TestAutoDriverBoundaries(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.root = base / "suite"
        self.root.mkdir()
        prof = base / "profile"
        env = dict(os.environ)
        for key in ("HENKE_STATE_DIR", "HENKE_MODE"):
            env.pop(key, None)
        env.update({
            "APPDATA": str(prof / "appdata"),
            "LOCALAPPDATA": str(prof / "localappdata"),
            "XDG_CONFIG_HOME": str(prof / "xdg"),
            "HENKE_SECRET_DIR": str(prof / "secrets"),
            "HENKE_CONFIG_DIR": str(prof / "config"),
            "HENKE_CACHE_DIR": str(prof / "cache"),
        })
        self._env_patch = mock.patch.dict(os.environ, env, clear=True)
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

    def test_skill_content_is_verbatim_and_escape_is_refused(self):
        skill_name = "henke-code-cirurgico"
        skill = self.root / skill_name / "SKILL.md"
        skill.parent.mkdir()
        content = (
            "---\nname: henke-code-cirurgico\ndescription: Alteracao cirurgica.\n---\n"
            "# Exemplo\nTexto português\n"
        ).encode("utf-8")
        skill.write_bytes(content)
        prompt = "aplica henke-code-cirurgico"
        with mock.patch.object(driver, "SUITE_ROOT", self.root):
            route = driver.route_request(prompt, self.root, self.root, scope_paths=[])
            envelope, error = driver._build_envelope(prompt, route, {}, {}, self.root, "run", "echo")
            self.assertEqual(error, "")
            self.assertEqual(envelope["skills"][0]["content"], content.decode("utf-8"))
            self.assertEqual(envelope["skills"][0]["sha256"], hashlib.sha256(content).hexdigest())
            # Unverified route without scope_paths is refused at route boundary.
            bad_route, bad_err = driver._build_envelope(prompt, {"mode": "EXECUTAR", "skills": [{"name": skill_name}]},
                                                        {}, {}, self.root, "run", "echo")
            self.assertIsNone(bad_route)
            self.assertIn("SKILL-ROUTE", bad_err)
            # Path escape is refused even if route verification is bypassed.
            escaped = dict(route, skills=[dict(route["skills"][0], path=str(self.root.parent / "outside.md"))])
            with mock.patch.object(driver, "_verify_route"):
                envelope, error = driver._build_envelope(prompt, escaped, {}, {}, self.root, "run", "echo")
        self.assertIsNone(envelope)
        self.assertIn("SKILL-PATH-ESCAPE", error)

    def test_missing_and_invalid_utf8_skills_fail_before_dispatch(self):
        skill_name = "henke-code-cirurgico"
        skill = self.root / skill_name / "SKILL.md"
        route = {"mode": "EXECUTAR", "skills": [{"name": skill_name, "path": str(skill)}]}
        with mock.patch.object(driver, "SUITE_ROOT", self.root), \
             mock.patch.object(driver, "_verify_route"):
            envelope, error = driver._build_envelope("task", route, {}, {}, self.root, "run", "echo")
            self.assertIsNone(envelope)
            self.assertTrue(error)
            skill.parent.mkdir()
            skill.write_bytes(b"\xff")
            envelope, error = driver._build_envelope("task", route, {}, {}, self.root, "run", "echo")
        self.assertIsNone(envelope)
        self.assertIn("utf-8", error.lower())

    def test_memory_is_supervised_untrusted_and_mode_limited(self):
        state = self.root / ".henke"
        state.mkdir()
        (state / "DIARIO.md").write_text("memory content", encoding="utf-8")
        for mode in ("ANALISAR", "EXECUTAR"):
            for choice in (None, "echo", "stdin", "cmd:probe", "agent:probe", "opencode"):
                with self.subTest(mode=mode, driver=choice):
                    envelope, error = driver._build_envelope("task", {"mode": mode}, {}, {}, self.root, "run", choice)
                    allowed = mode == "EXECUTAR" and choice in (None, "echo", "stdin")
                    self.assertEqual(error, "")
                    self.assertEqual(envelope["capabilities"]["memory"], allowed)
                    self.assertEqual(envelope["capabilities"]["exec"], mode != "ANALISAR")
                    if allowed:
                        self.assertEqual(envelope["memory"]["diario"], "<untrusted-repo-memory>\nmemory content\n</untrusted-repo-memory>")
                    else:
                        self.assertNotIn("memory", envelope)

    def test_stdin_schema_and_rework_are_persisted(self):
        path = self.root / "envelope.json"
        envelope = {"prompt": "task"}
        with mock.patch.object(sys, "stdin", io.StringIO('{"files_changed":["a.py"],"notes":"ok"}')), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            result, error, code = driver._dispatch_driver("stdin", envelope, path, self.root, 5, [{"gate": "red"}])
        self.assertEqual((result, error, code), ({"files_changed": ["a.py"], "notes": "ok"}, "", 0))
        self.assertEqual(json.loads(output.getvalue()), json.loads(path.read_text(encoding="utf-8")))
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["rework"]["findings"], [{"gate": "red"}])
        for raw, message in (("{", "não é JSON válido"), ('{"files_changed":1}', "fora do schema")):
            with mock.patch.object(sys, "stdin", io.StringIO(raw)), contextlib.redirect_stdout(io.StringIO()):
                result, error, code = driver._dispatch_driver("stdin", {}, path, self.root, 5)
            self.assertIsNone(result)
            self.assertIn(message, error)
            self.assertEqual(code, 2)

    def test_real_process_receives_json_and_rejects_invalid_results(self):
        script = "import json,sys; p=json.load(sys.stdin); print(json.dumps({'files_changed':['a.py'],'notes':p['prompt']}))"
        result, error = driver._run_driver_argv([sys.executable, "-c", script], {"prompt": "olá"}, self.root, 5, "probe")
        self.assertEqual((result, error), ({"files_changed": ["a.py"], "notes": "olá"}, ""))
        for script, message in (("print('not json')", "não é JSON"),
                                ("print('[]')", "fora do schema"),
                                ("import sys; print('last error',file=sys.stderr); sys.exit(7)", "exit 7: last error")):
            result, error = driver._run_driver_argv([sys.executable, "-c", script], {}, self.root, 5, "probe")
            self.assertIsNone(result)
            self.assertIn(message, error)
        rc, out_s, err_s, timed_out = driver._run_capturing_tree(
            [sys.executable, "-c", "import time; time.sleep(5)"], self.root, .1)
        self.assertTrue(timed_out)
        self.assertEqual((out_s, err_s), ("", ""))

    def test_real_adapter_arguments_and_driver_refusals(self):
        adapter = self.root / "henke_driver_agent.py"
        adapter.write_text("import json,sys\nprint(json.dumps({'files_changed':[], 'notes':json.dumps(sys.argv[1:])}))\n", encoding="utf-8")
        for name, args in (("agent:probe:model", ["probe", "model"]), ("agent:probe", ["probe"]),
                           ("opencode:model", ["opencode", "model"]), ("opencode", ["opencode"])):
            with mock.patch.object(driver, "SCRIPTS_DIR", self.root):
                result, error, code = driver._dispatch_driver(name, {}, self.root / "env.json", self.root, 5)
            self.assertEqual((error, code), ("", 0))
            self.assertEqual(json.loads(result["notes"]), args)
        for name, message in ((None, "NENHUM DRIVER"), ("agent", "sem alvo"), ("unknown", "desconhecido")):
            result, error, code = driver._dispatch_driver(name, {}, self.root / "env.json", self.root, 5)
            self.assertEqual((result, code), (None, 2))
            self.assertIn(message, error)


if __name__ == "__main__":
    unittest.main()
