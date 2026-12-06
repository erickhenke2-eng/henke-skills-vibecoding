"""Behavior boundaries for the first ratchet refactor batch."""
from __future__ import annotations

from dataclasses import astuple
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from henke import exec_contract as ec
from henke import rs_git
from henke import _paths, ephemeral, henke_session
from evals import bench_wave7


class TestExecutionCountBoundaries(unittest.TestCase):
    def test_count_verdicts_preserve_priority_and_fields(self):
        cases = (
            ((-1, 10, 1), (0, 0, False, "negative_counts", "none")),
            ((10, -1, 0), (0, 0, False, "negative_counts", "none")),
            ((0, 1, 1), (0, 0, False, "passed_gt_discovered", "stdout_parse")),
            ((2, 3, 0), (2, 0, False, "passed_gt_discovered", "stdout_parse")),
            ((3, 3, 1), (3, 0, False, "rc_mismatch_zeroed", "stdout_parse")),
            ((0, 0, 1), (0, 0, False, "zero_tests_discovered", "stdout_parse")),
            ((0, 0, 0), (0, 0, False, "zero_tests_discovered", "stdout_parse")),
            ((3, 1, 1), (3, 1, True, "ok", "stdout_parse")),
            ((3, 3, 0), (3, 3, True, "ok", "stdout_parse")),
        )
        for (discovered, passed, code), expected in cases:
            with self.subTest(counts=(discovered, passed), code=code):
                with patch.object(ec, "_is_test_command", return_value=True), \
                        patch.object(ec, "_parse_counts", return_value=(discovered, passed)):
                    verdict = ec.evaluate_execution("python -m unittest", code, "", "")
                d, p, eligible, reason, source = expected
                self.assertEqual((True, d, p, code, eligible, reason, source), astuple(verdict))

    def test_non_test_never_reads_scoreboard(self):
        with patch.object(ec, "_is_test_command", return_value=False), \
                patch.object(ec, "_parse_counts", side_effect=AssertionError("untrusted scoreboard")):
            verdict = ec.evaluate_execution("echo '99 passed'", 7, "99 passed", "")
        self.assertEqual((False, 0, 0, 7, False, "not_test_command", "none"), astuple(verdict))

    def test_parser_errors_and_conversion_remain_fail_closed(self):
        for result in (ValueError("bad parser"), ("not-a-count", 1)):
            parser = SimpleNamespace(parse_test_runner_output=lambda *args: result)
            if isinstance(result, Exception):
                parser.parse_test_runner_output = unittest.mock.Mock(side_effect=result)
            with self.subTest(result=result), \
                    patch.object(ec, "_is_test_command", return_value=True), \
                    patch.object(ec, "_load_suite_module", return_value=parser):
                verdict = ec.evaluate_execution("python -m unittest", 0, "", "")
            self.assertEqual((True, 0, 0, 0, False, "zero_tests_discovered", "stdout_parse"), astuple(verdict))

    def test_integer_counts_keep_partial_failure_credit(self):
        parser = SimpleNamespace(parse_test_runner_output=lambda *args: ("5", "3"))
        with patch.object(ec, "_is_test_command", return_value=True), \
                patch.object(ec, "_load_suite_module", return_value=parser):
            verdict = ec.evaluate_execution("python -m unittest", 1, "", "")
        self.assertEqual((True, 5, 3, 1, True, "ok", "stdout_parse"), astuple(verdict))


