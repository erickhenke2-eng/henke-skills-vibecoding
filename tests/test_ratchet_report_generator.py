"""Behavioral proofs for HTML report inputs, provenance and atomic output."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from henke import report_generator as report


class TestReportBoundaries(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.repo = base / "repo"
        self.repo.mkdir()
        prof = base / "profile"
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
        self.state = self.repo / ".henke"
        self.state.mkdir()

    def ledger(self, value):
        (self.state / "LEDGER.json").write_text(json.dumps(value), encoding="utf-8")

    def test_complete_html_bytes_match_pre_refactor_baseline(self):
        repo = self.repo / "golden-project"
        state = repo / ".henke"
        state.mkdir(parents=True)
        ledger = {"audit_date": "2026-01-02 03:04:05 UTC", "verdict": "failed",
                  "gates_passed": 2, "gates_failed": 1, "stacks": ["Python", "<stack>"],
                  "plain_summary": "<summary>",
                  "findings": [{"severity": "high", "message": "<unsafe>", "file": "src/a.py"}]}
        (state / "LEDGER.json").write_text(json.dumps(ledger), encoding="utf-8")
        classification = SimpleNamespace(detected_stacks=[SimpleNamespace(name="Python")])
        with mock.patch("henke.state_paths.state_dir", return_value=state), \
             mock.patch("henke.mission_classifier.classify_repository", return_value=classification):
            content = report.generate_report(repo).read_bytes()
        expected = ("abada5d01e3fed07812dab5977cf85e2d72dfb79148c15d8d15e6641de08481a"
                    if os.linesep == "\r\n" else
                    "81e92b4297a3ef3cec5b25e650e0d2b4b083c2162eaa06fe8a43fcbc68d6c33f")
        self.assertEqual(hashlib.sha256(content).hexdigest(), expected)

    def test_list_ledger_preserves_missing_exit_and_failure_distinctions(self):
        self.ledger([{}, {"exit": 0}, {"exit": 0, "passed": False}, {"exit": 2}, "ignored"])
        content = report.generate_report(self.repo).read_text(encoding="utf-8")
        self.assertIn('badge-danger">REPROVADO</span>', content)
        self.assertIn('1</div>\n        <div class="card-label">Portões Aprovados', content)
        self.assertIn('2</div>\n        <div class="card-label">Portões Reprovados', content)
        self.assertIn('Detalhes dos Portões e Achados (2)', content)

    def test_unknown_verdict_and_non_dict_finding_are_escaped(self):
        self.ledger({"verdict": "<unknown>", "findings": ["<failure>"], "stacks": ["<stack>", "<stack>"]})
        content = report.generate_report(self.repo).read_text(encoding="utf-8")
        self.assertIn('badge-danger">REPROVADO</span>', content)
        self.assertIn('&lt;failure&gt;', content)
        self.assertNotIn('<failure>', content)
        self.assertEqual(content.count('class="stack-tag">&lt;stack&gt;'), 1)
        self.ledger({"verdict": "<unknown>"})
        content = report.generate_report(self.repo).read_text(encoding="utf-8")
        self.assertIn('badge-warning">&lt;unknown&gt;</span>', content)

    def test_external_runs_take_precedence_and_attachments_are_excluded(self):
        external = self.repo / "external"
        local = self.state / "runs"
        for directory in (external / "runs", local):
            directory.mkdir(parents=True)
        (external / "runs" / "shared.json").write_text(json.dumps({"run_id": "shared", "mode": "EXTERNAL"}), encoding="utf-8")
        (local / "shared.json").write_text(json.dumps({"run_id": "shared", "mode": "LOCAL"}), encoding="utf-8")
        (local / "attachment.envelope.json").write_text(json.dumps({"run_id": "ATTACHMENT"}), encoding="utf-8")
        (local / "invalid.json").write_text("{", encoding="utf-8")
        (local / "scalar.json").write_text("[]", encoding="utf-8")
        with mock.patch("henke.state_paths.state_dir", return_value=external):
            content = report.generate_report(self.repo).read_text(encoding="utf-8")
        self.assertIn('Execuções Recentes (1)', content)
        self.assertIn('<td>EXTERNAL</td>', content)
        self.assertNotIn('<td>LOCAL</td>', content)
        self.assertNotIn('ATTACHMENT', content)

    def test_recent_runs_are_sorted_and_only_ten_rows_render(self):
        directory = self.state / "runs"
        directory.mkdir()
        for number in range(12):
            target = directory / f"{number}.json"
            target.write_text(json.dumps({"run_id": f"RUN_{number:02}", "status": "PENDING"}), encoding="utf-8")
            os.utime(target, (1000 + number, 1000 + number))
        content = report.generate_report(self.repo).read_text(encoding="utf-8")
        self.assertIn('Execuções Recentes (12)', content)
        self.assertLess(content.index('RUN_11'), content.index('RUN_10'))
        self.assertIn('RUN_02', content)
        self.assertNotIn('RUN_01', content)
        self.assertNotIn('RUN_00', content)

    def test_failed_replace_preserves_old_report_and_removes_temporary_file(self):
        target = self.repo / "report.html"
        target.write_bytes(b"old report")
        with mock.patch.object(report.os, "replace", side_effect=OSError("locked")):
            with self.assertRaisesRegex(OSError, "locked"):
                report.generate_report(self.repo, target)
        self.assertEqual(target.read_bytes(), b"old report")
        self.assertEqual(list(self.repo.glob("report.html.tmp.*")), [])

    def test_classifier_failure_is_reported_and_invalid_metrics_fail_cli(self):
        with mock.patch("henke.mission_classifier.classify_repository", side_effect=ValueError("invalid stack")), \
             contextlib.redirect_stderr(io.StringIO()) as error:
            content = report.generate_report(self.repo).read_text(encoding="utf-8")
        self.assertIn('invalid stack', error.getvalue())
        self.assertIn('Padrão Henke / Poliglota', content)
        self.ledger({"gates_passed": "not a number"})
        with contextlib.redirect_stderr(io.StringIO()) as error:
            result = report.main(["--repo", str(self.repo)])
        self.assertEqual(result, 1)
        self.assertIn('[ERRO] Falha ao gerar relatório:', error.getvalue())


if __name__ == "__main__":
    unittest.main()
