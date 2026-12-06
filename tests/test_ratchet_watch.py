"""Behavioral proofs for foreground watch and its refusal paths."""
import contextlib
import io
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import sys

from henke import henke_watch as watch
from henke.gate_parallel import GateResult, GateSpec


def result(passed=True, timed_out=False, output="ok"):
    return GateResult("probe", 0 if passed else 1, output, "", passed, False,
                      timed_out, 1, False, False)


class TestRatchetWatch(unittest.TestCase):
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
        self._env_patch = mock.patch.dict(os.environ, env, clear=True)
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

    def test_snapshot_rejects_unstable_and_oversized_trees(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            file = root / "file.txt"
            file.write_text("test", encoding="utf-8")
            entry = SimpleNamespace(kind="file", path=file, relative_path="file.txt")
            for entries in ([SimpleNamespace(kind="error")],
                            [SimpleNamespace(kind="directory"), SimpleNamespace(kind="error")],
                            [SimpleNamespace(kind="file", path=root / "absent", relative_path="absent")]):
                with self.subTest(entries=entries), mock.patch.object(watch.winpath, "iter_tree", return_value=entries):
                    self.assertIsNone(watch._snapshot(root))
            with mock.patch.object(watch.winpath, "iter_tree", return_value=[entry]), \
                 mock.patch.object(watch, "_MAX_SNAPSHOT_FILES", 0):
                self.assertIsNone(watch._snapshot(root))
            with mock.patch.object(watch.winpath, "iter_tree", return_value=[entry]):
                self.assertEqual(watch._snapshot(root), {"file.txt": (4, file.stat().st_mtime_ns)})

    def test_failure_resets_quiet_and_prints_only_ten_tail_lines(self):
        ctl = watch.WatchController(watch.WatchConfig(Path("."), quiet=True))
        output = io.StringIO()
        with contextlib.redirect_stdout(output), mock.patch.object(watch.time, "strftime", return_value="12:00:00"):
            ctl._print_result([result()], "one")
            ctl._print_result([result()], "one")
            ctl._print_result([result(False, True, "\n".join(str(n) for n in range(15)))], "ignored")
            ctl._print_result([result()], "one")
        text = output.getvalue()
        self.assertEqual(text.count("watch: verde"), 2)
        self.assertIn("[TIMEOUT] probe", text)
        self.assertNotIn("    4\n", text)
        self.assertIn("    5\n", text)
        self.assertIn("    14\n", text)
        self.assertEqual(ctl._last_green_hash, "one")

    def test_foreground_debounces_change_and_restores_signal(self):
        ctl = watch.WatchController(watch.WatchConfig(Path("watch-empty")))
        runs = []

        def gates(specs, max_parallel):
            runs.append(max_parallel)
            if len(runs) == 2:
                ctl._stop.set()
            return [result()]
        original_handler = object()
        with mock.patch.object(watch, "_snapshot", side_effect=[{}, {}, None, {"x": (1, 1)}, None]), \
             mock.patch.object(watch.time, "sleep"), \
             mock.patch.object(watch.time, "monotonic", side_effect=[0, 0]), \
             mock.patch.object(watch.signal, "signal", return_value=original_handler) as signal_call, \
             mock.patch.object(watch, "run_gates_parallel", side_effect=gates), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(ctl.run_foreground(), 130)
        self.assertEqual(runs, [2, 2])
        self.assertEqual(signal_call.call_args_list[-1], mock.call(watch.signal.SIGINT, original_handler))
        self.assertIn("encerrado (130)", out.getvalue())

    def test_interrupt_and_signal_install_failure_still_exit_130(self):
        ctl = watch.WatchController(watch.WatchConfig(Path(".")))
        with mock.patch.object(watch, "_snapshot", return_value={}), \
             mock.patch.object(watch.signal, "signal", side_effect=ValueError("not main thread")), \
             mock.patch.object(watch, "run_gates_parallel", side_effect=KeyboardInterrupt), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(ctl.run_foreground(), 130)
        self.assertIn("encerrado (130)", out.getvalue())

    def test_real_supervised_gate_is_printed_before_foreground_shutdown(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td).resolve()
            ctl = watch.WatchController(watch.WatchConfig(repo))
            spec = GateSpec("real", (sys.executable, "-c", "print('WATCH_REAL_PROBE')"), repo, timeout_sec=15)
            original = watch.run_gates_parallel

            def run(specs, max_parallel):
                results = original(specs, max_parallel=max_parallel)
                ctl._stop.set()
                self.assertEqual(results[0].stdout.strip(), "WATCH_REAL_PROBE")
                self.assertEqual(results[0].exit_code, 0)
                return results
            with mock.patch.object(ctl, "_gate_specs", return_value=[spec]), \
                 mock.patch.object(watch, "run_gates_parallel", side_effect=run), \
                 contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(ctl.run_foreground(), 130)
            self.assertIn("real=0", out.getvalue())


if __name__ == "__main__":
    unittest.main()
