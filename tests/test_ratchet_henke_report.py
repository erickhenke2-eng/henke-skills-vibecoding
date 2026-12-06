"""Behavioral proofs for the textual, evidence-backed run report."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from henke import henke_report as report


class TestTextReport(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.repo = base / 'repo'
        self.repo.mkdir()
        prof = base / 'profile'
        env = dict(os.environ)
        env.pop('HENKE_STATE_DIR', None)
        env.update({
            'HENKE_SECRET_DIR': str(prof / 'secrets'),
            'HENKE_CONFIG_DIR': str(prof / 'config'),
            'HENKE_CACHE_DIR': str(prof / 'cache'),
        })
        self._env_patch = mock.patch.dict(os.environ, env, clear=True)
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)
        self.state = self.repo / '.henke'
        (self.state / 'runs').mkdir(parents=True)
        self.run = self.state / 'runs' / 'sample.json'

    def write_run(self, data):
        self.run.write_text(json.dumps(data), encoding='utf-8')

    def render(self, outcome='failed', reasons=None):
        with mock.patch.object(report, '_derive_outcome', return_value=(
                outcome, reasons or [], 'derivado + henke run verify')):
            return report.render_run_report(self.repo, 'sample')

    def test_sections_follow_order_and_missing_evidence_is_explicit(self):
        self.write_run({})
        text = self.render()
        headers = ['## O que foi pedido', '## O que mudou', '## O que foi verificado',
                   '## O que NÃO foi verificado', '## Próximo passo']
        positions = [text.index(header) for header in headers]
        self.assertEqual(positions, sorted(positions))
        self.assertIn('**Pedido:** não registrado', text)
        self.assertIn('nenhuma verificação registrada', text)
        self.assertIn('exec_log.jsonl` ausente ou vazio', text)
        self.assertIn('Run `failed`', text)

    def test_recorded_sources_and_gaps_are_not_lost(self):
        self.write_run({'prompt': '  pedido real  ', 'mode': 'EXECUTAR',
                        'outcome': 'verified', 'files_changed': ['a.py'],
                        'scope_amendments': [{'file': 'b.py', 'reason': 'necessário'}, 'nota'],
                        'review_status': 'goldfish_unavailable', 'human_approval': 'pending',
                        'gates': {'z': {'exit_code': 1}, 'a': {'exit_code': 0, 'summary': 'real'}}})
        entries = [{'cmd': 'python -m unittest', 'exit': 1, 'testes_descobertos': 3,
                    'testes_passados': 2, 'stdout_sha256': '123456789012345'},
                   {'cmd': 'diagnóstico', 'exit': 0, 'testes_descobertos': 0}]
        (self.state / 'exec_log.jsonl').write_text('\n'.join(map(json.dumps, entries)), encoding='utf-8')
        (self.state / 'LEDGER.json').write_text('[{"exit":0},{"exit":1},null]', encoding='utf-8')
        text = self.render('unverified', ['prova ausente'])
        for expected in ('pedido real', '`a.py`', '`b.py` — necessário', '- nota',
                         '`a` (exit 0', '`z` (exit 1)', '2/3 testes passaram',
                         '123456789012…', '3 execução(ões)', '1 com exit 0',
                         'prova ausente', 'STATE-DERIVED-CONFLICT', 'sem evidência de testes',
                         'Goldfish indisponível', 'aprovação/revisão humana pendente'):
            self.assertIn(expected, text)

    def test_malformed_auxiliary_files_are_declared(self):
        self.write_run({'request': 'alternativo'})
        (self.state / 'exec_log.jsonl').write_text('\n{bad\n[]\n{"cmd":"x","exit":0}\n', encoding='utf-8')
        (self.state / 'LEDGER.json').write_text('{}', encoding='utf-8')
        text = self.render('blocked')
        self.assertIn('alternativo', text)
        self.assertIn('raiz não é uma lista JSON', text)
        self.assertIn('comando `x` executado', text)
        self.assertIn('Run `blocked`', text)
        (self.state / 'LEDGER.json').write_text('{bad', encoding='utf-8')
        self.assertIn('ilegível/corrompido', self.render())

    def test_invalid_run_and_path_escape_are_refused(self):
        outside = self.repo / 'outside.json'
        outside.write_text('{}', encoding='utf-8')
        for ref in (str(outside), '../../outside'):
            with self.subTest(ref=ref), self.assertRaisesRegex(FileNotFoundError, 'fora de .henke/runs/'):
                report.render_run_report(self.repo, ref)
        self.run.write_text('{bad', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'JSON malformado'):
            report.render_run_report(self.repo, 'sample')
        self.run.write_text('[]', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'raiz não é um objeto'):
            report.render_run_report(self.repo, 'sample')

    def test_declared_verified_without_custody_is_not_reported_as_verified(self):
        self.write_run({'version': 1, 'run_id': 'sample', 'mode': 'EXECUTAR',
                        'outcome': 'verified', 'mandatory_gates': ['g'],
                        'gates': {'g': {'exit_code': 0}}})
        text = report.render_run_report(self.repo, 'sample')
        self.assertNotIn('**Outcome:** `verified`', text)
        self.assertIn('Outcome declarado no arquivo', text)
        self.assertIn('STATE-DERIVED-CONFLICT', text)

    def test_cli_returns_two_for_missing_run_and_zero_for_rendered_report(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(report.main(['absent', '--repo', str(self.repo)]), 2)
        self.assertIn('ERRO:', err.getvalue())
        self.write_run({})
        out = io.StringIO()
        with mock.patch.object(report, '_derive_outcome', return_value=('failed', [], 'derivado')), \
             contextlib.redirect_stdout(out):
            self.assertEqual(report.main(['sample', '--repo', str(self.repo)]), 0)
        self.assertIn('# Relatório da Run', out.getvalue())


if __name__ == '__main__':
    unittest.main()
