"""Behavioral boundaries for the exec parser, timeout and capture helpers."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from henke import cli_exec_proc as subject


class TestExecProcessRefactor(unittest.TestCase):
    def test_runner_counts_and_precedence(self):
        cases = [
            ("", "", (0, 0)),
            ("Tests: 999 passed", "Ran 5 tests in 0.1s\nOK (skipped=2)", (3, 3)),
            ("Ran 7 tests in 0.1s\nFAILED (failures=1, errors=1, skipped=1, expected failures=1, unexpected successes=1)", "", (5, 2)),
            ("Tests: 999 passed\nTests: 2 failed | 3 skipped | 4 passed", "", (6, 4)),
            ("test result: ok. 2 passed; 0 failed\ntest result: FAILED. 1 passed; 1 failed", "", (4, 3)),
            ("999/999 canários aprovados\n4/5 canários aprovados", "", (5, 4)),
            ("999 passed\n4 passed, 2 failed", "", (6, 4)),
            ("ok pkg/a\nFAIL pkg/b", "", (2, 1)),
            ("Ran 1 test in 0.1s\nRan 3 tests in 0.1s", "", (3, 3)),
        ]
        for out, err, expected in cases:
            with self.subTest(out=out):
                self.assertEqual(subject.parse_test_runner_output(out, err), expected)

    def test_timeout_precedence_and_invalid_project_values(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / '.henke').mkdir()
            project = root / '.henke/PROJECT.json'
            for value, expected in [(12, 12), (1e9, 3600), (True, 180),
                                    (0, 180), (-1, 180), ('12', 180), (None, 180)]:
                project.write_text(json.dumps({'timeout_sec': value}), encoding='utf-8')
                with self.subTest(value=value):
                    self.assertEqual(subject._resolve_exec_timeout(root, None), expected)
                    self.assertEqual(subject._resolve_exec_timeout(root, 9), 9)
            project.write_text('{', encoding='utf-8')
            self.assertEqual(subject._resolve_exec_timeout(root, float('nan')), 180)
            self.assertEqual(subject._resolve_exec_timeout(root, float('inf')), 180)
            self.assertEqual(subject._resolve_exec_timeout(root, 1e9), 3600)

    def test_capture_real_stdout_stderr_and_status(self):
        with tempfile.TemporaryDirectory() as td:
            result = subject._run_capture_tree(
                [sys.executable, '-c', 'import sys;print("out");print("err",file=sys.stderr);sys.exit(7)'],
                cwd=Path(td).resolve(), env=dict(os.environ), timeout_sec=10)
            self.assertEqual(result, (7, b'out' + os.linesep.encode(),
                                      b'err' + os.linesep.encode(), False))

    def test_capture_timeout_is_bounded(self):
        proc = mock.Mock(returncode=-9)
        proc.communicate.side_effect = subprocess.TimeoutExpired('child', 1)
        with mock.patch.object(subject.subprocess, 'Popen', return_value=proc), \
             mock.patch.object(subject, '_kill_process_tree') as kill:
            self.assertEqual(subject._run_capture_tree(['child'], cwd=Path('.'),
                                                       env={}, timeout_sec=1),
                             (124, b'', b'', True))
        proc.communicate.assert_called_once_with(timeout=1.0)
        kill.assert_called_once_with(proc)

    def test_kill_windows_fallback_and_completed_child(self):
        proc = mock.Mock(pid=123, returncode=None)
        proc.poll.return_value = 0
        with mock.patch.object(subject.os, 'name', 'nt'), \
             mock.patch.object(subject.subprocess, 'run', side_effect=OSError) as run:
            subject._kill_process_tree(proc)
            run.assert_not_called()
            proc.poll.return_value = None
            subject._kill_process_tree(proc)
        self.assertEqual(run.call_args,
                         mock.call(['taskkill', '/F', '/T', '/PID', '123'],
                                   capture_output=True, timeout=20))
        proc.kill.assert_called_once_with()
        child = subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(60)'])
        try:
            with mock.patch.object(subject.os, 'name', 'nt'), \
                 mock.patch.object(subject.subprocess, 'run', side_effect=OSError):
                subject._kill_process_tree(child)
            self.assertNotEqual(child.wait(timeout=10), 0)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)


if __name__ == '__main__':
    unittest.main()
