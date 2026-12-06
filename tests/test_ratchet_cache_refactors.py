"""Cache, pipeline and incremental scan behavior at trust boundaries."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from henke import gate_cache, gate_parallel, gate_pipeline
from henke.metricas import scan_manifest


class TestAuthenticatedCacheBoundaries(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        env = dict(os.environ)
        env.pop("HENKE_STATE_DIR", None)
        env.update({
            "HENKE_CACHE_DIR": str(self.root / "cache"),
            "HENKE_SECRET_DIR": str(self.root / "secrets"),
            "HENKE_CONFIG_DIR": str(self.root / "config"),
        })
        self.environ = patch.dict(os.environ, env, clear=True)
        self.environ.start()
        self.addCleanup(self.environ.stop)
        with gate_cache._CACHE_LOCK:
            gate_cache._IN_MEMORY_CACHE.clear()

    def test_individual_entry_precedes_stale_consolidated_and_wrapped_fallback_works(self):
        gate_cache.store_cached_gate("key", {"exit_code": 0, "stdout": "old"}, self.repo)
        index = self.root / "cache/gate_cache.json"
        stale = index.read_bytes()
        gate_cache.store_cached_gate("key", {"exit_code": 1, "stdout": "new"}, self.repo)
        index.write_bytes(stale)
        gate_cache._IN_MEMORY_CACHE.clear()
        self.assertEqual("new", gate_cache.get_cached_gate("key", self.repo)["stdout"])
        (self.root / "cache/gates/key.json").unlink()
        index.write_text(json.dumps({"schema": 2, "entries": json.loads(stale)}), encoding="utf-8")
        gate_cache._IN_MEMORY_CACHE.clear()
        self.assertEqual("old", gate_cache.get_cached_gate("key", self.repo)["stdout"])

    def test_failed_store_removes_signed_stale_memory_and_disk(self):
        gate_cache.store_cached_gate("key", {"stdout": "old"}, self.repo)
        original = gate_cache._atomic_write_file

        def refuse_individual(path, content):
            if path.parent.name == "gates":
                raise OSError("write failed")
            original(path, content)

        with patch.object(gate_cache, "_atomic_write_file", side_effect=refuse_individual):
            gate_cache.store_cached_gate("key", {"stdout": "new"}, self.repo)
        self.assertIsNone(gate_cache.get_cached_gate("key", self.repo))
        self.assertNotIn("key", json.loads((self.root / "cache/gate_cache.json").read_text(encoding="utf-8")))
        self.assertFalse((self.root / "cache/gates/key.json").exists())

    def test_entry_hmac_ignores_access_metadata_but_rejects_verdict_changes(self):
        entry = {"exit_code": 0, "stdout": "allowed", "access_count": 1, "last_accessed": "old"}
        entry["hmac"] = gate_cache._compute_entry_hmac(b"trusted", "key", entry)
        entry.update(access_count=100, last_accessed="new")
        self.assertTrue(gate_cache._verify_entry_hmac(b"trusted", "key", entry))
        entry["exit_code"] = 1
        self.assertFalse(gate_cache._verify_entry_hmac(b"trusted", "key", entry))
        self.assertFalse(gate_cache._verify_entry_hmac(None, "key", entry))

    def test_hash_inputs_include_hidden_configuration_and_ignore_runtime_state(self):
        (self.repo / ".github").mkdir()
        (self.repo / ".github/config.yml").write_text("on: push", encoding="utf-8")
        (self.repo / ".henke").mkdir()
        (self.repo / ".henke/CONFIG.json").write_text("{}", encoding="utf-8")
        (self.repo / ".henke/events.jsonl").write_text("runtime", encoding="utf-8")
        (self.repo / "main.py").write_text("print('ok')", encoding="utf-8")
        rows = dict(gate_cache._collect_files_to_hash([], self.repo))
        self.assertEqual({".github/config.yml", ".henke/CONFIG.json", "main.py"}, set(rows))
        self.assertEqual(hashlib.sha256(b"print('ok')").hexdigest(), rows["main.py"])


class TestPipelineBoundaries(unittest.TestCase):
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

    def test_incomplete_and_failed_collector_never_call_the_gate(self):
        for response in (subprocess.CompletedProcess([], 2, "rows", "failure"),
                         subprocess.CompletedProcess([], 0, "rows", "SKIP-PARSE: broken.py")):
            with tempfile.TemporaryDirectory() as temporary:
                repo = Path(temporary).resolve()
                baseline = repo / "baseline.tsv"
                baseline.write_text("a.py\t2\t1\t0\n", encoding="utf-8")
                with patch.object(gate_pipeline, "_run", side_effect=[response]), \
                        patch("sys.stderr", io.StringIO()):
                    self.assertEqual(2, gate_pipeline.main(["ratchet", "--repo", str(repo), "--baseline", str(baseline)]))
                self.assertFalse((repo / ".henke/evidence/pipeline").exists())

    def test_empty_fence_is_na_and_does_not_write_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary).resolve()
            fence = repo / "fence.json"
            fence.write_text("{}", encoding="utf-8")
            with patch.object(gate_pipeline, "_run", side_effect=[subprocess.CompletedProcess([], 0, "[]", "")]), \
                    patch("sys.stdout", io.StringIO()):
                self.assertEqual(3, gate_pipeline.main(["fence", "--repo", str(repo), "--fence", str(fence)]))
            self.assertFalse((repo / ".henke/evidence/pipeline").exists())

    def test_gate_consumes_private_run_and_promotion_keeps_exact_collector_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary).resolve()
            baseline = repo / "baseline.tsv"
            baseline.write_text("a.py\t2\t1\t0\n", encoding="utf-8")
            collector = "a.py\t2\t1\t0\n"
            consumed = []

            def execute(argv, **kwargs):
                if "--current" not in argv:
                    return subprocess.CompletedProcess(argv, 0, collector, "")
                artifact = Path(argv[argv.index("--current") + 1])
                consumed.append((artifact.name, artifact.read_text(encoding="utf-8")))
                return subprocess.CompletedProcess(argv, 1, "red verdict\n", "")

            with patch.object(gate_pipeline, "_run", side_effect=execute), patch("sys.stdout", io.StringIO()):
                self.assertEqual(1, gate_pipeline.main(["ratchet", "--repo", str(repo), "--baseline", str(baseline)]))
            self.assertNotEqual("ratchet-current.tsv", consumed[0][0])
            self.assertEqual(collector, consumed[0][1])
            self.assertEqual(collector, (repo / ".henke/evidence/pipeline/ratchet-current.tsv").read_text(encoding="utf-8"))


class TestParallelAndManifestBoundaries(unittest.TestCase):
    def test_missing_executable_does_not_cancel_the_other_gate(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary).resolve()
            specs = [gate_parallel.GateSpec("missing", (str(repo / "missing-executable"),), repo),
                     gate_parallel.GateSpec("allowed", (sys.executable, "-Es", "-c", "print('actual result')"), repo)]
            results = gate_parallel.run_gates_parallel(specs, max_parallel=2)
        self.assertEqual(["missing", "allowed"], [r.name for r in results])
        self.assertEqual([2, 0], [r.exit_code for r in results])
        self.assertTrue(results[0].output_error)
        self.assertIn("actual result", results[1].stdout)
        self.assertTrue(results[1].passed)
        self.assertEqual(2, gate_parallel.aggregate_exit_code(results))

    def test_old_dependencies_invalidate_reverse_users_after_edge_removal(self):
        merged = {"user.py": {"dependency.py"}, "top.py": {"user.py"}}
        self.assertEqual({"dependency.py", "user.py", "top.py"},
                         scan_manifest._reverse_closure(merged, {"dependency.py"}))

    def test_manifest_hmac_and_every_fingerprint_axis_are_required(self):
        manifest = {"schema_version": 1, "files": {"a.py": {"findings": []}}}
        manifest["hmac"] = scan_manifest._manifest_hmac(b"trusted", manifest)
        self.assertTrue(scan_manifest._manifest_hmac_ok(b"trusted", manifest))
        manifest["files"]["a.py"]["findings"] = [{"rule": "changed"}]
        self.assertFalse(scan_manifest._manifest_hmac_ok(b"trusted", manifest))
        fp = {key: key for key in ("id", "version", "script_sha256", "engine_sha256", "python", "args_sha256", "config_sha256", "graph_version")}
        self.assertTrue(scan_manifest._manifest_fingerprint_ok({"scanner": dict(fp)}, fp))
        for key in fp:
            with self.subTest(axis=key):
                changed = {**fp, key: "different"}
                self.assertFalse(scan_manifest._manifest_fingerprint_ok({"scanner": changed}, fp))

    def test_locked_manifest_runs_fresh_without_persisting(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            repo = root / "repo"
            repo.mkdir()
            (repo / "view.html").write_text("<button>Allowed</button>", encoding="utf-8")
            spec = next(s for s in scan_manifest.scanner_specs() if s.scanner_id == "a11y")
            with patch.dict(os.environ, {"HENKE_CACHE_DIR": str(root / "cache"), "HENKE_SECRET_DIR": str(root / "secrets")}), \
                    patch.object(scan_manifest._ManifestLock, "acquire", return_value=False):
                result = scan_manifest.run_incremental_scan(repo, spec)
            self.assertEqual(0, result.exit_code)
            self.assertEqual(("view.html",), result.scanned_files)
            self.assertIn("manifest_locked", result.reasons)
            self.assertEqual([], list((root / "cache").rglob("a11y.json")))


if __name__ == "__main__":
    unittest.main()
