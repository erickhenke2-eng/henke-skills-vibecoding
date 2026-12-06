"""Benchmark corpus, result accounting and strict CLI refusal proofs."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from evals import bench_corpus as bench


class TestBenchmarkCorpus(unittest.TestCase):
    def setUp(self):
        self.sb = tempfile.TemporaryDirectory()
        self.addCleanup(self.sb.cleanup)
        prof = Path(self.sb.name).resolve()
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

    def test_corpus_contains_fifteen_commits_and_original_fixtures(self):
        with tempfile.TemporaryDirectory() as td:
            repo = bench.build_corpus(Path(td).resolve())
            count = subprocess.run(['git', 'rev-list', '--count', 'HEAD'], cwd=repo,
                                   check=True, capture_output=True, text=True)
            self.assertEqual(count.stdout.strip(), '15')
            self.assertEqual(len(list((repo / 'src/exec').glob('f*.py'))), 10)
            self.assertEqual(len(list((repo / 'src/exec').glob('g*.py'))), 55)
            self.assertIn('def test_engole()', (repo / 'tests/test_fake.py').read_text(encoding='utf-8'))
            self.assertIn('assert soma(1, 1) == 2', (repo / 'tests/test_real.py').read_text(encoding='utf-8'))
            self.assertEqual((repo / 'src/exec/worker.py').read_text(encoding='utf-8').count('    if '), 20)
            self.assertEqual((repo / 'src/exec/monstroTs.ts').read_text(encoding='utf-8').count('  if '), 20)
            self.assertIn('src/ok.py', (repo / 'spec.md').read_text(encoding='utf-8'))
            self.assertIn('../ui/telaTs.js', (repo / 'src/exec/invasor.ts').read_text(encoding='utf-8'))

    def test_missing_instruments_preserve_all_defects_and_control(self):
        with tempfile.TemporaryDirectory() as td:
            rows = bench.run(bench.Suite(Path(td).resolve() / 'missing'))
        self.assertEqual(len(rows), 24)
        self.assertEqual([row[0].split()[0] for row in rows],
                         ['D1', 'D9', 'D2', 'D3', 'D4', 'D5', 'D6', 'D7', 'D8',
                          'D10', 'D11', 'D12', 'D13', 'D14', 'D15', 'D16',
                          'D17', 'D18', 'D19', 'D20', 'D21', 'D22', 'D23', 'D24'])
        self.assertEqual({row[1] for row in rows}, {'NO-INSTRUMENT'})
        self.assertEqual([row[0].split()[0] for row in rows if row[3]], ['D9'])

    def test_shell_capture_keeps_stdout_separate_when_requested(self):
        command = [sys.executable, '-c', "import sys; print('out'); print('err', file=sys.stderr)"]
        code, merged = bench.sh(command)
        self.assertEqual((code, merged), (0, 'out\nerr\n'))
        code, stdout = bench.sh(command, merge_err=False)
        self.assertEqual((code, stdout), (0, 'out\n'))

    def test_cli_keeps_controls_out_of_recall_denominator(self):
        rows = [('defect', 'DETECTED', '', False), ('miss', 'MISSED', '', False),
                ('control', 'APPROVED', '', True)]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / 'henke').mkdir()
            output = io.StringIO()
            with mock.patch.object(sys, 'argv', ['bench', '--suite-dir', str(root)]), \
                 mock.patch.object(bench, 'run', return_value=rows), contextlib.redirect_stdout(output):
                self.assertIsNone(bench.main())
        text = output.getvalue()
        self.assertIn('Resumo (defeitos=2, controles=1)', text)
        self.assertIn('Recall de defeitos (sobre instrumentados): 1/2 (50%)', text)
        self.assertIn('Cobertura instrumental: 2/2 defeitos (100%)', text)
        self.assertIn('control   [controle]', text)

    def test_strict_refuses_misses_errors_false_red_and_missing_instruments(self):
        for status, control in [('MISSED', False), ('ERROR:2', False),
                                ('FALSE-RED', True), ('NO-INSTRUMENT', False)]:
            with self.subTest(status=status), tempfile.TemporaryDirectory() as td:
                root = Path(td).resolve()
                (root / 'henke').mkdir()
                rows = [('found', 'DETECTED', '', False), ('bad', status, '', control)]
                output = io.StringIO()
                with mock.patch.object(sys, 'argv', ['bench', '--suite-dir', str(root), '--strict']), \
                     mock.patch.object(bench, 'run', return_value=rows), contextlib.redirect_stdout(output):
                    with self.assertRaises(SystemExit) as error:
                        bench.main()
                self.assertEqual(error.exception.code, 1)
                self.assertIn('--strict: 1 não-conformidade(s)', output.getvalue())
                self.assertIn('— reprovado.', output.getvalue())

    def test_cli_refuses_non_suite_path(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            with mock.patch.object(sys, 'argv', ['bench', '--suite-dir', str(root)]), \
                 contextlib.redirect_stderr(io.StringIO()) as output:
                with self.assertRaises(SystemExit) as error:
                    bench.main()
            self.assertEqual(error.exception.code, 2)
            self.assertIn('não parece um checkout da suíte', output.getvalue())


if __name__ == '__main__':
    unittest.main()
