"""Behavioral boundaries for the process, path, security and event refactor."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from henke import event_store, process_runner, process_supervisor, security_signals, state_paths, winpath


class TestProcessBoundaries(unittest.TestCase):
    def test_explicit_environment_is_integral_and_not_mutated(self):
        environment = {"ONLY_THIS": "kept", "PYTHONPATH": "explicit-value"}
        result = process_runner.run_process(
            [sys.executable, "-Es", "-c", "import os,json;print(json.dumps([os.getenv('ONLY_THIS'),os.getenv('PYTHONPATH')]))"],
            env=environment, timeout_sec=10)
        self.assertEqual(0, result.returncode)
        self.assertEqual(["kept", "explicit-value"], json.loads(result.stdout))
        self.assertEqual({"ONLY_THIS": "kept", "PYTHONPATH": "explicit-value"}, environment)

    def test_builtin_metacharacters_are_refused_before_start(self):
        with patch.object(process_runner.sys, "platform", "win32"), \
                patch.object(process_runner.shutil, "which", return_value=None):
            with self.assertRaisesRegex(ValueError, "metacaractere de shell"):
                process_runner.run_process(["echo", "ok&unexpected"], env={})

    def test_incomplete_capture_never_reports_the_child_zero_as_success(self):
        supervisor = process_supervisor.ChildSupervisor()
        proc = SimpleNamespace(wait=lambda **kwargs: 0, returncode=0, stdin=None)
        digest = hashlib.sha256(b"partial").hexdigest()
        out = SimpleNamespace(join=lambda **kwargs: None, is_alive=lambda: False,
                              error="read failed", finish=lambda: ("partial", digest, True))
        err = SimpleNamespace(join=lambda **kwargs: None, is_alive=lambda: False,
                              error=None, finish=lambda: ("", hashlib.sha256(b"").hexdigest(), False))
        child = process_supervisor.ChildHandle(supervisor, 1, proc, None, None, (out, err))
        result = supervisor.wait(child, timeout_sec=1)
        self.assertEqual(process_supervisor.SUPERVISOR_UNAVAILABLE, result.returncode)
        self.assertEqual("stream_capture_incomplete", result.termination_reason)
        self.assertEqual("partial", result.stdout)
        self.assertEqual(digest, result.stdout_sha256)
        self.assertTrue(result.output_truncated)
        self.assertFalse(result.timed_out)
        self.assertTrue(child._done)

    def test_foreign_handle_cannot_authorize_wait_or_termination(self):
        owner = process_supervisor.ChildSupervisor()
        stranger = process_supervisor.ChildSupervisor()
        child = process_supervisor.ChildHandle(owner, 1, None, None, None, None)
        with self.assertRaisesRegex(ValueError, "não pertence"):
            stranger.wait(child)
        with self.assertRaisesRegex(ValueError, "não pertence"):
            stranger.terminate(child, reason="test")
        self.assertFalse(child._done)
        self.assertFalse(child._terminated)

    def test_posix_group_guard_never_signals_the_parent_group(self):
        for pgid, expected in ((100, ["kill"]), (101, [(101, process_supervisor.signal.SIGTERM), "wait", "kill"])):
            actions = []
            supervisor = process_supervisor.ChildSupervisor()
            proc = SimpleNamespace(poll=lambda: None, kill=lambda: actions.append("kill"),
                                   wait=lambda **kwargs: actions.append("wait"))
            child = process_supervisor.ChildHandle(supervisor, 1, proc, None, pgid, None)
            with self.subTest(pgid=pgid), patch.object(process_supervisor, "_IS_WINDOWS", False), \
                    patch.object(process_supervisor.os, "getpgrp", return_value=100, create=True), \
                    patch.object(process_supervisor.os, "killpg", side_effect=lambda group, sig: actions.append((group, sig)), create=True):
                supervisor.terminate(child, reason="test")
            self.assertEqual(expected, actions)
            self.assertTrue(child._terminated)
            self.assertEqual("test", child._term_reason)


class TestPathAndEnvironmentBoundaries(unittest.TestCase):
    def test_child_path_keeps_only_absolute_external_entries(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            repo, outside = root / "repo", root / "outside"
            supplied = os.pathsep.join(("", ".", str(repo), str(repo / "bin"), str(outside)))
            with patch.dict(os.environ, {"PATH": supplied, "GIT_DIR": "hostile",
                                         "PYTHONPATH": "hostile", "npm_config_prefix": "hostile"}, clear=True):
                env = state_paths.sanitized_child_env(repo)
            self.assertEqual(str(outside), env["PATH"])
            self.assertNotIn("GIT_DIR", env)
            self.assertNotIn("PYTHONPATH", env)
            self.assertNotIn("npm_config_prefix", env)
            self.assertEqual("1", env["NoDefaultCurrentDirectoryInExePath"])

    def test_relative_paths_preserve_rejections_and_separator_normalization(self):
        self.assertEqual("a/b/c.txt", winpath.assert_safe_relative("a\\b/c.txt"))
        for value in ("../outside", "C:/outside", "a//b", "a/./b", "CON.txt", "a\x00b", " "):
            with self.subTest(path=value), self.assertRaises(winpath.PathSafetyError):
                winpath.assert_safe_relative(value)

    def test_tree_breadth_order_pruning_and_depth_boundary(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root / "A/deeper").mkdir(parents=True)
            (root / "b").mkdir()
            (root / "A/a.txt").write_bytes(b"a")
            (root / "z.txt").write_bytes(b"z")
            rows = list(winpath.iter_tree(root, prune_names=frozenset({"B"}), max_depth=2))
            self.assertEqual(["A", "b", "z.txt", "A/a.txt", "A/deeper"], [r.relative_path for r in rows])
            self.assertEqual(["directory", "skipped", "file", "file", "skipped"], [r.kind for r in rows])
            self.assertEqual("pruned", rows[1].reason)
            self.assertEqual("max_depth", rows[-1].reason)

    def test_hash_refuses_size_change_after_read(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary).resolve() / "sample"
            path.write_bytes(b"abc")
            before = path.stat()
            after = SimpleNamespace(st_mode=before.st_mode, st_size=before.st_size + 1,
                                    st_mtime_ns=before.st_mtime_ns, st_file_attributes=0)
            with patch.object(winpath, "_lstat", side_effect=[before, after]):
                with self.assertRaisesRegex(winpath.UnstableFileError, "arquivo instável"):
                    winpath.sha256_file(path)


class TestSecurityMatchingBoundaries(unittest.TestCase):
    def test_unicode_fragmentation_and_ui_collision_keep_their_meaning(self):
        for text, signal in (("dele\u200bta", "deleta"), ("git\u00a0push --force", "git push"),
                             ("de le te", "delete"), ("checkout--", "checkout --")):
            with self.subTest(text=text, signal=signal):
                self.assertTrue(security_signals._has_signal(security_signals._norm(text), signal))
        self.assertFalse(security_signals._has_signal("layout estoura", "estoura"))
        self.assertFalse(security_signals._has_signal("checklist", "check"))
        self.assertFalse(security_signals._has_flex_signal("bolo", "bola"))


class TestEventIntegrityBoundaries(unittest.TestCase):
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

    def test_pinned_journal_rejects_hardlinks_without_writing(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            journal = root / "events.jsonl"
            journal.write_bytes(b"original")
            os.link(journal, root / "alias.jsonl")
            with self.assertRaisesRegex(ValueError, "arquivo de eventos inválido"):
                with event_store._open_pinned_journal(journal):
                    self.fail("hardlinked journal was opened")
            self.assertEqual(b"original", journal.read_bytes())

    def test_anchor_failure_rolls_back_journal_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary).resolve()
            with patch.dict(os.environ, {"HENKE_STATE_DIR": str(repo / ".henke")}), \
                    patch.object(event_store, "_record_tip", side_effect=OSError("anchor unavailable")):
                with self.assertRaisesRegex(OSError, "anchor unavailable"):
                    event_store.append_event(repo, "exec", {"cmd": "test"}, pinned_parent=True)
                self.assertEqual(b"", event_store.events_path(repo).read_bytes())
                self.assertEqual([], event_store.verify(repo))

    def test_verification_retains_parse_and_chain_error_order(self):
        with patch.object(event_store, "load_tip", return_value=None):
            events, errors = event_store._verify_lines(Path("."), ["{}", "invalid json"])
        self.assertEqual([{}], events)
        self.assertIn("linha 2: JSON malformado", errors[0])
        self.assertIn("schema None", errors[1])
        self.assertIn("prev_hash divergente", errors[2])

    def test_composite_state_key_keeps_alias_identical_and_separates_distinct_clones_and_states(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            first, second = root / "first", root / "second"
            for repo in (first, second):
                (repo / ".henke").mkdir(parents=True)
                (repo / ".henke/CONFIG.json").write_text(json.dumps({"identidade_repo": "shared-test-lineage"}), encoding="utf-8")
            with patch.dict(os.environ):
                os.environ.pop("HENKE_STATE_DIR", None)
                default_first = event_store._tip_path(first)
                # Separate clones have distinct canonical state_dir keys (RC-05 / PROTOCOLO.md §6).
                self.assertNotEqual(default_first, event_store._tip_path(second))
                # Lexical alias to the same default state_dir maps to the exact same anchor.
                os.environ["HENKE_STATE_DIR"] = str(first / "nested" / ".." / ".henke")
                self.assertEqual(default_first, event_store._tip_path(first))
                os.environ["HENKE_STATE_DIR"] = str(root / "state-one")
                one = event_store._tip_path(first)
                os.environ["HENKE_STATE_DIR"] = str(root / "state-two")
                self.assertNotEqual(one, event_store._tip_path(first))


if __name__ == "__main__":
    unittest.main()
