#!/usr/bin/env python3
"""Testes do núcleo de bootstrap/ack da Wave 9."""
from __future__ import annotations

from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from henke.agent_bootstrap import (  # noqa: E402
    ACK_REL,
    BEGIN,
    END,
    ENTRYPOINTS,
    ack_session,
    bootstrap_status,
    canonical_block,
    enforce_bootstrap,
    sync_agent_entrypoints,
    validate_ack,
    main as bootstrap_main,
    _parse_iso,
    _sha256_text,
)
from henke.install_hook import install_hook  # noqa: E402


class TempRepo:
    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "repo"
        self.path.mkdir()
        self.env = mock.patch.dict(os.environ, {
            "CI": "false",
            "GITHUB_ACTIONS": "false",
            "HENKE_AGENT": "",
            "HENKE_SECRET_DIR": str(Path(self.tmp.name) / "secrets"),
            "HENKE_CONFIG_DIR": str(Path(self.tmp.name) / "config"),
        })
        self.env.start()
        os.environ.pop("HENKE_STATE_DIR", None)
        subprocess.run(["git", "init", "-q"], cwd=self.path, check=True, capture_output=True)
        return self

    def __exit__(self, *exc):
        self.env.stop()
        self.tmp.cleanup()
        return False


class TestSyncAgents(unittest.TestCase):
    def test_syncs_seven_entrypoints_idempotently(self):
        with TempRepo() as tr:
            first = sync_agent_entrypoints(tr.path)
            self.assertTrue(first["ok"], first["errors"])
            self.assertEqual(len(first["files"]), 7)
            for rel in ENTRYPOINTS:
                text = (tr.path / rel).read_text(encoding="utf-8")
                self.assertIn(BEGIN, text)
                self.assertIn(END, text)
            cursor = (tr.path / ".cursor/rules/henke-protocolo.mdc").read_text(encoding="utf-8")
            kiro = (tr.path / ".kiro/steering/henke-protocolo.md").read_text(encoding="utf-8")
            self.assertIn("alwaysApply: true", cursor)
            self.assertIn("inclusion: always", kiro)
            self.assertLess(len(canonical_block().splitlines()), 45)
            check = sync_agent_entrypoints(tr.path, check=True)
            self.assertTrue(check["ok"], check["errors"])
            second = sync_agent_entrypoints(tr.path)
            self.assertEqual({f["status"] for f in second["files"]}, {"synchronized"})

    def test_preserves_user_content_outside_markers(self):
        with TempRepo() as tr:
            target = tr.path / "AGENTS.md"
            original = "cabecalho do usuario\n" + canonical_block() + "\nrodape do usuario\n"
            target.write_text(original, encoding="utf-8")
            res = sync_agent_entrypoints(tr.path)
            self.assertTrue(res["ok"], res["errors"])
            self.assertEqual(target.read_text(encoding="utf-8"), original)
            corrupted = canonical_block().replace("Henke", "Alterado")
            target.write_text("cabecalho do usuario\n" + corrupted + "\nrodape do usuario\n", encoding="utf-8")
            res = sync_agent_entrypoints(tr.path)
            after = target.read_text(encoding="utf-8")
            self.assertTrue(after.startswith("cabecalho do usuario\n"))
            self.assertTrue(after.endswith("\nrodape do usuario\n"))
            self.assertIn("## Henke", after)

    def test_sync_preserves_bom_mixed_newlines_and_whitespace(self):
        with TempRepo() as tr:
            target = tr.path / "AGENTS.md"
            prefix = b"\xef\xbb\xbfRegras do usuario\r\n\r\n"
            suffix = b"\r\nRodape\n \r\n"
            canonical = canonical_block().rstrip("\n").replace("\n", "\r\n").encode("utf-8")
            target.write_bytes(prefix + canonical.replace(b"Henke", b"Alterado") + suffix)
            whitespace = tr.path / "CLAUDE.md"
            whitespace.write_bytes(b" \r\n\t")

            result = sync_agent_entrypoints(tr.path)
            self.assertTrue(result["ok"], result["errors"])
            self.assertEqual(target.read_bytes(), prefix + canonical + suffix)
            self.assertTrue(whitespace.read_bytes().endswith(b" \r\n\t"))
            self.assertTrue(sync_agent_entrypoints(tr.path, check=True)["ok"])

    def test_check_and_dry_run_do_not_write(self):
        with TempRepo() as tr:
            missing = sync_agent_entrypoints(tr.path, check=True)
            self.assertFalse(missing["ok"])
            self.assertFalse((tr.path / "AGENTS.md").exists())
            dry = sync_agent_entrypoints(tr.path, dry_run=True)
            self.assertTrue(dry["ok"])
            self.assertFalse((tr.path / "AGENTS.md").exists())
            sync_agent_entrypoints(tr.path)
            (tr.path / "CLAUDE.md").write_text("corrompido\n", encoding="utf-8")
            bad = sync_agent_entrypoints(tr.path, check=True)
            self.assertFalse(bad["ok"])
            self.assertTrue(any("CLAUDE.md" in e for e in bad["errors"]))

    def test_existing_frontmatter_is_merged_not_destroyed(self):
        with TempRepo() as tr:
            cursor = tr.path / ".cursor/rules/henke-protocolo.mdc"
            cursor.parent.mkdir(parents=True)
            cursor.write_text("---\ndescription: custom\n---\nregras do usuario\n", encoding="utf-8")
            res = sync_agent_entrypoints(tr.path)
            self.assertTrue(res["ok"], res["errors"])
            text = cursor.read_text(encoding="utf-8")
            self.assertIn("description: custom\nalwaysApply: true\n---\n", text)
            self.assertIn(BEGIN, text)
            self.assertTrue(text.endswith("regras do usuario\n"))
            self.assertTrue(sync_agent_entrypoints(tr.path, check=True)["ok"])

    def test_existing_managed_blocks_require_active_frontmatter(self):
        with TempRepo() as tr:
            sync_agent_entrypoints(tr.path)
            cursor = tr.path / ".cursor/rules/henke-protocolo.mdc"
            kiro = tr.path / ".kiro/steering/henke-protocolo.md"
            cursor.write_bytes(canonical_block().encode("utf-8"))
            kiro_before = kiro.read_bytes().replace(b"inclusion: always", b"inclusion: manual")
            kiro.write_bytes(kiro_before)
            check = sync_agent_entrypoints(tr.path, check=True)
            self.assertFalse(check["ok"])
            self.assertIn(f"{cursor.relative_to(tr.path).as_posix()}: divergent", check["errors"])
            self.assertTrue(any("inclusion: always" in e for e in check["errors"]), check)
            sync = sync_agent_entrypoints(tr.path)
            self.assertFalse(sync["ok"])
            self.assertIn(b"alwaysApply: true", cursor.read_bytes())
            self.assertEqual(kiro.read_bytes(), kiro_before)

    def test_malformed_markers_fail_closed(self):
        with TempRepo() as tr:
            (tr.path / "AGENTS.md").write_text("cabecalho\n" + BEGIN + "\nsem fim\n", encoding="utf-8")
            res = sync_agent_entrypoints(tr.path)
            self.assertFalse(res["ok"])
            self.assertTrue(any("marcadores Henke malformados" in e for e in res["errors"]))

    def test_time_and_hash_helpers_cover_edge_shapes(self):
        self.assertIsNone(_parse_iso(""))
        self.assertIsNone(_parse_iso("nao-e-data"))
        naive = _parse_iso("2026-01-01T00:00:00")
        self.assertIsNotNone(naive.tzinfo)
        self.assertEqual(
            _sha256_text("henke"),
            "ab7a5f09b11e5644c563092be26b327d4f8b27a348c61205e25e3b4e5a4871c6",
        )
        self.assertNotEqual(_sha256_text("henke"), _sha256_text("alterado"))

    def test_symlink_entrypoint_is_rejected(self):
        with TempRepo() as tr:
            outside = tr.path / "outside.md"
            outside.write_text("fora\n", encoding="utf-8")
            link = tr.path / "AGENTS.md"
            try:
                link.symlink_to(outside)
            except (OSError, NotImplementedError):
                self.skipTest("sem permissão para symlink nesta plataforma")
            res = sync_agent_entrypoints(tr.path)
            self.assertFalse(res["ok"])
            self.assertEqual(outside.read_text(encoding="utf-8"), "fora\n")


