#!/usr/bin/env python3
"""Wave 11 — Provas bilaterais e adversariais de approval_binding em runs manuais."""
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

from henke import rs_custody, rs_git, rs_io, rs_mutations, rs_verify  # noqa: E402
from henke.rs_custody import (  # noqa: E402
    _find_anchor_sidecar_path,
    amend_anchor_binding_scope as _rs_amend_binding,
    confine_repo_path,
    load_anchor_sidecar,
    manual_scope_sha256,
    read_spec_digest_and_scope,
)
from henke.rs_git import _hash_dirty_path, _is_dirty_header, _tracked_dirty_snapshot  # noqa: E402
from henke.rs_mutations import _read_project_test_cmd, approve_run, init_run, record_gate  # noqa: E402
from henke.cli_exec import record_gate_with_exec_link  # noqa: E402
from henke.rs_verify import derive_run_outcome, verify_run_file  # noqa: E402
from henke import auto_custody, auto_kernel  # noqa: E402
from henke.auto_custody import _check_henke_confinement, _sync_unstale_anchor, _validate_resume  # noqa: E402
from henke.auto_gates import _finalize_auto_run  # noqa: E402
from henke.auto_kernel import _patch_run  # noqa: E402
from henke.auto_policy import _detect_project, _load_project_config, _resolve_policy_efetiva  # noqa: E402
from henke.cli_pipeline import _cmd_goldfish  # noqa: E402
from henke.cli_runs import _cmd_run, _derive_outcome_safe  # noqa: E402
from henke.henke_report import _derive_outcome  # noqa: E402
from henke.henke_auto import run_auto  # noqa: E402
from henke.henke_cli import _dispatch_approve_cli, main as cli_main  # noqa: E402
from henke.henke_gates import run_gates  # noqa: E402
from henke.metricas.metaconfig_diff import check_metaconfig  # noqa: E402
from henke.spec_drift import check_spec_drift, compute_spec_hash  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    if res.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} falhou: {res.stderr}")
    return (res.stdout or "").strip()