class TestGitSnapshotBoundaries(unittest.TestCase):
    def test_status_prefix_sorting_and_empty_entries(self):
        status = "?? z file\0!! z ignored\0?? \0!! a ignored\0?? a file\0!! \0 M tracked\0"
        response = SimpleNamespace(returncode=0, stdout=status)
        with patch.object(rs_git.subprocess, "run", return_value=response):
            self.assertEqual(["a ignored", "z ignored"], rs_git._git_ignored(Path(".")))
            self.assertEqual(["a file", "z file"], rs_git._git_untracked(Path(".")))

    def test_git_errors_remain_absent_snapshots(self):
        functions = (rs_git._git_head, rs_git._git_root_commit,
                     rs_git._git_ignored, rs_git._git_untracked)
        for failure in (OSError("missing git"), subprocess.TimeoutExpired("git", 1)):
            for function in functions:
                with self.subTest(function=function.__name__, failure=type(failure).__name__), \
                        patch.object(rs_git.subprocess, "run", side_effect=failure):
                    self.assertIsNone(function(Path(".")))
        for function in functions:
            with self.subTest(function=function.__name__), \
                    patch.object(rs_git.subprocess, "run", return_value=SimpleNamespace(returncode=1, stdout="forged")):
                self.assertIsNone(function(Path(".")))

    def test_root_selects_first_nonempty_line_and_ignores_blank_output(self):
        for stdout, expected in ((" \n first \nsecond\n", "first"), (" \n\t", None), (None, None)):
            with self.subTest(stdout=stdout), \
                    patch.object(rs_git.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=stdout)):
                self.assertEqual(expected, rs_git._git_root_commit(Path(".")))

    def test_hash_snapshot_preserves_content_directory_missing_and_io_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root / "file").write_bytes(b"first")
            (root / "directory").mkdir()
            names = ["file", "directory", "missing"]
            with patch.object(rs_git, "_git_ignored", return_value=names):
                first = rs_git._git_ignored_hashes(root)
                (root / "file").write_bytes(b"changed")
                changed = rs_git._git_ignored_hashes(root)
                with patch.object(Path, "read_bytes", side_effect=OSError("unreadable")):
                    unreadable = rs_git._git_ignored_hashes(root)
            self.assertEqual({"sha256": hashlib.sha256(b"first").hexdigest(), "size": 5}, first["file"])
            self.assertEqual({"sha256": hashlib.sha256(b"changed").hexdigest(), "size": 7}, changed["file"])
            self.assertEqual({"sha256": None, "size": -1}, first["directory"])
            self.assertNotIn("missing", first)
            self.assertEqual({"sha256": None, "size": -2}, unreadable["file"])
            self.assertEqual({"sha256": None, "size": -1}, unreadable["directory"])
        with patch.object(rs_git, "_git_ignored", return_value=None):
            self.assertIsNone(rs_git._git_ignored_hashes(Path(".")))

    def test_symlink_file_is_omitted_and_directory_alias_keeps_sentinel(self):
        with patch.object(rs_git, "_git_ignored", return_value=["alias"]), \
                patch.object(Path, "is_file", return_value=True), \
                patch.object(Path, "is_symlink", return_value=True), \
                patch.object(Path, "is_dir", return_value=False):
            self.assertEqual({}, rs_git._git_ignored_hashes(Path(".")))
        with patch.object(rs_git, "_git_ignored", return_value=["alias"]), \
                patch.object(Path, "is_file", return_value=False), \
                patch.object(Path, "is_dir", return_value=True):
            self.assertEqual({"alias": {"sha256": None, "size": -1}}, rs_git._git_ignored_hashes(Path(".")))

    def test_real_git_ignored_and_untracked_names(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            subprocess.run(["git", "init", "--quiet", str(root)], check=True, capture_output=True)
            (root / ".gitignore").write_text("*.ignored\n", encoding="utf-8")
            (root / "one.ignored").write_bytes(b"secret")
            (root / "one untracked").write_bytes(b"public")
            self.assertEqual(["one.ignored"], rs_git._git_ignored(root))
            self.assertEqual([".gitignore", "one untracked"], rs_git._git_untracked(root))
            self.assertEqual({"one.ignored": {"sha256": hashlib.sha256(b"secret").hexdigest(), "size": 6}},
                             rs_git._git_ignored_hashes(root))


class TestSuiteRootsBoundaries(unittest.TestCase):
    def test_optional_root_failures_keep_order_of_remaining_candidates(self):
        here = Path(tempfile.gettempdir()).resolve() / "ratchet-suite-root"

        def get_path(key, scheme=None):
            if scheme is not None:
                raise ValueError("scheme unavailable")
            return str(here / key)

        with patch.object(_paths, "_HERE", here), \
                patch.object(_paths.sysconfig, "get_path", side_effect=get_path), \
                patch.object(_paths.site, "getusersitepackages", side_effect=RuntimeError("no site")), \
                patch.object(_paths.site, "getuserbase", return_value=str(here / "user")):
            roots = _paths._candidate_roots()
        expected = [ancestor / "henke_data" for ancestor in (here, *here.parents)]
        expected += [here / key / "henke_data" for key in ("data", "platlib", "purelib", "user")]
        self.assertEqual(expected, roots)

    def test_checkout_precedes_install_and_honest_fallback(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            here = base / "checkout"
            installed = base / "installed"
            for root in (here, installed):
                (root / "henke-test").mkdir(parents=True)
                (root / "henke-test/SKILL.md").write_text("skill", encoding="utf-8")
            with patch.object(_paths, "_HERE", here), \
                    patch.object(_paths, "_candidate_roots", return_value=[installed]):
                self.assertEqual(here, _paths.suite_root())
                (here / "henke-test/SKILL.md").unlink()
                self.assertEqual(installed, _paths.suite_root())
                (installed / "henke-test/SKILL.md").unlink()
                self.assertEqual(here, _paths.suite_root())


class TestGarbageCollectionBoundaries(unittest.TestCase):
    def test_ephemeral_marker_owner_and_expiry_are_required(self):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            repo = root / "repo"
            cases = (("expired", now, str(repo.resolve())),
                     ("live", now + timedelta(seconds=1), str(repo.resolve())),
                     ("foreign", now, str(root / "other")))
            for name, expires, owner in cases:
                workspace = root / f"henke-eph-{name}"
                workspace.mkdir()
                (workspace / ephemeral._MARKER_NAME).write_text(json.dumps({
                    "kind": "henke-ephemeral", "workspace_id": name,
                    "repo": owner, "expires_at": expires.isoformat(),
                }), encoding="utf-8")
            with patch.object(ephemeral.tempfile, "gettempdir", return_value=str(root)):
                self.assertEqual(1, ephemeral.ephemeral_gc(repo, now=now))
            self.assertFalse((root / "henke-eph-expired").exists())
            self.assertTrue((root / "henke-eph-live").is_dir())
            self.assertTrue((root / "henke-eph-foreign").is_dir())

    def test_marker_rejects_malformed_identity_and_repository(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            workspace = root / "henke-eph-valid"
            workspace.mkdir()
            marker = workspace / ephemeral._MARKER_NAME
            valid = {"kind": "henke-ephemeral", "workspace_id": "valid", "repo": str(root.resolve())}
            cases = ([], {**valid, "kind": "other"}, {**valid, "workspace_id": 1},
                     {**valid, "workspace_id": ""}, {**valid, "workspace_id": "wrong"},
                     {**valid, "repo": "wrong"})
            for data in cases:
                with self.subTest(data=data):
                    marker.write_text(json.dumps(data), encoding="utf-8")
                    self.assertIsNone(ephemeral._validate_marker(marker, workspace, repo_root=root))
            marker.write_text(json.dumps(valid), encoding="utf-8")
            self.assertEqual(valid, ephemeral._validate_marker(marker, workspace, repo_root=root))

    def test_session_reaps_boundary_but_preserves_closed_live_and_bad_schema(self):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            sessions = root / ".henke/sessions"
            sessions.mkdir(parents=True)
            cases = (("expired", "active", 1, now),
                     ("live", "active", 1, now + timedelta(seconds=1)),
                     ("closed", "closed", 1, now), ("schema", "active", 2, now))
            for name, state, schema, expires in cases:
                (sessions / f"{name}.sentinel.json").write_text(json.dumps({
                    "schema_version": schema, "state": state,
                    "heartbeat_expires_at": expires.isoformat(), "agent": "Ação",
                }), encoding="utf-8")
            with patch.dict(os.environ, {"HENKE_STATE_DIR": str(root / ".henke")}), \
                    patch.object(henke_session, "ephemeral_gc", return_value=0):
                self.assertEqual(1, henke_session.session_gc(root, now=now))
            for name, expected in (("expired", "reaped"), ("live", "active"), ("closed", "closed"), ("schema", "active")):
                data = json.loads((sessions / f"{name}.sentinel.json").read_text(encoding="utf-8"))
                self.assertEqual(expected, data["state"])
                self.assertEqual("Ação", data["agent"])
            self.assertEqual([], list(sessions.glob("*.tmp")))


class TestBenchmarkReportBoundaries(unittest.TestCase):
    def test_gate_report_retains_invalid_verdict_and_drain_errors(self):
        seq = [SimpleNamespace(name="usage", exit_code=2, output_error=False),
               SimpleNamespace(name="dirty", exit_code=1, output_error=False)]
        par = [SimpleNamespace(name="drain", exit_code=0, output_error=True),
               SimpleNamespace(name="killed", exit_code=125, output_error=False)]
        with patch("henke.gate_parallel.run_gates_parallel", side_effect=[seq, par]), \
                patch.object(bench_wave7, "_ms", side_effect=[100, 80]):
            report = bench_wave7.bench_gates(Path("."))
        self.assertEqual({"sequential_ms": 100, "parallel4_ms": 80, "speedup": 1.25,
                          "verdicts_equal": False, "gate_errors": ["dirty", "drain", "killed", "usage"]}, report)

    def test_strict_main_retains_json_verdict_and_exit(self):
        for nodes, expected in ((1, 0), (0, 1)):
            stdout, stderr = io.StringIO(), io.StringIO()
            gates = {"verdicts_equal": True, "gate_errors": [], "parallel4_ms": 100, "sequential_ms": 100}
            manifest = {"exit_codes": [0, 0], "reused": 1, "incremental_ms": 100, "full_ms": 100}
            with self.subTest(nodes=nodes), \
                    patch("sys.argv", ["bench_wave7", "--strict"]), \
                    patch.object(bench_wave7, "bench_gates", return_value=gates), \
                    patch.object(bench_wave7, "bench_manifest", return_value=manifest), \
                    patch.object(bench_wave7, "bench_tia", return_value={"nodes": nodes}), \
                    patch("sys.stdout", stdout), patch("sys.stderr", stderr):
                self.assertEqual(expected, bench_wave7.main())
            report = json.loads(stdout.getvalue())
            self.assertEqual("verified" if nodes else "failed", report["strict"]["verdict"])
            self.assertEqual(0 if nodes else 1, len(report["strict"]["violations"]))
            self.assertIn("--strict:", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
