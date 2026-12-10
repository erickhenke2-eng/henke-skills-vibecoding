"""E2 §2.14.2 — vínculo de execução: os cinco campos de ``exec_log.jsonl``.

Cinco casos, um por campo: log válido nos outros quatro e divergente no
quinto. Todos devem resultar em ``GATE-EXEC-UNLINKED``.

Mais o caso de ausência: campo faltando é recusado, nunca aceito por omissão.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from henke.rs_mutations import _verify_exec_log_link, init_run, record_gate

SHA = hashlib.sha256(b"stdout-do-portao").hexdigest()
BASE = {
    "cmd": "python -m pytest -q",
    "exit": 0,
    "stdout_sha256": SHA,
    "run_id": "run-x",
    "gate": "hazard_scan",
}
KW = {
    "run_id": "run-x",
    "gate": "hazard_scan",
    "command": "python -m pytest -q",
    "exit_code": 0,
    "evidence_sha256": SHA,
}


def _write(state_root: Path, rec: dict) -> None:
    (state_root / "exec_log.jsonl").write_text(
        json.dumps(rec) + "\n", encoding="utf-8"
    )


class TestGateExecBinding(unittest.TestCase):
    def test_all_five_match_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sr = Path(td)
            _write(sr, dict(BASE))
            # Retorno None = aceito (o veredito é a exceção, ausente aqui).
            self.assertIsNone(_verify_exec_log_link(sr, 0, **KW))

    def test_run_id_divergent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sr = Path(td)
            rec = dict(BASE, run_id="outra-run")
            _write(sr, rec)
            with self.assertRaises(ValueError) as ctx:
                _verify_exec_log_link(sr, 0, **KW)
            self.assertIn("GATE-EXEC-UNLINKED", str(ctx.exception))
            self.assertIn("run_id", str(ctx.exception))

    def test_gate_divergent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sr = Path(td)
            _write(sr, dict(BASE, gate="assertless_scan"))
            with self.assertRaises(ValueError) as ctx:
                _verify_exec_log_link(sr, 0, **KW)
            self.assertIn("gate", str(ctx.exception))

    def test_command_divergent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sr = Path(td)
            _write(sr, dict(BASE, cmd="python -m pytest -q tests/outro"))
            with self.assertRaises(ValueError) as ctx:
                _verify_exec_log_link(sr, 0, **KW)
            self.assertIn("command", str(ctx.exception))

    def test_exit_code_divergent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sr = Path(td)
            _write(sr, dict(BASE, exit=1))
            with self.assertRaises(ValueError) as ctx:
                _verify_exec_log_link(sr, 0, **KW)
            self.assertIn("exit_code", str(ctx.exception))

    def test_stdout_sha256_divergent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sr = Path(td)
            _write(sr, dict(BASE, stdout_sha256="0" * 64))
            with self.assertRaises(ValueError) as ctx:
                _verify_exec_log_link(sr, 0, **KW)
            self.assertIn("stdout_sha256", str(ctx.exception))

    def test_absent_field_is_refused_not_defaulted(self) -> None:
        """Ausência nunca é aceita por omissão."""
        for field in ("run_id", "gate", "cmd", "exit", "stdout_sha256"):
            with self.subTest(field=field):
                with tempfile.TemporaryDirectory() as td:
                    sr = Path(td)
                    rec = {k: v for k, v in BASE.items() if k != field}
                    _write(sr, rec)
                    with self.assertRaises(ValueError) as ctx:
                        _verify_exec_log_link(sr, 0, **KW)
                    self.assertIn("GATE-EXEC-UNLINKED", str(ctx.exception))
                    self.assertIn("ausente", str(ctx.exception))

    def test_seq_out_of_range_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sr = Path(td)
            _write(sr, dict(BASE))
            for bad in (-1, 99):
                with self.subTest(seq=bad):
                    with self.assertRaises(ValueError) as ctx:
                        _verify_exec_log_link(sr, bad, **KW)
                    self.assertIn("GATE-EXEC-UNLINKED", str(ctx.exception))

    def test_missing_log_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError) as ctx:
                _verify_exec_log_link(Path(td), 0, **KW)
            self.assertIn("GATE-EXEC-UNLINKED", str(ctx.exception))

    def test_historical_record_without_linkage_is_refused(self) -> None:
        """Registro pré-E2 (sem run_id/gate) é recusado por record_gate.

        O log continua válido como log — só não serve como vínculo de portão.
        """
        with tempfile.TemporaryDirectory() as td:
            sr = Path(td)
            legacy = {
                "timestamp": "2026-11-01T00:00:00+00:00",
                "cmd": "python -m pytest -q",
                "exit": 0,
                "stdout_sha256": SHA,
                "prev_hash": "0" * 64,
            }
            _write(sr, legacy)
            with self.assertRaises(ValueError):
                _verify_exec_log_link(sr, 0, **KW)

    def test_command_normalization_tolerates_spacing(self) -> None:
        """Espaçamento extra não é divergência."""
        with tempfile.TemporaryDirectory() as td:
            sr = Path(td)
            _write(sr, dict(BASE, cmd="python   -m   pytest -q"))
            self.assertIsNone(_verify_exec_log_link(sr, 0, **KW))


class TestRecordGateLinkContract(unittest.TestCase):
    """§2.14.1 + §2.14.2 — o vínculo é obrigatório e o portão obrigatório
    nunca é aprovado por atestação manual."""

    def _repo(self, td: str, run_id: str, mandatory: list[str] | None = None):
        repo = Path(td) / "repo"
        repo.mkdir(parents=True, exist_ok=True)
        cfg = Path(td) / "cfg"
        cfg.mkdir(parents=True, exist_ok=True)
        env = mock.patch.dict(
            os.environ,
            {"HENKE_CONFIG_DIR": str(cfg), "HENKE_SECRET_DIR": str(cfg / "secrets")},
        )
        env.start()
        self.addCleanup(env.stop)
        run_path = init_run(repo, run_id, mode="EXECUTAR", mandatory_gates=mandatory)
        return repo, run_path

    def test_record_gate_without_seq_is_refused(self) -> None:
        """PoC C-01 causa 2: command inventado + evidência falsa é recusado."""
        with tempfile.TemporaryDirectory() as td:
            repo, run_path = self._repo(td, "run-forge")
            ev = repo / "ev.txt"
            ev.write_text("conteudo inventado\n", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                record_gate(
                    run_path, "hazard_scan", 0, "ok",
                    command="python henke/metricas/hazard_scan.py .",
                    evidence_file=ev,
                )
            self.assertIn("GATE-EXEC-UNLINKED", str(ctx.exception))

    def test_manual_true_for_mandatory_gate_is_refused(self) -> None:
        """§2.14.1: `manual=True` é proibido para portão obrigatório."""
        with tempfile.TemporaryDirectory() as td:
            _repo, run_path = self._repo(td, "run-manual", ["hazard_scan"])
            with self.assertRaises(ValueError) as ctx:
                record_gate(run_path, "hazard_scan", 0, "ok", manual=True)
            self.assertIn("GATE-MANUAL-NOT-EXECUTABLE", str(ctx.exception))

    def test_canonical_producer_link_is_accepted(self) -> None:
        """Caminho feliz: produtor canônico grava a linha, `record_gate` confere."""
        from henke.cli_exec import append_exec_log_entry

        with tempfile.TemporaryDirectory() as td:
            repo, run_path = self._repo(td, "run-link", ["hazard_scan"])
            ev_dir = repo / ".henke" / "evidence" / "run-link"
            ev_dir.mkdir(parents=True, exist_ok=True)
            ev = ev_dir / "hazard_scan.out"
            ev_bytes = b"OK: 0 findings\n"
            ev.write_bytes(ev_bytes)
            sha = hashlib.sha256(ev_bytes).hexdigest()
            seq, entry_hash, entry = append_exec_log_entry(
                repo,
                cmd="python hazard_scan.py",
                cmd_tokens=["python", "hazard_scan.py"],
                argv_resolvido=["python", "hazard_scan.py"],
                exit_code=0,
                stdout_sha256=sha,
                run_id="run-link",
                gate="hazard_scan",
                exec_log_path=repo / ".henke" / "exec_log.jsonl",
                ledger_path=repo / ".henke" / "LEDGER.json",
            )
            self.assertEqual(entry["run_id"], "run-link")
            self.assertEqual(entry["gate"], "hazard_scan")
            record_gate(
                run_path, "hazard_scan", 0, "ok",
                command="python hazard_scan.py", evidence_file=ev, exec_log_seq=seq,
            )
            data = json.loads(Path(run_path).read_text(encoding="utf-8"))
            gate = data["gates"]["hazard_scan"]
            self.assertEqual(gate["exec_log_seq"], seq)
            self.assertEqual(gate["evidence_sha256"], sha)
            self.assertEqual(gate["exit_code"], 0)
            self.assertNotIn("manual", gate)
            self.assertTrue(entry_hash)

    def test_wrong_seq_is_refused(self) -> None:
        """Seq que aponta para outra linha → GATE-EXEC-UNLINKED (fail-closed)."""
        from henke.cli_exec import append_exec_log_entry

        with tempfile.TemporaryDirectory() as td:
            repo, run_path = self._repo(td, "run-wrong")
            ev_dir = repo / ".henke" / "evidence" / "run-wrong"
            ev_dir.mkdir(parents=True, exist_ok=True)
            ev = ev_dir / "hazard_scan.out"
            ev_bytes = b"OK: 0 findings\n"
            ev.write_bytes(ev_bytes)
            sha = hashlib.sha256(ev_bytes).hexdigest()
            append_exec_log_entry(
                repo, cmd="outro comando", cmd_tokens=["outro"],
                argv_resolvido=["outro"], exit_code=0, stdout_sha256=sha,
                run_id="run-wrong", gate="outro_gate",
                exec_log_path=repo / ".henke" / "exec_log.jsonl",
                ledger_path=repo / ".henke" / "LEDGER.json",
            )
            with self.assertRaises(ValueError) as ctx:
                record_gate(
                    run_path, "hazard_scan", 0, "ok",
                    command="python hazard_scan.py", evidence_file=ev, exec_log_seq=0,
                )
            self.assertIn("GATE-EXEC-UNLINKED", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