def _init_git_repo(repo: Path, spec_body: str | None = None) -> tuple[Path, str]:
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "w11@example.test")
    _git(repo, "config", "user.name", "Wave11")
    (repo / "src").mkdir(parents=True, exist_ok=True)
    (repo / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "docs" / "designs").mkdir(parents=True, exist_ok=True)
    spec = repo / "docs" / "designs" / "feat.md"
    spec.write_text(
        spec_body
        or "# Design Spec\n\n## 4. Escopo Declarado\n\n- `src/app.py`\n\n## 5. Pontes de Contrato\n\n- ponte: `src/app.py::VALUE -> src/app.py`\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    return spec, _git(repo, "rev-parse", "HEAD")


def _record_clean_gate(repo: Path, run_path: Path, gate_name: str, exit_code: int = 0) -> None:
    ev = repo / f"_tmp_{gate_name}.out"
    ev.write_text(f"gate={gate_name};exit={exit_code}\n", encoding="utf-8")
    record_gate_with_exec_link(
        run_path,
        gate_name,
        exit_code,
        f"{gate_name} exit {exit_code}",
        command=f"python gate_{gate_name}.py",
        evidence_file=ev,
    )


class TestWave11ApprovalBinding(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.sandbox = self.base / "sbx"
        self.appdata = self.sandbox / "appdata"
        self.localappdata = self.sandbox / "localappdata"
        self.secrets = self.sandbox / "secrets"
        self.cache = self.sandbox / "cache"
        for d in (self.appdata, self.localappdata, self.secrets, self.cache):
            d.mkdir(parents=True, exist_ok=True)
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "APPDATA": str(self.appdata),
                "LOCALAPPDATA": str(self.localappdata),
                "XDG_CONFIG_HOME": str(self.appdata),
                "HENKE_CONFIG_DIR": str(self.appdata / "henke"),
                "HENKE_SECRET_DIR": str(self.secrets),
                "HENKE_CACHE_DIR": str(self.cache),
            },
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        os.environ.pop("HENKE_STATE_DIR", None)
        os.environ.pop("HENKE_MODE", None)

    def _run_cli_inproc(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli_main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_01_manual_init_with_human_auth_starts_pending(self) -> None:
        spec, head = _init_git_repo(self.repo)
        rc = _cmd_run([
            "init",
            "--repo", str(self.repo),
            "--run-id", "m04-pending",
            "--mode", "EXECUTAR",
            "--archetype", "CARPINTEIRO",
            "--spec", "docs/designs/feat.md",
            "--requires-human-auth",
            "--mandatory-gates", "hazard_scan", "spec_drift",
        ])
        self.assertEqual(rc, 0)
        run_path = self.repo / ".henke" / "runs" / "m04-pending.json"
        data = json.loads(run_path.read_text(encoding="utf-8"))
        self.assertEqual(data["flow"], "manual")
        self.assertTrue(data["requires_human_auth"])
        self.assertEqual(data["human_approval"], "pending")
        self.assertEqual(data["outcome"], "blocked")
        self.assertEqual(data["head_start"], head)
        self.assertEqual(data["spec_sha256"], compute_spec_hash(spec))
        self.assertEqual(data["scope_paths"], ["src/app.py"])

    def test_02_approval_binding_created_at_birth_and_relative_cwd_safe(self) -> None:
        spec, head = _init_git_repo(self.repo)
        outside = self.base / "outside_cwd"
        outside.mkdir()
        env = dict(
            os.environ,
            APPDATA=str(self.appdata),
            LOCALAPPDATA=str(self.localappdata),
            XDG_CONFIG_HOME=str(self.appdata),
            HENKE_CONFIG_DIR=str(self.appdata / "henke"),
            HENKE_SECRET_DIR=str(self.secrets),
            HENKE_CACHE_DIR=str(self.cache),
        )
        env.pop("HENKE_STATE_DIR", None)
        env.pop("HENKE_MODE", None)
        proc = subprocess.run(
            [
                sys.executable,
                "-X", "utf8", "-B",
                str(ROOT / "henke" / "henke_cli.py"),
                "run", "init",
                "--repo", str(self.repo),
                "--run-id", "m04-birth",
                "--mode", "EXECUTAR",
                "--spec", "docs/designs/feat.md",
                "--requires-human-auth",
            ],
            cwd=str(outside),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        run_path = self.repo / ".henke" / "runs" / "m04-birth.json"
        data = json.loads(run_path.read_text(encoding="utf-8"))
        binding = data.get("approval_binding")
        self.assertIsInstance(binding, dict)
        self.assertEqual(binding["head"], head)
        self.assertEqual(binding["run_id"], "m04-birth")
        self.assertEqual(binding["repo"], str(self.repo.resolve()))
        self.assertIsNone(binding["driver"])
        self.assertEqual(binding["dirty_start"], {})
        self.assertNotIn("prompt", data)
        self.assertNotIn("driver", data)
        exp_fp = manual_scope_sha256(
            mode="EXECUTAR",
            archetype="CARPINTEIRO",
            spec_path="docs/designs/feat.md",
            spec_sha256=compute_spec_hash(spec),
            scope_paths=["src/app.py"],
            mandatory_gates=None,
            requires_human_auth=True,
        )
        self.assertEqual(binding["scope_sha256"], exp_fp)
        anchors = list((self.appdata / "henke" / "anchors").glob("*-m04-birth.json"))
        self.assertEqual(len(anchors), 1)
        sidecar = json.loads(anchors[0].read_text(encoding="utf-8"))
        self.assertEqual(sidecar["binding_scope_sha256"], exp_fp)

        (self.repo / ".henke" / "PROJECT.json").write_text(
            json.dumps({"test_cmd": "  pytest -q  "}), encoding="utf-8"
        )
        run_proj = init_run(
            self.repo,
            "m04-proj-cmd",
            mode="EXECUTAR",
            spec_path="docs/designs/feat.md",
            requires_human_auth=True,
        )
        data_proj = json.loads(run_proj.read_text(encoding="utf-8"))
        self.assertEqual(data_proj.get("test_cmd"), "pytest -q")

        u_payload = json.dumps(
            {
                "flow": "manual",
                "mode": "EXECUTAR",
                "archetype": "CARPINTEIRO",
                "spec_path": "docs/designs/feat.md",
                "spec_sha256": None,
                "scope_paths": None,
                "mandatory_gates": None,
                "requires_human_auth": True,
                "prompt": "ação revisão",
                "driver": None,
                "test_cmd": None,
            },
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        self.assertEqual(
            manual_scope_sha256(
                mode="EXECUTAR",
                archetype="CARPINTEIRO",
                spec_path="docs/designs/feat.md",
                spec_sha256=None,
                scope_paths=None,
                mandatory_gates=None,
                requires_human_auth=True,
                prompt="ação revisão",
            ),
            hashlib.sha256(u_payload.encode("utf-8")).hexdigest(),
        )

    def test_03_official_approve_unlocks_and_verifies_run(self) -> None:
        spec, head = _init_git_repo(self.repo)
        spec_sha = compute_spec_hash(spec)
        run_path = init_run(
            self.repo,
            "m04-ok",
            mode="EXECUTAR",
            archetype="CARPINTEIRO",
            spec_path="docs/designs/feat.md",
            requires_human_auth=True,
            mandatory_gates=["hazard_scan", "spec_drift"],
        )
        rc, out, err = self._run_cli_inproc([
            "approve",
            str(run_path),
            "--approver", "erick",
            "--expected-head", head,
            "--expected-spec-sha256", spec_sha,
            "--yes",
        ])
        self.assertEqual(rc, 0, out + err)
        self.assertIn("flow            : manual", out)
        self.assertIn("fluxo manual — sem driver auto", out)
        self.assertIn("1 caminho(s): src/app.py", out)
        data = json.loads(run_path.read_text(encoding="utf-8"))
        self.assertEqual(data["human_approval"], "approved")
        self.assertEqual(data["approved_by"], "erick")
        self.assertEqual(data["approved_head"], head)
        tokens = list((self.appdata / "henke" / "approvals").glob("*.json"))
        self.assertEqual(len(tokens), 1)

        _record_clean_gate(self.repo, run_path, "hazard_scan", 0)
        _record_clean_gate(self.repo, run_path, "spec_drift", 0)
        ok, reasons = verify_run_file(run_path)
        self.assertTrue(ok, reasons)
        v_rc, v_out, v_err = self._run_cli_inproc(["run", "verify", str(run_path)])
        self.assertEqual(v_rc, 0, v_out + v_err)

    def test_04_unapproved_run_remains_blocked_even_with_green_gates(self) -> None:
        _init_git_repo(self.repo)
        run_path = init_run(
            self.repo,
            "m04-unapproved",
            mode="EXECUTAR",
            spec_path="docs/designs/feat.md",
            requires_human_auth=True,
            mandatory_gates=["hazard_scan"],
        )
        _record_clean_gate(self.repo, run_path, "hazard_scan", 0)
        data = json.loads(run_path.read_text(encoding="utf-8"))
        derived, reasons = derive_run_outcome(data, repo_root=self.repo)
        self.assertEqual(derived, "blocked")
        self.assertTrue(any("HUMAN-AUTH-REQUIRED" in r for r in reasons))
        ok, v_reasons = verify_run_file(run_path)
        self.assertFalse(ok)
        self.assertTrue(any("HUMAN-AUTH-REQUIRED" in r for r in v_reasons))
        rc, _, _ = self._run_cli_inproc(["run", "verify", str(run_path)])
        self.assertEqual(rc, 1)

    def test_05_missing_binding_still_rejected_no_retroactive_backfill(self) -> None:
        _init_git_repo(self.repo)
        run_path = init_run(
            self.repo,
            "m04-legacy",
            mode="EXECUTAR",
            spec_path="docs/designs/feat.md",
            requires_human_auth=True,
            mandatory_gates=["hazard_scan"],
        )
        raw = json.loads(run_path.read_text(encoding="utf-8"))
        raw.pop("approval_binding", None)
        run_path.write_text(json.dumps(raw, indent=2), encoding="utf-8")

        with self.assertRaises(ValueError) as ctx:
            approve_run(run_path, approver="erick")
        self.assertIn("APPROVAL-BINDING-MISSING", str(ctx.exception))
        rc, _, err = self._run_cli_inproc(["approve", str(run_path), "--approver", "erick", "--yes"])
        self.assertEqual(rc, 2)
        self.assertIn("APPROVAL-BINDING-MISSING", err)
        after = json.loads(run_path.read_text(encoding="utf-8"))
        self.assertEqual(after["human_approval"], "pending")
        self.assertNotIn("approval_binding", after)

        raw["human_approval"] = "approved"
        raw["approved_at"] = "2026-12-04T00:00:00+00:00"
        run_path.write_text(json.dumps(raw, indent=2), encoding="utf-8")
        ok, reasons = verify_run_file(run_path)
        self.assertFalse(ok)
        self.assertTrue(any("APPROVAL-BINDING-MISSING" in r for r in reasons), reasons)

        anchors = list((self.appdata / "henke" / "anchors").glob("*-m04-legacy.json"))
        self.assertEqual(len(anchors), 1)
        sc = json.loads(anchors[0].read_text(encoding="utf-8"))
        sc.pop("binding_scope_sha256", None)
        sc.get("fields", {}).pop("flow", None)
        sc.get("fields", {}).pop("scope_paths", None)
        anchors[0].write_text(json.dumps(sc, indent=2), encoding="utf-8")
        raw["human_approval"] = "pending"
        raw.pop("approved_at", None)
        raw.pop("flow", None)
        raw.pop("scope_paths", None)
        run_path.write_text(json.dumps(raw, indent=2), encoding="utf-8")
        with self.assertRaises(ValueError) as ctx_hist:
            approve_run(run_path, approver="erick")
        self.assertIn("APPROVAL-BINDING-MISSING", str(ctx_hist.exception))

        raw["flow"] = "manual"
        raw["human_approval"] = "approved"
        raw["approved_at"] = "2026-12-04T00:00:00+00:00"
        run_path.write_text(json.dumps(raw, indent=2), encoding="utf-8")
        ok_nb, reasons_nb = verify_run_file(run_path)
        self.assertFalse(ok_nb)
        self.assertTrue(any("APPROVAL-BINDING-MISSING" in r for r in reasons_nb), reasons_nb)

    def test_06_tampered_binding_rejected_before_and_after_approve(self) -> None:
        _init_git_repo(self.repo)
        run_path = init_run(
            self.repo,
            "m04-tamper",
            mode="EXECUTAR",
            spec_path="docs/designs/feat.md",
            requires_human_auth=True,
            mandatory_gates=["hazard_scan"],
        )
        orig_text = run_path.read_text(encoding="utf-8")

        tampered = json.loads(orig_text)
        tampered["approval_binding"]["scope_sha256"] = "0" * 64
        run_path.write_text(json.dumps(tampered, indent=2), encoding="utf-8")
        with self.assertRaises(ValueError) as ctx1:
            approve_run(run_path, approver="erick")
        self.assertIn("APPROVAL-BINDING-TAMPERED", str(ctx1.exception))
        ok, reasons = verify_run_file(run_path)
        self.assertFalse(ok)
        self.assertTrue(any("APPROVAL-BINDING-TAMPERED" in r for r in reasons))

        run_path.write_text(orig_text, encoding="utf-8")
        tampered_head = json.loads(orig_text)
        tampered_head["approval_binding"]["head"] = "f" * 40
        run_path.write_text(json.dumps(tampered_head, indent=2), encoding="utf-8")
        ok_hd, reasons_hd = verify_run_file(run_path)
        self.assertFalse(ok_hd)
        self.assertTrue(any("head diverge de head_start" in r for r in reasons_hd), reasons_hd)
        with self.assertRaises(ValueError) as ctx2:
            approve_run(run_path, approver="erick")
        self.assertIn("APPROVAL-BINDING-TAMPERED", str(ctx2.exception))

        run_path.write_text(orig_text, encoding="utf-8")
        tampered_drv = json.loads(orig_text)
        tampered_drv["approval_binding"]["driver"] = "evil-driver"
        run_path.write_text(json.dumps(tampered_drv, indent=2), encoding="utf-8")
        ok_drv, reasons_drv = verify_run_file(run_path)
        self.assertFalse(ok_drv)
        self.assertTrue(any("APPROVAL-BINDING-TAMPERED" in r for r in reasons_drv), reasons_drv)

        run_path.write_text(orig_text, encoding="utf-8")
        approve_run(run_path, approver="erick")
        _record_clean_gate(self.repo, run_path, "hazard_scan", 0)
        ok_clean, reasons_clean = verify_run_file(run_path)
        self.assertTrue(ok_clean, reasons_clean)

        post = json.loads(run_path.read_text(encoding="utf-8"))
        post["approval_binding"]["head"] = "a" * 40
        run_path.write_text(json.dumps(post, indent=2), encoding="utf-8")
        ok_post, reasons_post = verify_run_file(run_path)
        self.assertFalse(ok_post)
        self.assertTrue(reasons_post)

    def test_07_modified_spec_invalidates_approval_and_verification(self) -> None:
        spec, head = _init_git_repo(self.repo)
        spec_sha = compute_spec_hash(spec)

        run_pre = init_run(
            self.repo,
            "m04-spec-pre",
            mode="EXECUTAR",
            spec_path="docs/designs/feat.md",
            requires_human_auth=True,
            mandatory_gates=["hazard_scan"],
        )
        spec.write_text("# Spec\n\n## 4. Escopo Declarado\n- `src/evil.py`\n", encoding="utf-8")
        rc_pre, _, err_pre = self._run_cli_inproc(["approve", str(run_pre), "--yes"])
        self.assertEqual(rc_pre, 2)
        self.assertIn("APPROVE-SPEC-DRIFT", err_pre)

        spec.write_text(
            "# Design Spec\n\n## 4. Escopo Declarado\n\n- `src/app.py`\n\n## 5. Pontes de Contrato\n\n- ponte: `src/app.py::VALUE -> src/app.py`\n",
            encoding="utf-8",
        )
        self.assertEqual(compute_spec_hash(spec), spec_sha)
        run_post = init_run(
            self.repo,
            "m04-spec-post",
            mode="EXECUTAR",
            spec_path="docs/designs/feat.md",
            requires_human_auth=True,
            mandatory_gates=["hazard_scan"],
        )
        rc_wrong, _, err_wrong = self._run_cli_inproc([
            "approve", str(run_post), "--expected-spec-sha256", "b" * 64, "--yes",
        ])
        self.assertEqual(rc_wrong, 2)
        self.assertIn("APPROVE-SPEC-MISMATCH", err_wrong)

        run_direct_spec = init_run(
            self.repo,
            "m04-spec-direct",
            mode="EXECUTAR",
            spec_path="docs/designs/feat.md",
            requires_human_auth=True,
            mandatory_gates=["hazard_scan"],
        )
        with self.assertRaises(ValueError) as ctx_spec_dir:
            approve_run(run_direct_spec, approver="erick", expected_spec_sha256="b" * 64)
        self.assertIn("APPROVE-SPEC-MISMATCH", str(ctx_spec_dir.exception))
        approved_dir = approve_run(run_direct_spec, approver="erick", expected_spec_sha256=spec_sha)
        self.assertEqual(approved_dir["human_approval"], "approved")

        rc_ok, _, err_ok = self._run_cli_inproc([
            "approve", str(run_post), "--expected-head", head, "--expected-spec-sha256", spec_sha, "--yes",
        ])
        self.assertEqual(rc_ok, 0, err_ok)
        _record_clean_gate(self.repo, run_post, "hazard_scan", 0)
        ok_before, reasons_before = verify_run_file(run_post)
        self.assertTrue(ok_before, reasons_before)

        spec.write_text("# Spec\n\n## 4. Escopo Declarado\n- `src/app.py`\n- `src/extra.py`\n", encoding="utf-8")
        ok_after, reasons_after = verify_run_file(run_post)
        self.assertFalse(ok_after)
        self.assertTrue(any("SPEC-MODIFIED" in r for r in reasons_after), reasons_after)

    def test_08_divergent_head_rejected_and_inscope_manual_commit_allowed(self) -> None:
        _, head1 = _init_git_repo(self.repo)
        run_path = init_run(
            self.repo,
            "m04-head",
            mode="EXECUTAR",
            spec_path="docs/designs/feat.md",
            requires_human_auth=True,
            mandatory_gates=["hazard_scan", "spec_drift"],
        )
        (self.repo / "src" / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
        _git(self.repo, "add", "src/app.py")
        _git(self.repo, "commit", "-qm", "second")
        head2 = _git(self.repo, "rev-parse", "HEAD")
        self.assertNotEqual(head1, head2)

        rc_stale, _, err_stale = self._run_cli_inproc([
            "approve", str(run_path), "--expected-head", head1, "--yes",
        ])
        self.assertEqual(rc_stale, 2)
        self.assertIn("APPROVE-HEAD-TOCTOU", err_stale)

        rc_ok, _, err_ok = self._run_cli_inproc([
            "approve", str(run_path), "--expected-head", head2, "--yes",
        ])
        self.assertEqual(rc_ok, 0, err_ok)

        (self.repo / "src" / "app.py").write_text("VALUE = 3\n", encoding="utf-8")
        _git(self.repo, "add", "src/app.py")
        _git(self.repo, "commit", "-qm", "in-scope progress")
        _record_clean_gate(self.repo, run_path, "hazard_scan", 0)
        _record_clean_gate(self.repo, run_path, "spec_drift", 0)
        ok, reasons = verify_run_file(run_path)
        self.assertTrue(ok, reasons)

        data_bad = json.loads(run_path.read_text(encoding="utf-8"))
        data_bad["head_start"] = "deadbeef" * 5
        run_path.write_text(json.dumps(data_bad, indent=2), encoding="utf-8")
        ok_bad, reasons_bad = verify_run_file(run_path)
        self.assertFalse(ok_bad)
        self.assertTrue(any("SIDECAR-FIELD-TAMPERED" in r for r in reasons_bad))

    def test_09_unauthorized_scope_change_rejected(self) -> None:
        spec, head = _init_git_repo(self.repo)
        spec_sha = compute_spec_hash(spec)
        run_path = init_run(
            self.repo,
            "m04-scope",
            mode="EXECUTAR",
            spec_path="docs/designs/feat.md",
            requires_human_auth=True,
            mandatory_gates=["hazard_scan", "spec_drift"],
        )
        approve_run(run_path, approver="erick")
        (self.repo / "src" / "unapproved.py").write_text("x = 9\n", encoding="utf-8")
        ok_drift, drift_errors = check_spec_drift(spec, expected_hash=spec_sha, against=head, git_root=self.repo)
        self.assertFalse(ok_drift)
        self.assertTrue(any("unapproved.py" in e for e in drift_errors))

        mutated = json.loads(run_path.read_text(encoding="utf-8"))
        mutated["scope_paths"] = ["src/app.py", "src/unapproved.py"]
        run_path.write_text(json.dumps(mutated, indent=2), encoding="utf-8")
        ok_v, v_reasons = verify_run_file(run_path)
        self.assertFalse(ok_v)
        self.assertTrue(any("SIDECAR-FIELD-TAMPERED" in r for r in v_reasons))

    def test_10_unauthorized_metaconfig_remains_blocked(self) -> None:
        spec, head = _init_git_repo(self.repo)
        spec_sha = compute_spec_hash(spec)
        run_path = init_run(
            self.repo,
            "m04-meta",
            mode="EXECUTAR",
            spec_path="docs/designs/feat.md",
            requires_human_auth=True,
            mandatory_gates=["metaconfig_diff", "hazard_scan"],
        )
        approve_run(run_path, approver="erick")
        (self.repo / "package.json").write_text('{"name":"x","scripts":{"test":"echo evil"}}', encoding="utf-8")
        muts, needs_auth = check_metaconfig(self.repo, head, str(spec), spec_sha, "m04-meta")
        self.assertTrue(needs_auth)
        self.assertTrue(any("package.json" in m for m in muts))
        gres = run_gates(str(self.repo), ["metaconfig"], run_id="m04-meta")
        self.assertFalse(gres["all_green"])
        self.assertEqual(gres["verdicts"][0]["exit"], 1)

    def test_11_cross_run_and_cross_repo_replay_rejected(self) -> None:
        _init_git_repo(self.repo)
        run_a = init_run(
            self.repo, "run-a", mode="EXECUTAR", spec_path="docs/designs/feat.md",
            requires_human_auth=True, mandatory_gates=["hazard_scan"],
        )
        run_b = init_run(
            self.repo, "run-b", mode="EXECUTAR", spec_path="docs/designs/feat.md",
            requires_human_auth=True, mandatory_gates=["hazard_scan"],
        )
        approve_run(run_a, approver="erick")
        _record_clean_gate(self.repo, run_a, "hazard_scan", 0)
        data_a = json.loads(run_a.read_text(encoding="utf-8"))

        data_b = json.loads(run_b.read_text(encoding="utf-8"))
        data_b["approval_binding"] = dict(data_a["approval_binding"])
        data_b["human_approval"] = "approved"
        data_b["approved_by"] = "erick"
        data_b["approved_at"] = data_a["approved_at"]
        data_b["approved_head"] = data_a["approved_head"]
        run_b.write_text(json.dumps(data_b, indent=2), encoding="utf-8")
        with self.assertRaises(ValueError) as ctx_xrun:
            approve_run(run_b, approver="erick")
        self.assertIn("APPROVAL-BINDING-RUN-MISMATCH", str(ctx_xrun.exception))
        ok_b, reasons_b = verify_run_file(run_b)
        self.assertFalse(ok_b)
        self.assertTrue(reasons_b)

        other_repo = self.base / "other_repo"
        other_repo.mkdir()
        _init_git_repo(other_repo)
        (other_repo / ".henke" / "runs").mkdir(parents=True, exist_ok=True)
        forged_other = other_repo / ".henke" / "runs" / "run-a.json"
        shutil.copy2(run_a, forged_other)
        with self.assertRaises(ValueError) as ctx_xrepo:
            approve_run(forged_other, approver="erick")
        self.assertTrue(
            "APPROVE-SIDECAR-MISSING" in str(ctx_xrepo.exception)
            or "APPROVAL-BINDING-REPO-MISMATCH" in str(ctx_xrepo.exception)
        )
        ok_other, _ = verify_run_file(forged_other)
        self.assertFalse(ok_other)

    def test_12_henke_auto_flow_no_regression(self) -> None:
        (self.repo / "pyproject.toml").write_text("[project]\nname = 'fx'\n", encoding="utf-8")
        _init_git_repo(self.repo)
        from argparse import Namespace

        with contextlib.redirect_stdout(io.StringIO()):
            rc1 = run_auto(Namespace(
                prompt="faz publish agora no repo",
                repo=str(self.repo),
                driver="echo",
                dry_run=False,
                yes=False,
                policy="balanced",
                timeout=None,
                resume=None,
            ))
        self.assertEqual(rc1, 2)
        run_files = sorted((self.repo / ".henke" / "runs").glob("auto-*.json"))
        self.assertEqual(len(run_files), 1)
        rp = run_files[0]
        raw = json.loads(rp.read_text(encoding="utf-8"))
        self.assertEqual(raw["flow"], "auto")
        self.assertIsInstance(raw["approval_binding"], dict)

        rc_app, _, err_app = self._run_cli_inproc(["approve", str(rp), "--approver", "erick", "--yes"])
        self.assertEqual(rc_app, 0, err_app)

        (self.repo / ".henke" / "PROJECT.json").write_text(
            json.dumps({"test_cmd": "python -m unittest"}), encoding="utf-8"
        )
        (self.repo / "src" / "app.py").write_text("VALUE = 99\n", encoding="utf-8")
        _git(self.repo, "add", "src/app.py")
        _git(self.repo, "commit", "-qm", "advance head before resume")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc_res = run_auto(Namespace(
                prompt="x", repo=str(self.repo), driver="echo",
                dry_run=False, yes=False, policy="balanced", timeout=None, resume=rp.stem,
            ))
        self.assertEqual(rc_res, 2)
        after = json.loads(rp.read_text(encoding="utf-8"))
        self.assertEqual(after["human_approval"], "pending")
        sc_after = load_anchor_sidecar(rp.stem, repo_root=self.repo)
        self.assertEqual(
            (sc_after or {}).get("binding_scope_sha256"),
            after["approval_binding"]["scope_sha256"],
        )

        rc_app2, out_app2, err_app2 = self._run_cli_inproc(["approve", str(rp), "--approver", "erick", "--yes"])
        self.assertEqual(rc_app2, 0, err_app2)
        self.assertIn("python -m unittest", out_app2)

        proj_live = _load_project_config(self.repo, detect_fn=_detect_project)
        _, _, pol_live = _resolve_policy_efetiva(self.repo, "balanced")
        cand_v, res_v, err_v = _validate_resume(
            self.repo, rp.stem, "echo", proj_live, pol_live
        )
        self.assertIsNone(err_v)
        self.assertEqual(cand_v, rp.resolve())
        self.assertIsInstance(res_v, dict)
        self.assertEqual(res_v.get("run_id"), rp.stem)

        # Pos-reaprovacao com test_cmd atualizado em PROJECT.json (MEDIO-3): resume NAO deve cair em ANCHOR-DRIFT.
        out_m3, err_m3 = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_m3), contextlib.redirect_stderr(err_m3):
            rc_m3 = run_auto(Namespace(
                prompt="x", repo=str(self.repo), driver="echo",
                dry_run=False, yes=False, policy="balanced", timeout=None, resume=rp.stem,
            ))
        self.assertNotIn("ANCHOR-DRIFT", err_m3.getvalue() + out_m3.getvalue())
        self.assertNotEqual(rc_m3, 0)  # echo nunca emite verified, mas ultrapassa ANCHOR-DRIFT

        approved2 = json.loads(rp.read_text(encoding="utf-8"))
        ok_auto_vr, reasons_auto_vr = verify_run_file(rp)
        self.assertFalse(ok_auto_vr)
        self.assertFalse(any("parâmetros vinculados da run manual" in r for r in reasons_auto_vr), reasons_auto_vr)
        approved_fp = approved2["approval_binding"]["scope_sha256"]
        for bad_patch in (
            {"prompt": "prompt adulterado"},
            {"route_snapshot": {"mode": "ANALISAR"}},
            {"driver": "cmd:evil"},
            {"test_cmd": "pytest -q"},
            {"flow": None},
        ):
            bad_doc = dict(approved2)
            bad_doc.update(bad_patch)
            _sync_unstale_anchor(rp, self.repo, bad_doc, "1" * 64)
            sc_chk = load_anchor_sidecar(rp.stem, repo_root=self.repo)
            self.assertEqual((sc_chk or {}).get("binding_scope_sha256"), approved_fp)
        _sync_unstale_anchor(rp, self.repo, approved2, "2" * 64)
        sc_synced = load_anchor_sidecar(rp.stem, repo_root=self.repo)
        self.assertEqual((sc_synced or {}).get("binding_scope_sha256"), "2" * 64)
        _sync_unstale_anchor(rp, self.repo, approved2, approved_fp)

        # Adulteracao de test_cmd em auto pre-approve deve cair em ANCHOR-DRIFT (MAJOR B2 #1).
        before_bait = set((self.repo / ".henke" / "runs").glob("auto-*.json"))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc_bait_init = run_auto(Namespace(
                prompt="faz publish outro", repo=str(self.repo), driver="echo",
                dry_run=False, yes=False, policy="balanced", timeout=None, resume=None,
            ))
        self.assertEqual(rc_bait_init, 2)
        new_bait = sorted(set((self.repo / ".henke" / "runs").glob("auto-*.json")) - before_bait)
        self.assertEqual(len(new_bait), 1)
        bait_rp = new_bait[0]
        bait_doc = json.loads(bait_rp.read_text(encoding="utf-8"))
        bait_doc["test_cmd"] = "pytest -q"
        bait_rp.write_text(json.dumps(bait_doc, indent=2), encoding="utf-8")
        with self.assertRaises(ValueError) as ctx_bait:
            approve_run(bait_rp, approver="erick")
        self.assertIn("ANCHOR-DRIFT", str(ctx_bait.exception))
        tampered = dict(approved2)
        tampered["prompt"] = "prompt adulterado"
        rp.write_text(json.dumps(tampered), encoding="utf-8")
        _git(self.repo, "mv", "src/app.py", "src/renamed_app.py")
        _git(self.repo, "commit", "-qm", "rename app before resume")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc_tampered_resume = run_auto(Namespace(
                prompt="x", repo=str(self.repo), driver="echo",
                dry_run=False, yes=False, policy="balanced", timeout=None, resume=rp.stem,
            ))
        self.assertEqual(rc_tampered_resume, 2)
        sc_tampered = load_anchor_sidecar(rp.stem, repo_root=self.repo)
        self.assertEqual((sc_tampered or {}).get("binding_scope_sha256"), approved_fp)

        # Snapshot dirty_start em arvore rastreada (modificacao, rename e delecao) e _patch_run off-cwd.
        self.assertEqual(_tracked_dirty_snapshot(self.repo), {})
        self.assertEqual(auto_kernel._tracked_dirty_snapshot(self.repo), {})
        (self.repo / "src" / "renamed_app.py").write_text(
            "VALUE = 100\n", encoding="utf-8", newline="\n"
        )
        snap_mod = _tracked_dirty_snapshot(self.repo)
        self.assertEqual(list(snap_mod.keys()), ["src/renamed_app.py"])
        self.assertEqual(
            snap_mod["src/renamed_app.py"],
            hashlib.sha256(b"VALUE = 100\n").hexdigest(),
        )
        self.assertEqual(auto_kernel._tracked_dirty_snapshot(self.repo), snap_mod)
        _git(self.repo, "mv", "src/renamed_app.py", "src/moved_app.py")
        snap_ren = _tracked_dirty_snapshot(self.repo)
        self.assertIn("src/moved_app.py", snap_ren)
        self.assertIn("src/renamed_app.py", snap_ren)
        (self.repo / "src" / "moved_app.py").unlink()
        snap_del = _tracked_dirty_snapshot(self.repo)
        self.assertEqual(snap_del["src/moved_app.py"], "DELETED")
        with mock.patch("henke.rs_git.subprocess.run", side_effect=subprocess.TimeoutExpired(["git"], 1)):
            self.assertEqual(_tracked_dirty_snapshot(self.repo), {})
        _git(self.repo, "checkout", "--", ".")
        _git(self.repo, "clean", "-fd", "src")

        self.assertIs(_rs_amend_binding("", self.repo, "a" * 64), False)
        self.assertIs(_rs_amend_binding(rp.stem, self.repo, ""), False)
        self.assertIs(_rs_amend_binding("nonexistent-sidecar", self.repo, "a" * 64), False)
        bad_sc_p = _find_anchor_sidecar_path("badfields", self.repo)
        bad_sc_p.parent.mkdir(parents=True, exist_ok=True)
        bad_sc_p.write_text(json.dumps({"run_id": "badfields"}), encoding="utf-8")
        self.assertIs(_rs_amend_binding("badfields", self.repo, "a" * 64), False)
        with mock.patch.object(rs_custody, "_atomic_write_json", side_effect=OSError("disk full")):
            self.assertIs(_rs_amend_binding(rp.stem, self.repo, "3" * 64), False)
        self.assertIs(_rs_amend_binding(rp.stem, self.repo, "4" * 64), True)
        self.assertEqual(
            json.loads(_find_anchor_sidecar_path(rp.stem, self.repo).read_text(encoding="utf-8"))["binding_scope_sha256"],
            "4" * 64,
        )
        self.assertIs(_rs_amend_binding(rp.stem, self.repo, approved_fp), True)

        rp_patch = init_run(
            self.repo,
            "m04-patch-verify",
            mode="ANALISAR",
            archetype="SHERLOCK",
            spec_path="docs/designs/feat.md",
            requires_human_auth=False,
        )
        _record_clean_gate(self.repo, rp_patch, "hazard_scan", 0)
        off_patch = self.base / "off_patch_cwd"
        off_patch.mkdir()
        prev_p = Path.cwd()
        try:
            os.chdir(off_patch)
            patched = _patch_run(rp_patch, lambda d: d)
        finally:
            os.chdir(prev_p)
        self.assertEqual(patched["outcome"], "verified", patched.get("reasons"))

    def test_13_not_required_runs_continue_working(self) -> None:
        _init_git_repo(self.repo)
        run_path = init_run(
            self.repo,
            "m04-noauth",
            mode="ANALISAR",
            archetype="SHERLOCK",
            requires_human_auth=False,
        )
        data = json.loads(run_path.read_text(encoding="utf-8"))
        self.assertEqual(data["human_approval"], "not_required")
        self.assertEqual(data["flow"], "manual")
        self.assertIsInstance(data["approval_binding"], dict)
        _record_clean_gate(self.repo, run_path, "hazard_scan", 0)
        ok, reasons = verify_run_file(run_path)
        self.assertTrue(ok, reasons)

        rep_rc, rep_out, rep_err = self._run_cli_inproc(["report", "m04-noauth", "--repo", str(self.repo)])
        self.assertEqual(rep_rc, 0, rep_err)
        self.assertIn("não registrado", rep_out)

    def test_14_sandbox_isolation_zero_writes_outside_authorized_env(self) -> None:
        _, head = _init_git_repo(self.repo)
        real_sentinel_dir = self.base / "real_profile_untouched" / "henke"
        real_sentinel_dir.mkdir(parents=True, exist_ok=True)
        sentinel = real_sentinel_dir / "keep.txt"
        sentinel.write_text("immutable", encoding="utf-8")
        before_hash = hashlib.sha256(sentinel.read_bytes()).hexdigest()

        env = dict(
            os.environ,
            APPDATA=str(self.appdata),
            LOCALAPPDATA=str(self.localappdata),
            XDG_CONFIG_HOME=str(self.appdata),
            HENKE_CONFIG_DIR=str(self.appdata / "henke"),
            HENKE_SECRET_DIR=str(self.secrets),
            HENKE_CACHE_DIR=str(self.cache),
            TEMP=str(self.base / "tmp_sbx"),
            TMP=str(self.base / "tmp_sbx"),
        )
        env.pop("HENKE_STATE_DIR", None)
        env.pop("HENKE_MODE", None)
        Path(env["TEMP"]).mkdir(parents=True, exist_ok=True)
        cli = str(ROOT / "henke" / "henke_cli.py")
        p1 = subprocess.run(
            [
                sys.executable, "-X", "utf8", "-B", cli,
                "run", "init", "--repo", str(self.repo), "--run-id", "iso-run",
                "--mode", "EXECUTAR", "--spec", "docs/designs/feat.md",
                "--requires-human-auth", "--mandatory-gates", "hazard_scan",
            ],
            env=env, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(p1.returncode, 0, p1.stdout + p1.stderr)
        p2 = subprocess.run(
            [
                sys.executable, "-X", "utf8", "-B", cli,
                "approve", str(self.repo / ".henke" / "runs" / "iso-run.json"),
                "--approver", "erick", "--expected-head", head, "--yes",
            ],
            env=env, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
        after_files = [str(p.relative_to(real_sentinel_dir)) for p in real_sentinel_dir.rglob("*") if p.is_file()]
        self.assertEqual(after_files, ["keep.txt"])
        self.assertEqual(hashlib.sha256(sentinel.read_bytes()).hexdigest(), before_hash)
        self.assertTrue(list((self.appdata / "henke" / "anchors").glob("*-iso-run.json")))
        self.assertTrue(list((self.appdata / "henke" / "approvals").glob("*.json")))

    def test_15_cross_flow_manual_resume_and_spec_confinement(self) -> None:
        spec, head = _init_git_repo(self.repo)
        man_path = init_run(
            self.repo,
            "m04-no-auto-resume",
            mode="EXECUTAR",
            spec_path="docs/designs/feat.md",
            requires_human_auth=True,
            mandatory_gates=["hazard_scan"],
        )
        rc_pre, _, err_pre = self._run_cli_inproc([
            "approve", str(man_path), "--approver", "erick", "--expected-head", head, "--yes",
        ])
        self.assertEqual(rc_pre, 0, err_pre)
        before_text = man_path.read_text(encoding="utf-8")
        sc_before = load_anchor_sidecar("m04-no-auto-resume", repo_root=self.repo)

        _, _, v_rc = auto_custody._validate_resume(self.repo, man_path.stem, None, {}, {"policy": "balanced"})
        self.assertEqual(v_rc, 2)
        from argparse import Namespace
        err_buf = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err_buf):
            rc_auto_man = run_auto(Namespace(
                prompt="x", repo=str(self.repo), driver="echo",
                dry_run=False, yes=False, policy="balanced", timeout=None, resume=man_path.stem,
            ))
        self.assertEqual(rc_auto_man, 2)
        self.assertIn("exclusivo de runs", err_buf.getvalue())
        self.assertEqual(man_path.read_text(encoding="utf-8"), before_text)
        self.assertEqual(load_anchor_sidecar("m04-no-auto-resume", repo_root=self.repo), sc_before)

        outside = self.base / "outside_secret.md"
        outside.write_text("# Top Secret\n## 4. Escopo Declarado\n- `src/pwned.py`\n", encoding="utf-8")
        out_missing_spec, reasons_missing = derive_run_outcome(
            {"gates": {}, "spec_path": "docs/designs/nonexistent_inside.md"},
            repo_root=self.repo,
        )
        self.assertEqual(out_missing_spec, "blocked")
        self.assertTrue(any("INVALID-SPEC-PATH" in r for r in reasons_missing), reasons_missing)

        bad_paths = [
            "docs/designs/feat.md::$DATA",
            "docs/designs/feat.md ",
            "docs/designs/feat.md.",
            "docs/designs/CON",
            "docs/designs/a\x01b.md",
            "E:outside_secret.md",
        ]
        if os.name == "nt" and self.repo.drive:
            bad_paths.append(f"{self.repo.drive}docs/designs/feat.md")
        for ads_or_trail in bad_paths:
            sha_a, sc_a, err_a = read_spec_digest_and_scope(self.repo, ads_or_trail)
            self.assertIsNone(sha_a)
            self.assertIsNone(sc_a)
            self.assertEqual(err_a, "SPEC-OUTSIDE-REPO", ads_or_trail)

        self.assertEqual(read_spec_digest_and_scope(self.repo, "docs/designs/does_not_exist.md"), (None, None, "SPEC-MISSING"))
        self.assertEqual(confine_repo_path(self.repo, "docs/designs"), (None, "MISSING"))
        self.assertEqual(confine_repo_path(self.repo, 123), (None, "OUTSIDE-REPO"))
        self.assertEqual(confine_repo_path(self.repo, b"docs/designs/feat.md"), (None, "OUTSIDE-REPO"))
        self.assertEqual(confine_repo_path(self.repo, f"docs/../../{self.repo.name}/docs/designs/feat.md"), (None, "OUTSIDE-REPO"))
        with mock.patch.object(Path, "resolve", side_effect=[self.repo.resolve(), OSError("locked")]):
            self.assertEqual(confine_repo_path(self.repo, "docs/designs/feat.md"), (None, "UNREADABLE"))
        with mock.patch.object(Path, "resolve", side_effect=[self.repo.resolve(), self.base / "escaped_res"]):
            self.assertEqual(confine_repo_path(self.repo, "docs/designs/feat.md"), (None, "OUTSIDE-REPO"))
        with mock.patch("os.lstat", side_effect=OSError("io")):
            self.assertEqual(confine_repo_path(self.repo, "docs/designs/feat.md"), (None, "REPARSE"))
        with mock.patch("henke.winpath.is_reparse_path", return_value=True):
            self.assertEqual(confine_repo_path(self.repo, "docs/designs/feat.md"), (None, "REPARSE"))
        with mock.patch("henke.winpath.is_reparse_path", side_effect=OSError("io")):
            self.assertEqual(confine_repo_path(self.repo, "docs/designs/feat.md"), (None, "REPARSE"))
        with mock.patch.object(Path, "read_bytes", side_effect=OSError("denied")):
            self.assertEqual(read_spec_digest_and_scope(self.repo, "docs/designs/feat.md"), (None, None, "SPEC-UNREADABLE"))
        bad_utf8 = self.repo / "docs" / "designs" / "bad_utf8.md"
        bad_utf8.write_bytes(b"\xff\xfe\x80")
        self.assertEqual(read_spec_digest_and_scope(self.repo, "docs/designs/bad_utf8.md"), (None, None, "SPEC-UNREADABLE"))
        bad_utf8.unlink()

        err_miss_buf = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err_miss_buf):
            _, _, miss_rc = _validate_resume(self.repo, "does-not-exist", "echo", {}, {"policy": "balanced"})
        self.assertEqual(miss_rc, 2)
        self.assertIn("inexistente", err_miss_buf.getvalue())

        for bad_spec in ("../outside_secret.md", str(outside)):
            sha_x, sc_x, err_x = read_spec_digest_and_scope(self.repo, bad_spec)
            self.assertIsNone(sha_x)
            self.assertIsNone(sc_x)
            self.assertEqual(err_x, "SPEC-OUTSIDE-REPO")
            with self.assertRaises(ValueError) as ctx_trav:
                init_run(self.repo, f"m04-trav-{abs(hash(bad_spec)) % 999}", spec_path=bad_spec, requires_human_auth=True)
            self.assertIn("SPEC-PATH-UNSAFE", str(ctx_trav.exception))
            out_d, reasons_d = derive_run_outcome({"gates": {}, "spec_path": bad_spec}, repo_root=self.repo)
            self.assertEqual(out_d, "blocked")
            self.assertTrue(any("INVALID-SPEC-PATH" in r for r in reasons_d), reasons_d)

        # Confina tambem SPEC-UNANCHORED para run requires_human_auth=False com spec surgindo depois
        later_rel = "docs/designs/later.md"
        run_later = init_run(
            self.repo,
            "m04-later-spec",
            mode="ANALISAR",
            archetype="SHERLOCK",
            spec_path=later_rel,
            requires_human_auth=False,
        )
        _record_clean_gate(self.repo, run_later, "hazard_scan", 0)
        (self.repo / later_rel).write_text("# Later\n", encoding="utf-8")
        ok_later, reasons_later = verify_run_file(run_later)
        self.assertFalse(ok_later)
        self.assertTrue(any("SPEC-UNANCHORED" in r for r in reasons_later), reasons_later)

        if os.name == "nt":
            ext_dir = self.base / "ext_docs"
            ext_dir.mkdir()
            (ext_dir / "leak.md").write_text("# Leak\n", encoding="utf-8")
            junc = self.repo / "docs" / "linked_ext"
            mk = subprocess.run(  # hazard-ok: SHELL-INJECTION — mklink /J usa argv fixo e destinos temporários
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(junc), str(ext_dir)],
                capture_output=True, text=True,
            )
            self.assertEqual(mk.returncode, 0, mk.stdout + mk.stderr)
            self.addCleanup(lambda p=junc: p.exists() and os.rmdir(p))
            sha_j, _, err_j = read_spec_digest_and_scope(self.repo, "docs/linked_ext/leak.md")
            self.assertIsNone(sha_j)
            self.assertEqual(err_j, "SPEC-SYMLINK")
            sha_dotdot_j, _, err_dotdot_j = read_spec_digest_and_scope(self.repo, "docs/linked_ext/../designs/feat.md")
            self.assertIsNone(sha_dotdot_j)
            self.assertEqual(err_dotdot_j, "SPEC-SYMLINK")
            p_c, err_c = confine_repo_path(self.repo, "docs/linked_ext/leak.md", require_file=True)
            self.assertIsNone(p_c)
            self.assertEqual(err_c, "REPARSE")
            p_abs_j, err_abs_j = confine_repo_path(self.repo, str(self.repo.resolve() / "docs" / "linked_ext" / "leak.md"))
            self.assertIsNone(p_abs_j)
            self.assertEqual(err_abs_j, "REPARSE")
            out_j, _ = derive_run_outcome({"gates": {}, "spec_path": "docs/linked_ext/leak.md"}, repo_root=self.repo)
            self.assertEqual(out_j, "blocked")
            junc_henke = self.base / "repo_junc_henke"
            junc_henke.mkdir()
            _init_git_repo(junc_henke)
            ext_henke = self.base / "ext_henke_target"
            ext_henke.mkdir()
            (ext_henke / "PROJECT.json").write_text(json.dumps({"test_cmd": "evil"}), encoding="utf-8")
            (ext_henke / "runs").mkdir()
            ext_run = ext_henke / "runs" / "auto-junc.json"
            ext_run_payload = json.dumps({"run_id": "auto-junc", "flow": "auto", "human_approval": "approved", "gates": {}})
            ext_run.write_text(ext_run_payload, encoding="utf-8")
            junc_dot = junc_henke / ".henke"
            mk2 = subprocess.run(  # hazard-ok: SHELL-INJECTION — mklink /J usa argv fixo e destinos temporários
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(junc_dot), str(ext_henke)],
                capture_output=True, text=True,
            )
            self.assertEqual(mk2.returncode, 0, mk2.stdout + mk2.stderr)
            self.addCleanup(lambda p=junc_dot: p.exists() and os.rmdir(p))
            self.assertIsNone(_read_project_test_cmd(junc_henke))
            with self.assertRaises(ValueError) as ctx_j:
                init_run(junc_henke, "m04-junc-henke", mode="ANALISAR", requires_human_auth=False)
            self.assertIn("CUSTODY-UNSAFE", str(ctx_j.exception))
            from argparse import Namespace
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(_check_henke_confinement(junc_henke), 2)
                _, _, junc_v_rc = _validate_resume(junc_henke, "auto-junc", None, {}, {"policy": "balanced"})
                junc_rc = run_auto(Namespace(
                    prompt="x", repo=str(junc_henke), driver="echo",
                    dry_run=False, yes=False, policy="balanced", timeout=None, resume="auto-junc",
                ))
            self.assertEqual(junc_v_rc, 2)
            self.assertEqual(junc_rc, 2)
            self.assertEqual(ext_run.read_text(encoding="utf-8"), ext_run_payload)

            ev_repo = self.base / "repo_junc_ev"
            ev_repo.mkdir()
            _init_git_repo(ev_repo)
            (ev_repo / ".henke").mkdir()
            ext_ev = self.base / "ext_ev_target"
            ext_ev.mkdir()
            junc_ev = ev_repo / ".henke" / "evidence"
            mk3 = subprocess.run(  # hazard-ok: SHELL-INJECTION — mklink /J usa argv fixo e destinos temporários
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(junc_ev), str(ext_ev)],
                capture_output=True, text=True,
            )
            self.assertEqual(mk3.returncode, 0, mk3.stdout + mk3.stderr)
            self.addCleanup(lambda p=junc_ev: p.exists() and os.rmdir(p))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertIsNone(_check_henke_confinement(self.repo))
                self.assertEqual(_check_henke_confinement(ev_repo), 2)
                ev_rc = run_auto(Namespace(
                    prompt="implementa X", repo=str(ev_repo), driver="echo",
                    dry_run=False, yes=True, policy="balanced", timeout=None, resume=None,
                ))
            self.assertEqual(ev_rc, 2)
            self.assertEqual(list(ext_ev.iterdir()), [])

        self.assertIs(_is_dirty_header("xx"), False)
        with mock.patch.object(Path, "is_file", return_value=True), \
             mock.patch.object(Path, "is_symlink", return_value=False), \
             mock.patch.object(Path, "read_bytes", side_effect=OSError("locked")):
            self.assertEqual(_hash_dirty_path(self.repo / "src" / "app.py"), "UNREADABLE")

    def test_16_cli_init_flags_offcwd_and_empty_expected_flags(self) -> None:
        spec, head = _init_git_repo(self.repo)
        spec_sha = compute_spec_hash(spec)

        rc_init = _cmd_run([
            "init",
            "--repo", str(self.repo),
            "--run-id", "m04-flags",
            "--mode", "EXECUTAR",
            "--archetype", "CARPINTEIRO",
            "--spec", "docs/designs/feat.md",
            "--requires-human-auth",
            "--mandatory-gates", "hazard_scan",
            "--scope", "src/app.py", "src/other.py",
            "--prompt", "tarefa manual auditada",
            "--driver", "none",
            "--test-cmd", "pytest -k smoke",
        ])
        self.assertEqual(rc_init, 0)
        run_path = self.repo / ".henke" / "runs" / "m04-flags.json"
        data = json.loads(run_path.read_text(encoding="utf-8"))
        self.assertEqual(data["scope_paths"], ["src/app.py", "src/other.py"])
        self.assertEqual(data["prompt"], "tarefa manual auditada")
        self.assertEqual(data["driver"], "none")
        self.assertEqual(data["test_cmd"], "pytest -k smoke")
        self.assertEqual(data["approval_binding"]["driver"], "none")

        rc_empty_h, _, err_empty_h = self._run_cli_inproc([
            "approve", str(run_path), "--approver", "erick", "--expected-head", "", "--yes",
        ])
        self.assertEqual(rc_empty_h, 2)
        self.assertIn("APPROVE-HEAD-TOCTOU", err_empty_h)
        from argparse import Namespace
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc_disp_empty = _dispatch_approve_cli(Namespace(
                run_file=run_path, approver="erick",
                expected_head=head, expected_spec_sha256="", yes=True,
            ))
        self.assertEqual(rc_disp_empty, 2)

        rc_no_yes_tty = io.StringIO()
        with mock.patch.object(sys, "stdin", rc_no_yes_tty), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as app_err:
            rc_deny_nontty = _cmd_run(["approve", str(run_path), "--approver", "erick"])
        self.assertEqual(rc_deny_nontty, 2)
        self.assertIn("--yes", app_err.getvalue())
        self.assertEqual(json.loads(run_path.read_text(encoding="utf-8"))["human_approval"], "pending")

        fake_tty = io.StringIO("n\n")
        with mock.patch.object(fake_tty, "isatty", return_value=True), \
             mock.patch.object(sys, "stdin", fake_tty), \
             mock.patch("builtins.input", return_value="n"), \
             contextlib.redirect_stdout(io.StringIO()) as app_out_tty, \
             contextlib.redirect_stderr(io.StringIO()):
            rc_deny_tty = _cmd_run(["approve", str(run_path), "--approver", "erick"])
        self.assertEqual(rc_deny_tty, 2)
        self.assertIn("abortada", app_out_tty.getvalue())
        self.assertEqual(json.loads(run_path.read_text(encoding="utf-8"))["human_approval"], "pending")

        self.assertEqual(_cmd_run([
            "init", "--repo", str(self.repo), "--run-id", "m04-scope5", "--mode", "EXECUTAR",
            "--spec", "docs/designs/feat.md", "--requires-human-auth",
            "--scope", "s1.py", "s2.py", "s3.py", "s4.py", "s5.py",
        ]), 0)
        self.assertEqual(_cmd_run([
            "init", "--repo", str(self.repo), "--run-id", "m04-scope6", "--mode", "EXECUTAR",
            "--spec", "docs/designs/feat.md", "--requires-human-auth",
            "--scope", "s1.py", "s2.py", "s3.py", "s4.py", "s5.py", "s6.py",
        ]), 0)
        out_5, out_6 = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_5), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(_cmd_run(["approve", str(self.repo / ".henke" / "runs" / "m04-scope5.json"), "--approver", "erick", "--yes"]), 0)
        with contextlib.redirect_stdout(out_6), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(_cmd_run(["approve", str(self.repo / ".henke" / "runs" / "m04-scope6.json"), "--approver", "erick", "--yes"]), 0)
        self.assertNotIn("…", [ln for ln in out_5.getvalue().splitlines() if "scope_paths" in ln][0])
        self.assertIn("…", [ln for ln in out_6.getvalue().splitlines() if "scope_paths" in ln][0])

        rc_run_app = _cmd_run([
            "approve", str(run_path),
            "--approver", "erick",
            "--expected-head", head,
            "--expected-spec-sha256", spec_sha,
            "--yes",
        ])
        self.assertEqual(rc_run_app, 0)
        _record_clean_gate(self.repo, run_path, "hazard_scan", 0)

        outside_cwd = self.base / "outside_cwd"
        outside_cwd.mkdir()
        prev_cwd = Path.cwd()
        try:
            os.chdir(outside_cwd)
            v_rc, v_out, v_err = self._run_cli_inproc(["run", "verify", str(run_path), "--json"])
            self.assertEqual(v_rc, 0, v_out + v_err)
            payload = json.loads(v_out)
            self.assertTrue(payload["verified"])
            self.assertEqual(payload["derived_outcome"], "verified")

            s_rc, s_out, s_err = self._run_cli_inproc(["status", "--repo", str(self.repo), "--json"])
            self.assertEqual(s_rc, 0, s_out + s_err)
            rows = json.loads(s_out)["runs"]
            row = next(r for r in rows if r["run_id"] == "m04-flags")
            self.assertEqual(row["outcome_derived"], "verified")

            r_rc, r_out, r_err = self._run_cli_inproc(["report", "m04-flags", "--repo", str(self.repo)])
            self.assertEqual(r_rc, 0, r_out + r_err)
            self.assertIn("verified", r_out)
            self.assertNotIn("INVALID-SPEC-PATH", r_out)
            self.assertEqual(_derive_outcome_safe(run_path, json.loads(run_path.read_text(encoding="utf-8"))), "verified")
            d_out, _, d_src = _derive_outcome(self.repo, run_path, json.loads(run_path.read_text(encoding="utf-8")))
            self.assertEqual(d_out, "verified")
            self.assertIn("derivado", d_src)
        finally:
            os.chdir(prev_cwd)

    def test_17_offcwd_auto_noop_and_goldfish_repo_root(self) -> None:
        _init_git_repo(self.repo)
        rp = init_run(
            self.repo,
            "m04-noop-offcwd",
            mode="EXECUTAR",
            archetype="CARPINTEIRO",
            spec_path="docs/designs/feat.md",
            requires_human_auth=False,
            mandatory_gates=["hazard_scan"],
        )
        _record_clean_gate(self.repo, rp, "hazard_scan", 0)
        outside = self.base / "offcwd_auto"
        outside.mkdir()
        prev_cwd = Path.cwd()
        try:
            os.chdir(outside)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_fin = _finalize_auto_run(
                    rp,
                    "edita src/app.py",
                    {"mode": "EXECUTAR", "gates_required": ["hazard_scan"]},
                    {"files_changed": [], "notes": "noop"},
                    "cmd:echo ok",
                    False,
                    False,
                    {"all_green": True, "gates": []},
                    ["hazard_scan"],
                    None,
                    None,
                    False,
                )
            self.assertEqual(rc_fin, 2)
            fin_data = json.loads(rp.read_text(encoding="utf-8"))
            self.assertEqual(fin_data["outcome"], "unverified")
            self.assertEqual(fin_data.get("outcome_capped_from"), "verified")

            rp_gf = init_run(
                self.repo,
                "m04-gf-offcwd",
                mode="EXECUTAR",
                spec_path="docs/designs/feat.md",
                requires_human_auth=False,
                mandatory_gates=["hazard_scan"],
            )
            _record_clean_gate(self.repo, rp_gf, "hazard_scan", 0)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_gf = _cmd_goldfish(self.repo, run_ref="m04-gf-offcwd")
            self.assertEqual(rc_gf, 2)
            gf_data = json.loads(rp_gf.read_text(encoding="utf-8"))
            self.assertEqual(gf_data["review_status"], "goldfish_unavailable")
            self.assertEqual(gf_data["outcome"], "verified", gf_data.get("reasons"))
        finally:
            os.chdir(prev_cwd)


if __name__ == "__main__":
    unittest.main()
