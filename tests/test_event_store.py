#!/usr/bin/env python3
"""P1-03: event store v2 — append encadeado, verificação, migração, views."""
from __future__ import annotations

import concurrent.futures
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "henke"))

import henke.event_store as es  # noqa: E402


class TestAppendAndChain(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="evstore_")
        self.repo = Path(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def test_append_chains_and_verifies(self):
        e1 = es.append_event(self.repo, "exec", {"cmd": "pytest", "exit": 0})
        e2 = es.append_event(self.repo, "gate_result", {"key": "k", "gate": "h"})
        self.assertEqual(e2["seq"], e1["seq"] + 1)
        self.assertEqual(e2["prev_hash"], e1["entry_hash"])
        self.assertEqual(es.verify(self.repo), [])

    def test_invalid_kind_rejected(self):
        with self.assertRaises(ValueError):
            es.append_event(self.repo, "bogus", {})

    def test_tamper_detected(self):
        es.append_event(self.repo, "exec", {"a": 1})
        es.append_event(self.repo, "exec", {"a": 2})
        p = es.events_path(self.repo)
        lines = p.read_text(encoding="utf-8").splitlines()
        obj = json.loads(lines[0])
        obj["payload"] = {"forjado": True}
        lines[0] = json.dumps(obj, ensure_ascii=False)
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        errs = es.verify(self.repo)
        self.assertTrue(errs, "adulteração passou na verificação")

    def test_tail_truncation_detected_by_tip(self):
        es.append_event(self.repo, "exec", {"a": 1})
        es.append_event(self.repo, "exec", {"a": 2})
        p = es.events_path(self.repo)
        lines = p.read_text(encoding="utf-8").splitlines()
        p.write_text(lines[0] + "\n", encoding="utf-8")  # corta o rabo
        errs = es.verify(self.repo)
        self.assertTrue(any("âncora" in e for e in errs),
                        f"truncamento passou: {errs}")


class TestExternalStateAnchors(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="evstate_")
        root = Path(self.td.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        self.profile = root / "profile"
        self.env_patch = mock.patch.dict(os.environ, {
            "APPDATA": str(self.profile / "appdata"),
            "XDG_CONFIG_HOME": str(self.profile / "xdg"),
        })
        self.env_patch.start()

    def tearDown(self):
        self.env_patch.stop()
        self.td.cleanup()

    def state(self, name):
        return Path(self.td.name) / name

    def test_external_states_have_independent_anchors_and_do_not_touch_default(self):
        state_a = self.state("state-a")
        state_b = self.state("state-b")
        with mock.patch.dict(os.environ, {"HENKE_STATE_DIR": str(state_a)}):
            first_a = es.append_event(self.repo, "exec", {"state": "a"})
            tip_a = es._tip_path(self.repo)

        default = es.append_event(self.repo, "exec", {"state": "default"})
        self.assertEqual(default["seq"], 1)
        self.assertEqual(es.verify(self.repo), [])

        with mock.patch.dict(os.environ, {"HENKE_STATE_DIR": str(state_b)}):
            first_b = es.append_event(self.repo, "exec", {"state": "b"})
            self.assertEqual(first_b["seq"], 1)
            self.assertEqual(first_b["prev_hash"], "0" * 64)
            self.assertEqual(es.verify(self.repo), [])
            tip_b = es._tip_path(self.repo)

        with mock.patch.dict(os.environ, {"HENKE_STATE_DIR": str(state_a)}):
            second_a = es.append_event(self.repo, "exec", {"state": "a2"})
            self.assertEqual(second_a["seq"], first_a["seq"] + 1)
            self.assertEqual(es.verify(self.repo), [])
        self.assertNotEqual(tip_a, tip_b)

    def test_alias_of_default_state_uses_default_anchor(self):
        alias = self.repo / "nested" / ".." / ".henke"
        with mock.patch.dict(os.environ, {"HENKE_STATE_DIR": str(alias)}):
            first = es.append_event(self.repo, "exec", {"n": 1})
        second = es.append_event(self.repo, "exec", {"n": 2})
        self.assertEqual(second["seq"], first["seq"] + 1)
        self.assertEqual(second["prev_hash"], first["entry_hash"])
        self.assertEqual(es.verify(self.repo), [])

    def test_external_log_without_own_anchor_is_refused(self):
        state_a = self.state("state-a")
        state_b = self.state("state-b")
        with mock.patch.dict(os.environ, {"HENKE_STATE_DIR": str(state_a)}):
            es.append_event(self.repo, "exec", {"state": "a"})
            source = es.events_path(self.repo).read_bytes()
        state_b.mkdir(parents=True)
        (state_b / "events.jsonl").write_bytes(source)

        with mock.patch.dict(os.environ, {"HENKE_STATE_DIR": str(state_b)}):
            errors = es.verify(self.repo)
            self.assertTrue(any("âncora" in error for error in errors), errors)
            with self.assertRaisesRegex(ValueError, "append recusado"):
                es.append_event(self.repo, "exec", {"state": "b"})

    def test_external_truncation_and_removed_anchor_are_detected(self):
        state = self.state("state-truncate")
        with mock.patch.dict(os.environ, {"HENKE_STATE_DIR": str(state)}):
            es.append_event(self.repo, "exec", {"n": 1})
            es.append_event(self.repo, "exec", {"n": 2})
            path = es.events_path(self.repo)
            first_line = path.read_text(encoding="utf-8").splitlines()[0]
            path.write_text(first_line + "\n", encoding="utf-8")
            self.assertTrue(es.verify(self.repo))

            tip = es._tip_path(self.repo)
            if tip.exists():
                tip.unlink()
            self.assertTrue(es.verify(self.repo))
            with self.assertRaisesRegex(ValueError, "append recusado"):
                es.append_event(self.repo, "exec", {"n": 3})

    def test_external_state_accepts_concurrent_appends(self):
        state = self.state("state-concurrent")
        with mock.patch.dict(os.environ, {"HENKE_STATE_DIR": str(state)}):
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(lambda n: es.append_event(self.repo, "exec", {"n": n}), range(8)))
            self.assertEqual(es.verify(self.repo), [])
            seqs = [event["seq"] for event in es._iter_events(es.events_path(self.repo))]
            self.assertEqual(seqs, list(range(1, 9)))


class TestMigrate(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="evmig_")
        self.repo = Path(self.td.name)
        (self.repo / ".henke" / "cache" / "scans").mkdir(parents=True)

    def tearDown(self):
        self.td.cleanup()

    def test_migrate_imports_legacy_stores(self):
        (self.repo / ".henke" / "exec_log.jsonl").write_text(
            json.dumps({"cmd": "pytest", "exit": 0,
                        "testes_descobertos": 5, "entry_hash": "x"}) + "\n",
            encoding="utf-8")
        (self.repo / ".henke" / "cache" / "gate_cache.json").write_text(
            json.dumps({"entries": {"k1": {"key": "k1", "gate": "h",
                                          "exit_code": 0}}}),
            encoding="utf-8")
        (self.repo / ".henke" / "cache" / "scans" / "hazard.json").write_text(
            json.dumps({"scanner": "hazard", "exit": 0}), encoding="utf-8")
        stats = es.migrate(self.repo)
        self.assertEqual(stats["exec"], 1)
        self.assertEqual(stats["gate_result"], 1)
        self.assertEqual(stats["scan_result"], 1)
        self.assertEqual(es.verify(self.repo), [])
        # Idempotente
        stats2 = es.migrate(self.repo)
        self.assertTrue(stats2["skipped"])
        self.assertEqual(stats2["exec"], 0)

    def test_rebuild_derived_regenerates_ledger(self):
        (self.repo / ".henke" / "exec_log.jsonl").write_text(
            json.dumps({"cmd": "python -m pytest", "exit": 0,
                        "testes_descobertos": 7, "testes_passados": 7,
                        "stdout_sha256": "s", "entry_hash": "h"}) + "\n",
            encoding="utf-8")
        es.migrate(self.repo)
        out = es.rebuild_derived(self.repo)
        self.assertEqual(out["ledger_entries"], 1)
        ledger = json.loads(
            (self.repo / ".henke" / "LEDGER.json").read_text(encoding="utf-8"))
        self.assertEqual(ledger[0]["testes_descobertos"], 7)


if __name__ == "__main__":
    unittest.main()
