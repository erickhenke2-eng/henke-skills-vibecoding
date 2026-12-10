"""E2 §3.4 / C-01 causa 3 — identidade de aprovação no `approval_binding`.

`approved_by` + `purpose` são obrigatórios para bindings NOVOS. Binding LEGADO
(sem identidade) só passa com prova local (token com `approved_by`); sem
identidade em nenhum dos dois, a aprovação é recusada.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from henke.rs_custody import verify_approval_token, write_approval_token


class TestApprovalIdentity(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.env = mock.patch.dict(os.environ, {
            "HENKE_CONFIG_DIR": str(self.base / "cfg"),
            "HENKE_SECRET_DIR": str(self.base / "sec"),
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        os.environ.pop("HENKE_STATE_DIR", None)
        self.run_path = self.repo / ".henke" / "runs" / "run-x.json"
        self.run_path.parent.mkdir(parents=True)

    def _binding(self, **over) -> dict:
        binding = {
            "head": "a" * 40,
            "scope_sha256": "b" * 64,
            "driver": "SubQ Savant 1.4 (subq)",
            "run_id": "run-x",
            "repo": str(self.repo),
            "spec_sha256": "c" * 64,
            "approved_by": "ErickHenke",
            "purpose": "Operação Fênix RC3 G",
        }
        binding.update(over)
        return binding

    def _run(self, binding: dict) -> dict:
        return {"run_id": "run-x", "approval_binding": binding}

    def test_full_binding_with_token_is_accepted(self) -> None:
        binding = self._binding()
        self.assertIsNotNone(write_approval_token(binding, "ErickHenke", self.run_path))
        ok, reason = verify_approval_token(self._run(binding), repo_root=self.repo)
        self.assertTrue(ok, reason)

    def test_binding_without_approved_by_is_refused(self) -> None:
        binding = self._binding()
        binding.pop("approved_by")
        write_approval_token(binding, "ErickHenke", self.run_path)
        ok, reason = verify_approval_token(self._run(binding), repo_root=self.repo)
        self.assertFalse(ok)
        self.assertIn("APPROVAL-BINDING", reason)

    def test_binding_without_purpose_is_refused(self) -> None:
        binding = self._binding()
        binding.pop("purpose")
        write_approval_token(binding, "ErickHenke", self.run_path)
        ok, reason = verify_approval_token(self._run(binding), repo_root=self.repo)
        self.assertFalse(ok)
        self.assertIn("PURPOSE", reason)

    def test_binding_for_another_run_is_refused(self) -> None:
        binding = self._binding(run_id="outra-run")
        ok, reason = verify_approval_token(self._run(binding), repo_root=self.repo)
        self.assertFalse(ok)
        self.assertIn("RUN-MISMATCH", reason)

    def test_binding_for_another_repo_is_refused(self) -> None:
        other = self.base / "outro-repo"
        other.mkdir()
        binding = self._binding(repo=str(other))
        ok, reason = verify_approval_token(self._run(binding), repo_root=self.repo)
        self.assertFalse(ok)
        self.assertIn("REPO-MISMATCH", reason)

    def test_binding_without_local_token_is_refused(self) -> None:
        binding = self._binding()
        ok, reason = verify_approval_token(self._run(binding), repo_root=self.repo)
        self.assertFalse(ok)
        self.assertIn("APPROVAL-TOKEN-MISSING", reason)

    def test_token_for_other_binding_is_refused(self) -> None:
        approved = self._binding()
        write_approval_token(approved, "ErickHenke", self.run_path)
        # Mesmo run/repo, mas outro head: o endereço do token muda → sem prova.
        tampered = self._binding(head="d" * 40)
        ok, reason = verify_approval_token(self._run(tampered), repo_root=self.repo)
        self.assertFalse(ok)
        self.assertIn("APPROVAL-TOKEN-MISSING", reason)

    def test_corrupt_token_content_is_refused(self) -> None:
        import json
        from henke.rs_custody import _binding_token, _config_dir
        tampered = self._binding(head="d" * 40)
        d = _config_dir(self.repo) / "approvals"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{_binding_token(tampered)}.json").write_text(json.dumps({
            "binding": {"head": "z" * 40}, "approved_by": "ErickHenke",
        }), encoding="utf-8")
        ok, reason = verify_approval_token(self._run(tampered), repo_root=self.repo)
        self.assertFalse(ok)
        self.assertIn("APPROVAL-TOKEN-MISMATCH", reason)

    def test_legacy_binding_with_local_approver_is_accepted(self) -> None:
        # Run RC2 aprovada antes de `approved_by`/`purpose` existirem: o token
        # local registra o aprovador → migração legítima, não recriação.
        legacy = {
            "head": "a" * 40,
            "scope_sha256": "b" * 64,
            "driver": "d",
            "run_id": "run-x",
            "repo": str(self.repo),
        }
        self.assertIsNotNone(write_approval_token(legacy, "ErickHenke", self.run_path))
        ok, reason = verify_approval_token(self._run(legacy), repo_root=self.repo)
        self.assertTrue(ok, reason)

    def test_legacy_binding_without_any_identity_is_refused(self) -> None:
        legacy = {
            "head": "a" * 40,
            "scope_sha256": "b" * 64,
            "driver": "d",
            "run_id": "run-x",
            "repo": str(self.repo),
        }
        # Token escrito sem aprovador: não há identidade em lugar nenhum.
        import json
        from henke.rs_custody import _binding_token, _config_dir
        d = _config_dir(self.repo) / "approvals"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{_binding_token(legacy)}.json").write_text(json.dumps({
            "binding": legacy, "approved_by": "", "approved_at": "x", "run_file": "y",
        }), encoding="utf-8")
        ok, reason = verify_approval_token(self._run(legacy), repo_root=self.repo)
        self.assertFalse(ok)
        self.assertIn("IDENTITY-MISSING", reason)

    def test_no_binding_is_not_a_failure(self) -> None:
        ok, reason = verify_approval_token({"run_id": "run-x"})
        self.assertEqual((ok, reason), (True, ""))


if __name__ == "__main__":
    unittest.main()
