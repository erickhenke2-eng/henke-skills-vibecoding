"""Behavior boundaries for the PR13 policy decomposition."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from henke import auto_policy


class PolicyRefactorTests(unittest.TestCase):
    def test_route_skills_preserve_compact_and_full_inputs_and_reject_malformed(self):
        route = auto_policy._normalize_route({"skills": ["alpha", {"name": " beta ", "path": "custom"}]})
        self.assertEqual([item["name"] for item in route["skills"]], ["alpha", "beta"])
        self.assertTrue(route["skills"][0]["path"].endswith("/alpha/SKILL.md"))
        self.assertEqual(route["skills"][1]["path"], "custom")
        with self.assertRaisesRegex(ValueError, "SKILL-SELECTION: nome ausente"):
            auto_policy._normalize_route({"skills": [{}]})
        with self.assertRaisesRegex(ValueError, "SKILL-SELECTION: entrada inválida"):
            auto_policy._normalize_route({"skills": [4]})

    def test_invalid_allowlist_denies_and_strict_mode_requires_approval(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory).resolve()
            (repo / ".henke").mkdir()
            (repo / ".henke" / "POLICY.json").write_text(
                json.dumps({"policy": "strict", "allowed_cmds": 12}), encoding="utf-8")
            with patch.dict(os.environ, {"HENKE_STATE_DIR": ""}):
                doc, name, policy = auto_policy._resolve_policy_efetiva(repo, None)
            self.assertEqual(name, "strict")
            self.assertEqual(policy["allowed_cmds"], ["__deny_all__"])
            self.assertTrue(auto_policy._decide_authorization(set(), doc, name, "EXECUTAR", False)[0])
            self.assertFalse(auto_policy._decide_authorization(set(), doc, name, "EXECUTAR", True)[0])
            self.assertTrue(auto_policy._decide_authorization({"publish"}, doc, name, "EXECUTAR", True)[0])

    def test_malformed_policy_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory).resolve()
            (repo / ".henke").mkdir()
            (repo / ".henke" / "POLICY.json").write_text("{broken", encoding="utf-8")
            with patch.dict(os.environ, {"HENKE_STATE_DIR": ""}):
                doc, source = auto_policy._load_policy(repo)
            self.assertEqual(source, "malformed-hardened")
            self.assertEqual(doc["policy"], "strict")
            self.assertEqual(doc["auto_approve"], [])

    def test_scope_heuristics_preserve_hard_authorization(self):
        scopes = auto_policy._classify_scopes("deploy app", {"skills": [], "requires_human_auth": True})
        self.assertIn("publish", scopes)
        self.assertTrue(auto_policy._decide_authorization(scopes, {}, "yolo", "EXECUTAR", True)[0])


if __name__ == "__main__":
    unittest.main()
