#!/usr/bin/env python3
"""Suíte dedicada de regressões e garantias da Hotfix 5.1.0-rc.2.

Cobre explicitamente:
- Garantias 1–5 (preservação byte-a-byte v2, --allow-unanchored com autorização humana e
  não-certificação permanente, selo HMAC-SHA256 com custódia independente, compatibilidade
  legada sem vazamento cross-repo/cross-env, dívida histórica no --staged vs regressões).
- Correções P0, P1 e P2 declaradas em docs/designs/spec-hotfix-5-1-0-rc2.md.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from henke.rs_io import _config_dir  # noqa: F401
from henke.rs_custody import (
    _v2_seal_key_path,
    _v2_seal_path,
    is_exec_tip_unanchored,
    load_anchor_sidecar,
    load_exec_tip,
    load_v2_seal,
    record_exec_tip,
    remove_v2_seal,
    write_anchor_sidecar,
)
from henke.rs_git import (
    _has_rename_source,
    _is_dirty_header,
    _iter_dirty_paths,
    _tracked_dirty_snapshot,
)
from henke import rs_mutations as _rs_mutations_preload  # noqa: F401
from henke import rs_verify as _rs_verify_preload  # noqa: F401
from henke.run_state import init_run
from henke import cli_check, gate_registry, henke_gates
from henke.audit_ledger import inspect_exec_log_for_v2_seal, verify_exec_log, verify_log_chain
from henke.event_store import load_tip as load_event_tip
from henke.henke_cli import main as cli_main
from henke.install_hook import install_hook
from henke.winpath import resolve_filesystem_path


def _git(repo: Path, *args: str) -> str:
    env = dict(os.environ)
    env["GIT_AUTHOR_NAME"] = "Henke Test"
    env["GIT_AUTHOR_EMAIL"] = "henke@example.test"
    env["GIT_COMMITTER_NAME"] = "Henke Test"
    env["GIT_COMMITTER_EMAIL"] = "henke@example.test"
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=30,
    )
    if res.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} falhou: {res.stdout}\n{res.stderr}")
    return (res.stdout or "").strip()


def _init_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "henke@example.test")
    _git(repo, "config", "user.name", "Henke Test")
    (repo / "src").mkdir(parents=True, exist_ok=True)
    (repo / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "README.md").write_text("# Demo Repo\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    return _git(repo, "rev-parse", "HEAD")


def _build_pipe_v2_history(repo: Path, state_root: Path, count: int = 3) -> tuple[Path, Path, str, bytes]:
    """Cria histórico real no schema pipe_v2 pré-5.1.0 + LEDGER.json pareado."""
    state_root.mkdir(parents=True, exist_ok=True)
    tests_d = repo / "tests"
    tests_d.mkdir(parents=True, exist_ok=True)
    test_f = tests_d / "test_hist.py"
    if not test_f.exists():
        test_f.write_text(
            "import unittest\nclass HTest(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(1 + 1, 2)\n",
            encoding="utf-8",
        )
    log_p = state_root / "exec_log.jsonl"
    ledger_p = state_root / "LEDGER.json"
    prev_hash = "0" * 64
    lines: list[str] = []
    ledger_items: list[dict] = []
    cwd_s = str(resolve_filesystem_path(repo))
    exe_s = str(Path(sys.executable).resolve())
    for idx in range(count):
        argv = [exe_s, "-m", "unittest", "tests/test_hist.py"]
        stdout_txt = f"Ran 1 test in 0.00{idx}s\n\nOK\n"
        out_sha = hashlib.sha256(stdout_txt.encode("utf-8")).hexdigest()
        snap = hashlib.sha256(
            json.dumps(
                {"argv_resolvido": argv, "cwd": cwd_s, "executavel_resolvido": exe_s},
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()
        cmd_s = f"python -m unittest tests/test_hist.py"
        reason_s = "unittest"
        ehash = hashlib.sha256(
            f"{prev_hash}|{cmd_s}|0|1|1|{out_sha}|{reason_s}".encode("utf-8")
        ).hexdigest()
        rec: dict = {
            "cmd": cmd_s,
            "exit": 0,
            "testes_descobertos": 1,
            "testes_passados": 1,
            "stdout_sha256": out_sha,
            "evidence_reason": reason_s,
            "cwd": cwd_s,
            "argv_resolvido": argv,
            "executavel_resolvido": exe_s,
            "snapshot": snap,
            "prev_hash": prev_hash,
            "entry_hash": ehash,
        }
        prev_hash = ehash
        lines.append(json.dumps(rec, ensure_ascii=False))
        if idx == count - 1:
            ledger_items = [{
                "cmd": cmd_s,
                "exit": 0,
                "testes_descobertos": 1,
                "testes_passados": 1,
                "stdout_sha256": out_sha,
                "entry_hash": ehash,
            }]
    raw_bytes = ("\n".join(lines) + "\n").encode("utf-8")
    log_p.write_bytes(raw_bytes)
    ledger_p.write_text(json.dumps(ledger_items, indent=2), encoding="utf-8")
    return log_p, ledger_p, prev_hash, raw_bytes


class TestHotfix510Rc2(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.repo = self.base / "repo"
        self.appdata = self.base / "sbx" / "appdata"
        self.secrets = self.base / "sbx" / "secrets"
        self.cache = self.base / "sbx" / "cache"
        for d in (self.appdata, self.secrets, self.cache):
            d.mkdir(parents=True, exist_ok=True)
        env = {
            "APPDATA": str(self.appdata),
            "LOCALAPPDATA": str(self.appdata),
            "XDG_CONFIG_HOME": str(self.appdata),
            "HENKE_CONFIG_DIR": str(self.appdata / "henke"),
            "HENKE_SECRET_DIR": str(self.secrets),
            "HENKE_CACHE_DIR": str(self.cache),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.env_patch = mock.patch.dict(os.environ, env)
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        os.environ.pop("HENKE_STATE_DIR", None)
        os.environ.pop("HENKE_MODE", None)

    def _run_cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli_main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def test_01_v2_hmac_seal_custody_tampering_replacement_replay_cross_repo_and_rollback(self) -> None:
        _init_repo(self.repo)
        state_dir = self.repo / ".henke"
        log_p, ledger_p, tip, original_bytes = _build_pipe_v2_history(self.repo, state_dir, count=4)
        record_exec_tip(self.repo, tip, state_root=state_dir)

        rc_m, out_m, err_m = self._run_cli(
            "ledger", "migrate-v2", "--repo", str(self.repo), "--reason", "homologacao historico real"
        )
        self.assertEqual(rc_m, 0, out_m + err_m)
        payload = json.loads(out_m)
        self.assertTrue(payload["migrated"])
        self.assertTrue(payload["certified"])
        self.assertEqual(payload["provenance"], "anchored_exec_tip")
        # Garantia 1: exec_log historico preservado byte-a-byte.
        self.assertEqual(log_p.read_bytes(), original_bytes)

        # Verificação criptográfica e cadeia contínua passam após migração.
        seal = load_v2_seal(self.repo, state_root=state_dir)
        self.assertIsNotNone(seal)
        self.assertTrue(seal["certified"])
        items = json.loads(ledger_p.read_text(encoding="utf-8"))
        self.assertEqual(verify_exec_log(items, log_p, repo_root=self.repo, state_root=state_dir), [])

        # Forward compat: novo `henke exec` encadeia após prefixo v2 e passa sem marcar origem unanchored.
        rc_ex, out_ex, err_ex = self._run_cli(
            "exec", "--repo", str(self.repo), "--", sys.executable, "-c", "print('forward-v3')"
        )
        self.assertEqual(rc_ex, 0, out_ex + err_ex)
        self.assertFalse(is_exec_tip_unanchored(self.repo, state_root=state_dir))
        self.assertTrue(log_p.read_bytes().startswith(original_bytes))
        items_after = json.loads(ledger_p.read_text(encoding="utf-8"))
        self.assertEqual(verify_exec_log(items_after, log_p, repo_root=self.repo, state_root=state_dir), [])

        # Estado externo limpo também grava exec_tip sem tain unanchored
        ext_exec_sd = self.base / "ext_exec_state"
        rc_ext_ex, out_ext_ex, err_ext_ex = self._run_cli(
            "exec", "--repo", str(self.repo),
            "--exec-log", str(ext_exec_sd / "exec_log.jsonl"),
            "--ledger", str(ext_exec_sd / "LEDGER.json"),
            "--", sys.executable, "-c", "print('clean-ext')",
        )
        self.assertEqual(rc_ext_ex, 0, out_ext_ex + err_ext_ex)
        self.assertFalse(is_exec_tip_unanchored(self.repo, state_root=ext_exec_sd))

        # Rollback remove selo e restaura exatamente o prefixo histórico se reverter append, ou remove só selo.
        seal_p = _v2_seal_path(resolve_filesystem_path(self.repo), resolve_filesystem_path(state_dir))
        key_p = _v2_seal_key_path(resolve_filesystem_path(self.repo), resolve_filesystem_path(state_dir))
        self.assertTrue(seal_p.is_file())
        self.assertTrue(key_p.is_file())

        # Garantia 3 — ataques sobre selo HMAC-SHA256:
        saved_seal = seal_p.read_bytes()
        saved_log = log_p.read_bytes()
        saved_key = key_p.read_bytes()

        # (a) Adulteração 1 byte no prefixo histórico selado
        tampered_line0 = json.loads(saved_log.splitlines()[0].decode("utf-8"))
        tampered_line0["evidence_reason"] = "adulterado"
        lines_mod = saved_log.splitlines()
        lines_mod[0] = json.dumps(tampered_line0, ensure_ascii=False).encode("utf-8")
        log_p.write_bytes(b"\n".join(lines_mod) + b"\n")
        errs_tamper_log, _ = verify_log_chain(log_p, repo_root=self.repo, state_root=state_dir)
        self.assertTrue(errs_tamper_log)
        log_p.write_bytes(saved_log)

        # (b) Adulteração do selo JSON (provenance/hmac/sealed_lines)
        bad_seal = json.loads(saved_seal.decode("utf-8"))
        bad_seal["reason"] = "adulterado"
        seal_p.write_bytes(json.dumps(bad_seal).encode("utf-8"))
        self.assertIsNone(load_v2_seal(self.repo, state_root=state_dir))
        errs_bad_seal, _ = verify_log_chain(log_p, repo_root=self.repo, state_root=state_dir)
        self.assertTrue(errs_bad_seal)
        seal_p.write_bytes(saved_seal)

        # (c) Truncamento do prefixo selado (replay parcial)
        partial_lines = saved_log.splitlines()[:2]
        log_p.write_bytes(b"\n".join(partial_lines) + b"\n")
        errs_trunc, _ = verify_log_chain(log_p, repo_root=self.repo, state_root=state_dir)
        self.assertTrue(errs_trunc)
        log_p.write_bytes(saved_log)

        # (d) Remoção/troca da chave secreta independente -> falha HMAC
        key_p.write_bytes(b"0" * 64 + b"\n")
        self.assertIsNone(load_v2_seal(self.repo, state_root=state_dir))
        key_p.unlink()
        self.assertIsNone(load_v2_seal(self.repo, state_root=state_dir))
        key_p.write_bytes(saved_key)

        # (e) Reuso cruzado em outro repositório ou state_dir diferente -> recusado
        other_repo = self.base / "repo_clone"
        _init_repo(other_repo)
        other_state = other_repo / ".henke"
        _build_pipe_v2_history(other_repo, other_state, count=2)
        other_seal_p = _v2_seal_path(resolve_filesystem_path(other_repo), resolve_filesystem_path(other_state))
        other_seal_p.parent.mkdir(parents=True, exist_ok=True)
        other_seal_p.write_bytes(saved_seal)
        self.assertIsNone(load_v2_seal(other_repo, state_root=other_state))
        self.assertIsNone(load_v2_seal(self.repo, state_root=self.base / "alt_state"))

        # Rollback restaura ausência do selo sem alterar bytes do exec_log
        log_p.write_bytes(original_bytes)
        rc_rb, out_rb, err_rb = self._run_cli(
            "ledger", "rollback-v2", "--repo", str(self.repo), "--reason", "teste rollback seguro"
        )
        self.assertEqual(rc_rb, 0, out_rb + err_rb)
        self.assertTrue(json.loads(out_rb)["rolled_back"])
        self.assertEqual(log_p.read_bytes(), original_bytes)
        self.assertIsNone(load_v2_seal(self.repo, state_root=state_dir))
        self.assertFalse(remove_v2_seal(self.repo, state_root=state_dir))

    def test_02_allow_unanchored_requires_human_auth_and_remains_permanently_unverified(self) -> None:
        _init_repo(self.repo)
        state_dir = self.repo / ".henke"
        log_p, ledger_p, _tip, _orig = _build_pipe_v2_history(self.repo, state_dir, count=2)

        # 1. Sem --allow-unanchored recusa exit 2
        rc0, _, err0 = self._run_cli("ledger", "migrate-v2", "--repo", str(self.repo), "--reason", "motivo suficientemente longo")
        self.assertEqual(rc0, 2, err0)

        # 2. Autorização humana incompleta recusa exit 2 (sem --human-approved, --approver vazio, --reason curto, sem --yes)
        for bad_args in (
            ["--allow-unanchored", "--approver", "erick", "--reason", "motivo longo ok", "--yes"],
            ["--allow-unanchored", "--human-approved", "--approver", "", "--reason", "motivo longo ok", "--yes"],
            ["--allow-unanchored", "--human-approved", "--approver", "erick", "--reason", "curto", "--yes"],
            ["--allow-unanchored", "--human-approved", "--approver", "erick", "--reason", "motivo longo ok"],
        ):
            rc_b, _, _ = self._run_cli("ledger", "migrate-v2", "--repo", str(self.repo), *bad_args)
            self.assertEqual(rc_b, 2, f"Deveria recusar {bad_args}")
            self.assertIsNone(load_v2_seal(self.repo, state_root=state_dir))

        # 3. Com autorização completa, grava exceção NÃO VERIFICADA
        rc_ok, out_ok, err_ok = self._run_cli(
            "ledger", "migrate-v2",
            "--repo", str(self.repo),
            "--allow-unanchored",
            "--human-approved",
            "--approver", "erick",
            "--reason", "recuperacao sem ancora externa",
            "--yes",
        )
        self.assertEqual(rc_ok, 0, out_ok + err_ok)
        data = json.loads(out_ok)
        self.assertFalse(data["certified"])
        self.assertTrue(data["unverified"])
        self.assertEqual(data["provenance"], "unanchored_exception_unverified")

        # 4. verify_log_chain e audit_ledger falham certificação imediatamente após migração unanchored
        chain_errs, _ = verify_log_chain(log_p, repo_root=self.repo, state_root=state_dir)
        self.assertTrue(any("UNANCHORED-HISTORY-EXCEPTION" in e for e in chain_errs), chain_errs)
        items = json.loads(ledger_p.read_text(encoding="utf-8"))
        errs1 = verify_exec_log(items, log_p, repo_root=self.repo, state_root=state_dir)
        self.assertTrue(any("UNANCHORED-HISTORY-EXCEPTION" in e for e in errs1), errs1)
        aud_proc = subprocess.run(
            [sys.executable, "-B", "-Es", str(ROOT / "henke" / "audit_ledger.py"),
             "--ledger", str(ledger_p), "--require-exec-log"],
            cwd=str(self.repo), capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(aud_proc.returncode, 1, aud_proc.stdout + aud_proc.stderr)
        self.assertIn("UNANCHORED-HISTORY-EXCEPTION", aud_proc.stdout + aud_proc.stderr)

        # 5. Append K+1 com `henke exec` funciona e avisa, mas certificação PERMANECE falhando
        rc_ex, out_ex, err_ex = self._run_cli(
            "exec", "--repo", str(self.repo), "--", sys.executable, "-c", "print('k_plus_1')"
        )
        self.assertEqual(rc_ex, 0, out_ex + err_ex)
        self.assertIn("UNANCHORED-HISTORY-EXCEPTION", err_ex)
        items_k1 = json.loads(ledger_p.read_text(encoding="utf-8"))
        errs2 = verify_exec_log(items_k1, log_p, repo_root=self.repo, state_root=state_dir)
        self.assertTrue(any("UNANCHORED-HISTORY-EXCEPTION" in e for e in errs2), errs2)

        # 6. Mesmo inspect_exec_log_for_v2_seal confirma que histórico não é certificado
        insp = inspect_exec_log_for_v2_seal(log_p, repo_root=self.repo, state_root=state_dir)
        self.assertFalse(insp["errors"])

        # 7. Anti-lavagem (P0 Goldfish): após K+1 via henke exec, nem segundo migrate-v2 nem rollback-v2+migrate-v2
        # podem promover o histórico unanchored para anchored_exec_tip / certified=True.
        self.assertTrue(is_exec_tip_unanchored(self.repo, state_root=state_dir))
        rc_l1, out_l1, err_l1 = self._run_cli(
            "ledger", "migrate-v2", "--repo", str(self.repo), "--reason", "tentativa lavagem direta"
        )
        self.assertEqual(rc_l1, 1, out_l1 + err_l1)
        seal_after_l1 = load_v2_seal(self.repo, state_root=state_dir)
        self.assertIsNotNone(seal_after_l1)
        self.assertFalse(seal_after_l1["certified"])
        self.assertEqual(seal_after_l1["provenance"], "unanchored_exception_unverified")

        rc_rb_l, out_rb_l, err_rb_l = self._run_cli(
            "ledger", "rollback-v2", "--repo", str(self.repo), "--reason", "tentativa rollback pre-lavagem"
        )
        self.assertEqual(rc_rb_l, 0, out_rb_l + err_rb_l)
        rc_l2, out_l2, err_l2 = self._run_cli(
            "ledger", "migrate-v2", "--repo", str(self.repo), "--reason", "tentativa lavagem pos rollback"
        )
        self.assertEqual(rc_l2, 1, out_l2 + err_l2)
        self.assertIsNone(load_v2_seal(self.repo, state_root=state_dir))
        errs_after_rb = verify_exec_log(items_k1, log_p, repo_root=self.repo, state_root=state_dir)
        self.assertTrue(errs_after_rb)

        # Mesmo com --allow-unanchored explícito sobre K+1, continua NUNCA certificado
        rc_re_un, out_re_un, err_re_un = self._run_cli(
            "ledger", "migrate-v2",
            "--repo", str(self.repo),
            "--allow-unanchored",
            "--human-approved",
            "--approver", "erick",
            "--reason", "reselo explicito mantendo unanchored",
            "--yes",
        )
        self.assertEqual(rc_re_un, 0, out_re_un + err_re_un)
        self.assertFalse(json.loads(out_re_un)["certified"])
        self.assertEqual(json.loads(out_re_un)["provenance"], "unanchored_exception_unverified")
        errs_after_re_un = verify_exec_log(items_k1, log_p, repo_root=self.repo, state_root=state_dir)
        self.assertTrue(any("UNANCHORED-HISTORY-EXCEPTION" in e for e in errs_after_re_un), errs_after_re_un)

    def test_03_legacy_sidecar_drive_case_compatibility_and_isolation_guarantees(self) -> None:
        _init_repo(self.repo)
        default_sd = self.repo / ".henke"
        custom_sd = self.base / "isolated_state"
        repo_res = resolve_filesystem_path(self.repo)
        repo_s = str(repo_res)
        # Simula variante de case de drive Windows (E:\ vs e:\) pré-5.1.0 sem campo state_dir
        alt_case = (repo_s[0].lower() if repo_s[0].isupper() else repo_s[0].upper()) + repo_s[1:]
        alt_tag32 = hashlib.sha256(alt_case.encode("utf-8")).hexdigest()[:32]
        alt_tag12 = alt_tag32[:12]
        cfg_dir = self.appdata / "henke"

        # Anchor legado sob case alternativo (chave 12 hex)
        anc_dir = cfg_dir / "anchors"
        anc_dir.mkdir(parents=True, exist_ok=True)
        (anc_dir / f"{alt_tag12}-legrun.json").write_text(
            json.dumps({
                "run_id": "legrun",
                "repo": alt_case,
                "spec_path": "README.md",
                "spec_sha256": "a" * 64,
                "head_start": "deadbeef",
            }),
            encoding="utf-8",
        )
        # Exec tip legado sob case alternativo (chave 32 hex)
        tip_dir = cfg_dir / "exec-tips"
        tip_dir.mkdir(parents=True, exist_ok=True)
        leg_tip = "b" * 64
        (tip_dir / f"{alt_tag32}.json").write_text(
            json.dumps({"repo": alt_case, "tip": leg_tip}),
            encoding="utf-8",
        )
        # Event tip legado sob case alternativo (chave 32 hex)
        ev_dir = cfg_dir / "events-tips"
        ev_dir.mkdir(parents=True, exist_ok=True)
        leg_ev_tip = "c" * 64
        (ev_dir / f"{alt_tag32}.json").write_text(
            json.dumps({"repo": alt_case, "tip": leg_ev_tip}),
            encoding="utf-8",
        )

        # Layout padrão (.henke) lê todas as âncoras legadas
        loaded_anc = load_anchor_sidecar("legrun", repo_root=self.repo, state_root=default_sd)
        self.assertIsNotNone(loaded_anc)
        self.assertEqual(loaded_anc["spec_sha256"], "a" * 64)
        self.assertEqual(load_exec_tip(self.repo, state_root=default_sd), leg_tip)
        os.environ["HENKE_STATE_DIR"] = str(default_sd)
        try:
            self.assertEqual(load_event_tip(self.repo), leg_ev_tip)
        finally:
            os.environ.pop("HENKE_STATE_DIR", None)

        # Bare {safe}.json NUNCA é aceito quando repo_root é informado (anti-sequestro por run_id homônimo)
        (anc_dir / "homonimo.json").write_text(
            json.dumps({"run_id": "homonimo", "spec_path": "README.md", "spec_sha256": "d" * 64}),
            encoding="utf-8",
        )
        self.assertIsNone(load_anchor_sidecar("homonimo", repo_root=self.repo, state_root=default_sd))

        # State_dir externo não-padrão NÃO reutiliza âncora legada pré-5.1.0 sem state_dir correspondente
        self.assertIsNone(load_anchor_sidecar("legrun", repo_root=self.repo, state_root=custom_sd))
        self.assertIsNone(load_exec_tip(self.repo, state_root=custom_sd))
        os.environ["HENKE_STATE_DIR"] = str(custom_sd)
        try:
            self.assertIsNone(load_event_tip(self.repo))
        finally:
            os.environ.pop("HENKE_STATE_DIR", None)

        # Clone/repositório diferente NÃO reutiliza âncora legada nem com state_dir default
        clone_repo = self.base / "clone_repo"
        _init_repo(clone_repo)
        self.assertIsNone(load_anchor_sidecar("legrun", repo_root=clone_repo, state_root=clone_repo / ".henke"))
        self.assertIsNone(load_exec_tip(clone_repo, state_root=clone_repo / ".henke"))

        # P1 Goldfish: _resolve_spec_anchor recupera âncora quando .henke/runs/<id>.json foi apagado
        # tanto para sidecar legado (tag12 hex, sem SHA-256 duplo) quanto para sidecar composto 5.1.0+
        (self.repo / "docs" / "designs").mkdir(parents=True, exist_ok=True)
        (self.repo / "docs" / "designs" / "deleted_run_spec.md").write_text("# Spec\n", encoding="utf-8")
        leg_sha, leg_head = cli_check._resolve_spec_anchor(self.repo, "README.md")
        self.assertEqual((leg_sha, leg_head), ("a" * 64, "deadbeef"))
        write_anchor_sidecar(
            "delcomp", "docs/designs/deleted_run_spec.md", "e" * 64, "cafebabe",
            repo_root=self.repo, state_root=default_sd,
        )
        comp_sha, comp_head = cli_check._resolve_spec_anchor(self.repo, "docs/designs/deleted_run_spec.md")
        self.assertEqual((comp_sha, comp_head), ("e" * 64, "cafebabe"))
        self.assertEqual(cli_check._resolve_spec_anchor(clone_repo, "README.md")[1], "HEAD")

    def test_04_staged_debt_comparison_vs_new_duplication_hunk_aggravation_and_env(self) -> None:
        _init_repo(self.repo)
        debt_py = self.repo / "src" / "legacy.py"
        debt_py.write_text(
            "import subprocess\n"
            "subprocess.run(['echo', 'old'], shell=True)\n"
            "def safe_value():\n"
            "    return 1\n",
            encoding="utf-8",
        )
        untouched_bad = self.repo / "src" / "other_debt.py"
        untouched_bad.write_text("import subprocess\nsubprocess.run('ls', shell=True)\n", encoding="utf-8")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-qm", "base with debt")

        # Non-staged full check CONTINUA repo-wide e falhando sobre a dívida histórica!
        full_rc, full_out, _ = self._run_cli("check", "--repo", str(self.repo), "--no-cache")
        self.assertEqual(full_rc, 1, full_out)
        self.assertIn("SHELL-INJECTION", full_out)

        # (a) Commit só de documentação quando outro arquivo tem dívida -> passa via staged_integrity + n/a nos scanners!
        (self.repo / "README.md").write_text("# Updated Docs\n", encoding="utf-8")
        _git(self.repo, "add", "README.md")
        doc_rc, doc_out, doc_err = self._run_cli("check", "--repo", str(self.repo), "--staged")
        self.assertEqual(doc_rc, 0, doc_out + doc_err)
        self.assertIn("[PASS] staged_integrity (exit 0)", doc_out)
        _git(self.repo, "reset", "--quiet", "HEAD", "README.md")
        _git(self.repo, "checkout", "--", "README.md")

        # (b) Alterar somente parte limpa de src/legacy.py mantendo dívida antiga intocada -> [HISTORICAL-DEBT], exit 0
        debt_py.write_text(
            "import subprocess\n"
            "subprocess.run(['echo', 'old'], shell=True)\n"
            "def safe_value():\n"
            "    return 2\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", "src/legacy.py")
        clean_mod_rc, clean_mod_out, clean_mod_err = self._run_cli("check", "--repo", str(self.repo), "--staged")
        self.assertEqual(clean_mod_rc, 0, clean_mod_out + clean_mod_err)
        self.assertIn("[HISTORICAL-DEBT]", clean_mod_out)

        # (c) Duplicação idêntica no hunk de arquivo modificado (ou remoção linha inofensiva + adição de dívida idêntica) -> exit 1!
        debt_py.write_text(
            "import subprocess\n"
            "subprocess.run(['echo', 'old'], shell=True)\n"
            "def safe_value():\n"
            "    subprocess.run(['echo', 'old'], shell=True)\n"
            "    return 2\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", "src/legacy.py")
        dup_rc, dup_out, dup_err = self._run_cli("check", "--repo", str(self.repo), "--staged")
        self.assertEqual(dup_rc, 1, dup_out + dup_err)
        self.assertNotIn("[HISTORICAL-DEBT]", dup_out)

        # Restaura legacy.py limpo
        _git(self.repo, "reset", "--quiet", "HEAD", "src/legacy.py")
        _git(self.repo, "checkout", "--", "src/legacy.py")

        # (d) Commit com .env no índice continua bloqueado globalmente pelo staged_integrity!
        (self.repo / ".env").write_text("API_SECRET=123456\n", encoding="utf-8")
        (self.repo / "README.md").write_text("# Doc + secret\n", encoding="utf-8")
        _git(self.repo, "add", ".env", "README.md")
        env_rc, env_out, env_err = self._run_cli("check", "--repo", str(self.repo), "--staged")
        self.assertEqual(env_rc, 1, env_out + env_err)
        self.assertIn("ENV-COMMITTED", env_out)

    def test_07_staged_multiline_call_swapped_sr_only_and_jsts_space_test_names(self) -> None:
        _init_repo(self.repo)
        multi_py = self.repo / "src" / "multi.py"
        multi_py.write_text(
            "import subprocess\n"
            "subprocess.run(\n"
            "    'echo ok',\n"
            "    shell=True,\n"
            ")\n",
            encoding="utf-8",
        )
        vue_p = self.repo / "src" / "Panel.vue"
        vue_p.write_text(
            "<template><div>\n"
            "  <button type=\"button\"><span class=\"sr-only\">Save</span><span>Save</span></button>\n"
            "  <button type=\"button\">\n"
            "    <span class=\"sr-only\">Save</span>\n"
            "    <span>Edit</span>\n"
            "  </button>\n"
            "</div></template>\n",
            encoding="utf-8",
        )
        js_test = self.repo / "tests" / "sample.test.js"
        js_test.parent.mkdir(parents=True, exist_ok=True)
        js_test.write_text(
            "test(\"untouched legacy space name\", () => {\n"
            "  const x = 1;\n"
            "});\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-qm", "base with multiline, vue and js debt")

        # (a) Editar argumento interno de chamada multilinha ('echo ok' -> 'rm -rf /') sem tocar linha 2 -> exit 1!
        multi_py.write_text(
            "import subprocess\n"
            "subprocess.run(\n"
            "    'rm -rf /',\n"
            "    shell=True,\n"
            ")\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", "src/multi.py")
        m_rc, m_out, m_err = self._run_cli("check", "--repo", str(self.repo), "--staged")
        self.assertEqual(m_rc, 1, m_out + m_err)
        self.assertNotIn("[HISTORICAL-DEBT]", m_out)
        _git(self.repo, "reset", "--quiet", "HEAD", "src/multi.py")
        _git(self.repo, "checkout", "--", "src/multi.py")

        # (b) Consertar botão 1 e quebrar botão 2 editando apenas <span>Edit</span> -> <span>Save</span> -> exit 1!
        vue_p.write_text(
            "<template><div>\n"
            "  <button type=\"button\"><span class=\"sr-only\">Save</span><span>Other</span></button>\n"
            "  <button type=\"button\">\n"
            "    <span class=\"sr-only\">Save</span>\n"
            "    <span>Save</span>\n"
            "  </button>\n"
            "</div></template>\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", "src/Panel.vue")
        v_rc, v_out, v_err = self._run_cli("check", "--repo", str(self.repo), "--staged")
        self.assertEqual(v_rc, 1, v_out + v_err)

        # (c) Comentário inofensivo ao final de Panel.vue preservando botão 1 intacto -> [HISTORICAL-DEBT], exit 0!
        _git(self.repo, "reset", "--quiet", "HEAD", "src/Panel.vue")
        _git(self.repo, "checkout", "--", "src/Panel.vue")
        vue_p.write_text(
            vue_p.read_text(encoding="utf-8") + "<!-- benign comment -->\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", "src/Panel.vue")
        vc_rc, vc_out, vc_err = self._run_cli("check", "--repo", str(self.repo), "--staged")
        self.assertEqual(vc_rc, 0, vc_out + vc_err)
        self.assertIn("[HISTORICAL-DEBT]", vc_out)
        _git(self.repo, "reset", "--quiet", "HEAD", "src/Panel.vue")
        _git(self.repo, "checkout", "--", "src/Panel.vue")

        # (d) Teste JS/TS com espaços simples no nome mantido intacto enquanto novo teste válido é adicionado -> exit 0!
        js_test.write_text(
            js_test.read_text(encoding="utf-8")
            + "test(\"valid newly added assertion\", () => {\n  expect(2).toBe(2);\n});\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", "tests/sample.test.js")
        j_rc, j_out, j_err = self._run_cli("check", "--repo", str(self.repo), "--staged")
        self.assertEqual(j_rc, 0, j_out + j_err)
        self.assertIn("[HISTORICAL-DEBT]", j_out)

    def test_05_gate_registry_tornado_baseline_warning_hazard_na_and_custom_state_dir(self) -> None:
        _init_repo(self.repo)
        # Matrix parity: 17 gates particionados + tornado sem repo posicional + ui-craft nos modos
        self.assertEqual(len(gate_registry.GATES), 17)
        self.assertFalse(gate_registry.GATES["tornado"].takes_repo_positional)
        self.assertIn("ui-craft", gate_registry.MODE_GATE_KEYS["ANALISAR"])
        self.assertIn("ui-craft", gate_registry.MODE_GATE_KEYS["EXECUTAR"])
        self.assertIn("ui-craft", gate_registry.MODE_GATE_KEYS["EXECUTAR_COMPOUND"])
        union_keys = set(gate_registry.AUXILIARY_GATE_KEYS)
        for keys in gate_registry.MODE_GATE_KEYS.values():
            union_keys.update(keys)
        self.assertEqual(union_keys, set(gate_registry.GATES))

        # tornado sem positional repo via _cmd_gate funciona (--order sem injetar repo_root)
        t_tsv = self.base / "tornado_sample.tsv"
        t_tsv.write_text(
            "c1\t2\nc2\t2\nc3\t2\nc4\t2\nc5\t2\nc6\t2\n",
            encoding="utf-8",
        )
        t_rc = cli_check._cmd_gate(
            "tornado",
            ["--order", "oldest-first", "--window", "3", "--baseline", "3", str(t_tsv), "--no-cache"],
            repo_root=self.repo,
        )
        self.assertEqual(t_rc, 0)

        # hazard_scan --na-on-empty -> exit 3 em dir vazio, exit 2 por padrão
        empty_dir = self.base / "empty_scan"
        empty_dir.mkdir()
        h_def = subprocess.run(
            [sys.executable, "-Es", str(ROOT / "henke" / "metricas" / "hazard_scan.py"), str(empty_dir)],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(h_def.returncode, 2)
        h_na = subprocess.run(
            [sys.executable, "-Es", str(ROOT / "henke" / "metricas" / "hazard_scan.py"), str(empty_dir), "--na-on-empty"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(h_na.returncode, 3)

        # install_hook emite aviso quando .henke/gate-baseline.json pré-existe
        (self.repo / ".henke").mkdir(exist_ok=True)
        (self.repo / ".henke" / "gate-baseline.json").write_text("{}", encoding="utf-8")
        ok_hook, hook_msg = install_hook(self.repo)
        self.assertTrue(ok_hook)
        self.assertIn("AVISO", hook_msg)
        self.assertIn("gate-baseline.json", hook_msg)
        (self.repo / ".henke" / "gate-baseline.json").unlink()

        # Custom HENKE_STATE_DIR com check --record-run e henke_gates.run_gates não escreve evidência no repo
        ext_state = self.base / "ext_state"
        prev_sd = os.environ.get("HENKE_STATE_DIR")
        os.environ["HENKE_STATE_DIR"] = str(ext_state)
        try:
            spec = self.repo / "docs" / "designs" / "rc2.md"
            spec.parent.mkdir(parents=True, exist_ok=True)
            spec.write_text("# Spec\n\n## 4. Escopo Declarado\n\n- `src/app.py`\n", encoding="utf-8")
            _git(self.repo, "add", "docs/designs/rc2.md")
            _git(self.repo, "commit", "-qm", "add spec")
            rp = init_run(
                self.repo, "rc2-ext", mode="EXECUTAR",
                spec_path="docs/designs/rc2.md", mandatory_gates=["hazard_scan"],
            )
            self.assertEqual(rp.parent.parent.resolve(), ext_state.resolve())
            g_res = henke_gates.run_gates(self.repo, ["hazard"], run_id="rc2-ext", record=True)
            self.assertTrue(g_res["all_green"], g_res)
            self.assertEqual(g_res["verdicts"][0]["exit"], 0, g_res)
            self.assertTrue((ext_state / "evidence" / "rc2-ext").is_dir())
            self.assertFalse((self.repo / ".henke" / "evidence" / "rc2-ext").exists())
            rec_rc, rec_out, rec_err = self._run_cli(
                "check", "--repo", str(self.repo), "--state-dir", str(ext_state),
                "--record-run", "rc2-ext",
            )
            self.assertEqual(rec_rc, 0, rec_out + rec_err)
        finally:
            if prev_sd is None:
                os.environ.pop("HENKE_STATE_DIR", None)
            else:
                os.environ["HENKE_STATE_DIR"] = prev_sd

    def test_06_tracked_dirty_snapshot_modified_deleted_renamed_and_headers(self) -> None:
        _init_repo(self.repo)
        (self.repo / "src" / "extra.py").write_text("X = 10\n", encoding="utf-8")
        _git(self.repo, "add", "src/extra.py")
        _git(self.repo, "commit", "-qm", "add extra")

        # Limpo -> snapshot vazio
        self.assertEqual(_tracked_dirty_snapshot(self.repo), {})
        # Repo inexistente -> fail-safe {}
        self.assertEqual(_tracked_dirty_snapshot(self.base / "nao_existe"), {})

        # Modifica um arquivo, deleta outro e renomeia em stage
        (self.repo / "src" / "app.py").write_bytes(b"VALUE = 999\n")
        (self.repo / "README.md").unlink()
        (self.repo / "src" / "extra_mv.py").write_bytes(b"X = 10\n")
        _git(self.repo, "rm", "--quiet", "src/extra.py")
        _git(self.repo, "add", "src/extra_mv.py")

        snap = _tracked_dirty_snapshot(self.repo)
        self.assertEqual(snap["src/app.py"], hashlib.sha256(b"VALUE = 999\n").hexdigest())
        self.assertEqual(snap["README.md"], "DELETED")
        self.assertEqual(snap["src/extra.py"], "DELETED")
        self.assertEqual(snap["src/extra_mv.py"], hashlib.sha256(b"X = 10\n").hexdigest())

        # Helpers de cabeçalho e stream -z
        self.assertTrue(_is_dirty_header(" M a.py"))
        self.assertFalse(_is_dirty_header("bad"))
        self.assertFalse(_is_dirty_header("!!xx"))
        self.assertTrue(_has_rename_source("R  "))
        self.assertFalse(_has_rename_source(" M "))
        self.assertEqual(list(_iter_dirty_paths("R  new.py\x00old.py\x00 M a.py\x00")), ["new.py", "old.py", "a.py"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
