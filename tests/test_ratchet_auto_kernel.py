"""Behavioral proofs for the tracked worktree approval snapshot."""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from henke import auto_kernel as kernel


class TestTrackedSnapshotBoundaries(unittest.TestCase):
    def test_real_git_modified_deleted_and_renamed_paths(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td).resolve()

            def git(*args):
                return subprocess.run(["git", "-C", str(repo), *args], check=True,
                                      capture_output=True, text=True)
            git("init", "-q")
            git("config", "user.name", "Test")
            git("config", "user.email", "test@example.invalid")
            for name in ("a.py", "b.py", "old name.txt"):
                (repo / name).write_bytes(b"original")
            git("add", ".")
            git("commit", "-qm", "baseline")
            self.assertEqual(kernel._tracked_dirty_snapshot(repo), {})
            (repo / "a.py").write_bytes(b"changed")
            (repo / "b.py").unlink()
            git("mv", "old name.txt", "new name.txt")
            (repo / "untracked.py").write_bytes(b"ignored")
            self.assertEqual(kernel._tracked_dirty_snapshot(repo), {
                "a.py": hashlib.sha256(b"changed").hexdigest(),
                "b.py": "DELETED",
                "new name.txt": hashlib.sha256(b"original").hexdigest(),
                "old name.txt": "DELETED",
            })

    def test_status_entries_keep_order_and_missing_rename_origin(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td).resolve()
            (repo / "a").write_bytes(b"alpha")
            (repo / "renamed").write_bytes(b"renamed")
            (repo / "directory").mkdir()
            raw = " M a\0D  missing\0R  renamed\0 original \0X! invalid\0M\0AM directory\0R  lone"
            response = subprocess.CompletedProcess([], 0, raw, "")
            with mock.patch.object(kernel.subprocess, "run", return_value=response):
                actual = kernel._tracked_dirty_snapshot(repo)
            self.assertEqual(list(actual), ["a", "missing", "renamed", "original", "directory", "lone"])
            self.assertEqual(actual, {
                "a": hashlib.sha256(b"alpha").hexdigest(), "missing": "DELETED",
                "renamed": hashlib.sha256(b"renamed").hexdigest(),
                "original": "DELETED", "directory": "NONFILE", "lone": "DELETED",
            })

    def test_unreadable_and_symlink_paths_have_distinct_markers(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td).resolve()
            (repo / "file").write_bytes(b"content")
            response = subprocess.CompletedProcess([], 0, " M file\0", "")
            with mock.patch.object(kernel.subprocess, "run", return_value=response):
                with mock.patch.object(Path, "read_bytes", side_effect=OSError("locked")):
                    self.assertEqual(kernel._tracked_dirty_snapshot(repo), {"file": "UNREADABLE"})
                with mock.patch.object(Path, "is_symlink", return_value=True):
                    self.assertEqual(kernel._tracked_dirty_snapshot(repo), {"file": "NONFILE"})

    def test_git_failure_timeout_or_empty_output_cannot_create_snapshot_entries(self):
        responses = [subprocess.CompletedProcess([], 1, " M ignored\0", "failure"),
                     subprocess.CompletedProcess([], 0, "", ""),
                     subprocess.CompletedProcess([], 0, None, "")]
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td).resolve()
            for response in responses:
                with self.subTest(response=response), mock.patch.object(kernel.subprocess, "run", return_value=response):
                    self.assertEqual(kernel._tracked_dirty_snapshot(repo), {})
            for error in (OSError("unavailable"), subprocess.TimeoutExpired("git", 30)):
                with self.subTest(error=error), mock.patch.object(kernel.subprocess, "run", side_effect=error):
                    self.assertEqual(kernel._tracked_dirty_snapshot(repo), {})


if __name__ == "__main__":
    unittest.main()
