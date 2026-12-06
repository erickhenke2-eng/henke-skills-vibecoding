"""Behavioral boundaries for the CLI operations refactor."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from henke import cli_ops
from henke.test_impact import GitDiscoveryError, ImpactSelection
from henke.winpath import resolve_filesystem_path


def _make_distinct_alias(root: Path, target: Path) -> Path:
    if sys.platform == "win32":
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(target), buf, len(buf))
        if n and buf.value and buf.value.lower() != str(resolve_filesystem_path(target)).lower():
            return Path(buf.value)
        import _winapi
        alias = root / "repo_junction_alias"
        _winapi.CreateJunction(str(resolve_filesystem_path(target)), str(alias))
        return alias
    alias = root / "repo_symlink_alias"
    alias.symlink_to(resolve_filesystem_path(target), target_is_directory=True)
    return alias


class CliOpsTests(unittest.TestCase):
    def test_audit_copy_manifest_write_failure_is_not_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            (repo / "sample.txt").write_text("fixture", encoding="utf-8")
            out = root / "copy"
            with patch.object(Path, "write_text", side_effect=OSError("fixture write error")), \
                    redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(cli_ops._cmd_audit_copy(repo, out), 2)
            self.assertEqual((out / "sample.txt").read_text(encoding="utf-8"), "fixture")
            self.assertFalse((root / "copy.manifest.json").exists())
            self.assertIn("manifesto falhou", stderr.getvalue())
            self.assertEqual(stdout.getvalue(), "")

    def test_audit_copy_hash_order_ignores_cache_and_refuses_destinations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            (repo / "z.txt").write_bytes(b"z")
            (repo / "a.txt").write_bytes(b"abc")
            (repo / "__pycache__").mkdir()
            (repo / "__pycache__" / "x").write_bytes(b"ignored")
            out = root / "copy"
            with redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(cli_ops._cmd_audit_copy(repo, out), 0)
            manifest = json.loads(stdout.getvalue())
            expected = hashlib.sha256(b"a.txt\0" + b"3\0abc" + b"z.txt\0" + b"1\0z").hexdigest()
            self.assertEqual((manifest["files"], manifest["tree_sha256"]), (2, expected))
            self.assertEqual(json.loads((root / "copy.manifest.json").read_text(encoding="utf-8")), manifest)
            self.assertFalse((out / "__pycache__").exists())
            with redirect_stderr(io.StringIO()) as stderr:
                self.assertIs(cli_ops._audit_copy_destination_allowed(repo, out), False)
                self.assertIs(cli_ops._audit_copy_destination_allowed(repo, repo / "inside"), False)
                self.assertEqual(cli_ops._cmd_audit_copy(repo, out), 2)
                self.assertEqual(cli_ops._cmd_audit_copy(repo, repo / "inside"), 2)
            self.assertIn("destino já existe", stderr.getvalue())
            self.assertIn("dentro do repo", stderr.getvalue())
            self.assertFalse((repo / "inside").exists())

            long_repo = root / "repository_short83_containment_probe"
            long_repo.mkdir()
            (long_repo / "probe.txt").write_bytes(b"ok")
            alias_repo = _make_distinct_alias(root, long_repo)
            resolved_long = resolve_filesystem_path(long_repo)
            with redirect_stderr(io.StringIO()) as alias_err:
                self.assertEqual(cli_ops._cmd_audit_copy(alias_repo, alias_repo / "inside"), 2)
                self.assertEqual(cli_ops._cmd_audit_copy(alias_repo, resolved_long / "inside"), 2)
            self.assertIn("dentro do repo", alias_err.getvalue())
            self.assertFalse((resolved_long / "inside").exists())

    def test_clean_requires_confirmation_and_preserves_restore_precedence(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stderr(io.StringIO()) as stderr:
            root = Path(tmp)
            self.assertEqual(cli_ops._cmd_clean(root, restore="batch", purge_expired=True), 2)
            self.assertEqual(cli_ops._cmd_clean(root, purge_expired=True, execute=True), 2)
            self.assertIn("--restore exige --execute", stderr.getvalue())
            self.assertIn("--confirm-batch", stderr.getvalue())
            self.assertEqual(list(root.iterdir()), [])
            with patch("henke.henke_clean.purge_expired_batch", return_value=1), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(
                    cli_ops._cmd_clean(root, purge_expired=True, execute=True, confirm_batch="b1"),
                    0,
                )
            self.assertIn("batch b1 purgado (1)", out.getvalue())

    def test_clean_dry_run_json_and_restore_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(cli_ops._cmd_clean(root, as_json=True), 0)
            self.assertEqual(json.loads(stdout.getvalue()), {"candidates": [], "staging_leftovers": [], "dry_run": True})
            with patch("henke.henke_clean.restore_batch", return_value=0), redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(cli_ops._cmd_clean(root, execute=True, restore="x"), 1)
            self.assertIn("0 item(ns) restaurado(s)", stderr.getvalue())

    def test_clean_quarantine_and_restore_real_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = resolve_filesystem_path(tmp)
            cache = root / "__pycache__"
            cache.mkdir()
            (cache / "sample.pyc").write_bytes(b"payload")
            with redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(cli_ops._cmd_clean(root, as_json=True), 0)
            plan = json.loads(stdout.getvalue())
            self.assertTrue(plan["dry_run"])
            self.assertEqual([item["source"] for item in plan["candidates"]], [str(cache)])
            self.assertEqual((cache / "sample.pyc").read_bytes(), b"payload")
            with redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(cli_ops._cmd_clean(root, execute=True), 0)
            self.assertFalse(cache.exists())
            batch = stdout.getvalue().split("[OK] batch ", 1)[1].split(":", 1)[0]
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cli_ops._cmd_clean(root, execute=True, restore=batch), 0)
            self.assertEqual((cache / "sample.pyc").read_bytes(), b"payload")

    def test_test_impact_selected_no_changes_does_not_execute(self):
        selection = ImpactSelection("selected", (), (), (), ())
        with tempfile.TemporaryDirectory() as tmp, patch("henke.import_graph.build_import_graph") as graph, \
                patch("henke.test_impact.select_tests", return_value=selection), \
                patch.object(cli_ops, "_cmd_exec") as execute, redirect_stdout(io.StringIO()) as stdout:
            graph.return_value.direct = {}
            graph.return_value.unresolved = ()
            self.assertEqual(cli_ops._cmd_test_impact(Path(tmp), "main", run=True, as_json=True), 0)
        self.assertIn('"mode": "selected"', stdout.getvalue())
        self.assertIn("no_changes", stdout.getvalue())
        execute.assert_not_called()

    def test_test_impact_full_selection_and_discovery_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("henke.test_impact.discover_changed_files", return_value=["b.py", "a.py"]), \
                    redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(cli_ops._cmd_test_impact(root, "main", full=True, as_json=True), 0)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["changed_files"], ["b.py", "a.py"])
            self.assertEqual(payload["reasons"], ["forced_full"])
            with patch("henke.test_impact.discover_changed_files", side_effect=GitDiscoveryError("failed")), \
                    redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(cli_ops._cmd_test_impact(root, "main", full=True), 2)
            self.assertIn("descoberta Git falhou: failed", stderr.getvalue())

    def test_watch_refuses_non_tty(self):
        with patch.object(cli_ops.sys.stdin, "isatty", return_value=False), redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(cli_ops._cmd_watch(Path(".")), 2)
        self.assertIn("TTY exigido", stderr.getvalue())