class TestAckSession(unittest.TestCase):
    def test_ack_validates_and_bootstrap_passes(self):
        with TempRepo() as tr:
            sync_agent_entrypoints(tr.path)
            data = ack_session(tr.path, "devin", "EXECUTAR")
            self.assertEqual(data["mode"], "EXECUTAR")
            self.assertTrue((tr.path / ACK_REL).is_file())
            ok, errors = validate_ack(tr.path)
            self.assertTrue(ok, errors)
            self.assertTrue(bootstrap_status(tr.path)["ok"])

    def test_ack_requires_synced_entrypoints_and_valid_mode(self):
        with TempRepo() as tr:
            with self.assertRaises(ValueError):
                ack_session(tr.path, "devin", "EXECUTAR")
            sync_agent_entrypoints(tr.path)
            with self.assertRaises(ValueError):
                ack_session(tr.path, "devin", "CODAR")
            with self.assertRaisesRegex(ValueError, "agent inválido"):
                ack_session(tr.path, " ", "EXECUTAR")

    def test_expired_hash_and_head_mutation_fail_closed(self):
        with TempRepo() as tr:
            sync_agent_entrypoints(tr.path)
            ack_session(tr.path, "devin", "EXECUTAR")
            path = tr.path / ACK_REL
            data = json.loads(path.read_text(encoding="utf-8"))
            data["created_at"] = (datetime.now(timezone.utc) - timedelta(hours=13)).isoformat()
            data["chain_sha256"] = " adulterado "
            path.write_text(json.dumps(data), encoding="utf-8")
            ok, errors = validate_ack(tr.path)
            self.assertFalse(ok)
            self.assertTrue(any("CHAIN" in e for e in errors))

    def test_issued_receipts_form_a_chain_and_expire(self):
        with TempRepo() as tr:
            sync_agent_entrypoints(tr.path)
            first = ack_session(tr.path, "devin", "EXECUTAR")
            second = ack_session(tr.path, "codex", "EXECUTAR")
            self.assertEqual(second["previous_chain_sha256"], first["chain_sha256"])
            current_time = datetime.fromisoformat(second["created_at"])

            with mock.patch("henke.agent_bootstrap._now", return_value=current_time + timedelta(hours=12)):
                ok, errors = validate_ack(tr.path, agent="codex")
            self.assertTrue(ok, errors)
            with mock.patch("henke.agent_bootstrap._now", return_value=current_time + timedelta(hours=13)):
                ok, errors = validate_ack(tr.path, agent="codex")
            self.assertFalse(ok)
            self.assertTrue(any("SESSION-ACK-EXPIRED" in e for e in errors), errors)

    def test_receipt_requires_its_local_anchor(self):
        with TempRepo() as tr:
            sync_agent_entrypoints(tr.path)
            ack_session(tr.path, "codex", "EXECUTAR")
            anchor_dir = Path(os.environ["HENKE_SECRET_DIR"]) / "bootstrap"
            anchors = list(anchor_dir.glob("*.tip"))
            self.assertEqual(len(anchors), 1)
            anchors[0].unlink()
            ok, errors = validate_ack(tr.path)
            self.assertFalse(ok)
            self.assertTrue(any("SESSION-ACK-ANCHOR" in e for e in errors), errors)

    def test_protocol_and_map_are_read_and_changes_invalidate_ack(self):
        with TempRepo() as tr:
            sync_agent_entrypoints(tr.path)
            protocol = tr.path / "PROTOCOLO.md"
            mapa = tr.path / ".henke" / "MAPA.md"
            mapa.parent.mkdir()
            protocol.write_text("Protocolo original", encoding="utf-8")
            mapa.write_text("Mapa original", encoding="utf-8")
            receipt = ack_session(tr.path, "codex", "EXECUTAR")
            self.assertIsNotNone(receipt["mapa_sha256"])

            protocol.write_text("Protocolo atualizado", encoding="utf-8")
            mapa.write_text("Mapa atualizado", encoding="utf-8")
            ok, errors = validate_ack(tr.path)
            self.assertFalse(ok)
            self.assertTrue(any("SESSION-ACK-PROTOCOL" in e for e in errors), errors)
            self.assertTrue(any("SESSION-ACK-MAPA" in e for e in errors), errors)

    def test_ci_exception_is_reported_and_keeps_entrypoint_check(self):
        with TempRepo() as tr:
            sync_agent_entrypoints(tr.path)
            self.assertFalse(bootstrap_status(tr.path)["ok"])
            with mock.patch.dict(os.environ, {"CI": "true"}):
                status = bootstrap_status(tr.path)
                self.assertTrue(status["ok"], status)
                self.assertTrue(status["ci_bypass"])
                self.assertFalse(status["ack_ok"])

                (tr.path / "AGENTS.md").write_text("arquivo incompleto", encoding="utf-8")
                status = bootstrap_status(tr.path)
                self.assertFalse(status["ok"], status)
                self.assertTrue(any("AGENTS.md" in e for e in status["errors"]), status)

    def test_ack_file_missing_or_malformed_fails(self):
        with TempRepo() as tr:
            ok, errors = validate_ack(tr.path)
            self.assertFalse(ok)
            self.assertIn("SESSION-ACK-MISSING", errors[0])
            (tr.path / ".henke").mkdir()
            (tr.path / ACK_REL).write_text("[]", encoding="utf-8")
            ok, _ = validate_ack(tr.path)
            self.assertFalse(ok)

    def test_enforce_bootstrap_policy_shape(self):
        with TempRepo() as tr:
            self.assertFalse(enforce_bootstrap(tr.path))
            (tr.path / ".henke").mkdir()
            policy = tr.path / ".henke" / "POLICY.json"
            policy.write_text('{"enforce_bootstrap": true}', encoding="utf-8")
            self.assertTrue(enforce_bootstrap(tr.path))
            policy.write_text('{"enforce_bootstrap": false}', encoding="utf-8")
            self.assertFalse(enforce_bootstrap(tr.path))
            policy.write_text('{"enforce_bootstrap": "true"}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "booleano"):
                enforce_bootstrap(tr.path)
            policy.write_text("{", encoding="utf-8")
            with self.assertRaises(ValueError):
                enforce_bootstrap(tr.path)

    def test_ack_validation_reports_each_tamper_dimension(self):
        with TempRepo() as tr:
            (tr.path / "base.txt").write_text("base\n", encoding="utf-8")
            subprocess.run(["git", "add", "base.txt"], cwd=tr.path, check=True, capture_output=True)
            subprocess.run([
                "git", "-c", "user.name=test", "-c", "user.email=test@example.com",
                "commit", "-q", "-m", "base"
            ], cwd=tr.path, check=True, capture_output=True)
            sync_agent_entrypoints(tr.path)
            ack_session(tr.path, "devin", "EXECUTAR")
            path = tr.path / ACK_REL
            original = json.loads(path.read_text(encoding="utf-8"))

            def check(mutate, needle):
                data = dict(original)
                mutate(data)
                path.write_text(json.dumps(data), encoding="utf-8")
                ok, errors = validate_ack(tr.path, agent="devin", mode="EXECUTAR")
                self.assertFalse(ok)
                self.assertTrue(any(needle in e for e in errors), errors)

            check(lambda d: d.update(schema=2), "SCHEMA")
            check(lambda d: d.update(protocol_sha256="x"), "PROTOCOL")
            check(lambda d: d.update(mapa_sha256="x"), "MAPA")
            check(lambda d: d.update(head_sha="x"), "HEAD")
            check(lambda d: d.update(created_at="ruim"), "TIME")
            check(lambda d: d.update(mode="RUIM"), "MODE")
            path.write_text(json.dumps(original), encoding="utf-8")
            ok, errors = validate_ack(tr.path, agent="outro")
            self.assertFalse(ok)
            self.assertTrue(any("AGENT" in e for e in errors))
            ok, errors = validate_ack(tr.path, mode="PLANEJAR")
            self.assertFalse(ok)
            self.assertTrue(any("MODE-MISMATCH" in e for e in errors))

    def test_receipt_binds_to_real_git_head(self):
        with TempRepo() as tr:
            git = ["git", "-c", "user.name=test", "-c", "user.email=test@example.com"]
            commit = git + ["commit", "-q", "--allow-empty", "-m"]
            subprocess.run(commit + ["Initial revision"], cwd=tr.path, check=True, capture_output=True)
            head = subprocess.check_output(
                git + ["rev-parse", "HEAD"], cwd=tr.path, encoding="ascii"
            ).strip()

            sync_agent_entrypoints(tr.path)
            receipt = ack_session(tr.path, "codex", "EXECUTAR")
            self.assertEqual(receipt["head_sha"], head)

            subprocess.run(commit + ["Next revision"], cwd=tr.path, check=True, capture_output=True)
            ok, errors = validate_ack(tr.path)
            self.assertFalse(ok)
            self.assertTrue(any("SESSION-ACK-HEAD" in e for e in errors), errors)

    def test_bootstrap_main_in_process_exit_codes(self):
        with TempRepo() as tr:
            buf = StringIO()
            with redirect_stdout(buf):
                denied = bootstrap_main(["--repo", str(tr.path)])
            self.assertEqual(denied, 1)
            sync_agent_entrypoints(tr.path)
            ack_session(tr.path, "devin", "EXECUTAR")
            buf = StringIO()
            with redirect_stdout(buf):
                allowed = bootstrap_main(["--repo", str(tr.path), "--json"])
            self.assertEqual(allowed, 0)
            self.assertIn('"ack_ok": true', buf.getvalue())

    def test_bootstrap_can_check_entrypoints_in_separate_snapshot(self):
        with TempRepo() as tr:
            sync_agent_entrypoints(tr.path)
            ack_session(tr.path, "codex", "EXECUTAR")
            snapshot = Path(tr.tmp.name) / "snapshot"
            sync_agent_entrypoints(snapshot)
            argv = ["--repo", str(tr.path), "--entrypoints-root", str(snapshot)]
            with redirect_stdout(StringIO()):
                self.assertEqual(bootstrap_main(argv), 0)
            (snapshot / "AGENTS.md").unlink()
            buf = StringIO()
            with redirect_stdout(buf):
                self.assertEqual(bootstrap_main(argv), 1)
            self.assertIn("AGENTS.md: missing", buf.getvalue())

    def test_snapshot_requires_the_acknowledged_normative_documents(self):
        with TempRepo() as tr:
            sync_agent_entrypoints(tr.path)
            snapshot = Path(tr.tmp.name) / "snapshot"
            sync_agent_entrypoints(snapshot)
            documents = {
                "PROTOCOLO.md": "SESSION-ACK-PROTOCOL",
                ".henke/MAPA.md": "SESSION-ACK-MAPA",
                ".henke/DECISOES.md": "SESSION-ACK-DECISOES",
            }
            (tr.path / ".henke").mkdir()
            (snapshot / ".henke").mkdir()
            for relative in documents:
                (tr.path / relative).write_bytes(b"Texto do projeto\r\n")
                (snapshot / relative).write_bytes(b"Texto do projeto\n")
            ack_session(tr.path, "codex", "EXECUTAR")
            status = bootstrap_status(tr.path, entrypoints_root=snapshot)
            self.assertTrue(status["ok"], status)

            for relative, code in documents.items():
                with self.subTest(document=relative):
                    target = snapshot / relative
                    target.write_bytes(b"Outra versao do texto\n")
                    status = bootstrap_status(tr.path, entrypoints_root=snapshot)
                    self.assertFalse(status["ok"], status)
                    self.assertTrue(any(code in item for item in status["errors"]), status)
                    target.write_bytes(b"Texto do projeto\n")

    def test_gate_requires_the_requested_agent_and_mode(self):
        with TempRepo() as tr:
            sync_agent_entrypoints(tr.path)
            ack_session(tr.path, "outro", "ANALISAR")
            argv = ["--repo", str(tr.path), "--agent", "codex", "--required-mode", "EXECUTAR"]
            denied = StringIO()
            with redirect_stdout(denied):
                self.assertEqual(bootstrap_main(argv), 1)
            self.assertIn("SESSION-ACK-AGENT", denied.getvalue())
            self.assertIn("SESSION-ACK-MODE-MISMATCH", denied.getvalue())

            ack_session(tr.path, "codex", "EXECUTAR")
            allowed = StringIO()
            with redirect_stdout(allowed):
                self.assertEqual(bootstrap_main(argv), 0)
            self.assertIn('"ack_ok": true', allowed.getvalue())


class TestBootstrapCli(unittest.TestCase):
    def test_ack_excludes_local_receipt_without_henke_init_or_setup(self):
        # Wave 9 §3.4: the receipt is local state ignored by Git.
        with TempRepo() as tr:
            exclude = tr.path / ".git" / "info" / "exclude"
            user_rules = b"# User exclusions\n/local-notes.txt\n"
            exclude.write_bytes(user_rules)
            git = ["git", "-C", str(tr.path)]
            subprocess.run(
                git + ["config", "--local", "core.excludesFile", str(exclude.with_name("unused-excludes"))],
                capture_output=True, check=True,
            )
            check_ignore = git + ["check-ignore", "--", ACK_REL]
            self.assertEqual(subprocess.run(check_ignore, capture_output=True).returncode, 1)

            cli = [sys.executable, str(ROOT / "henke" / "henke_cli.py")]
            subprocess.run(cli + ["sync-agents", "--repo", str(tr.path)], capture_output=True, check=True)
            subprocess.run(
                cli + ["ack", "--repo", str(tr.path), "--agent", "tester", "--mode", "EXECUTAR"],
                capture_output=True, check=True,
            )

            self.assertTrue((tr.path / ACK_REL).is_file())
            ignored = subprocess.run(check_ignore, capture_output=True, text=True)
            self.assertEqual(ignored.returncode, 0, ignored.stderr)
            self.assertEqual(ignored.stdout.strip(), ACK_REL)
            self.assertTrue(exclude.read_bytes().startswith(user_rules))

    def test_installed_hook_requires_ack_for_a_clean_commit(self):
        with TempRepo() as tr:
            sync_agent_entrypoints(tr.path)
            policy = tr.path / ".henke" / "POLICY.json"
            policy.parent.mkdir()
            policy.write_text('{"enforce_bootstrap": true}', encoding="utf-8")
            protocol = tr.path / "PROTOCOLO.md"
            protocol.write_bytes(b"Protocolo inicial\n")
            installed, message = install_hook(tr.path)
            self.assertTrue(installed, message)
            git = ["git", "-c", "user.name=test", "-c", "user.email=test@example.com"]
            subprocess.run(git + ["add", "--", *ENTRYPOINTS, ".henke/POLICY.json", "PROTOCOLO.md"],
                           cwd=tr.path, check=True, capture_output=True)
            commit = git + ["commit", "-q", "-m", "Initialize bootstrap"]
            denied = subprocess.run(commit, cwd=tr.path, capture_output=True, encoding="utf-8", timeout=120)
            self.assertEqual(denied.returncode, 1, denied.stdout + denied.stderr)
            self.assertIn("SESSION-ACK-MISSING", denied.stdout + denied.stderr)

            ack_session(tr.path, "codex", "ANALISAR")
            wrong_mode = subprocess.run(commit, cwd=tr.path, capture_output=True, encoding="utf-8", timeout=120)
            self.assertEqual(wrong_mode.returncode, 1, wrong_mode.stdout + wrong_mode.stderr)
            self.assertIn("SESSION-ACK-MODE-MISMATCH", wrong_mode.stdout + wrong_mode.stderr)

            protocol.write_bytes(b"Protocolo revisado\n")
            ack_session(tr.path, "codex", "EXECUTAR")
            agent_path = tr.path / "AGENTS.md"
            synchronized = agent_path.read_bytes()
            agent_path.write_text("Rascunho incompleto\n", encoding="utf-8")
            subprocess.run(git + ["add", "--", "AGENTS.md"], cwd=tr.path, check=True, capture_output=True)
            agent_path.write_bytes(synchronized)
            stale_index = subprocess.run(commit, cwd=tr.path, env=dict(os.environ, HENKE_AGENT="outro"),
                                         capture_output=True, encoding="utf-8", timeout=120)
            self.assertEqual(stale_index.returncode, 1, stale_index.stdout + stale_index.stderr)
            self.assertIn("AGENTS.md: divergent", stale_index.stdout + stale_index.stderr)
            self.assertIn("SESSION-ACK-PROTOCOL", stale_index.stdout + stale_index.stderr)
            self.assertIn("SESSION-ACK-AGENT", stale_index.stdout + stale_index.stderr)

            subprocess.run(git + ["add", "--", "AGENTS.md", "PROTOCOLO.md"],
                           cwd=tr.path, check=True, capture_output=True)
            expected_agent = dict(os.environ, HENKE_AGENT="codex")
            allowed = subprocess.run(commit, cwd=tr.path, env=expected_agent, capture_output=True,
                                     encoding="utf-8", timeout=120)
            self.assertEqual(allowed.returncode, 0, allowed.stdout + allowed.stderr)
            self.assertIn("[PASS] bootstrap", allowed.stdout + allowed.stderr)

            # Wave 9 §3.4: o recibo precisa conferir com o índice de commit --all.
            next_protocol = b"Protocolo revisado para commit automatico\n"
            protocol.write_bytes(next_protocol)
            ack_session(tr.path, "codex", "EXECUTAR")
            automatic = subprocess.run(
                git + ["commit", "--all", "-q", "-m", "Update tracked protocol"],
                cwd=tr.path, env=expected_agent, capture_output=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(automatic.returncode, 0, automatic.stdout + automatic.stderr)
            self.assertIn("[PASS] bootstrap", automatic.stdout + automatic.stderr)
            committed = subprocess.run(
                git + ["show", "HEAD:PROTOCOLO.md"], cwd=tr.path, capture_output=True, check=True,
            )
            self.assertEqual(committed.stdout, next_protocol)

    def test_henke_check_blocks_without_ack_and_passes_after_ack(self):
        with TempRepo() as tr:
            (tr.path / ".henke").mkdir()
            (tr.path / ".henke" / "POLICY.json").write_text(
                '{"enforce_bootstrap": true}', encoding="utf-8")
            (tr.path / "tests").mkdir()
            (tr.path / "tests" / "test_ok.py").write_text(
                "def f():\n    return 1\n\ndef test_ok():\n    assert f() == 1\n",
                encoding="utf-8")
            cli = [sys.executable, str(ROOT / "henke" / "henke_cli.py")]
            sync = subprocess.run(cli + ["sync-agents", "--repo", str(tr.path)], capture_output=True, text=True)
            self.assertEqual(sync.returncode, 0, sync.stdout + sync.stderr)
            denied = subprocess.run(
                cli + ["check", "--repo", str(tr.path), "--no-cache", "--full"],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(denied.returncode, 1, denied.stdout + denied.stderr)
            self.assertIn("bootstrap", denied.stdout + denied.stderr)
            ack = subprocess.run(
                cli + ["ack", "--repo", str(tr.path), "--agent", "tester", "--mode", "EXECUTAR"],
                capture_output=True, text=True)
            self.assertEqual(ack.returncode, 0, ack.stdout + ack.stderr)
            allowed = subprocess.run(
                cli + ["check", "--repo", str(tr.path), "--no-cache", "--full"],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(allowed.returncode, 0, allowed.stdout + allowed.stderr)

    def test_module_gate_exit_codes(self):
        with TempRepo() as tr:
            cmd = [sys.executable, str(ROOT / "henke" / "agent_bootstrap.py"), "--repo", str(tr.path)]
            missing = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(missing.returncode, 1)
            sync_agent_entrypoints(tr.path)
            ack_session(tr.path, "devin", "ANALISAR")
            ok = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)


if __name__ == "__main__":
    unittest.main()
