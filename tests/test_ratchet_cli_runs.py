import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from henke import cli_runs


class RunCliBehaviorTests(unittest.TestCase):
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

    def test_listing_handles_invalid_files_and_derives_outcome(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            runs = root / '.henke' / 'runs'
            runs.mkdir(parents=True)
            (runs / 'b.json').write_text('{', encoding='utf-8')
            (runs / 'a.json').write_text(json.dumps({'run_id': 'a', 'outcome': 'verified'}), encoding='utf-8')
            (runs / 'a.envelope.json').write_text('{}', encoding='utf-8')
            (runs / 'a.goldfish.json').write_text('{}', encoding='utf-8')
            with patch.object(cli_runs, '_derive_outcome_safe', return_value='blocked'), contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(cli_runs._cmd_list_runs(root, as_json=True), 0)
            rows = json.loads(output.getvalue())['runs']
            self.assertEqual([row['run_id'] for row in rows], ['a', 'b'])
            self.assertEqual(rows[0]['outcome_declared'], 'verified')
            self.assertEqual(rows[0]['outcome_derived'], 'blocked')
            self.assertEqual(rows[1]['mode'], 'não registrado')

    def test_resolve_run_ref_rejects_outside_and_traversal(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            runs = root / '.henke' / 'runs'
            runs.mkdir(parents=True)
            target = runs / 'one.json'
            target.write_text('{}', encoding='utf-8')
            outside = root / 'outside.json'
            outside.write_text('{}', encoding='utf-8')
            self.assertEqual(cli_runs._resolve_run_ref(root, 'one'), target.resolve())
            self.assertEqual(cli_runs._resolve_run_ref(root, str(target)), target.resolve())
            self.assertIsNone(cli_runs._resolve_run_ref(root, str(outside)))
            self.assertIsNone(cli_runs._resolve_run_ref(root, '../outside'))
            self.assertIsNone(cli_runs._resolve_run_ref(root, None))

    def test_run_dispatch_help_invalid_and_forwarding(self):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli_runs._cmd_run([]), 2)
            self.assertIn('Uso:', err.getvalue())
            self.assertEqual(cli_runs._cmd_run(['--help']), 0)
            self.assertIn('Uso:', out.getvalue())
            self.assertEqual(cli_runs._cmd_run(['list', '--bad']), 2)
            self.assertIn('unrecognized arguments', err.getvalue())
        with patch('henke.run_state.main', return_value=17) as main:
            self.assertEqual(cli_runs._cmd_run(['verify', '--json', 'x']), 17)
            main.assert_called_once_with(['verify', '--json', 'x'])

    def test_report_refusal_and_success(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(cli_runs._cmd_report(root, '../outside'), 2)
                self.assertIn('ERRO:', err.getvalue())
            runs = root / '.henke' / 'runs'
            runs.mkdir(parents=True)
            (runs / 'one.json').write_text('{}', encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli_runs._cmd_report(root, 'one'), 0)
                self.assertTrue(out.getvalue().strip())

    def test_snapshot_non_git_is_honest(self):
        with tempfile.TemporaryDirectory() as td:
            content, origin = cli_runs._git_diff_snapshot(Path(td).resolve())
            self.assertIsNone(content)
            self.assertTrue(origin.startswith('indisponível:'))


if __name__ == '__main__':
    unittest.main()
