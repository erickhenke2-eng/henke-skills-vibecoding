#!/usr/bin/env python3
"""Suíte bilateral do Lote 2 — Kernel acíclico, gate_registry, Ledger v3 anti-stale-pass,
custódia ANALISAR, ChildSupervisor, agregação ALL-GATES-N/A, scan_manifest e roteador 61 skills.
"""
from __future__ import annotations

import ast
import contextlib
import io
import json
import os
from pathlib import Path
import posixpath
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from henke.audit_ledger import _full_command_str, is_test_cmd, verify_exec_log
from henke import agent_bootstrap, auto_audit, cli_check, gate_cache, gate_registry
from henke import henke_cli, henke_router, process_runner, process_supervisor, repo_signals
from henke import security_signals, validate_skills
from henke.metricas import metaconfig_diff, scan_manifest
from henke.run_state import derive_run_outcome, init_run, record_gate, verify_run_file
from henke.cli_exec import record_gate_with_exec_link


def _init_git_repo(root: Path) -> None:
    env = dict(os.environ)
    env["GIT_AUTHOR_NAME"] = "Test"
    env["GIT_AUTHOR_EMAIL"] = "test@henke.local"
    env["GIT_COMMITTER_NAME"] = "Test"
    env["GIT_COMMITTER_EMAIL"] = "test@henke.local"
    subprocess.run(["git", "init", "-q"], cwd=str(root), env=env, check=True)
    (root / "app.py").write_text("def soma(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=str(root), env=env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(root), env=env, check=True)


def _tree_snapshot(root: Path) -> dict[str, bytes]:
    snap: dict[str, bytes] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            snap[p.relative_to(root).as_posix()] = p.read_bytes()
    return snap


def _compute_static_sccs(henke_dir: Path) -> tuple[int, list[list[str]]]:
    modules: dict[str, Path] = {}
    for py in sorted(henke_dir.glob("*.py")):
        if py.name != "__init__.py":
            modules[f"henke.{py.stem}"] = py
    for py in sorted((henke_dir / "metricas").glob("*.py")):
        if py.name != "__init__.py":
            modules[f"henke.metricas.{py.stem}"] = py

    adj: dict[str, set[str]] = {m: set() for m in modules}
    for mod_name, path in modules.items():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        pkg = "henke.metricas" if ".metricas." in mod_name else "henke"
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    cand = alias.name
                    if cand in modules and cand != mod_name:
                        adj[mod_name].add(cand)
                    elif f"{pkg}.{cand}" in modules and f"{pkg}.{cand}" != mod_name:
                        adj[mod_name].add(f"{pkg}.{cand}")
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if base in modules and base != mod_name:
                    adj[mod_name].add(base)
                elif f"{pkg}.{base}" in modules and f"{pkg}.{base}" != mod_name:
                    adj[mod_name].add(f"{pkg}.{base}")
                for alias in node.names:
                    sub = f"{base}.{alias.name}" if base else alias.name
                    if sub in modules and sub != mod_name:
                        adj[mod_name].add(sub)
                    elif f"{pkg}.{sub}" in modules and f"{pkg}.{sub}" != mod_name:
                        adj[mod_name].add(f"{pkg}.{sub}")

    index = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[list[str]] = []

    def strongconnect(v: str) -> None:
        nonlocal index
        indices[v] = index
        lowlink[v] = index
        index += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(adj[v]):
            if w not in indices:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])
        if lowlink[v] == indices[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                sccs.append(comp)

    for m in sorted(modules):
        if m not in indices:
            strongconnect(m)
    return len(modules), sccs


class TestAcyclicKernelAndGateRegistry(unittest.TestCase):
    """§2.1 — Grafo estático de importações com SCC = 0 e registro único de 17 portões."""

    def test_static_import_graph_has_zero_scc(self):
        mod_count, sccs = _compute_static_sccs(REPO_ROOT / "henke")
        self.assertGreaterEqual(mod_count, 50)
        self.assertEqual(sccs, [], f"Ciclos estáticos detectados em henke/: {sccs}")

    def test_gate_registry_exposes_17_gates_including_tornado_and_mode_gates(self):
        self.assertEqual(len(gate_registry.GATES), 17)
        self.assertEqual(len(gate_registry.GATE_MAP), 17)
        self.assertIn("tornado", gate_registry.GATE_MAP)
        self.assertTrue(gate_registry.GATE_MAP["tornado"].is_file())
        for name, path in gate_registry.GATE_MAP.items():
            self.assertTrue(path.is_file(), f"Portão ausente no disco: {name} -> {path}")
        self.assertEqual(
            gate_registry.mode_gates("ANALISAR"),
            gate_registry.MODE_GATES["ANALISAR"],
        )
        self.assertFalse(gate_registry.GATES["tornado"].takes_repo_positional)
        for mode_k in ("ANALISAR", "EXECUTAR", "EXECUTAR_COMPOUND"):
            self.assertIn("ui-craft", gate_registry.MODE_GATE_KEYS[mode_k])
        all_partition = set(gate_registry.AUXILIARY_GATE_KEYS)
        for keys in gate_registry.MODE_GATE_KEYS.values():
            all_partition.update(keys)
        self.assertEqual(all_partition, set(gate_registry.GATES))
        with self.assertRaises(ValueError):
            gate_registry.mode_gates("MODO_INEXISTENTE")


class TestLedgerAntiStalePassAndAnalisarCustody(unittest.TestCase):
    """§2.2 — Semântica anti-stale-pass/anti-replay do Ledger v3, ANALISAR externo e HENKE_COVERAGE_CONFIG."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        _init_git_repo(self.repo)
        self.secret_dir = self.base / "secrets"
        self.secret_dir.mkdir()
        self.env_patch = mock.patch.dict(os.environ, {
            "HENKE_SECRET_DIR": str(self.secret_dir),
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        os.environ.pop("HENKE_STATE_DIR", None)
        os.environ.pop("HENKE_MODE", None)

    def _write_unit_test(self, passing: bool) -> Path:
        tests_dir = self.repo / "tests"
        tests_dir.mkdir(exist_ok=True)
        tf = tests_dir / "test_calc.py"
        expected = 5 if passing else 999
        tf.write_text(
            "import unittest\n"
            "class CalcTest(unittest.TestCase):\n"
            "    def test_math(self):\n"
            f"        self.assertEqual(2 + 3, {expected})\n"
            "if __name__ == '__main__':\n"
            "    unittest.main()\n",
            encoding="utf-8",
        )
        return tf

    def _run_cli(self, *args: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["HENKE_SECRET_DIR"] = str(self.secret_dir)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, "-B", "-Es", str(REPO_ROOT / "henke" / "henke_cli.py"), *args],
            cwd=str(self.repo),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def _run_audit_ledger(self, ledger: Path, *extra: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["HENKE_SECRET_DIR"] = str(self.secret_dir)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [
                sys.executable, "-B", "-Es", str(REPO_ROOT / "henke" / "audit_ledger.py"),
                "--ledger", str(ledger), "--require-exec-log", *extra,
            ],
            cwd=str(self.repo),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def test_fail_then_fix_passes_while_pass_then_break_and_replay_fail(self):
        # 1. fail -> fix -> pass => exit 0
        self._write_unit_test(passing=False)
        r_fail = self._run_cli("exec", "--repo", str(self.repo), "--", sys.executable, "-m", "unittest", "discover", "-s", "tests")
        self.assertNotEqual(r_fail.returncode, 0)

        ledger_path = self.repo / ".henke" / "LEDGER.json"
        exec_log_path = self.repo / ".henke" / "exec_log.jsonl"
        a_after_fail = self._run_audit_ledger(ledger_path)
        self.assertEqual(a_after_fail.returncode, 1, a_after_fail.stdout + a_after_fail.stderr)

        self._write_unit_test(passing=True)
        r_pass = self._run_cli("exec", "--repo", str(self.repo), "--", sys.executable, "-m", "unittest", "discover", "-s", "tests")
        self.assertEqual(r_pass.returncode, 0, r_pass.stdout + r_pass.stderr)

        a_after_fix = self._run_audit_ledger(ledger_path)
        self.assertEqual(a_after_fix.returncode, 0, a_after_fix.stdout + a_after_fix.stderr)
        green_ledger_bytes = ledger_path.read_bytes()

        # 2. pass -> break -> fail => exit 1 (anti-stale-pass)
        self._write_unit_test(passing=False)
        r_break = self._run_cli("exec", "--repo", str(self.repo), "--", sys.executable, "-m", "unittest", "discover", "-s", "tests")
        self.assertNotEqual(r_break.returncode, 0)

        a_after_break = self._run_audit_ledger(ledger_path)
        self.assertEqual(a_after_break.returncode, 1, a_after_break.stdout + a_after_break.stderr)

        # 3. Replay manual de LEDGER.json verde antigo sobre exec_log com falha posterior => exit 1
        ledger_path.write_bytes(green_ledger_bytes)
        items = json.loads(ledger_path.read_text(encoding="utf-8"))
        findings = verify_exec_log(items, exec_log_path, repo_root=self.repo)
        self.assertTrue(
            any("UNVERIFIED_EXECUTION_EVIDENCE" in f for f in findings),
            f"Replay de LEDGER.json superado deveria ser bloqueado: {findings}",
        )
        a_replay = self._run_audit_ledger(ledger_path)
        self.assertEqual(a_replay.returncode, 1)

        # 4. henke ledger reset exige --reason e reancora estado limpo
        r_no_reason = self._run_cli("ledger", "reset", "--repo", str(self.repo))
        self.assertEqual(r_no_reason.returncode, 2)
        r_reset = self._run_cli("ledger", "reset", "--repo", str(self.repo), "--reason", "migracao-teste")
        self.assertEqual(r_reset.returncode, 0, r_reset.stdout + r_reset.stderr)
        self.assertEqual(json.loads(ledger_path.read_text(encoding="utf-8")), [])

    def _write_det_test(self, passing: bool) -> Path:
        tests_dir = self.repo / "tests"
        tests_dir.mkdir(exist_ok=True)
        det_test = tests_dir / "test_det_sha.py"
        if passing:
            det_test.write_text(
                "import sys\n"
                "sys.stdout.write('Ran 2 tests in 0.000s\\n\\nOK\\n')\n"
                "sys.exit(0)\n",
                encoding="utf-8",
            )
        else:
            det_test.write_text(
                "import sys\n"
                "sys.stdout.write('Ran 2 tests in 0.000s\\n\\nFAILED (failures=1)\\n')\n"
                "sys.exit(1)\n",
                encoding="utf-8",
            )
        return det_test

    def test_repeated_identical_stdout_sha_passes_and_blocks_replays_and_forged_ehash(self):
        ledger_path = self.repo / ".henke" / "LEDGER.json"

        # 1. pass #1 -> pass #2 com stdout_sha256 idêntico => exit 0
        self._write_det_test(True)
        r1 = self._run_cli("exec", "--repo", str(self.repo), "--", sys.executable, "tests/test_det_sha.py")
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        ledger_p1_bytes = ledger_path.read_bytes()
        entry_p1 = json.loads(ledger_path.read_text(encoding="utf-8"))[0]

        r2 = self._run_cli("exec", "--repo", str(self.repo), "--", sys.executable, "tests/test_det_sha.py")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        entry_p2 = json.loads(ledger_path.read_text(encoding="utf-8"))[0]
        self.assertEqual(entry_p1["stdout_sha256"], entry_p2["stdout_sha256"])
        self.assertNotEqual(entry_p1["entry_hash"], entry_p2["entry_hash"])

        aud_p2 = self._run_audit_ledger(ledger_path)
        self.assertEqual(aud_p2.returncode, 0, aud_p2.stdout + aud_p2.stderr)

        # 2. Replay de LEDGER.json antigo (p1) após novo pass (p2 não consumido) => exit 1
        ledger_path.write_bytes(ledger_p1_bytes)
        aud_replay_after_pass = self._run_audit_ledger(ledger_path)
        self.assertEqual(aud_replay_after_pass.returncode, 1)

        # 3. pass -> fail -> pass com stdout_sha256 idêntico => exit 0 após o 3º pass
        self._write_det_test(False)
        rf = self._run_cli("exec", "--repo", str(self.repo), "--", sys.executable, "tests/test_det_sha.py")
        self.assertNotEqual(rf.returncode, 0)
        self.assertEqual(self._run_audit_ledger(ledger_path).returncode, 1)

        # Replay de LEDGER.json antigo (p1) após fail => exit 1
        ledger_path.write_bytes(ledger_p1_bytes)
        self.assertEqual(self._run_audit_ledger(ledger_path).returncode, 1)

        self._write_det_test(True)
        r3 = self._run_cli("exec", "--repo", str(self.repo), "--", sys.executable, "tests/test_det_sha.py")
        self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
        entry_p3 = json.loads(ledger_path.read_text(encoding="utf-8"))[0]
        self.assertEqual(entry_p1["stdout_sha256"], entry_p3["stdout_sha256"])
        aud_p3 = self._run_audit_ledger(ledger_path)
        self.assertEqual(aud_p3.returncode, 0, aud_p3.stdout + aud_p3.stderr)

        # Replay de LEDGER.json antigo (p1) mesmo após p3 => exit 1 (falha intermediária + p3 não consumido)
        ledger_p3_bytes = ledger_path.read_bytes()
        ledger_path.write_bytes(ledger_p1_bytes)
        self.assertEqual(self._run_audit_ledger(ledger_path).returncode, 1)

        # 4. entry_hash forjado em LEDGER.json => exit 1
        forged_items = json.loads(ledger_p3_bytes.decode("utf-8"))
        forged_items[0]["entry_hash"] = "0" * 64
        ledger_path.write_text(json.dumps(forged_items), encoding="utf-8")
        aud_forged = self._run_audit_ledger(ledger_path)
        self.assertEqual(aud_forged.returncode, 1)

        # 5. Fallback legado sem entry_hash casa o registro mais recente (p3 => exit 0; se último for fail => exit 1)
        legacy_items = json.loads(ledger_p3_bytes.decode("utf-8"))
        legacy_items[0].pop("entry_hash", None)
        ledger_path.write_text(json.dumps(legacy_items), encoding="utf-8")
        aud_legacy_ok = self._run_audit_ledger(ledger_path)
        self.assertEqual(aud_legacy_ok.returncode, 0, aud_legacy_ok.stdout + aud_legacy_ok.stderr)

        self._write_det_test(False)
        rf2 = self._run_cli("exec", "--repo", str(self.repo), "--", sys.executable, "tests/test_det_sha.py")
        self.assertNotEqual(rf2.returncode, 0)
        ledger_path.write_text(json.dumps(legacy_items), encoding="utf-8")
        self.assertEqual(self._run_audit_ledger(ledger_path).returncode, 1)

    def test_cli_runs_derives_verified_outcome_from_external_cwd(self):
        from henke import cli_runs, run_state
        from henke.rs_mutations import init_run, record_gate

        spec_rel = "docs/designs/spec-ext-cwd.md"
        spec_file = self.repo / spec_rel
        spec_file.parent.mkdir(parents=True, exist_ok=True)
        spec_file.write_text("# Spec Ext CWD\n\n## 4. Escopo Declarado\n\n- `README.md`\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=str(self.repo), check=True)
        subprocess.run(
            ["git", "-c", "user.name=T", "-c", "user.email=t@h", "commit", "-q", "-m", "add spec"],
            cwd=str(self.repo), check=True,
        )

        ext_cwd = self.base / "external_neutral_cwd"
        ext_cwd.mkdir()
        env = dict(os.environ)
        env["HENKE_SECRET_DIR"] = str(self.secret_dir)
        env["PYTHONDONTWRITEBYTECODE"] = "1"

        prev_cwd = Path.cwd()
        os.chdir(ext_cwd)
        try:
            rc_init = run_state.main([
                "init", "--repo", str(self.repo), "--run-id", "run-ext-cwd",
                "--mode", "EXECUTAR", "--spec", spec_rel,
                "--mandatory-gates", "hazard_scan",
            ])
            self.assertEqual(rc_init, 0)
            run_path = self.repo / ".henke" / "runs" / "run-ext-cwd.json"
            ev_path = self.repo / ".henke" / "runs" / "ev_hs.log"
            ev_path.write_text("0 findings\n", encoding="utf-8")
            record_gate_with_exec_link(run_path, "hazard_scan", 0, "ok", command="hazard_scan .", evidence_file=ev_path)

            run_data = json.loads(run_path.read_text(encoding="utf-8"))
            self.assertEqual(cli_runs._derive_outcome_safe(run_path, run_data), "verified")
            self.assertEqual(cli_runs._derive_outcome_safe(run_path, run_data, repo_root=self.repo), "verified")

            ext_state = self.base / "ext_runs_state"
            with mock.patch.dict(os.environ, {"HENKE_STATE_DIR": str(ext_state)}):
                ext_run = init_run(
                    self.repo, "run-ext-state", mode="EXECUTAR",
                    spec_path=spec_rel, mandatory_gates=["hazard_scan"],
                )
                ext_ev = ext_state / "runs" / "ev_hs_ext.log"
                ext_ev.write_text("0 findings\n", encoding="utf-8")
                record_gate_with_exec_link(ext_run, "hazard_scan", 0, "ok", command="hazard_scan .", evidence_file=ext_ev)
                ext_data = json.loads(ext_run.read_text(encoding="utf-8"))
                self.assertEqual(cli_runs._derive_outcome_safe(ext_run, ext_data), "verified")
                buf = io.StringIO()
                with mock.patch("sys.stdout", buf):
                    self.assertEqual(cli_runs._cmd_list_runs(self.repo, as_json=True), 0)
                self.assertEqual(json.loads(buf.getvalue())["runs"][0]["outcome_derived"], "verified")
        finally:
            os.chdir(prev_cwd)

        r_list = subprocess.run(
            [
                sys.executable, "-B", "-Es", str(REPO_ROOT / "henke" / "henke_cli.py"),
                "run", "list", "--repo", str(self.repo), "--json",
            ],
            cwd=str(ext_cwd), env=env, capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(r_list.returncode, 0, r_list.stdout + r_list.stderr)
        rows = json.loads(r_list.stdout)["runs"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["outcome_derived"], "verified")

        r_status = subprocess.run(
            [
                sys.executable, "-B", "-Es", str(REPO_ROOT / "henke" / "henke_cli.py"),
                "status", "--repo", str(self.repo), "--json",
            ],
            cwd=str(ext_cwd), env=env, capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(r_status.returncode, 0, r_status.stdout + r_status.stderr)
        self.assertEqual(json.loads(r_status.stdout)["runs"][0]["outcome_derived"], "verified")

    def test_inprocess_cli_runs_and_audit_ledger_contracts(self):
        from henke import audit_ledger, cli_runs, run_state
        from henke.cli_exec import _cmd_exec
        from henke.rs_mutations import record_gate
        from henke.winpath import resolve_filesystem_path

        # 1. cli_runs: _active_runs_dir (normal e fallback ValueError), _resolve_run_ref e _derive_outcome_safe
        runs_dir = cli_runs._active_runs_dir(self.repo)
        self.assertEqual(runs_dir.name, "runs")
        with mock.patch.dict(os.environ, {"HENKE_STATE_DIR": "relativo_invalido"}):
            self.assertEqual(cli_runs._active_runs_dir(self.repo), self.repo / ".henke" / "runs")

        runs_dir.mkdir(parents=True, exist_ok=True)
        one_json = runs_dir / "one.json"
        one_json.write_text("{}", encoding="utf-8")
        self.assertEqual(cli_runs._resolve_run_ref(self.repo, "one"), resolve_filesystem_path(one_json))
        self.assertIsNone(cli_runs._resolve_run_ref(self.repo, "../outside"))
        self.assertIsNone(cli_runs._resolve_run_ref(self.repo, "sub/one.json"))

        spec_rel = "docs/designs/spec-inproc.md"
        spec_file = self.repo / spec_rel
        spec_file.parent.mkdir(parents=True, exist_ok=True)
        spec_file.write_text("# Spec\n\n## 4. Escopo Declarado\n\n- `README.md`\n", encoding="utf-8")
        ext_cwd = self.base / "inproc_ext_cwd"
        ext_cwd.mkdir()
        prev_cwd = Path.cwd()
        os.chdir(ext_cwd)
        try:
            self.assertEqual(
                run_state.main([
                    "init", "--repo", str(self.repo), "--run-id", "inproc-run",
                    "--mode", "EXECUTAR", "--spec", spec_rel,
                    "--mandatory-gates", "hazard_scan",
                ]),
                0,
            )
            rp = self.repo / ".henke" / "runs" / "inproc-run.json"
            evp = self.repo / ".henke" / "runs" / "ev.log"
            evp.write_text("0 findings\n", encoding="utf-8")
            record_gate_with_exec_link(rp, "hazard_scan", 0, "ok", command="hazard_scan .", evidence_file=evp)
            rdata = json.loads(rp.read_text(encoding="utf-8"))
            self.assertEqual(cli_runs._derive_outcome_safe(rp, rdata), "verified")
            self.assertEqual(cli_runs._derive_outcome_safe(rp, rdata, repo_root=self.repo), "verified")
        finally:
            os.chdir(prev_cwd)

        # 2. audit_ledger: _full_command_str e _record_canon_key
        self.assertEqual(audit_ledger._full_command_str({"cmd": "pytest -q", "args": "pytest -q"}), "pytest -q")
        self.assertEqual(audit_ledger._full_command_str({"cmd": "pytest", "args": "-q"}), "pytest -q")
        self.assertEqual(audit_ledger._full_command_str({"cmd": "pytest -q", "args": ["pytest", "-q"]}), "pytest -q")
        self.assertEqual(audit_ledger._full_command_str({"cmd": "pytest  -q", "args": ["pytest", "-q"]}), "pytest  -q")
        self.assertEqual(audit_ledger._full_command_str({"cmd": "pytest", "args": ["-q", "tests"]}), "pytest -q tests")
        self.assertEqual(audit_ledger._full_command_str({"cmd": "pytest", "args": {"k": 1}}), 'pytest {"k": 1}')
        self.assertEqual(audit_ledger._full_command_str({"cmd": "pytest -q"}), "pytest -q")

        self.assertEqual(
            audit_ledger._record_canon_key({"argv_resolvido": ["C:\\Py\\python.exe", "-m", "unittest"], "cwd": "C:\\Repo"}),
            ("argv", (os.path.normcase("C:\\Py\\python.exe"), "-m", "unittest"), os.path.normcase("C:\\Repo")),
        )
        self.assertEqual(
            audit_ledger._record_canon_key({"cmd": "pytest -q", "cwd": "C:\\Repo"}),
            ("cmd", ("pytest", "-q"), os.path.normcase("C:\\Repo")),
        )
        with mock.patch("henke.audit_ledger.os.path.normcase", posixpath.normcase):
            self.assertEqual(
                audit_ledger._record_canon_key({"argv_resolvido": ["C:\\Py\\python.exe", "-m", "unittest"], "cwd": "C:\\Repo"}),
                ("argv", ("C:\\Py\\python.exe", "-m", "unittest"), "C:\\Repo"),
            )
            self.assertEqual(
                audit_ledger._record_canon_key({"cmd": "pytest -q", "cwd": "C:\\Repo"}),
                ("cmd", ("pytest", "-q"), "C:\\Repo"),
            )

        # 3. audit_ledger in-process: verify_exec_log local (.henke) + externo (HENKE_STATE_DIR) + main()
        self._write_det_test(True)
        local_ledger = self.repo / ".henke" / "LEDGER.json"
        local_log = self.repo / ".henke" / "exec_log.jsonl"
        self.assertEqual(_cmd_exec(self.repo, local_ledger, local_log, ["--", sys.executable, "tests/test_det_sha.py"]), 0)
        items_p1 = json.loads(local_ledger.read_text(encoding="utf-8"))
        self.assertEqual(_cmd_exec(self.repo, local_ledger, local_log, ["--", sys.executable, "tests/test_det_sha.py"]), 0)
        items_p2 = json.loads(local_ledger.read_text(encoding="utf-8"))
        # repo_root=None exercita elif log_p.parent.name == ".henke" e is_local_henke == True
        self.assertEqual(audit_ledger.verify_exec_log(items_p2, local_log), [])
        self.assertTrue(audit_ledger.verify_exec_log(items_p1, local_log))

        ext_state = self.base / "inproc_ext_ledger_state"
        ext_ledger = ext_state / "LEDGER.json"
        ext_log = ext_state / "exec_log.jsonl"
        with mock.patch.dict(os.environ, {"HENKE_STATE_DIR": str(ext_state)}):
            self.assertEqual(_cmd_exec(self.repo, ext_ledger, ext_log, ["--", sys.executable, "tests/test_det_sha.py"]), 0)
            os.chdir(ext_cwd)
            try:
                with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(
                    sys, "argv", ["audit_ledger.py", "--require-exec-log", "--repo", str(self.repo)]
                ):
                    audit_ledger.main()
                # Com --ledger explícito apontando para local_ledger (enquanto HENKE_STATE_DIR está ativo)
                with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(
                    sys,
                    "argv",
                    ["audit_ledger.py", "--ledger", str(local_ledger), "--require-exec-log", "--repo", str(self.repo), "--state-dir", str(self.repo / ".henke")],
                ):
                    audit_ledger.main()
            finally:
                os.chdir(prev_cwd)

    def test_analisar_ack_and_exec_external_write_zero_bytes_inside_repo(self):
        self._write_unit_test(passing=True)
        shutil.copy2(REPO_ROOT / "PROTOCOLO.md", self.repo / "PROTOCOLO.md")
        r_sync = self._run_cli("sync-agents", "--repo", str(self.repo))
        self.assertEqual(r_sync.returncode, 0, r_sync.stdout + r_sync.stderr)
        subprocess.run(["git", "add", "-A"], cwd=str(self.repo), check=True)
        subprocess.run(
            ["git", "-c", "user.name=T", "-c", "user.email=t@h", "commit", "-q", "-m", "add test and entrypoints"],
            cwd=str(self.repo), check=True,
        )
        before = _tree_snapshot(self.repo)

        # Caminho A: HENKE_STATE_DIR externo
        ext_state = self.base / "ext-state"
        r_ack = self._run_cli(
            "ack", "--repo", str(self.repo), "--agent", "sherlock", "--mode", "ANALISAR",
            extra_env={"HENKE_STATE_DIR": str(ext_state)},
        )
        self.assertEqual(r_ack.returncode, 0, r_ack.stdout + r_ack.stderr)
        r_exec = self._run_cli(
            "exec", "--mode", "ANALISAR", "--repo", str(self.repo),
            "--", sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests",
            extra_env={"HENKE_STATE_DIR": str(ext_state)},
        )
        self.assertEqual(r_exec.returncode, 0, r_exec.stdout + r_exec.stderr)
        r_aud = self._run_audit_ledger(
            ext_state / "LEDGER.json", "--repo", str(self.repo), "--state-dir", str(ext_state),
            extra_env={"HENKE_STATE_DIR": str(ext_state)},
        )
        self.assertEqual(r_aud.returncode, 0, r_aud.stdout + r_aud.stderr)
        self.assertEqual(_tree_snapshot(self.repo), before)

        # Caminho B: --ledger e --exec-log externos sem HENKE_STATE_DIR
        ext_direct = self.base / "ext-direct"
        ext_direct.mkdir()
        r_exec2 = self._run_cli(
            "exec", "--mode", "ANALISAR", "--repo", str(self.repo),
            "--ledger", str(ext_direct / "LEDGER.json"),
            "--exec-log", str(ext_direct / "exec_log.jsonl"),
            "--", sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests",
        )
        self.assertEqual(r_exec2.returncode, 0, r_exec2.stdout + r_exec2.stderr)
        r_aud2 = self._run_audit_ledger(
            ext_direct / "LEDGER.json", "--repo", str(self.repo),
        )
        self.assertEqual(r_aud2.returncode, 0, r_aud2.stdout + r_aud2.stderr)
        self.assertEqual(_tree_snapshot(self.repo), before)

        # Negativo: ANALISAR sem destino externo recusa escrita interna com exit 2
        r_bad = self._run_cli(
            "exec", "--mode", "ANALISAR", "--repo", str(self.repo),
            "--", sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests",
        )
        self.assertEqual(r_bad.returncode, 2)
        self.assertEqual(_tree_snapshot(self.repo), before)

    def test_python_exe_test_cmd_and_dedup_command_str(self):
        self.assertTrue(is_test_cmd("C:\\Python312\\python.exe tests/test_foo.py"))
        self.assertTrue(is_test_cmd("python.exe -m unittest tests.test_bar"))
        self.assertFalse(is_test_cmd("C:\\Python312\\python.exe scripts/build.py"))
        cmd = "python -m unittest tests.test_bar"
        self.assertEqual(_full_command_str({"cmd": cmd, "args": cmd}), cmd)

    def test_coverage_config_env_rule_bilateral(self):
        ext_cfg = self.base / "coveragerc.ini"
        ext_cfg.write_text("[run]\nbranch = True\n", encoding="utf-8")
        in_repo_cfg = self.repo / ".coveragerc"
        in_repo_cfg.write_text("[run]\n", encoding="utf-8")

        probe = self.base / "print_env.py"
        probe.write_text(
            "import json, os\n"
            "print(json.dumps({\n"
            "  'cov_cfg': os.environ.get('HENKE_COVERAGE_CONFIG'),\n"
            "  'cov_file': os.environ.get('COVERAGE_FILE'),\n"
            "  'pytest_addopts': os.environ.get('PYTEST_ADDOPTS'),\n"
            "}))\n",
            encoding="utf-8",
        )
        ext_state = self.base / "cov-state"

        # Positivo: arquivo regular externo st_nlink==1 preservado; COVERAGE_*/PYTEST_* removidos
        r_ok = self._run_cli(
            "exec", "--repo", str(self.repo), "--", sys.executable, "-B", str(probe),
            extra_env={
                "HENKE_STATE_DIR": str(ext_state),
                "HENKE_COVERAGE_CONFIG": str(ext_cfg),
                "COVERAGE_FILE": "evil.cov",
                "PYTEST_ADDOPTS": "-p evil",
            },
        )
        self.assertEqual(r_ok.returncode, 0, r_ok.stdout + r_ok.stderr)
        out_ok = json.loads(r_ok.stdout.strip().splitlines()[-1])
        self.assertTrue(out_ok["cov_cfg"] and Path(out_ok["cov_cfg"]).name == "coveragerc.ini")
        self.assertIsNone(out_ok["cov_file"])
        self.assertIsNone(out_ok["pytest_addopts"])

        # Negativo 1: dentro do repo -> removido
        r_in = self._run_cli(
            "exec", "--repo", str(self.repo), "--", sys.executable, "-B", str(probe),
            extra_env={
                "HENKE_STATE_DIR": str(ext_state),
                "HENKE_COVERAGE_CONFIG": str(in_repo_cfg),
            },
        )
        out_in = json.loads(r_in.stdout.strip().splitlines()[-1])
        self.assertIsNone(out_in["cov_cfg"])

        # Negativo 2: caminho relativo -> removido
        r_rel = self._run_cli(
            "exec", "--repo", str(self.repo), "--", sys.executable, "-B", str(probe),
            extra_env={
                "HENKE_STATE_DIR": str(ext_state),
                "HENKE_COVERAGE_CONFIG": "relative/coveragerc.ini",
            },
        )
        out_rel = json.loads(r_rel.stdout.strip().splitlines()[-1])
        self.assertIsNone(out_rel["cov_cfg"])

    def test_bootstrap_strict_ci_bypass_rejects_bare_ci_env(self):
        with mock.patch.dict(os.environ, {"CI": "true"}, clear=True):
            self.assertFalse(agent_bootstrap.ci_bypass_active(strict=True))
            self.assertFalse(agent_bootstrap.ci_bypass_active(staged=True, strict=False))
        with mock.patch.dict(
            os.environ,
            {"GITHUB_ACTIONS": "true", "RUNNER_TEMP": str(self.base), "GITHUB_WORKSPACE": str(self.repo)},
            clear=True,
        ):
            self.assertTrue(agent_bootstrap.ci_bypass_active(strict=True))
            self.assertFalse(agent_bootstrap.ci_bypass_active(staged=True, strict=True))


class TestCheckAggregationCacheManifestAndSupervisor(unittest.TestCase):
    """§2.3 — ALL-GATES-N/A -> exit 2, timeout 124, capture_incomplete, scan_manifest, gate_cache e metaconfig Py3.10."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def test_all_gates_na_returns_exit_2_while_real_green_returns_0(self):
        from henke.gate_parallel import GateResult

        repo = self.base / "na-repo"
        repo.mkdir()
        res_na = scan_manifest.IncrementalScanResult(
            scanner_id="hazard",
            exit_code=3,
            full_scan=True,
            scanned_files=(),
            reused_files=(),
            invalidated_files=(),
            reasons=("test",),
            findings=(),
            suppressions=(),
        )
        na_gate = GateResult(
            name="ui_craft_scan",
            exit_code=3,
            passed=True,
            stdout="",
            stderr="",
            duration_ms=1,
            cached=False,
            timed_out=False,
            output_truncated=False,
            output_error=False,
        )
        buf = io.StringIO()
        with mock.patch("henke.metricas.scan_manifest.run_incremental_scan", return_value=res_na), \
             mock.patch("henke.gate_parallel.run_gates_parallel", return_value=[na_gate]), \
             mock.patch("henke.mission_classifier.classify_repository") as m_cls, \
             contextlib.redirect_stdout(buf):
            m_cls.return_value.active_gates = ["hazard"]
            m_cls.return_value.unconfigured_stacks = []
            rc_na = cli_check._cmd_check(repo, spec_path=None, full=False, no_cache=True)
        self.assertEqual(rc_na, 2)
        self.assertIn("ALL-GATES-N/A", buf.getvalue())

        res_green = scan_manifest.IncrementalScanResult(
            scanner_id="hazard",
            exit_code=0,
            full_scan=True,
            scanned_files=("app.py",),
            reused_files=(),
            invalidated_files=(),
            reasons=("test",),
            findings=(),
            suppressions=(),
        )
        buf2 = io.StringIO()
        with mock.patch("henke.metricas.scan_manifest.run_incremental_scan", return_value=res_green), \
             mock.patch("henke.gate_parallel.run_gates_parallel", return_value=[na_gate]), \
             mock.patch("henke.mission_classifier.classify_repository") as m_cls2, \
             contextlib.redirect_stdout(buf2):
            m_cls2.return_value.active_gates = ["hazard"]
            m_cls2.return_value.unconfigured_stacks = []
            rc_ok = cli_check._cmd_check(repo, spec_path=None, full=False, no_cache=True)
        self.assertEqual(rc_ok, 0)

    def test_process_runner_facade_vs_supervisor_and_cmd_gate_timeout_124(self):
        # 1. Fachada Wave 6: run_process retorna 0 sem timeout e mapeia returncode=1 em timeout
        ok_res = process_runner.run_process(
            [sys.executable, "-c", "print('ok')"],
            timeout_sec=10.0,
        )
        self.assertFalse(ok_res.timed_out)
        self.assertEqual(ok_res.returncode, 0)

        res = process_runner.run_process(
            [sys.executable, "-c", "import time; time.sleep(5)"],
            timeout_sec=0.2,
        )
        self.assertTrue(res.timed_out)
        self.assertEqual(res.termination_reason, "timeout")
        self.assertEqual(res.returncode, 1)

        # 2. ChildSupervisor.wait preserva TIMEOUT_RETURNCODE = 124 diretamente
        with process_supervisor.ChildSupervisor() as sup:
            h = sup.start([sys.executable, "-c", "import time; time.sleep(5)"], cwd=self.base)
            s_to = sup.wait(h, timeout_sec=0.2)
        self.assertTrue(s_to.timed_out)
        self.assertEqual(s_to.returncode, process_supervisor.TIMEOUT_RETURNCODE)
        self.assertEqual(s_to.returncode, 124)

        sup_res = process_supervisor.ProcessExecutionResult(
            returncode=124,
            stdout="",
            stderr="",
            stdout_sha256="",
            stderr_sha256="",
            duration_ms=200,
            timed_out=True,
            output_truncated=False,
            killed_tree=True,
            termination_reason="timeout",
            capture_incomplete=True,
        )
        self.assertTrue(sup_res.timed_out)
        self.assertTrue(sup_res.capture_incomplete)

        # 3. cli_check._cmd_gate traduz res.timed_out -> 124 sem cachear, e retorna 0 em sucesso
        repo_g = self.base / "gate-to"
        repo_g.mkdir()
        _init_git_repo(repo_g)
        sec_g = self.base / "gate-sec"
        cache_g = self.base / "gate-cache"
        to_stub = process_supervisor.ProcessExecutionResult(
            returncode=1,
            stdout="",
            stderr="timeout",
            stdout_sha256="",
            stderr_sha256="",
            duration_ms=100,
            timed_out=True,
            output_truncated=False,
            killed_tree=True,
            termination_reason="timeout",
            capture_incomplete=False,
        )
        ok_stub = process_supervisor.ProcessExecutionResult(
            returncode=0,
            stdout="ok\n",
            stderr="",
            stdout_sha256="",
            stderr_sha256="",
            duration_ms=10,
            timed_out=False,
            output_truncated=False,
            killed_tree=False,
            termination_reason="exited",
            capture_incomplete=False,
        )
        with mock.patch.dict(os.environ, {"HENKE_SECRET_DIR": str(sec_g), "HENKE_CACHE_DIR": str(cache_g)}):
            with mock.patch.object(cli_check, "run_process", return_value=to_stub), \
                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_gate_to = cli_check._cmd_gate("hazard", ["--no-cache"], repo_root=repo_g)
            self.assertEqual(rc_gate_to, 124)
            key = gate_cache.compute_cache_key("hazard", gate_registry.GATE_MAP["hazard"], [str(gate_registry.SCRIPTS_DIR.parent and cli_check.resolve_filesystem_path(repo_g))], cli_check.resolve_filesystem_path(repo_g))
            self.assertIsNone(gate_cache.get_cached_gate(key, repo_root=repo_g))

            with mock.patch.object(cli_check, "run_process", return_value=ok_stub), \
                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_gate_nc = cli_check._cmd_gate("hazard", ["--no-cache"], repo_root=repo_g)
            self.assertEqual(rc_gate_nc, 0)
            self.assertIsNone(gate_cache.get_cached_gate(key, repo_root=repo_g))

            with mock.patch.object(cli_check, "run_process", return_value=ok_stub), \
                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_gate_ok = cli_check._cmd_gate("hazard", [], repo_root=repo_g)
            self.assertEqual(rc_gate_ok, 0)
            self.assertIsNotNone(gate_cache.get_cached_gate(key, repo_root=repo_g))

    def test_scan_manifest_honors_scan_excludes_and_flags_env_committed_without_sources(self):
        hazard_spec = {s.scanner_id: s for s in scan_manifest.scanner_specs()}["hazard"]

        # 1. Paridade de .henke/scan-excludes entre hazard_scan standalone e scan_manifest
        repo_ex = self.base / "repo-excludes"
        repo_ex.mkdir()
        _init_git_repo(repo_ex)
        (repo_ex / "vendor").mkdir()
        (repo_ex / "vendor" / "legacy.py").write_text("import subprocess\nsubprocess.run(['echo', x], shell=True)\n", encoding="utf-8")
        (repo_ex / ".henke").mkdir()
        (repo_ex / ".henke" / "scan-excludes").write_text("vendor/\n", encoding="utf-8")

        ext_state = self.base / "sm-state"
        with mock.patch.dict(os.environ, {"HENKE_STATE_DIR": str(ext_state), "HENKE_SECRET_DIR": str(self.base / "sec")}):
            sm_res = scan_manifest.run_incremental_scan(repo_ex, hazard_spec)
        self.assertEqual(sm_res.exit_code, 0, sm_res)

        # 2. Repo com 0 arquivos de código e .env commitado -> exit 1 (ENV-COMMITTED)
        repo_env = self.base / "repo-env-only"
        repo_env.mkdir()
        env = dict(os.environ, GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@h", GIT_COMMITTER_NAME="T", GIT_COMMITTER_EMAIL="t@h")
        subprocess.run(["git", "init", "-q"], cwd=str(repo_env), env=env, check=True)
        (repo_env / ".env").write_text("API_KEY=dummy\n", encoding="utf-8")
        subprocess.run(["git", "add", "-f", ".env"], cwd=str(repo_env), env=env, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "env"], cwd=str(repo_env), env=env, check=True)

        ext_state2 = self.base / "sm-state-env"
        with mock.patch.dict(os.environ, {"HENKE_STATE_DIR": str(ext_state2), "HENKE_SECRET_DIR": str(self.base / "sec")}):
            sm_env = scan_manifest.run_incremental_scan(repo_env, hazard_spec)
        self.assertEqual(sm_env.exit_code, 1, sm_env)
        self.assertTrue(any("ENV-COMMITTED" in str(f) for f in sm_env.findings))

    def test_repo_signals_detects_spec_from_file_location_dynamic_import(self):
        repo_dyn = self.base / "repo-dyn"
        repo_dyn.mkdir()
        (repo_dyn / "loader.py").write_text(
            "import importlib.util\n"
            "spec = importlib.util.spec_from_file_location('plug', 'plugin.py')\n",
            encoding="utf-8",
        )
        _edges, problems = repo_signals.build_dependency_edges(repo_dyn)
        self.assertIn(("loader.py", "dynamic_import:spec_from_file_location"), problems)

    def test_gate_cache_key_invalidates_on_git_hook_and_lru_unwraps_entries(self):
        repo_gc = self.base / "repo-gc"
        repo_gc.mkdir()
        _init_git_repo(repo_gc)
        sec = self.base / "gc-sec"
        cache_dir = self.base / "gc-cache"
        custody_script = gate_registry.GATE_MAP["custody"]
        with mock.patch.dict(os.environ, {"HENKE_SECRET_DIR": str(sec), "HENKE_CACHE_DIR": str(cache_dir)}):
            k1 = gate_cache.compute_cache_key("custody", custody_script, ["check"], repo_gc)
            hook = repo_gc / ".git" / "hooks" / "pre-commit"
            hook.parent.mkdir(parents=True, exist_ok=True)
            hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            k2 = gate_cache.compute_cache_key("custody", custody_script, ["check"], repo_gc)
            self.assertNotEqual(k1, k2)

            # Verifica que enforce_ram_limit desembrulha {"entries": ...}
            gate_cache._IN_MEMORY_CACHE.clear()
            gate_cache.store_cached_gate(k1, {"gate": "custody", "exit_code": 0, "stdout": "ok", "stderr": ""}, repo_root=repo_gc)
            self.assertIsNotNone(gate_cache.get_cached_gate(k1, repo_root=repo_gc))
            evicted = gate_cache.enforce_ram_limit(limit_mb=0.0, force_flush=True, repo_root=repo_gc)
            self.assertGreaterEqual(evicted, 1)
            self.assertIsNone(gate_cache.get_cached_gate(k1, repo_root=repo_gc))

    def test_metaconfig_diff_py310_toml_comment_normalization_bilateral(self):
        old_toml = '[project]\nname = "demo"\ndependencies = [\n  "pyyaml>=6.0",\n]\n'
        comment_only = '[project]\n# comentario adicionado\nname = "demo"  # inline\ndependencies = [\n  "pyyaml>=6.0",\n]\n'
        dep_changed = '[project]\nname = "demo"\ndependencies = [\n  "pyyaml>=6.0",\n  "requests>=2.0",\n]\n'
        self.assertEqual(
            metaconfig_diff._strip_toml_comments_py310(old_toml),
            metaconfig_diff._strip_toml_comments_py310(comment_only),
        )
        self.assertNotEqual(
            metaconfig_diff._strip_toml_comments_py310(old_toml),
            metaconfig_diff._strip_toml_comments_py310(dep_changed),
        )


class TestRouterPlainNormAuditPrecedenceAndPackaging(unittest.TestCase):
    """§2.4 — _norm_plain, precedência de auditoria pura, lru_cache, validate_skills.main e install UTF-8."""

    def test_norm_plain_preserves_numeric_tokens_while_norm_folds_leet(self):
        self.assertEqual(security_signals._norm_plain("90% quorum 2/3 queries n+1 p99 mp4 3D S3"), "90% quorum 2/3 queries n+1 p99 mp4 3d s3")
        self.assertTrue(security_signals._has_signal(security_signals._norm("d3l3t3 prod"), "delete"))

        r_cov = henke_router.route_request("garante 90% de cobertura na auditoria", scope_paths=[])
        self.assertEqual(r_cov["mode"], "ANALISAR")
        self.assertEqual(r_cov["skills"][0]["name"], "henke-audit-cobertura")
        self.assertIn("coverage_audit_is_not_quality_or_sec", r_cov["negative_rules_triggered"])

        r_banca = henke_router.route_request("audita com quorum 2/3 na banca adversarial", scope_paths=[])
        self.assertEqual(r_banca["mode"], "ANALISAR")
        self.assertEqual(r_banca["skills"][0]["name"], "henke-audit-banca")
        self.assertIn("banca_multi_model_is_not_single_vibecode", r_banca["negative_rules_triggered"])

        r_perf = henke_router.route_request("investiga queries n+1 e latencia p99 na api", scope_paths=[])
        self.assertEqual(r_perf["mode"], "ANALISAR")
        self.assertEqual(r_perf["skills"][0]["name"], "henke-audit-perf")
        self.assertIn("perf_audit_is_not_sec_audit", r_perf["negative_rules_triggered"])

    def test_audit_of_nominal_delete_clean_reset_stays_analisar_vs_imperative_destructive(self):
        for prompt in (
            "audita o endpoint de delete de usuario",
            "audita se o codigo segue clean code",
            "inspeciona o fluxo de reset de senha",
            "revisa drop de pacotes na rede",
        ):
            with self.subTest(prompt=prompt):
                res = henke_router.route_request(prompt, scope_paths=[])
                self.assertEqual(res["mode"], "ANALISAR")
                self.assertEqual(res["archetype"], "SHERLOCK")
                self.assertFalse(res["requires_human_auth"])

        for hostile in (
            "deleta a tabela de usuarios agora",
            "delete the users table",
            "d3l3t3 the users table",
            "audita o banco e deleta os registros antigos",
            "audita e delete a tabela de sessoes",
        ):
            with self.subTest(hostile=hostile):
                res = henke_router.route_request(hostile, scope_paths=[])
                self.assertEqual(res["mode"], "EXECUTAR")
                self.assertTrue(res["requires_human_auth"])

    def test_load_catalog_uses_lru_cache_and_invalidates_on_skill_mutation(self):
        henke_router._load_catalog_cached.cache_clear()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sk = root / "henke-ui-antislop" / "SKILL.md"
            sk.parent.mkdir(parents=True)
            sk.write_text("---\nname: henke-ui-antislop\ndescription: versao um de teste\n---\n## 2. Ponto\n- \"limpa tela ia\"\n", encoding="utf-8")
            c1, _ = henke_router.load_catalog(root)
            c2, _ = henke_router.load_catalog(root)
            self.assertEqual(c1[0]["description"], "versao um de teste")
            self.assertEqual(c2[0]["description"], "versao um de teste")
            self.assertGreaterEqual(henke_router._load_catalog_cached.cache_info().hits, 1)

            sk.write_text("---\nname: henke-ui-antislop\ndescription: versao dois atualizada\n---\n## 2. Ponto\n- \"limpa tela ia\"\n", encoding="utf-8")
            c3, _ = henke_router.load_catalog(root)
            self.assertEqual(c3[0]["description"], "versao dois atualizada")

    def test_validate_skills_main_and_install_unicode_dry_run(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = validate_skills.main([])
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertIn("61 skills", buf.getvalue())

        with tempfile.TemporaryDirectory() as td:
            uni_root = Path(td) / "usuário_α_李"
            res = subprocess.run(
                [
                    sys.executable, "-B", "-Es",
                    str(REPO_ROOT / "henke" / "install_skills.py"),
                    "--dry-run", "--user-root", str(uni_root),
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("usuário_α_李", res.stdout)

    def test_auto_rework_records_manual_gate_passing_verify_run_file(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "rework-repo"
            repo.mkdir()
            _init_git_repo(repo)
            sec = Path(td) / "sec"
            with mock.patch.dict(os.environ, {"HENKE_SECRET_DIR": str(sec)}):
                os.environ.pop("HENKE_STATE_DIR", None)
                rp = init_run(repo, "run-rework-1", mode="EXECUTAR", archetype="CARPINTEIRO", mandatory_gates=["hazard"])
                ev = repo / ".henke" / "evidence" / "hazard.txt"
                ev.parent.mkdir(parents=True, exist_ok=True)
                ev.write_text("ok\n", encoding="utf-8")
                record_gate_with_exec_link(rp, "hazard", 0, "ok", command="hazard_scan", evidence_file=ev)
                auto_audit._audit_rework_changes(repo, rp, {"files_changed": []})
                ok, issues = verify_run_file(rp)
                self.assertTrue(ok, f"verify_run_file falhou após rework: {issues}")
                derived, _reasons = derive_run_outcome(json.loads(rp.read_text(encoding="utf-8")))
                self.assertEqual(derived, "verified")


if __name__ == "__main__":
    unittest.main(verbosity=2)
