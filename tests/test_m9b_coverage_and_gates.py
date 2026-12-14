"""M9B: cobertura >=85% global e >=92% nos 8 modulos criticos com provas bilaterais."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

from henke.auto_audit import _audit_driver_changes, _audit_rework_changes
from henke.auto_gates import (
    _discover_spec,
    _evaluate_test_cmd_policy,
    _execute_gates_with_rework,
    _execute_project_tests,
    _finalize_auto_run,
    _gates_max_rework,
    _invoke_gates,
    _invoke_test_cmd,
    _preflight_gates,
    _print_report,
    _red_verdicts,
    _test_cmd_tokens,
)
from henke.metricas import coverage_ledger
from henke.metricas.coverage_ledger import init_ledger, render_gaps_markdown, verify_ledger
from henke.run_state import init_run
from henke import spec_drift
from henke.spec_drift import (
    _copy_bound_index,
    _git_paths_z,
    _hooks_fingerprint,
    _scope_glob_re,
    canonical_index_path,
    check_spec_drift,
    compute_spec_hash,
    get_git_root,
    get_touched_files,
    is_path_in_scope,
    parse_declared_scope,
    parse_declared_symbols,
    read_canonical_baseline,
    read_gate_baseline,
    read_staged_index,
)


def _git_init_repo(repo: Path) -> str:
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "M9B"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "m9b@local"], cwd=repo, check=True)
    (repo / ".gitignore").write_text("*.ign\nign_dir/\n.henke/gate-baseline.json\n", encoding="utf-8")
    (repo / "app.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()


class TestM9BAutoAudit(unittest.TestCase):
    """Cobertura bilateral de henke/auto_audit.py (_audit_driver_changes / _audit_rework_changes)."""

    def test_audit_driver_changes_clean_and_violations(self) -> None:
        with tempfile.TemporaryDirectory(prefix="m9b_aa_") as td:
            repo = Path(td)
            head = _git_init_repo(repo)
            (repo / "keep.ign").write_text("v1\n", encoding="utf-8")
            (repo / "del.ign").write_text("bye\n", encoding="utf-8")
            (repo / "type.ign").write_text("file\n", encoding="utf-8")
            (repo / "old_ut.txt").write_text("ut\n", encoding="utf-8")
            run_path = init_run(repo, "aa-run-1", mode="EXECUTAR", archetype="CARPINTEIRO")

            # 1) Caminho limpo (declaracao cobre o diff real)
            (repo / "app.py").write_text("def ok():\n    return 2\n", encoding="utf-8")
            _audit_driver_changes(repo, run_path, ["./app.py", "old_ut.txt"])
            data = json.loads(run_path.read_text(encoding="utf-8"))
            self.assertEqual(data["gates"]["files_changed_audit"]["exit_code"], 0)

            # 2) Violacoes combinadas: undeclared, NEVER_DECLARED, novo/deletado/modificado/tipo ignorado,
            #    untracked deletado, ignorado declarado, path invalido e phantom
            (repo / "secret_new.ign").write_text("hidden\n", encoding="utf-8")
            (repo / "del.ign").unlink()
            (repo / "keep.ign").write_text("v2-modified\n", encoding="utf-8")
            (repo / "type.ign").unlink()
            (repo / "type.ign").mkdir()
            (repo / "old_ut.txt").unlink()
            (repo / "extra.py").write_text("X = 1\n", encoding="utf-8")
            (repo / ".henke" / "POLICY.json").write_text("{}\n", encoding="utf-8")

            (repo / "ign_dir").mkdir(exist_ok=True)
            (repo / "ign_dir" / "inside.txt").write_text("hi\n", encoding="utf-8")
            _audit_driver_changes(repo, run_path, ["ign_dir/inside.txt", "phantom.py"])
            data2 = json.loads(run_path.read_text(encoding="utf-8"))
            gate = data2["gates"]["files_changed_audit"]
            self.assertEqual(gate["exit_code"], 2)
            ev_text = str(gate.get("summary", ""))
            for tag in (
                "IGNORED-WRITE-UNDECLARED",
                "FILES-CHANGED-IGNORED",
                "FILES-CHANGED-INCOMPLETE",
                "FILES-CHANGED-PHANTOM",
            ):
                self.assertIn(tag, ev_text, ev_text)
            _audit_driver_changes(repo, run_path, ["../escape.py", "/abs/path.py", "C:/win.py"])
            gate_inv = json.loads(run_path.read_text(encoding="utf-8"))["gates"]["files_changed_audit"]
            self.assertEqual(gate_inv["exit_code"], 2)
            self.assertIn("FILES-CHANGED-INVALID", str(gate_inv.get("summary", "")))

            # 3) Rework audit detecta edicao nao declarada + ramo de excecao
            _audit_rework_changes(repo, run_path, {"files_changed": ["app.py"]})
            data3 = json.loads(run_path.read_text(encoding="utf-8"))
            self.assertEqual(data3["gates"]["files_changed_audit"]["exit_code"], 1)

            with mock.patch("henke.auto_audit.load_anchor_sidecar", side_effect=RuntimeError("boom")):
                _audit_rework_changes(repo, run_path, {"files_changed": ["app.py"]})
                data4 = json.loads(run_path.read_text(encoding="utf-8"))
                self.assertEqual(data4["gates"]["files_changed_audit"]["exit_code"], 2)

            # 4) Fallback quando sidecar levanta erro e git status / check-ignore falham
            fake_fail = subprocess.CompletedProcess(["git"], 128, "", "fatal")
            with mock.patch("henke.auto_audit.load_anchor_sidecar", side_effect=RuntimeError("no sidecar")), \
                 mock.patch("henke.auto_audit.subprocess.run", return_value=fake_fail):
                _audit_driver_changes(repo, run_path, ["app.py"])
                data5 = json.loads(run_path.read_text(encoding="utf-8"))
                self.assertEqual(data5["gates"]["files_changed_audit"]["exit_code"], 2)

            # 4b) Sidecar retorna None -> fallback para run_path com ignored_start/untracked_start/hashes
            with mock.patch("henke.auto_audit.load_anchor_sidecar", return_value=None):
                _audit_driver_changes(repo, run_path, ["keep.ign"])
                data4b = json.loads(run_path.read_text(encoding="utf-8"))
                self.assertEqual(data4b["gates"]["files_changed_audit"]["exit_code"], 2)
            # 4c) Ignored file tipo alterado (is_reparse_entry True)
            with mock.patch("henke.auto_audit.is_reparse_entry", return_value=True):
                _audit_driver_changes(repo, run_path, [])
                data4c = json.loads(run_path.read_text(encoding="utf-8"))
                self.assertIn("tipo alterado", str(data4c["gates"]["files_changed_audit"].get("summary", "")))
            # 5) Excecao completa em get_touched_files -> AUDIT-UNAVAILABLE
            with mock.patch("henke.spec_drift.get_touched_files", side_effect=RuntimeError("git dead")):
                _audit_driver_changes(repo, run_path, ["app.py"])
                data6 = json.loads(run_path.read_text(encoding="utf-8"))
                self.assertEqual(data6["gates"]["files_changed_audit"]["exit_code"], 2)
            self.assertEqual(len(head), 40)


class TestM9BAutoGates(unittest.TestCase):
    """Cobertura bilateral de henke/auto_gates.py (_execute_gates_with_rework e helpers)."""

    def test_helpers_and_preflight_bilateral(self) -> None:
        with tempfile.TemporaryDirectory(prefix="m9b_ag_") as td:
            repo = Path(td)
            # _invoke_gates: modulo ausente, excecao e sucesso
            with mock.patch("henke.auto_gates._load_module", return_value=None):
                self.assertIsNone(_invoke_gates(repo, ["hazard_scan"], "r1", 10.0))
                self.assertEqual(_gates_max_rework(), 2)
                ok_pf, probs = _preflight_gates(repo, ["hazard_scan"])
                self.assertFalse(ok_pf)
                self.assertTrue(any("indispon" in p for p in probs))

            fake_mod = types.SimpleNamespace(
                MAX_REWORK=4,
                run_gates=mock.Mock(return_value={"all_green": True, "ran": 1}),
                _resolve_gate=lambda tok, _r, _s: None if tok == "unknown" else (tok, None if tok == "skip" else ["x"]),
                _SKIP_REASONS={"skip": "sem insumo"},
            )
            with mock.patch("henke.auto_gates._load_module", return_value=fake_mod):
                self.assertEqual(_invoke_gates(repo, ["hazard_scan"], "r1", 10.0), {"all_green": True, "ran": 1})
                self.assertEqual(_gates_max_rework(), 4)
                ok_pf2, probs2 = _preflight_gates(repo, ["unknown", "skip", "ok_gate"])
                self.assertFalse(ok_pf2)
                self.assertEqual(len(probs2), 2)

            bad_mod = types.SimpleNamespace(run_gates=mock.Mock(side_effect=RuntimeError("boom")))
            with mock.patch("henke.auto_gates._load_module", return_value=bad_mod):
                self.assertIsNone(_invoke_gates(repo, ["hazard_scan"], "r1", 10.0))

            # _discover_spec sucesso + erro
            with mock.patch("henke.spec_drift.discover_latest_spec", side_effect=RuntimeError("err")):
                self.assertIsNone(_discover_spec(repo))

            # _red_verdicts e _evaluate_test_cmd_policy e _test_cmd_tokens
            self.assertEqual(_red_verdicts(None), [])
            reds = _red_verdicts({"verdicts": [
                {"gate": "g1", "exit_code": 0},
                {"gate": "g2", "exit_code": 3},
                {"gate": "g3", "exit_code": 1, "detail": "fail"},
            ]})
            self.assertEqual([r["gate"] for r in reds], ["g3"])
            cmd_out, rej, eff = _evaluate_test_cmd_policy({"test_cmd": "pytest -q"}, {"allowed_cmds": "pytest -q"}, False)
            self.assertEqual(cmd_out, "pytest -q")
            self.assertFalse(rej)
            self.assertEqual(eff, "pytest -q")
            self.assertEqual(_test_cmd_tokens("python -m unittest"), ["python", "-m", "unittest"])
            self.assertEqual(_test_cmd_tokens("unterminated 'quote"), ["unterminated 'quote"])

    def test_invoke_test_cmd_and_rework_and_project_tests(self) -> None:
        with tempfile.TemporaryDirectory(prefix="m9b_ag2_") as td:
            repo = Path(td)
            _git_init_repo(repo)
            run_path = init_run(repo, "ag-run-1", mode="EXECUTAR", archetype="CARPINTEIRO")

            # _invoke_test_cmd: shlex ValueError fallback, vazio, OSError, sucesso e timeout
            with mock.patch("henke.auto_gates._run_capturing_tree", return_value=(0, "1 passed", "", False)):
                ec_bad, msg_bad = _invoke_test_cmd(repo, "bad 'quote", 10.0)
                self.assertEqual(ec_bad, 0)
                self.assertIn("1 passed", msg_bad)
                ec_ok, out_ok = _invoke_test_cmd(repo, "pytest -q", 10.0)
                self.assertEqual(ec_ok, 0)
                self.assertIn("1 passed", out_ok)
            ec_empty, msg_empty = _invoke_test_cmd(repo, "   ", 10.0)
            self.assertEqual(ec_empty, 2)
            self.assertIn("vazio", msg_empty)
            with mock.patch("henke.auto_gates._run_capturing_tree", side_effect=OSError("no exec")):
                ec_os, msg_os = _invoke_test_cmd(repo, "pytest -q", 10.0)
                self.assertEqual(ec_os, 2)
                self.assertIn("falha", msg_os)
            with mock.patch("henke.auto_gates._run_capturing_tree", return_value=(124, "", "", True)):
                ec_to, out_to = _invoke_test_cmd(repo, "pytest -q", 10.0)
                self.assertEqual(ec_to, 2)
                self.assertIn("TIMEOUT", out_to)

            # _execute_gates_with_rework: sem gates, gres=None, nan timeout, rework sucesso e erro
            g0, r0, _ = _execute_gates_with_rework(
                repo, run_path, "ag-run-1", [], None, float("nan"), None, False, None, None, 10.0, None
            )
            self.assertIsNone(g0)
            self.assertEqual(r0, 0)

            g1, r1, _ = _execute_gates_with_rework(
                repo, run_path, "ag-run-1", ["hazard_scan"], None, 10.0, "echo", False, None, None, 10.0, None,
                invoke_gates_fn=lambda *_a, **_kw: None,
            )
            self.assertIsNone(g1)
            self.assertEqual(r1, 0)

            calls = {"n": 0}
            def _flaky_gates(*_a, **_kw):
                calls["n"] += 1
                if calls["n"] == 1:
                    return {"ran": 1, "all_green": False, "verdicts": [{"gate": "hazard_scan", "exit_code": 1}]}
                return {"ran": 1, "all_green": True, "verdicts": [{"gate": "hazard_scan", "exit_code": 0}]}

            env_path = repo / ".henke" / "env.json"
            env_path.write_text("{}", encoding="utf-8")
            g2, r2, drv2 = _execute_gates_with_rework(
                repo, run_path, "ag-run-1", ["hazard_scan"], None, 10.0, "cmd:x", True,
                {"k": 1}, env_path, 10.0, {"files_changed": ["a.py"]},
                invoke_gates_fn=_flaky_gates,
                dispatch_fn=lambda *_a, **_kw: ({"files_changed": ["b.py"]}, None, None),
                max_rework_fn=lambda: 2,
            )
            self.assertTrue(g2["all_green"])
            self.assertEqual(r2, 1)
            self.assertEqual(drv2["files_changed"], ["b.py"])

            # rework onde dispatch retorna erro
            g3, r3, _ = _execute_gates_with_rework(
                repo, run_path, "ag-run-1", ["hazard_scan"], None, 10.0, "cmd:x", True,
                {"k": 1}, env_path, 10.0, {"files_changed": ["a.py"]},
                invoke_gates_fn=lambda *_a, **_kw: {"ran": 1, "all_green": False, "verdicts": [{"gate": "h", "exit_code": 1}]},
                dispatch_fn=lambda *_a, **_kw: (None, "driver crashed", None),
                max_rework_fn=lambda: 2,
            )
            self.assertFalse(g3["all_green"])
            self.assertEqual(r3, 1)

            # _execute_project_tests: rejeitado, zero tests, exec_log fail, evidence fail, sucesso
            info_rej = _execute_project_tests(repo, run_path, "ag-run-1", "pytest", True, {}, None)
            self.assertEqual(info_rej["exit"], 2)

            info_zero = _execute_project_tests(
                repo, run_path, "ag-run-1", "python -m pytest -q", False, {}, float("nan"),
                invoke_test_fn=lambda _r, _c, _t: (0, "collected 0 items\n"),
            )
            self.assertIn("0 testes", info_zero["detail"])

            info_ok = _execute_project_tests(
                repo, run_path, "ag-run-1", "python -m pytest -q", False, {"timeout_sec": 30}, None,
                invoke_test_fn=lambda _r, _c, _t: (0, "3 passed in 0.10s\n"),
            )
            self.assertEqual(info_ok["exit"], 0)
            self.assertIn("3/3", info_ok["detail"])

            run_path2 = init_run(repo, "ag-run-2", mode="EXECUTAR", archetype="CARPINTEIRO")
            with mock.patch("henke.cli_exec.append_exec_log_entry", side_effect=OSError("disk full")):
                info_unlinked = _execute_project_tests(
                    repo, run_path2, "ag-run-2", "python -m pytest -q", False, {}, 10,
                    invoke_test_fn=lambda _r, _c, _t: (0, "2 passed in 0.10s\n"),
                )
                self.assertIn("recusado", info_unlinked["detail"])

            with mock.patch("henke.auto_gates.is_reparse_entry", return_value=True):
                info_evfail = _execute_project_tests(
                    repo, run_path2, "ag-run-2", "python -m pytest -q", False, {}, 10,
                    invoke_test_fn=lambda _r, _c, _t: (0, "2 passed in 0.10s\n"),
                )
                self.assertEqual(info_evfail["exit"], 0)

            # _print_report e _finalize_auto_run cobrindo ramos finais
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                _print_report(
                    run_path, {"outcome": "blocked", "gates": {}}, "p", {"mode": "EXECUTAR"},
                    None, None, {"ran": 0}, {"cmd": "pytest", "exit": 0, "detail": "ok"}, ["x"],
                )
                _print_report(
                    run_path, {"outcome": "blocked", "gates": {}}, "p", {"mode": "EXECUTAR"},
                    None, None, None, None, ["y"],
                )
                run_path3 = init_run(repo, "ag-run-3", mode="EXECUTAR", archetype="CARPINTEIRO")
                rc_fin = _finalize_auto_run(
                    run_path3, "p", {"mode": "EXECUTAR"}, None, None, False, False,
                    None, ["hazard_scan"], None, None, True,
                )
            self.assertIn("henke approve", buf.getvalue())
            self.assertIn("nenhum port", buf.getvalue())
            self.assertEqual(rc_fin, 2)


class TestM9BSpecDrift(unittest.TestCase):
    """Cobertura bilateral de henke/spec_drift.py (parse_declared_scope, globs, symbols, CLI)."""

    def test_globs_scope_symbols_and_baselines(self) -> None:
        with tempfile.TemporaryDirectory(prefix="m9b_sd_") as td:
            repo = Path(td) / "repo"
            repo.mkdir()
            head = _git_init_repo(repo)
            spec = repo / "docs" / "designs" / "demo.md"
            spec.parent.mkdir(parents=True)
            spec.write_text(
                "# Spec\n## 4. Escopo Declarado\n"
                "- `src/mod.py::func_a`\n"
                "- src/other.py::func_b extra\n"
                "- `docs/**`\n"
                "- `pkg/*`\n"
                "- `cfg/[ab]?.json`\n"
                "- `cfg/[!z].txt`\n"
                "- `cfg/[]x].txt`\n"
                "- `cfg/[unclosed.txt`\n"
                "- `lit/\\*.py`\n"
                "- `deep/**/leaf.py`\n",
                encoding="utf-8",
            )
            declared = parse_declared_scope(spec)
            self.assertIn("src/mod.py", declared)
            syms = parse_declared_symbols(spec)
            self.assertIn(("src/mod.py", "func_a"), syms)
            self.assertIn(("src/other.py", "func_b"), syms)

            # Empty spec symbols
            empty_spec = repo / "empty.md"
            empty_spec.write_text("# No scope\n", encoding="utf-8")
            self.assertEqual(parse_declared_symbols(empty_spec), [])

            # Globs bilaterais
            self.assertTrue(_scope_glob_re("deep/**/leaf.py").match("deep/leaf.py"))
            self.assertTrue(_scope_glob_re("deep/**/leaf.py").match("deep/a/b/leaf.py"))
            self.assertTrue(_scope_glob_re("cfg/[ab]?.json").match("cfg/a1.json"))
            self.assertFalse(_scope_glob_re("cfg/[ab]?.json").match("cfg/c1.json"))
            self.assertTrue(_scope_glob_re("cfg/[!z].txt").match("cfg/a.txt"))
            self.assertFalse(_scope_glob_re("cfg/[!z].txt").match("cfg/z.txt"))
            self.assertTrue(_scope_glob_re("cfg/[]x].txt").match("cfg/].txt"))
            self.assertTrue(_scope_glob_re("cfg/[unclosed.txt").match("cfg/[unclosed.txt"))
            self.assertTrue(_scope_glob_re(r"lit/\*.py").match("lit/*.py"))
            self.assertFalse(_scope_glob_re(r"lit/\*.py").match("lit/ab.py"))

            # is_path_in_scope bilaterais
            self.assertTrue(is_path_in_scope("docs/a/b.md", ["docs/**"]))
            self.assertFalse(is_path_in_scope("other/a.md", ["docs/**"]))
            self.assertTrue(is_path_in_scope("pkg/one.py", ["pkg/*"]))
            self.assertFalse(is_path_in_scope("pkg/sub/one.py", ["pkg/*"]))
            self.assertTrue(is_path_in_scope("cfg/a1.json", ["cfg/[ab]?.json"]))
            self.assertFalse(is_path_in_scope("cfg/z1.json", ["cfg/[ab]?.json"]))

            # get_git_root (valido e fora de git), _hooks_fingerprint, read_gate_baseline
            self.assertEqual(get_git_root(repo), repo.resolve())
            non_git = Path(td) / "no_git"
            non_git.mkdir()
            with self.assertRaises(SystemExit) as cm_git:
                get_git_root(non_git)
            self.assertEqual(cm_git.exception.code, 2)

            hooks_dir = repo / ".git" / "hooks"
            hooks_dir.mkdir(parents=True, exist_ok=True)
            (hooks_dir / "pre-commit").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fp = _hooks_fingerprint(repo)
            self.assertIsNotNone(fp)
            self.assertEqual(len(fp["pre-commit"]), 64)

            # read_gate_baseline / read_canonical_baseline / canonical_index_path / read_staged_index
            self.assertIsNone(read_gate_baseline(repo))
            self.assertIsNone(read_canonical_baseline(repo))
            bp = repo / ".henke" / "gate-baseline.json"
            bp.parent.mkdir(parents=True, exist_ok=True)
            bp.write_text("{bad json", encoding="utf-8")
            with self.assertRaises(ValueError):
                read_gate_baseline(repo)
            bp.unlink()
            branch = subprocess.run(
                ["git", "branch", "--show-current"], cwd=repo, capture_output=True, text=True, check=True
            ).stdout.strip()
            cfg_sha = spec_drift._git_config_fingerprint(repo)
            base_ok = {
                "version": 1,
                "_self_rel": ".henke/gate-baseline.json",
                "dirty": {},
                "staged": {},
                "ignored": {},
                "captured_at": "2026-12-13T00:00:00+00:00",
                "head": head,
                "branch": branch,
                "toplevel": str(repo.resolve()),
                "git_config_sha256": cfg_sha,
                "hooks": fp,
            }
            for bad_bl in (
                {"version": 2},
                {**base_ok, "head": "0" * 40},
                {**base_ok, "toplevel": str(non_git.resolve())},
                {**base_ok, "hooks": {"pre-commit": "0" * 64}},
            ):
                with mock.patch("henke.spec_drift.read_canonical_baseline", return_value=bad_bl):
                    with self.assertRaises(ValueError):
                        read_gate_baseline(repo)
            with mock.patch("henke.spec_drift.read_canonical_baseline", return_value=base_ok):
                got_bl = read_gate_baseline(repo)
                self.assertEqual(got_bl["head"], head)
                self.assertEqual(got_bl["toplevel"], str(repo.resolve()))
            self.assertTrue(canonical_index_path(repo).name == "index")

            # staged index + _copy_bound_index
            (repo / "staged.txt").write_text("s\n", encoding="utf-8")
            subprocess.run(["git", "add", "staged.txt"], cwd=repo, check=True)
            idx_bytes = read_staged_index(canonical_index_path(repo))
            self.assertTrue(idx_bytes.startswith(b"DIRC"))
            self.assertGreater(len(idx_bytes), 12)
            idx_sha = hashlib.sha256(canonical_index_path(repo).read_bytes()).hexdigest()
            snap_dst = repo / "idx_copy"
            _copy_bound_index(repo, f"index:{idx_sha}", snap_dst)
            self.assertTrue(snap_dst.is_file())
            with self.assertRaises(ValueError):
                _copy_bound_index(repo, "index:" + "0" * 64, snap_dst)
            with self.assertRaises(ValueError):
                _copy_bound_index(repo, "bad-hash", snap_dst)

            # check_spec_drift erros de contrato
            ok_bad_against, errs_against = check_spec_drift(spec, against="deadbeefdeadbeef", git_root=repo)
            self.assertFalse(ok_bad_against)
            self.assertTrue(any("--against" in e for e in errs_against))

            ok_missing, errs_missing = check_spec_drift(repo / "missing.md", git_root=repo)
            self.assertFalse(ok_missing)
            self.assertTrue(errs_missing)

            ok_bad_hash, errs_hash = check_spec_drift(spec, expected_hash="0" * 64, git_root=repo)
            self.assertFalse(ok_bad_hash)
            self.assertTrue(errs_hash)

            # main() CLI branches
            with mock.patch("sys.argv", ["spec_drift", "--help"]):
                with self.assertRaises(SystemExit) as cm:
                    spec_drift.main()
                self.assertEqual(cm.exception.code, 2)
            with mock.patch("sys.argv", ["spec_drift", "--repo", str(repo), "--staged-index-binding", "0" * 64]):
                with self.assertRaises(SystemExit) as cm:
                    spec_drift.main()
                self.assertEqual(cm.exception.code, 2)
            with mock.patch("sys.argv", ["spec_drift", "--repo", str(non_git)]):
                with self.assertRaises(SystemExit) as cm:
                    spec_drift.main()
                self.assertEqual(cm.exception.code, 2)
            with mock.patch("sys.argv", ["spec_drift", "--repo", str(repo), "--spec", str(spec), "--json"]):
                with mock.patch("henke.spec_drift.check_spec_drift", side_effect=RuntimeError("boom")):
                    with self.assertRaises(SystemExit) as cm:
                        spec_drift.main()
                    self.assertEqual(cm.exception.code, 2)
            # _git_paths_z error path
            with mock.patch("henke.spec_drift.subprocess.run", side_effect=OSError("no git")):
                with self.assertRaises((OSError, RuntimeError)):
                    _git_paths_z(repo, "status")
            touched = get_touched_files(repo, against=head)
            self.assertIn("staged.txt", touched)
            self.assertEqual(len(compute_spec_hash(spec)), 64)


class TestM9BCoverageLedger(unittest.TestCase):
    """Cobertura bilateral de henke/metricas/coverage_ledger.py (init, verify_ledger, gaps, main)."""

    def test_verify_ledger_schema_and_all_unit_error_paths(self) -> None:
        with tempfile.TemporaryDirectory(prefix="m9b_cl_") as td:
            root = Path(td) / "proj"
            root.mkdir()
            f1 = root / "a.py"
            f2 = root / "b.py"
            f3 = root / "c.py"
            f1.write_text("X = 1\n", encoding="utf-8")
            f2.write_text("Y = 2\n", encoding="utf-8")
            f3.write_text("Z = 3\n", encoding="utf-8")
            sha1 = hashlib.sha256(f1.read_bytes()).hexdigest()
            sha2 = hashlib.sha256(f2.read_bytes()).hexdigest()
            sha3 = hashlib.sha256(f3.read_bytes()).hexdigest()
            lp = root / "ledger.json"

            # 1) Erros de schema / root / vazio
            lp.write_text("{broken", encoding="utf-8")
            ok, errs, _ = verify_ledger(lp, root)
            self.assertFalse(ok)
            self.assertTrue(any("SCHEMA-ERR" in e for e in errs))

            lp.write_text(json.dumps({"only": 1}), encoding="utf-8")
            self.assertFalse(verify_ledger(lp, root)[0])

            lp.write_text(json.dumps({"metadata": [], "units": {}}), encoding="utf-8")
            self.assertFalse(verify_ledger(lp, root)[0])

            lp.write_text(json.dumps({"metadata": {"profile": "bogus"}, "units": []}), encoding="utf-8")
            self.assertFalse(verify_ledger(lp, root)[0])

            lp.write_text(json.dumps({"metadata": {"profile": "standard"}, "units": []}), encoding="utf-8")
            self.assertFalse(verify_ledger(lp, root / "no_such_dir")[0])
            ok_empty, errs_empty, _ = verify_ledger(lp, root)
            self.assertFalse(ok_empty)
            self.assertTrue(any("EMPTY-LEDGER" in e for e in errs_empty))

            # 2) Todos os tipos de unidade com erros de validacao
            bad_ledger = {
                "metadata": {"profile": "standard", "scope": "**"},
                "units": [
                    "not-a-dict",
                    {"unit_id": "u1", "path": 123, "status": "covered"},
                    {"unit_id": "u2", "path": "a.py", "status": "bogus_status"},
                    {"unit_id": "u3", "path": "a.py", "status": "out_of_scope", "reason": "x"},
                    {"unit_id": "u4", "path": "a.py", "status": "covered", "checks": []},
                    {
                        "unit_id": "u5", "path": "gone.py", "status": "covered",
                        "checks": [
                            "bad-chk",
                            {"agent_id": "a"},
                            {"agent_id": "a", "invariant": "i", "result": "pass", "method": "local", "assumptions": "not-list"},
                            {"agent_id": "a", "invariant": "i", "result": "pass", "method": "local", "assumptions": [{"text": "", "status": "bad"}]},
                        ],
                    },
                    {
                        "unit_id": "u6", "path": "b.py", "status": "finding_confirmed", "sha256": sha2,
                        "checks": [],
                    },
                    {
                        "unit_id": "u7", "path": "c.py", "status": "needs_validation", "sha256": sha3,
                        "checks": ["bad-chk", {"agent_id": "a", "invariant": "i", "result": "invalid_res"}],
                    },
                ],
            }
            bad_ledger["findings"] = [
                "not-a-finding",
                {
                    "id": "f1", "status": "finding_confirmed", "severity": "bogus",
                    "boundary_crossed": "", "real_impact": "", "reproduction_cmd_or_poc": "",
                    "trace": [],
                },
                {
                    "id": "f2", "status": "finding_confirmed", "severity": "P0",
                    "boundary_crossed": "auth", "real_impact": "bypass", "reproduction_cmd_or_poc": "poc",
                    "trace": [
                        "bad-step",
                        {"file": 123, "line": 1},
                        {"file": "../outside.py", "line": 1},
                        {"file": "nope.py", "line": 1},
                        {"file": "a.py", "line": 999},
                    ],
                },
                {"id": "f3", "status": "needs_validation", "severity": "P1"},
                {"id": "f4", "status": "rejected", "reason": ""},
                {"id": "f5", "status": "unknown_st"},
            ]
            lp.write_text(json.dumps(bad_ledger), encoding="utf-8")
            ok_b, errs_b, _ = verify_ledger(lp, root)
            self.assertFalse(ok_b)
            joined = "\n".join(errs_b)
            for code in (
                "INVALID-UNIT",
                "DUPLICATE-PATH",
                "INVALID-STATUS",
                "STALE-DELETED",
                "MISSING-SHA",
                "MISSING-REASON",
                "EMPTY-CHECKS",
                "INVALID-CHECK",
                "INCOMPLETE-CHECK",
                "INVALID-ASSUMPTIONS",
                "INVALID-ASSUMPTION",
            ):
                self.assertIn(code, joined, joined)

            # 2b) Anti-diluicao por diretorio (DILUTED-OUT-OF-SCOPE mata mutante de _is_dir_unit)
            dil_dir = root / "core"
            dil_dir.mkdir()
            dil_units = []
            for idx_d, st_d in enumerate(("out_of_scope", "out_of_scope", "covered")):
                fp_d = dil_dir / f"m{idx_d}.py"
                fp_d.write_text(f"V = {idx_d}\n", encoding="utf-8")
                sh_d = hashlib.sha256(fp_d.read_bytes()).hexdigest()
                u_d = {"unit_id": f"d{idx_d}", "path": f"core/m{idx_d}.py", "status": st_d, "sha256": sh_d}
                if st_d == "out_of_scope":
                    u_d["reason"] = "fora de escopo"
                else:
                    u_d["checks"] = [{"agent_id": "v", "invariant": "i", "result": "pass", "method": "local"}]
                dil_units.append(u_d)
            lp_dil = root / "dil_ledger.json"
            lp_dil.write_text(json.dumps({"metadata": {"profile": "standard", "scope": "**"}, "units": dil_units}), encoding="utf-8")
            ok_dil, errs_dil, _ = verify_ledger(lp_dil, root)
            self.assertFalse(ok_dil)
            self.assertTrue(any("DILUTED-OUT-OF-SCOPE" in e for e in errs_dil), errs_dil)

            # 3) Caminho feliz com init_ledger + covered + render_gaps_markdown + CLI main()
            lp2 = root / "ok_ledger.json"
            ledger_init = init_ledger(root, lp2, profile="standard")
            self.assertGreaterEqual(len(ledger_init["units"]), 3)
            for u in ledger_init["units"]:
                u["status"] = "covered"
                u["checks"] = [{
                    "agent_id": "volund", "invariant": "inv1", "result": "pass", "method": "local",
                    "assumptions": [{"text": "ok", "status": "enforced"}],
                }]
            ledger_init["critic_passes"] = [{"agent": "argos", "round": 1, "rationale": "Auditoria completa das unidades do repositorio sem achados."}]
            lp2.write_text(json.dumps(ledger_init), encoding="utf-8")
            ok_g, errs_g, summary = verify_ledger(lp2, root)
            self.assertTrue(ok_g, errs_g)
            self.assertEqual(summary["counts"]["covered"], len(ledger_init["units"]))

            md_clean = render_gaps_markdown(lp2)
            self.assertIn("outcome=verified", md_clean)
            self.assertIn("coverage=100.0%", md_clean)
            self.assertNotIn("pending", md_clean)
            ledger_gap = json.loads(json.dumps(ledger_init))
            ledger_gap["units"][0]["status"] = "pending"
            ledger_gap["units"][1]["status"] = "needs_validation"
            ledger_gap["units"][1]["checks"][0]["assumptions"] = [{"text": "check me", "status": "unenforced"}]
            lp_gap = root / "gap_ledger.json"
            lp_gap.write_text(json.dumps(ledger_gap), encoding="utf-8")
            md_gap = render_gaps_markdown(lp_gap)
            self.assertIn("pending", md_gap)
            self.assertIn("unenforced_assumptions=1", md_gap)

            # CLI main() para init, verify (ok e erro), render-gaps e --help
            cli_out = root / "cli_ledger.json"
            for argv, want_rc in (
                (["coverage_ledger", "--help"], 2),
                (["coverage_ledger", "init", "--root", str(root / "missing_dir"), "--out", str(cli_out)], 2),
                (["coverage_ledger", "init", "--root", str(root), "--out", str(cli_out)], 0),
                (["coverage_ledger", "verify", str(lp2), "--root", str(root)], 0),
                (["coverage_ledger", "verify", str(lp), "--root", str(root)], 1),
                (["coverage_ledger", "verify", str(root / "missing.json"), "--root", str(root)], 2),
                (["coverage_ledger", "render-gaps", str(lp2)], 0),
                (["coverage_ledger", "render-gaps", str(root / "missing.json")], 2),
            ):
                with mock.patch("sys.argv", argv):
                    with self.assertRaises(SystemExit) as cm_cl:
                        coverage_ledger.main()
                    self.assertEqual(cm_cl.exception.code, want_rc, argv)
            self.assertTrue(cli_out.is_file())


class TestM9BCliExec(unittest.TestCase):
    """Cobertura bilateral de henke/cli_exec.py (append_exec_log_entry, find_exec_log_entry, _cmd_exec)."""

    def test_cli_exec_helpers_and_cmd_exec_bilateral(self) -> None:
        from henke.cli_exec import (
            _cmd_exec,
            _inspect_external_targets,
            _ledger_canon_key,
            _should_update_ledger,
            _validated_coverage_config,
            append_exec_log_entry,
            find_exec_log_entry,
            record_gate_with_exec_link,
        )

        with tempfile.TemporaryDirectory(prefix="m9b_ce_") as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            _git_init_repo(repo)

            # _validated_coverage_config: ausente, relativo, dentro do repo, fora do repo valido, reparse/inexistente
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("HENKE_COVERAGE_CONFIG", None)
                self.assertIsNone(_validated_coverage_config(repo))
            with mock.patch.dict(os.environ, {"HENKE_COVERAGE_CONFIG": "relative.rc"}):
                self.assertIsNone(_validated_coverage_config(repo))
            inside_rc = repo / "inside.rc"
            inside_rc.write_text("[run]\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"HENKE_COVERAGE_CONFIG": str(inside_rc)}):
                self.assertIsNone(_validated_coverage_config(repo))
            outside_rc = root / "outside.rc"
            outside_rc.write_text("[run]\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"HENKE_COVERAGE_CONFIG": str(outside_rc)}):
                self.assertEqual(_validated_coverage_config(repo), str(outside_rc.resolve()))
                with mock.patch("henke.cli_exec.is_reparse_path", return_value=True):
                    self.assertIsNone(_validated_coverage_config(repo))
            with mock.patch.dict(os.environ, {"HENKE_COVERAGE_CONFIG": str(root / "missing.rc")}):
                self.assertIsNone(_validated_coverage_config(repo))
            dir_rc = root / "dir_rc"
            dir_rc.mkdir()
            with mock.patch.dict(os.environ, {"HENKE_COVERAGE_CONFIG": str(dir_rc)}):
                self.assertIsNone(_validated_coverage_config(repo))

            # _inspect_external_targets: valido, diretorio invalido, hardlink, reparse
            led = root / "ext_ledger.json"
            elog = root / "ext_exec.jsonl"
            _inspect_external_targets(led, elog)
            bad_dir = root / "as_dir"
            bad_dir.mkdir()
            with self.assertRaises(ValueError):
                _inspect_external_targets(bad_dir, elog)
            hl_src = root / "hl_src.txt"
            hl_src.write_text("x", encoding="utf-8")
            hl_dst = root / "hl_dst.txt"
            os.link(hl_src, hl_dst)
            with self.assertRaises(ValueError):
                _inspect_external_targets(hl_dst, elog)
            with mock.patch("henke.cli_exec.is_reparse_path", return_value=True):
                with self.assertRaises(ValueError):
                    _inspect_external_targets(led, elog)

            # _ledger_canon_key: nao-dict, argv_resolvido, cmd fallback, vazio
            self.assertIsNone(_ledger_canon_key("bad", str(repo)))
            self.assertIsNone(_ledger_canon_key({}, str(repo)))
            k_argv = _ledger_canon_key({"argv_resolvido": ["python", "-m", "pytest"], "cwd": str(repo)}, str(repo))
            self.assertEqual(k_argv[0], "argv")
            k_cmd = _ledger_canon_key({"cmd": "pytest -q"}, str(repo))
            self.assertEqual(k_cmd[0], "cmd")

            # _should_update_ledger: nao-teste -> False; teste com descobertos -> True
            self.assertFalse(_should_update_ledger({"cmd": "echo hi"}, 5, 0, False))
            self.assertTrue(_should_update_ledger({"cmd": "python -m pytest -q"}, 2, 0, False))

            # append_exec_log_entry + find_exec_log_entry + record_gate_with_exec_link
            run_path = init_run(repo, "ce-run-1", mode="EXECUTAR", archetype="CARPINTEIRO")
            out_sha = hashlib.sha256(b"2 passed\n").hexdigest()
            seq1, h1, e1 = append_exec_log_entry(
                repo,
                cmd="python -m pytest -q",
                cmd_tokens=["python", "-m", "pytest", "-q"],
                argv_resolvido=[sys.executable, "-m", "pytest", "-q"],
                exit_code=0,
                stdout_sha256=out_sha,
                testes_descobertos=2,
                testes_passados=2,
                evidence_reason="ok",
                run_id="ce-run-1",
                gate="tests",
                is_test_invocation=True,
            )
            self.assertEqual(seq1, 0)
            self.assertEqual(len(h1), 64)
            self.assertEqual(e1["exit"], 0)

            log_file = repo / ".henke" / "exec_log.jsonl"
            found = find_exec_log_entry(log_file, run_id="ce-run-1", gate="tests")
            self.assertIsNotNone(found)
            self.assertEqual(found[0], 0)
            self.assertIsNone(find_exec_log_entry(repo / "missing.jsonl", run_id="ce-run-1", gate="tests"))
            corrupt_log = root / "mixed.jsonl"
            corrupt_log.write_text("\n{bad\n[]\n" + json.dumps({"run_id": "r9", "gate": "g9"}) + "\n", encoding="utf-8")
            found2 = find_exec_log_entry(corrupt_log, run_id="r9", gate="g9")
            self.assertIsNotNone(found2)
            self.assertEqual(found2[0], 3)

            ev_file = repo / ".henke" / "evidence" / "ce-run-1" / "tests.out"
            ev_file.parent.mkdir(parents=True, exist_ok=True)
            ev_file.write_bytes(b"2 passed\n")
            record_gate_with_exec_link(
                run_path, "tests", 0, "2/2 ok",
                command="python -m pytest -q",
                evidence_file=ev_file,
                is_test_invocation=True,
                testes_descobertos=2, testes_passados=2,
                evidence_reason="ok",
            )
            saved = json.loads(run_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["gates"]["tests"]["exit_code"], 0)

            # _cmd_exec caminhos de erro bilaterais
            repo_led = repo / ".henke" / "LEDGER.json"
            self.assertEqual(_cmd_exec(repo, repo_led, log_file, []), 2)
            self.assertEqual(_cmd_exec(repo, repo_led, log_file, ["echo", "hi"], cli_timeout=0), 2)
            self.assertEqual(_cmd_exec(repo, repo_led, log_file, ["definitely_missing_bin_m9b_xyz"]), 2)
            if os.name == "nt":
                self.assertEqual(_cmd_exec(repo, repo_led, log_file, ["echo", "a&b"]), 2)
            planted = repo / "planted_bin.exe"
            planted.write_bytes(b"MZ")
            with mock.patch("henke.cli_exec.shutil.which", return_value=str(planted)):
                self.assertEqual(_cmd_exec(repo, repo_led, log_file, ["planted_bin.exe"]), 2)

            with mock.patch("henke.cli_exec._run_capture_tree", return_value=(0, b"collected 0 items\n", b"", False)):
                self.assertEqual(_cmd_exec(repo, repo_led, log_file, [sys.executable, "-m", "pytest", "-q"]), 2)

            with mock.patch("henke.cli_exec._run_capture_tree", return_value=(124, b"", b"", True)):
                self.assertEqual(_cmd_exec(repo, repo_led, log_file, [sys.executable, "-c", "pass"], cli_timeout=1.0), 2)

            with mock.patch("henke.cli_exec._run_capture_tree", side_effect=OSError("spawn fail")):
                self.assertEqual(_cmd_exec(repo, repo_led, log_file, [sys.executable, "-c", "pass"]), 2)

            with mock.patch("henke.cli_exec._run_capture_tree", return_value=(0, b"ok\n", b"", False)), \
                 mock.patch.dict(sys.modules, {"henke.exec_contract": None, "exec_contract": None}):
                self.assertEqual(_cmd_exec(repo, repo_led, log_file, [sys.executable, "-c", "pass"]), 2)


class TestM9BRsCustody(unittest.TestCase):
    """Cobertura bilateral de henke/rs_custody.py (confine_repo_path, anchors, markers, seals, tokens)."""

    def test_custody_paths_markers_anchors_and_v2_seal(self) -> None:
        from henke.rs_custody import (
            _approval_proof,
            _load_evidence_manifest,
            _load_exec_tip_record,
            _same_repo_path,
            _verdict_sidecar_candidates,
            amend_anchor_binding_scope,
            amend_anchor_fields,
            confine_repo_path,
            custody_divergence,
            load_anchor_sidecar,
            load_v2_seal,
            read_custody_marker,
            record_exec_tip,
            remove_v2_seal,
            repo_identity,
            write_anchor_sidecar,
            write_custody_marker,
            write_v2_seal,
            write_verdict_sidecar,
        )

        with tempfile.TemporaryDirectory(prefix="m9b_rc_") as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            head = _git_init_repo(repo)
            cfg_dir = root / "custody_cfg"
            cfg_dir.mkdir()
            sec_dir = root / "custody_sec"
            sec_dir.mkdir()
            state_dir = repo / ".henke"
            state_dir.mkdir(exist_ok=True)

            env_patch = {
                "HENKE_CONFIG_DIR": str(cfg_dir),
                "HENKE_SECRET_DIR": str(sec_dir),
            }
            with mock.patch.dict(os.environ, env_patch):
                (repo / "sub").mkdir()
                (repo / "sub" / "a.py").write_text("X = 1\n", encoding="utf-8")
                inside, err_in = confine_repo_path(repo, "sub/a.py")
                self.assertIsNone(err_in)
                self.assertEqual(inside, (repo / "sub" / "a.py").resolve())
                esc_p, err_esc = confine_repo_path(repo, "../escape.py")
                self.assertIsNone(esc_p)
                self.assertIsNotNone(err_esc)
                miss_p, err_miss = confine_repo_path(repo, "sub/missing.py")
                self.assertIsNone(miss_p)
                self.assertEqual(err_miss, "MISSING")

                self.assertIsNone(repo_identity(None))
                ident = repo_identity(repo)
                self.assertIsNotNone(ident)
                bare_git = root / "bare_no_commit"
                bare_git.mkdir()
                subprocess.run(["git", "init", "-q"], cwd=bare_git, check=True)
                cfg_f = bare_git / ".henke" / "CONFIG.json"
                cfg_f.parent.mkdir(parents=True, exist_ok=True)
                cfg_f.write_text(json.dumps({"identidade_repo": "nonce12345678"}), encoding="utf-8")
                with mock.patch("henke.rs_git._git_root_commit", return_value=None):
                    ident_cfg = repo_identity(bare_git)
                    self.assertEqual(ident_cfg, "cfg:nonce12345678")
                    cfg_f.write_text("{bad-json", encoding="utf-8")
                    ident_cfg2 = repo_identity(bare_git)
                    self.assertTrue(ident_cfg2.startswith("cfg:"))
                no_git = root / "no_git_dir"
                no_git.mkdir()
                self.assertIsNone(repo_identity(no_git))
                self.assertFalse(_same_repo_path("", repo))

                with mock.patch.dict(os.environ, {"HENKE_MODE": "ANALISAR"}):
                    self.assertIsNone(write_custody_marker(repo, state_dir))
                marker_p = write_custody_marker(repo, state_dir)
                self.assertIsNotNone(marker_p)
                self.assertIsNotNone(read_custody_marker(state_dir))
                self.assertIsNone(read_custody_marker(None))
                bad_state = root / "bad_state"
                bad_state.mkdir()
                (bad_state / "custody-marker.json").write_text("{bad", encoding="utf-8")
                self.assertIsNone(read_custody_marker(bad_state))
                self.assertIsNone(custody_divergence(repo, state_dir))
                with mock.patch.dict(os.environ, {"HENKE_CONFIG_DIR": str(root / "other_cfg")}):
                    div_msg = custody_divergence(repo, state_dir)
                    self.assertIsNotNone(div_msg)

                self.assertIsNone(load_anchor_sidecar("", repo))
                self.assertFalse(amend_anchor_fields("", repo, {}))
                self.assertFalse(amend_anchor_fields("no-such-run", repo, {"k": 1}))
                self.assertFalse(amend_anchor_binding_scope("", repo, "a" * 64))
                self.assertFalse(amend_anchor_binding_scope("no-such-run", repo, "a" * 64))

                ap = write_anchor_sidecar(
                    "rc-run-1", "docs/s.md", "a" * 64, head, repo,
                    fields={"spec_path": "docs/s.md"},
                    state_root=state_dir,
                )
                self.assertIsNotNone(ap)
                self.assertTrue(amend_anchor_fields("rc-run-1", repo, {"extra_f": 42}, state_root=state_dir))
                self.assertTrue(amend_anchor_binding_scope("rc-run-1", repo, "b" * 64, state_root=state_dir))
                loaded = load_anchor_sidecar("rc-run-1", repo, state_root=state_dir)
                self.assertIsNotNone(loaded)
                self.assertEqual(loaded["fields"]["extra_f"], 42)
                self.assertEqual(loaded["binding_scope_sha256"], "b" * 64)
                self.assertIsNotNone(load_anchor_sidecar("rc-run-1", None, state_root=state_dir))
                self.assertIsNotNone(load_anchor_sidecar("rc-run-1", None, state_root=None))
                ap.write_text("{corrupt", encoding="utf-8")
                self.assertIsNone(load_anchor_sidecar("rc-run-1", repo, state_root=state_dir))
                self.assertFalse(amend_anchor_fields("rc-run-1", repo, {"k": 2}, state_root=state_dir))

                vp = write_verdict_sidecar(
                    {"run_id": "rc-run-1", "outcome": "verified", "head_start": head, "gates": {}},
                    run_path=state_dir / "runs" / "rc-run-1.json",
                    repo_root=repo, state_root=state_dir,
                )
                self.assertIsNotNone(vp)
                self.assertTrue(len(_verdict_sidecar_candidates("rc-run-1", repo, state_dir)) >= 1)
                self.assertIsNone(_load_evidence_manifest("no-such-run", repo, state_dir))

                tip_sha = "c" * 64
                record_exec_tip(repo, tip_sha, state_root=state_dir)
                tip_rec = _load_exec_tip_record(repo, state_root=state_dir)
                self.assertIsNotNone(tip_rec)
                self.assertEqual(tip_rec["tip"], tip_sha)

                ok_ap, _, lvl_ap = _approval_proof(
                    {"run_id": "r1", "approval_binding": {"repo": str(repo), "run_id": "r1"}, "approval_token": "tok1"},
                    repo_root=repo,
                )
                self.assertFalse(ok_ap)
                self.assertEqual(lvl_ap, "none")
                from henke.rs_custody import _binding_token
                binding_c = {"repo": str(repo), "run_id": "r1"}
                tok_id = _binding_token(binding_c)
                tok_dir = cfg_dir / "approvals"
                tok_dir.mkdir(parents=True, exist_ok=True)
                (tok_dir / f"{tok_id}.json").write_text("{bad", encoding="utf-8")
                ok_c, msg_c, _ = _approval_proof(
                    {"run_id": "r1", "approval_binding": binding_c},
                    repo_root=repo,
                )
                self.assertFalse(ok_c)
                self.assertIn("CORRUPT", msg_c)
                (tok_dir / f"{tok_id}.json").write_text(
                    json.dumps({"binding": {"repo": str(repo), "run_id": "other"}, "approved_by": "X"}),
                    encoding="utf-8",
                )
                ok_m, msg_m, _ = _approval_proof(
                    {"run_id": "r1", "approval_binding": binding_c},
                    repo_root=repo,
                )
                self.assertFalse(ok_m)
                self.assertIn("MISMATCH", msg_m)

                self.assertIsNone(load_v2_seal(None))
                seal_p = write_v2_seal(
                    repo,
                    prefix_bytes=120,
                    sealed_lines=2,
                    prefix_sha256="d" * 64,
                    sealed_tip="e" * 64,
                    provenance="anchored_exec_tip",
                    reason="m9b test seal",
                    state_root=state_dir,
                )
                self.assertIsNotNone(seal_p)
                seal_ok = load_v2_seal(repo, state_root=state_dir)
                self.assertIsNotNone(seal_ok)
                self.assertEqual(seal_ok["sealed_lines"], 2)
                raw_seal = json.loads(seal_p.read_text(encoding="utf-8"))
                for bad_patch in (
                    {"schema": "bad"},
                    {"repo": str(no_git)},
                    {"state_dir": str(root / "other")},
                    {"repo_identity": "wrong"},
                    {"prefix_bytes": 0},
                    {"sealed_lines": False},
                    {"prefix_sha256": "short"},
                    {"sealed_tip": "short"},
                    {"provenance": "unknown"},
                    {"certified": "yes"},
                    {"certified": False, "unverified": True},
                    {"hmac": "short"},
                    {"hmac": "0" * 64},
                ):
                    mutated = dict(raw_seal, **bad_patch)
                    seal_p.write_text(json.dumps(mutated), encoding="utf-8")
                    self.assertIsNone(load_v2_seal(repo, state_root=state_dir), bad_patch)
                seal_p.write_text("{broken", encoding="utf-8")
                self.assertIsNone(load_v2_seal(repo, state_root=state_dir))
                remove_v2_seal(repo, state_root=state_dir)
                self.assertFalse(seal_p.exists())


class TestM9BAuditLedger(unittest.TestCase):
    """Cobertura bilateral de henke/audit_ledger.py (audit_ledger_content, npm preamble, v2 seal, main)."""

    def test_npm_preamble_lifecycle_chain_v2_seal_and_cli(self) -> None:
        from henke import audit_ledger
        from henke.audit_ledger import (
            _npm_dir_redirect,
            _npm_preamble,
            _npm_script_name,
            _read_log_lines,
            _resolve_lifecycle_pkg,
            _strip_interp_argv,
            audit_ledger_content,
            inspect_exec_log_for_v2_seal,
            is_test_cmd,
            resolve_npm_lifecycle,
            verify_exec_log,
            verify_log_chain,
        )

        self.assertEqual(_npm_preamble("FOO=1 BAR=2 npm test"), ("npm", ["test"]))
        self.assertEqual(_npm_preamble('bash -e -lc "CI=1 npm run unit"'), ("npm", ["run", "unit"]))
        self.assertEqual(_npm_preamble("timeout -s TERM 30 env -u X npm test"), ("npm", ["test"]))
        self.assertEqual(_npm_preamble("nice -n 5 sudo -u root cmd /c pnpm.cmd test"), ("pnpm", ["test"]))
        self.assertIsNone(_npm_preamble("python -m pytest -q"))

        self.assertEqual(_npm_script_name("npm run --silent build"), "build")
        self.assertEqual(_npm_script_name("npm test"), "test")
        self.assertIsNone(_npm_script_name("npm --version"))
        self.assertEqual(_npm_dir_redirect("npm --prefix sub test")[0], "sub")
        self.assertEqual(_npm_dir_redirect("pnpm -C sub2 test")[0], "sub2")
        self.assertIn("pytest", _strip_interp_argv("python -W ignore -m pytest"))
        self.assertTrue(is_test_cmd("python -m pytest -q"))
        self.assertFalse(is_test_cmd("echo hello"))

        with tempfile.TemporaryDirectory(prefix="m9b_al_") as td:
            root = Path(td)
            sub_pkg_dir = root / "sub"
            sub_pkg_dir.mkdir()
            pkg = root / "package.json"
            pkg_data = {"scripts": {"pretest": "echo pre", "test": "jest", "posttest": "echo post"}}
            pkg.write_text(json.dumps(pkg_data), encoding="utf-8")
            (sub_pkg_dir / "package.json").write_text(json.dumps(pkg_data), encoding="utf-8")
            resolved_pkg, _ = _resolve_lifecycle_pkg("npm --prefix sub test", pkg_data, root)
            self.assertIsNotNone(resolved_pkg)
            _, miss_err = _resolve_lifecycle_pkg("npm --prefix nope test", pkg_data, root)
            self.assertIsNotNone(miss_err)
            self.assertEqual(len(resolve_npm_lifecycle("npm test", pkg_data)), 3)

            ok_empty, errs_empty, _ = audit_ledger_content([])
            self.assertFalse(ok_empty)
            self.assertTrue(any("vazio" in e for e in errs_empty))

            ok_bad, errs_bad, _ = audit_ledger_content([
                "not-dict",
                {"exit": 0},
                {"cmd": ["not-str"], "exit": 0},
                {
                    "cmd": "python -m pytest", "executável_resolvido": "/usr/bin/python",
                    "commit_snapshot": "bad", "stdout_sha256": "bad",
                    "exit": None, "testes_descobertos": None,
                },
                {"cmd": "python -m pytest", "exit": True, "testes_descobertos": True, "testes_passados": True},
                {"cmd": "python -m pytest", "exit": 1, "testes_descobertos": 2, "testes_passados": 1},
            ])
            self.assertFalse(ok_bad)
            self.assertGreaterEqual(len(errs_bad), 8)

            valid_sha = "a" * 64
            ok_v, errs_v, tot_v = audit_ledger_content([{
                "cmd": "python -m pytest -q",
                "commit_snapshot": valid_sha,
                "stdout_sha256": valid_sha,
                "exit": 0,
                "testes_descobertos": 3,
                "testes_passados": 3,
            }])
            self.assertTrue(ok_v, errs_v)
            self.assertEqual(tot_v, 3)

            log_p = root / "exec_log.jsonl"
            self.assertTrue(inspect_exec_log_for_v2_seal(root / "nope.jsonl")["errors"])
            log_p.write_text("", encoding="utf-8")
            self.assertTrue(inspect_exec_log_for_v2_seal(log_p)["errors"])
            self.assertTrue(verify_log_chain(root / "nope.jsonl"))
            self.assertTrue(verify_log_chain(log_p))
            self.assertTrue(verify_exec_log([], root / "nope.jsonl"))
            self.assertTrue(verify_exec_log([], log_p))

            sha_ok = "b" * 64
            prev0 = "0" * 64
            rec_ok = {
                "cmd": "python -m pytest -q", "exit": 0, "testes_descobertos": 2,
                "testes_passados": 2, "stdout_sha256": sha_ok, "evidence_reason": "ok",
                "prev_hash": prev0,
            }
            rec_ok["entry_hash"] = hashlib.sha256(
                json.dumps(rec_ok, sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest()
            bad_lines = [
                "{bad-json",
                "[]",
                json.dumps({"cmd": "x", "exit": 0, "stdout_sha256": "bad", "prev_hash": prev0, "entry_hash": sha_ok}),
                json.dumps({"cmd": "x", "exit": True, "stdout_sha256": sha_ok, "prev_hash": prev0, "entry_hash": sha_ok}),
                json.dumps({"cmd": "x", "exit": 0, "stdout_sha256": sha_ok, "prev_hash": "1" * 64, "entry_hash": sha_ok}),
                json.dumps({"cmd": "x", "exit": 0, "stdout_sha256": sha_ok, "prev_hash": prev0, "entry_hash": ""}),
                json.dumps({"cmd": "x", "exit": 0, "stdout_sha256": sha_ok, "prev_hash": prev0, "entry_hash": "f" * 64}),
            ]
            log_p.write_text("\n".join([json.dumps(rec_ok)] + bad_lines) + "\n", encoding="utf-8")
            insp = inspect_exec_log_for_v2_seal(log_p)
            self.assertGreaterEqual(len(insp["errors"]), 5)
            self.assertEqual(len(_read_log_lines(log_p)), len(bad_lines) + 1)

            from henke.rs_custody import record_exec_tip as _rec_tip
            (root / ".henke").mkdir(exist_ok=True)
            log_clean = root / ".henke" / "exec_log.jsonl"
            log_clean.write_text(json.dumps(rec_ok) + "\n", encoding="utf-8")
            _rec_tip(root, rec_ok["entry_hash"], state_root=root / ".henke")
            errs_clean, tip_clean = verify_log_chain(log_clean, repo_root=root, state_root=root / ".henke")
            self.assertEqual(errs_clean, [])
            self.assertEqual(tip_clean, rec_ok["entry_hash"])
            errs_match = verify_exec_log([
                "not-dict",
                {"cmd": "echo hi"},
                {"cmd": "echo fake", "testes_descobertos": 1},
                {
                    "cmd": "python -m pytest -q", "exit": 0, "testes_descobertos": 2,
                    "testes_passados": 2, "stdout_sha256": sha_ok,
                },
                {
                    "cmd": "python -m pytest -q", "exit": 0, "testes_descobertos": 99,
                    "testes_passados": 99, "stdout_sha256": sha_ok,
                },
            ], log_clean)
            self.assertGreaterEqual(len(errs_match), 2)

            bad_json_led = root / "bad.json"
            bad_json_led.write_text("{broken", encoding="utf-8")
            bad_pkg = root / "bad_pkg.json"
            bad_pkg.write_text("{broken", encoding="utf-8")
            zero_led = root / "zero.json"
            zero_led.write_text(json.dumps([{"cmd": "echo hi", "exit": 0}]), encoding="utf-8")
            for argv, want_rc in (
                (["audit_ledger", "--ledger", str(root / "missing.json")], 2),
                (["audit_ledger", "--ledger", str(bad_json_led)], 2),
                (["audit_ledger", "--ledger", str(zero_led), "--package-json", str(root / "nope_pkg.json")], 2),
                (["audit_ledger", "--ledger", str(zero_led), "--package-json", str(bad_pkg)], 2),
                (["audit_ledger", "--ledger", str(zero_led), "--exec-log", str(log_clean)], 1),
            ):
                with mock.patch("sys.argv", argv):
                    with self.assertRaises(SystemExit) as cm_al:
                        audit_ledger.main()
                    self.assertEqual(cm_al.exception.code, want_rc, argv)


class TestM9BCliCheck(unittest.TestCase):
    """Cobertura bilateral de henke/cli_check.py (_cmd_check, _cmd_gate, staged debt, spec anchor)."""

    def test_cli_check_helpers_and_cmd_check_bilateral(self) -> None:
        from henke.cli_check import (
            _cmd_check,
            _cmd_gate,
            _drop_repo_syspath,
            _evaluate_historical_debt,
            _finding_span,
            _format_manifest_output,
            _latest_ledger_test_snapshot,
            _map_staged_to_head_line,
            _materialize_head_subset,
            _parse_scanner_findings,
            _resolve_spec_anchor,
            _staged_added_hunk_lines,
        )

        with tempfile.TemporaryDirectory(prefix="m9b_cc_") as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            _git_init_repo(repo)
            (repo / "tests").mkdir()
            (repo / "tests" / "test_ok.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        val = len([1, 2])\n        self.assertEqual(val, 2)\n",
                encoding="utf-8",
            )

            self.assertEqual(_cmd_gate("unknown_gate_m9b", [], repo_root=repo), 2)
            self.assertEqual(_cmd_gate("assertless", ["--", "--clear-cache"], repo_root=repo), 0)
            with mock.patch(
                "henke.cli_check.get_cached_gate",
                return_value={"exit_code": 0, "stdout": "cached out", "stderr": "cached err"},
            ):
                self.assertEqual(_cmd_gate("hazard", [], repo_root=repo), 0)

            sup_file = repo / "sup.py"
            sup_file.write_text("x = 1  # hazard-ok: SHELL-INJECTION — motivo valido\n", encoding="utf-8")
            fake_res = types.SimpleNamespace(
                findings=[{"rule": "R1", "location": "sup.py:1", "scope": "py", "message": "m"}],
                reasons=["note1"],
                suppressions=None,
                scanned_files=["sup.py"],
                reused_files=["missing_reused.py"],
            )
            fmt = _format_manifest_output("hazard", fake_res, repo)
            self.assertIn("R1", fmt)
            self.assertIn("note: note1", fmt)

            spec = repo / "docs" / "designs" / "s1.md"
            spec.parent.mkdir(parents=True)
            spec.write_text("# S\n## 4. Escopo Declarado\n- `app.py`\n", encoding="utf-8")
            sha_standalone, head_standalone = _resolve_spec_anchor(repo, spec)
            self.assertEqual(len(sha_standalone), 64)
            self.assertEqual(head_standalone, "HEAD")

            bp = repo / ".henke" / "gate-baseline.json"
            bp.parent.mkdir(parents=True, exist_ok=True)
            bp.write_text(json.dumps({"head_commit": "a" * 40}), encoding="utf-8")
            _, head_with_bl = _resolve_spec_anchor(repo, spec)
            self.assertIsNone(head_with_bl)
            bp.unlink()

            run_p = init_run(
                repo, "cc-anchor-1", mode="EXECUTAR", archetype="CARPINTEIRO",
                spec_path="docs/designs/s1.md",
            )
            sha_r, head_r = _resolve_spec_anchor(repo, spec)
            self.assertEqual(len(sha_r), 64)
            self.assertIsNotNone(head_r)
            run_p.unlink()
            sha_sc, head_sc = _resolve_spec_anchor(repo, spec)
            self.assertEqual(len(sha_sc), 64)
            self.assertIsNotNone(head_sc)

            orig_syspath = list(sys.path)
            try:
                sys.path.insert(0, str(repo))
                _drop_repo_syspath(repo)
                self.assertNotIn(str(repo), sys.path)
            finally:
                sys.path[:] = orig_syspath

            led_p = repo / ".henke" / "LEDGER.json"
            self.assertIsNone(_latest_ledger_test_snapshot(led_p))
            led_p.write_text("{bad", encoding="utf-8")
            self.assertIsNone(_latest_ledger_test_snapshot(led_p))
            led_p.write_text(json.dumps(["bad", {"cmd": "python -m pytest", "exit": 0, "testes_descobertos": 2, "code_snapshot_sha256": "a" * 64}]), encoding="utf-8")
            self.assertEqual(_latest_ledger_test_snapshot(led_p), "a" * 64)

            def _mk_proc(rc, out="", timed_out=False):
                return types.SimpleNamespace(returncode=rc, stdout=out, stderr="", timed_out=timed_out)

            with mock.patch("henke.cli_check.run_process", return_value=_mk_proc(2)):
                self.assertEqual(_parse_scanner_findings("hazard_scan", repo / "s.py", repo, [str(repo)], {}, 5.0), (2, None))
            with mock.patch("henke.cli_check.run_process", return_value=_mk_proc(0)):
                self.assertEqual(_parse_scanner_findings("hazard_scan", repo / "s.py", repo, [str(repo)], {}, 5.0), (0, []))
            for bad_out in ("{bad", json.dumps({"findings": []}), json.dumps({"findings": ["x"]}), json.dumps({"findings": [{"rule": ""}]})):
                with mock.patch("henke.cli_check.run_process", return_value=_mk_proc(1, bad_out)):
                    self.assertIsNone(_parse_scanner_findings("hazard_scan", repo / "s.py", repo, [str(repo)], {}, 5.0)[1])
            with mock.patch("henke.cli_check.run_process", return_value=_mk_proc(1, "WARN  app.py:1  detalhe aqui\n")):
                rc_t, recs_t = _parse_scanner_findings("assertless_scan", repo / "s.py", repo, [str(repo)], {}, 5.0)
                self.assertEqual(rc_t, 1)
                self.assertEqual(len(recs_t), 1)
            with mock.patch("henke.cli_check.run_process", return_value=_mk_proc(1, "WARN  ../outside.py:1  sem_rel\n")):
                self.assertIsNone(_parse_scanner_findings("assertless_scan", repo / "s.py", repo, [str(repo)], {}, 5.0)[1])

            (repo / "app.py").write_text("def ok():\n    a = 1\n    return a\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
            added = _staged_added_hunk_lines(repo, "app.py", dict(os.environ))
            self.assertIsNotNone(added)
            self.assertIn(2, added)
            self.assertEqual(_map_staged_to_head_line([(2, 1, 2, 2)], 1), 1)
            self.assertIsNone(_map_staged_to_head_line([(2, 1, 2, 2)], 2))
            self.assertEqual(_map_staged_to_head_line([(2, 1, 2, 2)], 4), 3)
            span = _finding_span(repo, "app.py", 2, "assertless_scan", {}, {})
            self.assertLessEqual(span[0], 2)
            self.assertGreaterEqual(span[1], 2)
            span_h = _finding_span(repo, "app.py", 2, "hazard_scan", {}, {})
            self.assertEqual(span_h, (2, 2))
            mat_dir = root / "mat_head"
            _materialize_head_subset(repo, mat_dir, {"app.py"}, dict(os.environ), False)
            self.assertTrue((mat_dir / "app.py").is_file())

            self.assertIsNone(_evaluate_historical_debt(
                repo, "hazard_scan", repo / "s.py", repo, [str(repo)], {"app.py": "M"},
                False, root / "t_hd", dict(os.environ), dict(os.environ), 5.0,
            ))
            with mock.patch("henke.cli_check._parse_scanner_findings", return_value=(0, [])):
                self.assertIsNone(_evaluate_historical_debt(
                    repo, "hazard_scan", repo / "s.py", repo, [str(repo)], {"app.py": "M"},
                    True, root / "t_hd", dict(os.environ), dict(os.environ), 5.0,
                ))

            led_p.unlink(missing_ok=True)
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                rc_chk = _cmd_check(repo, staged=True, as_json=True, no_cache=True)
            self.assertEqual(rc_chk, 0)
            parsed_out = json.loads(buf.getvalue())
            self.assertTrue(parsed_out["passed"])
            self.assertTrue(parsed_out["staged"])
            gates_by_name = {g["gate"]: g for g in parsed_out["gates"]}
            self.assertIn("hazard_scan", gates_by_name)
            self.assertEqual(gates_by_name["hazard_scan"]["exit_code"], 0)
            self.assertTrue(gates_by_name["hazard_scan"]["passed"])
            self.assertTrue(all(g["passed"] for g in parsed_out["gates"]))


class TestM9BRemainingCriticalGaps(unittest.TestCase):
    """Fecha as lacunas restantes de audit_ledger, cli_exec, rs_custody e cli_check acima de 92%."""

    def test_audit_ledger_extra_chain_and_npm_paths(self) -> None:
        from henke import audit_ledger
        from henke.audit_ledger import (
            _npm_dir_redirect,
            _resolve_lifecycle_pkg,
            _strip_interp_argv,
            _verify_log_chain_core,
            audit_ledger_content,
            inspect_exec_log_for_v2_seal,
            is_test_cmd,
            resolve_npm_lifecycle,
            verify_exec_log,
            verify_log_chain,
        )

        # _npm_dir_redirect com --workspace e --
        self.assertEqual(_npm_dir_redirect("npm -w pkg-a test -- --prefix ignored"), (None, "pkg-a"))
        # _strip_interp_argv com aspas desbalanceadas e node
        self.assertIn("pytest", _strip_interp_argv("python -m pytest 'unclosed"))
        self.assertIn("--test", _strip_interp_argv("node --test foo.test.js"))
        self.assertTrue(is_test_cmd("npx jest"))
        self.assertEqual(resolve_npm_lifecycle("npm test", {"scripts": {"test": "jest"}}), [("test", "jest")])

        with tempfile.TemporaryDirectory(prefix="m9b_al2_") as td:
            root = Path(td)
            # _resolve_lifecycle_pkg com workspaces dict {"packages": [...]} e json invalido
            ws_dir = root / "pkgs" / "app"
            ws_dir.mkdir(parents=True)
            (ws_dir / "package.json").write_text("{bad", encoding="utf-8")
            root_pkg = {"workspaces": {"packages": ["pkgs/*"]}}
            res_ws, err_ws = _resolve_lifecycle_pkg("npm -w app test", root_pkg, root)
            self.assertIsNone(err_ws)
            self.assertEqual(res_ws, root_pkg)
            res_no_dir, err_no_dir = _resolve_lifecycle_pkg("npm --prefix sub test", root_pkg, None)
            self.assertIsNotNone(err_no_dir)
            self.assertEqual(res_no_dir, root_pkg)
            (root / "bad_sub").mkdir()
            (root / "bad_sub" / "package.json").write_text("[]", encoding="utf-8")
            _, err_arr = _resolve_lifecycle_pkg("npm --prefix bad_sub test", root_pkg, root)
            self.assertIsNotNone(err_arr)

            # audit_ledger_content nao-lista e snapshot invalido
            ok_nl, errs_nl, _ = audit_ledger_content({"not": "list"})
            self.assertFalse(ok_nl)
            self.assertTrue(any("array" in e for e in errs_nl))
            ok_sn, errs_sn, _ = audit_ledger_content([{"cmd": "echo a", "snapshot": "short", "exit": 0}])
            self.assertFalse(ok_sn)
            self.assertTrue(any("snapshot" in e for e in errs_sn))

            # _verify_log_chain_core: todos os ramos de corrupcao + inferencia de eff_repo via cwd
            sha = "a" * 64
            prev0 = "0" * 64
            rec_cwd = {
                "cmd": "python -m pytest -q", "exit": 0, "testes_descobertos": 1,
                "testes_passados": 1, "stdout_sha256": sha, "evidence_reason": "ok",
                "cwd": str(root), "prev_hash": prev0,
            }
            rec_cwd["entry_hash"] = hashlib.sha256(
                json.dumps(rec_cwd, sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest()
            corrupt_lines = [
                json.dumps({"cmd": "x", "exit": 0, "stdout_sha256": sha, "prev_hash": "1" * 64, "entry_hash": sha}),
                "{bad",
                "[]",
                json.dumps({"cmd": "x", "exit": True, "stdout_sha256": sha, "prev_hash": prev0, "entry_hash": sha}),
                json.dumps({"cmd": "x", "exit": 0, "stdout_sha256": "bad", "prev_hash": prev0, "entry_hash": sha}),
                json.dumps({"cmd": "x", "exit": 0, "stdout_sha256": sha, "prev_hash": "", "entry_hash": sha}),
                json.dumps({"cmd": "x", "exit": 0, "stdout_sha256": sha, "prev_hash": prev0, "entry_hash": ""}),
                json.dumps(rec_cwd),
            ]
            log_m = root / "mix.jsonl"
            log_m.write_text("\n".join(corrupt_lines) + "\n", encoding="utf-8")
            errs_c, _, _ = _verify_log_chain_core(corrupt_lines, log_m)
            self.assertGreaterEqual(len(errs_c), 6)
            insp_m = inspect_exec_log_for_v2_seal(log_m)
            self.assertGreaterEqual(len(insp_m["errors"]), 5)
            self.assertEqual(insp_m["eff_repo"], root.resolve())

            # Hazardous command in exec_log detected by verify_exec_log
            haz_rec = {
                "cmd": "python -m pytest -q && rm -rf /", "exit": 0, "testes_descobertos": 1,
                "testes_passados": 1, "stdout_sha256": sha, "evidence_reason": "ok",
                "prev_hash": prev0,
            }
            haz_rec["entry_hash"] = hashlib.sha256(
                json.dumps(haz_rec, sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest()
            log_h = root / "haz.jsonl"
            log_h.write_text(json.dumps(haz_rec) + "\n", encoding="utf-8")
            errs_h = verify_exec_log([{"cmd": "python -m pytest -q", "exit": 0, "testes_descobertos": 1, "stdout_sha256": "f" * 64}], log_h)
            self.assertTrue(any("EXEC-LOG-HAZARDOUS" in e for e in errs_h), errs_h)

            # Read error branches
            with mock.patch("henke.audit_ledger._read_log_raw_and_indexed", return_value=None):
                self.assertTrue(verify_log_chain(log_m)[0])
                self.assertTrue(verify_exec_log([], log_m))
                self.assertTrue(inspect_exec_log_for_v2_seal(log_m)["errors"])

            # main() com --state-dir e zero testes
            zero_l = root / "z.json"
            zero_l.write_text(json.dumps([{"cmd": "echo x", "exit": 0}]), encoding="utf-8")
            with mock.patch("sys.argv", ["audit_ledger", "--ledger", str(zero_l), "--state-dir", str(root)]):
                with self.assertRaises(SystemExit) as cm:
                    audit_ledger.main()
                self.assertEqual(cm.exception.code, 1)

    def test_cli_exec_extra_error_and_posix_paths(self) -> None:
        from henke.cli_exec import (
            ExecLogError,
            _cmd_exec,
            _inspect_implicit_state,
            _ledger_canon_key,
            append_exec_log_entry,
            record_gate_with_exec_link,
        )

        with tempfile.TemporaryDirectory(prefix="m9b_ce2_") as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            _git_init_repo(repo)
            sdir = repo / ".henke"
            sdir.mkdir(exist_ok=True)
            led = sdir / "LEDGER.json"
            elog = sdir / "exec_log.jsonl"

            # _ledger_canon_key OSError fallback
            with mock.patch("henke.cli_exec.resolve_filesystem_path", side_effect=OSError("bad")):
                k = _ledger_canon_key({"cmd": "pytest -q", "cwd": str(repo)}, str(repo))
                self.assertEqual(k[0], "cmd")

            # _inspect_implicit_state com hardlink no LEDGER.json
            src_h = root / "hsrc.json"
            src_h.write_text("[]", encoding="utf-8")
            os.link(src_h, led)
            with self.assertRaises(ValueError):
                _inspect_implicit_state(repo, led, elog)
            led.unlink()

            # append_exec_log_entry: ledger corrompido -> ExecLogError
            led.write_text("{corrupt", encoding="utf-8")
            with self.assertRaises(ExecLogError):
                append_exec_log_entry(
                    repo, cmd="python -m pytest -q", cmd_tokens=["python", "-m", "pytest", "-q"],
                    argv_resolvido=[sys.executable, "-m", "pytest", "-q"], exit_code=0,
                    stdout_sha256="a" * 64, testes_descobertos=1, testes_passados=1,
                    evidence_reason="ok", is_test_invocation=True,
                )
            led.unlink()

            # append_exec_log_entry: exec_log corrompido -> ExecLogError
            elog.write_text("{corrupt-line\n", encoding="utf-8")
            with self.assertRaises(ExecLogError):
                append_exec_log_entry(
                    repo, cmd="python -m pytest -q", cmd_tokens=["python", "-m", "pytest", "-q"],
                    argv_resolvido=[sys.executable, "-m", "pytest", "-q"], exit_code=0,
                    stdout_sha256="a" * 64, testes_descobertos=1, testes_passados=1,
                    evidence_reason="ok", is_test_invocation=True,
                )
            elog.unlink()

            # append_exec_log_entry: falha de estado / verify_log_chain ausente
            with mock.patch("henke.cli_exec._inspect_implicit_state", side_effect=ValueError("unsafe")):
                with self.assertRaises(ExecLogError):
                    append_exec_log_entry(
                        repo, cmd="echo 1", cmd_tokens=["echo", "1"],
                        argv_resolvido=["echo", "1"], exit_code=0, stdout_sha256="a" * 64,
                    )

            with mock.patch("henke.cli_exec._pin_windows_state_dirs", side_effect=OSError("pin fail")):
                with self.assertRaises(ExecLogError):
                    append_exec_log_entry(
                        repo, cmd="echo 1", cmd_tokens=["echo", "1"],
                        argv_resolvido=["echo", "1"], exit_code=0, stdout_sha256="a" * 64,
                    )

            # record_gate_with_exec_link: shlex erro + run fora de runs/
            run_p = init_run(repo, "ce2-run", mode="EXECUTAR", archetype="CARPINTEIRO")
            ev_f = sdir / "evidence" / "ce2-run" / "g.out"
            ev_f.parent.mkdir(parents=True, exist_ok=True)
            ev_f.write_bytes(b"ok\n")
            rec = record_gate_with_exec_link(
                run_p, "g1", 0, "ok", command="unclosed 'quote", evidence_file=ev_f,
            )
            self.assertEqual(rec["gates"]["g1"]["exit_code"], 0)
            with self.assertRaises((OSError, ValueError)):
                record_gate_with_exec_link(
                    run_p, "g2", 0, "ok", command="echo ok", evidence_file=root / "missing.out",
                )

            # append_exec_log_entry quando _atomic_write_json falha (testa rollback + ExecLogError)
            with mock.patch("henke.cli_exec.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises((ExecLogError, OSError)):
                    append_exec_log_entry(
                        repo, cmd="python -m pytest -q", cmd_tokens=["python", "-m", "pytest", "-q"],
                        argv_resolvido=[sys.executable, "-m", "pytest", "-q"], exit_code=0,
                        stdout_sha256="a" * 64, testes_descobertos=1, testes_passados=1,
                        evidence_reason="ok", is_test_invocation=True,
                    )
            # _cmd_exec quando repo_root.resolve() falha (fallback _rr = None)
            self.assertEqual(_cmd_exec(repo, led, elog, ["nonexistent_m9b_bin"]), 2)

    def test_rs_custody_extra_error_and_mismatch_paths(self) -> None:
        from henke.rs_custody import (
            _load_evidence_manifest,
            _load_exec_tip_record,
            _same_repo_path,
            _verdict_sidecar_candidates,
            amend_anchor_binding_scope,
            amend_anchor_fields,
            load_anchor_sidecar,
            load_v2_seal,
            load_verdict_sidecar,
            read_custody_marker,
            record_exec_tip,
            remove_v2_seal,
            verdict_sidecar_divergence,
            write_anchor_sidecar,
            write_custody_marker,
            write_v2_seal,
            write_verdict_sidecar,
        )

        with tempfile.TemporaryDirectory(prefix="m9b_rc2_") as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            head = _git_init_repo(repo)
            cfg_dir = root / "cfg"
            cfg_dir.mkdir()
            sec_dir = root / "sec"
            sec_dir.mkdir()
            sdir = repo / ".henke"
            sdir.mkdir(exist_ok=True)
            other_repo = root / "other"
            other_repo.mkdir()

            with mock.patch.dict(os.environ, {"HENKE_CONFIG_DIR": str(cfg_dir), "HENKE_SECRET_DIR": str(sec_dir)}):
                # _same_repo_path erro
                with mock.patch("henke.rs_custody.resolve_filesystem_path", side_effect=OSError("bad")):
                    self.assertFalse(_same_repo_path(str(repo), repo))

                # write_custody_marker: sd_r None + primeiro atomic falha e segundo escreve
                with mock.patch("henke.rs_custody._canonical_state_dir_for", return_value=None):
                    self.assertIsNone(write_custody_marker(repo, None))
                orig_aw = __import__("henke.rs_custody", fromlist=["_atomic_write_json"])._atomic_write_json
                calls = {"n": 0}
                def _fail_first(path, data):
                    calls["n"] += 1
                    if calls["n"] == 1:
                        raise OSError("fail primary")
                    return orig_aw(path, data)
                with mock.patch("henke.rs_custody._atomic_write_json", side_effect=_fail_first):
                    m2 = write_custody_marker(repo, sdir)
                    self.assertIsNotNone(m2)
                with mock.patch("henke.rs_custody._atomic_write_json", side_effect=OSError("fail both")):
                    self.assertIsNone(write_custody_marker(repo, sdir))

                # write_anchor_sidecar erros + amend_anchor_fields sem fields + load_anchor_sidecar mismatches
                self.assertIsNone(write_anchor_sidecar("", None, None, None, repo))
                with mock.patch("henke.rs_custody._atomic_write_json", side_effect=OSError("disk")):
                    self.assertIsNone(write_anchor_sidecar("r-err", "s.md", "a" * 64, head, repo, state_root=sdir))

                ap = write_anchor_sidecar("r-mis", "s.md", "a" * 64, head, repo, fields={"x": 1}, state_root=sdir)
                self.assertIsNotNone(ap)
                orig_sc = json.loads(ap.read_text(encoding="utf-8"))
                # sem fields dict -> amend False
                ap.write_text(json.dumps({"run_id": "r-mis"}), encoding="utf-8")
                self.assertFalse(amend_anchor_fields("r-mis", repo, {"k": 1}, state_root=sdir))
                # sem state_dir -> amend preenche state_dir
                no_sd = dict(orig_sc)
                no_sd.pop("state_dir", None)
                ap.write_text(json.dumps(no_sd), encoding="utf-8")
                self.assertTrue(amend_anchor_fields("r-mis", repo, {"k": 2}, state_root=sdir))
                # atomic write fail -> amend False
                with mock.patch("henke.rs_custody._atomic_write_json", side_effect=OSError("ro")):
                    self.assertFalse(amend_anchor_fields("r-mis", repo, {"k": 3}, state_root=sdir))
                    self.assertFalse(amend_anchor_binding_scope("r-mis", repo, "c" * 64, state_root=sdir))
                # load_anchor_sidecar mismatches (run_id, state_dir, repo, repo_identity)
                for bad_sc in (
                    {**orig_sc, "run_id": "other"},
                    {**orig_sc, "state_dir": str(root / "other_sd")},
                    {**orig_sc, "repo": str(other_repo)},
                    {**orig_sc, "repo_identity": "git:" + "0" * 40},
                ):
                    ap.write_text(json.dumps(bad_sc), encoding="utf-8")
                    self.assertIsNone(load_anchor_sidecar("r-mis", repo, state_root=sdir), bad_sc)

                # write_verdict_sidecar erros + verdict_sidecar_divergence gates mismatch
                self.assertIsNone(write_verdict_sidecar({}, repo_root=repo, state_root=sdir))
                with mock.patch("henke.rs_custody._verdict_sidecar_candidates", return_value=[]):
                    self.assertIsNone(write_verdict_sidecar({"run_id": "v1"}, repo_root=repo, state_root=sdir))
                with mock.patch("henke.rs_custody._atomic_write_json", side_effect=OSError("ro")):
                    self.assertIsNone(write_verdict_sidecar({"run_id": "v1", "outcome": "verified"}, repo_root=repo, state_root=sdir))
                vp = write_verdict_sidecar(
                    {"run_id": "v2", "outcome": "verified", "gates": {"g1": {"exit_code": 0}}},
                    run_path=sdir / "runs" / "v2.json", repo_root=repo, state_root=sdir,
                )
                self.assertIsNotNone(vp)
                sc_v2 = load_verdict_sidecar("v2", repo_root=repo, state_root=sdir)
                self.assertIsNotNone(sc_v2)
                div_g = verdict_sidecar_divergence(
                    {"run_id": "v2", "outcome": "verified", "gates": {"g1": {"exit_code": 1}}},
                    sc_v2,
                )
                self.assertIn("gates", div_g)
                self.assertIsNone(load_verdict_sidecar("", repo_root=repo))

                # _load_exec_tip_record corrompido + legacy mismatches
                record_exec_tip(repo, "d" * 64, state_root=sdir, unanchored_origin=True)
                tips_dir = cfg_dir / "exec-tips"
                for f in tips_dir.glob("*.json"):
                    f.write_text("{corrupt", encoding="utf-8")
                self.assertIsNone(_load_exec_tip_record(repo, state_root=sdir))
                # remove primary so legacy scan runs
                for f in tips_dir.glob("*.json"):
                    f.unlink()
                (tips_dir / "legacy_bad.json").write_text("[]", encoding="utf-8")
                (tips_dir / "legacy_sd.json").write_text(json.dumps({"state_dir": str(root / "x"), "repo": str(repo), "tip": "a" * 64}), encoding="utf-8")
                (tips_dir / "legacy_id.json").write_text(json.dumps({"repo_identity": "git:" + "0" * 40, "repo": str(repo), "tip": "a" * 64}), encoding="utf-8")
                (tips_dir / "legacy_rp.json").write_text(json.dumps({"repo": str(other_repo), "tip": "a" * 64}), encoding="utf-8")
                (tips_dir / "legacy_corrupt.json").write_text("{bad", encoding="utf-8")
                self.assertIsNone(_load_exec_tip_record(repo, state_root=sdir))

                # write_v2_seal erros (ANALISAR dentro repo, provenance invalida) + load_v2_seal key curta + remove OSError
                with mock.patch.dict(os.environ, {"HENKE_MODE": "ANALISAR"}):
                    with self.assertRaises(ValueError):
                        write_v2_seal(
                            repo, prefix_bytes=10, prefix_sha256="a" * 64, sealed_lines=1,
                            sealed_tip="b" * 64, provenance="anchored_exec_tip", reason="x", state_root=sdir,
                        )
                with self.assertRaises(ValueError):
                    write_v2_seal(
                        repo, prefix_bytes=10, prefix_sha256="a" * 64, sealed_lines=1,
                        sealed_tip="b" * 64, provenance="bogus_prov", reason="x", state_root=sdir,
                    )
                sp = write_v2_seal(
                    repo, prefix_bytes=10, prefix_sha256="a" * 64, sealed_lines=1,
                    sealed_tip="b" * 64, provenance="anchored_exec_tip", reason="ok", state_root=sdir,
                )
                with mock.patch("henke.rs_custody.resolve_filesystem_path", side_effect=OSError("bad")):
                    self.assertIsNone(load_v2_seal(repo, state_root=sdir))
                sp.write_text("[]", encoding="utf-8")
                self.assertIsNone(load_v2_seal(repo, state_root=sdir))
                with mock.patch.object(Path, "unlink", side_effect=OSError("locked")):
                    self.assertFalse(remove_v2_seal(repo, state_root=sdir))
                with mock.patch("henke.rs_custody._config_dir", side_effect=OSError("no cfg")):
                    self.assertEqual(_verdict_sidecar_candidates("v1", repo, sdir), [])
                self.assertIsNone(_load_evidence_manifest("", repo, sdir))

    def test_cli_check_extra_staged_debt_and_record_run_paths(self) -> None:
        from henke.cli_check import (
            _cmd_check,
            _drop_repo_syspath,
            _evaluate_historical_debt,
            _finding_span,
            _format_manifest_output,
            _map_staged_to_head_line,
            _materialize_head_subset,
            _record_check_evidence,
            _resolve_spec_anchor,
            _span_touched_by_hunks,
            _staged_added_hunk_lines,
        )

        with tempfile.TemporaryDirectory(prefix="m9b_cc2_") as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            _git_init_repo(repo)
            non_git = root / "not_a_git"
            non_git.mkdir()

            # _resolve_record_run_path e _cmd_check com --record-run invalido / sem ancora / spec divergente
            self.assertEqual(_cmd_check(repo, record_run="bad..id", no_cache=True), 2)
            self.assertEqual(_cmd_check(repo, record_run="missing_run_id", no_cache=True), 2)
            self.assertEqual(_cmd_check(non_git, staged=True, no_cache=True), 2)

            spec1 = repo / "docs" / "designs" / "s1.md"
            spec1.parent.mkdir(parents=True)
            spec1.write_text("# S1\n## 4. Escopo Declarado\n- `app.py`\n", encoding="utf-8")
            spec2 = repo / "docs" / "designs" / "s2.md"
            spec2.write_text("# S2\n## 4. Escopo Declarado\n- `app.py`\n", encoding="utf-8")
            rp = init_run(repo, "cc2-run", mode="EXECUTAR", archetype="CARPINTEIRO", spec_path="docs/designs/s1.md")
            self.assertEqual(_cmd_check(repo, spec_path=spec2, record_run="cc2-run", no_cache=True), 2)
            self.assertEqual(_cmd_check(repo, spec_path=spec1, expected_hash="0" * 64, record_run="cc2-run", no_cache=True), 2)
            # --staged com --spec fora do repo
            out_spec = root / "outside_spec.md"
            out_spec.write_text("# Out\n", encoding="utf-8")
            (repo / "app.py").write_text("def ok():\n    return 3\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
            self.assertEqual(_cmd_check(repo, staged=True, spec_path=out_spec, no_cache=True), 2)

            # --clear-cache + cache hit + ALL-GATES-N/A em --json
            self.assertEqual(_cmd_check(repo, clear_cache_flag=True, no_cache=True), 0)
            with mock.patch(
                "henke.cli_check.get_cached_gate",
                return_value={"exit_code": 3, "stdout": "", "stderr": "", "passed": True},
            ):
                buf_na = io.StringIO()
                with mock.patch("sys.stdout", buf_na):
                    _cmd_check(repo, as_json=True)
                self.assertIn("gates", json.loads(buf_na.getvalue()))
            with mock.patch(
                "henke.cli_check.get_cached_gate",
                return_value={"exit_code": 1, "stdout": "FAIL", "stderr": "", "passed": False},
            ):
                rc_cached_fail = _cmd_check(repo)
                self.assertEqual(rc_cached_fail, 1)

            # _record_check_evidence erro em modo ANALISAR dentro do repo
            with mock.patch.dict(os.environ, {"HENKE_MODE": "ANALISAR"}):
                with self.assertRaises(ValueError):
                    _record_check_evidence(repo, rp, [])
            with self.assertRaises(ValueError):
                _record_check_evidence(repo, root / "outside_run.json", [])

            # _map_staged_to_head_line com delecao pura (new_c == 0)
            self.assertEqual(_map_staged_to_head_line([(2, 3, 2, 0)], 1), 1)
            self.assertEqual(_map_staged_to_head_line([(2, 3, 2, 0)], 5), 8)
            self.assertTrue(_span_touched_by_hunks([(2, 1, 3, 0)], 1, 5))

            # _finding_span: arquivo ausente, SyntaxError python, JS com string escapada
            self.assertEqual(_finding_span(repo, "nope.py", 5, "assertless_scan", {}, {}), (5, 5))
            bad_py = repo / "broken.py"
            bad_py.write_text("def broken(:\n    pass\n", encoding="utf-8")
            self.assertEqual(_finding_span(repo, "broken.py", 1, "assertless_scan", {}, {}), (1, 2))
            js_f = repo / "sample.test.js"
            js_f.write_text('test("a \\"b\\"", () => {\n  const x = "ok";\n});\n', encoding="utf-8")
            sp_js = _finding_span(repo, "sample.test.js", 2, "assertless_scan", {}, {})
            self.assertLessEqual(sp_js[0], 2)

            # _materialize_head_subset com .henke/scan-excludes no HEAD
            excl = repo / ".henke" / "scan-excludes"
            excl.parent.mkdir(parents=True, exist_ok=True)
            excl.write_text("*.tmp\n", encoding="utf-8")
            subprocess.run(["git", "add", "-f", ".henke/scan-excludes"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "add excludes"], cwd=repo, check=True)
            mat2 = root / "mat_head2"
            _materialize_head_subset(repo, mat2, {"app.py"}, dict(os.environ), False)
            self.assertTrue((mat2 / ".henke" / "scan-excludes").is_file())

            # _evaluate_historical_debt todos os ramos de recusa fail-closed
            rec_staged = [("app.py", "R1", 1, "x = 1", "det")]
            with mock.patch("henke.cli_check._parse_scanner_findings", return_value=(1, rec_staged)), \
                 mock.patch("henke.cli_check._staged_diff_hunks", return_value=None):
                self.assertIsNone(_evaluate_historical_debt(
                    repo, "hazard_scan", repo / "s.py", repo, [str(repo)], {"app.py": "M"},
                    True, root / "t1", dict(os.environ), dict(os.environ), 5.0,
                ))
            with mock.patch("henke.cli_check._parse_scanner_findings", return_value=(1, [("app.py", "R1", None, "", "det")])), \
                 mock.patch("henke.cli_check._staged_diff_hunks", return_value=[]):
                self.assertIsNone(_evaluate_historical_debt(
                    repo, "hazard_scan", repo / "s.py", repo, [str(repo)], {"app.py": "M"},
                    True, root / "t2", dict(os.environ), dict(os.environ), 5.0,
                ))
            with mock.patch("henke.cli_check._parse_scanner_findings", return_value=(1, rec_staged)), \
                 mock.patch("henke.cli_check._staged_diff_hunks", return_value=[]), \
                 mock.patch("henke.cli_check._materialize_head_subset", side_effect=OSError("no mat")):
                self.assertIsNone(_evaluate_historical_debt(
                    repo, "hazard_scan", repo / "s.py", repo, [str(repo)], {"app.py": "M"},
                    True, root / "t3", dict(os.environ), dict(os.environ), 5.0,
                ))
            with mock.patch("henke.cli_check._parse_scanner_findings", side_effect=[(1, rec_staged), (2, None)]), \
                 mock.patch("henke.cli_check._staged_diff_hunks", return_value=[]):
                self.assertIsNone(_evaluate_historical_debt(
                    repo, "hazard_scan", repo / "s.py", repo, [str(repo)], {"app.py": "M"},
                    True, root / "t4", dict(os.environ), dict(os.environ), 5.0,
                ))
            with mock.patch("henke.cli_check._parse_scanner_findings", side_effect=[(1, rec_staged), (0, [])]), \
                 mock.patch("henke.cli_check._staged_diff_hunks", return_value=[]):
                self.assertIsNone(_evaluate_historical_debt(
                    repo, "hazard_scan", repo / "s.py", repo, [str(repo)], {"app.py": "M"},
                    True, root / "t5", dict(os.environ), dict(os.environ), 5.0,
                ))

            # _staged_added_hunk_lines quando _staged_diff_hunks retorna None
            with mock.patch("henke.cli_check._staged_diff_hunks", return_value=None):
                self.assertIsNone(_staged_added_hunk_lines(repo, "app.py", dict(os.environ)))

            # _format_manifest_output erro em _extract_suppressions
            fake_r = types.SimpleNamespace(findings=[], reasons=[], suppressions=None, scanned_files=["app.py"], reused_files=[])
            with mock.patch("henke.metricas.hazard_scan._extract_suppressions", side_effect=RuntimeError("boom")):
                out_fmt = _format_manifest_output("hazard", fake_r, repo)
                self.assertIn("suppression_scan_error", out_fmt)

            # _resolve_spec_anchor com run JSON corrompido e gate-baseline corrompido
            (repo / ".henke" / "runs" / "bad_json.json").write_text("{corrupt", encoding="utf-8")
            (repo / ".henke" / "gate-baseline.json").write_text("{corrupt", encoding="utf-8")
            sha_x, _ = _resolve_spec_anchor(repo, spec2)
            self.assertEqual(len(sha_x), 64)

            # _drop_repo_syspath remove str(repo) e "" mas preserva diretorio externo valido
            ext_keep = str(root)
            orig_sp = list(sys.path)
            try:
                sys.path.insert(0, ext_keep)
                sys.path.insert(0, str(repo))
                sys.path.insert(0, "")
                _drop_repo_syspath(repo)
                self.assertNotIn(str(repo), sys.path)
                self.assertNotIn("", sys.path)
                self.assertIn(ext_keep, sys.path)
            finally:
                sys.path[:] = orig_sp


class TestM9BGlobalCoverageExtras(unittest.TestCase):
    """Testes unitarios rapidos para modulos auxiliares (polyglot, validate_skills, henke_gates) garantindo >=85.5% global."""

    def test_polyglot_multilang_masking_functions_and_tests(self) -> None:
        from henke.metricas import polyglot

        js_src = (
            "// line comment\n"
            "/* block\n comment */\n"
            "import x from './dep';\n"
            "export function compute(a, b) {\n"
            "  const re = /[a-z]+\\/g/i;\n"
            "  const tpl = `hello ${a ? `nested ${b}` : 'x'} world`;\n"
            "  if (a > 0 && b > 0) { return a / b; }\n"
            "  return re.test(tpl) ? 1 : 0;\n"
            "}\n"
            "describe('suite', () => {\n"
            "  it('adds', () => {\n"
            "    expect(compute(2, 1)).toBe(2);\n"
            "  });\n"
            "});\n"
        )
        go_src = (
            "// go comment\n"
            'import "fmt"\n'
            "func Add(a int, b int) int {\n"
            "  s := `raw string`\n"
            "  if a > 0 || b > 0 { fmt.Println(s); return a + b }\n"
            "  return 0\n"
            "}\n"
            "func TestAdd(t *testing.T) {\n"
            "  if Add(1, 2) != 3 { t.Fatal() }\n"
            "}\n"
        )
        rs_src = (
            "// rust line\n"
            "/* outer /* inner */ comment */\n"
            "fn work(x: i32) -> i32 {\n"
            '  let raw = r#"hello "world""#;\n'
            "  if x > 0 { x + raw.len() as i32 } else { 0 }\n"
            "}\n"
            "#[test]\n"
            "fn test_work() {\n"
            "  assert_eq!(work(1), 14);\n"
            "}\n"
        )
        cs_src = (
            "// cs\n"
            "class Calc {\n"
            '  public int Run(int x) { var s = @"a""b"; return x > 0 ? x : s.Length; }\n'
            "  [Fact]\n"
            "  public void TestRun() { Assert.Equal(1, Run(1)); }\n"
            "}\n"
        )

        for lang, src in (("js", js_src), ("ts", js_src), ("go", go_src), ("rs", rs_src), ("cs", cs_src)):
            masked = polyglot.mask_c_like(src, lang)
            self.assertEqual(len(masked), len(src), lang)
            c_only = polyglot.mask_comments_only(src, lang)
            self.assertEqual(len(c_only), len(src), lang)
            spans = polyglot.find_comment_spans(src, lang)
            self.assertGreaterEqual(len(spans), 1, lang)
            fns = list(polyglot.find_functions(src, lang))
            if lang != "cs":
                self.assertGreaterEqual(len(fns), 1, lang)
            tbs = list(polyglot.find_test_blocks(src, lang))
            if lang != "cs":
                self.assertGreaterEqual(len(tbs), 1, lang)
            cc = polyglot.complexity_masked(masked, lang)
            self.assertGreaterEqual(cc, 1, lang)

        # mask_py + find_imports
        py_masked = polyglot.mask_py('def f(x):\n    """doc"""\n    # c\n    return "a"\n')
        self.assertIn("def f", py_masked)
        with tempfile.TemporaryDirectory(prefix="m9b_pg_") as td:
            root = Path(td)
            jf = root / "index.js"
            jf.write_text(js_src, encoding="utf-8")
            self.assertEqual(polyglot.find_imports(js_src, ".js"), ["./dep"])
            self.assertEqual(polyglot.find_imports(go_src, ".go"), ["fmt"])
            self.assertEqual(
                polyglot.find_imports("mod utils;\nuse crate::foo::bar;\n" + rs_src, ".rs"),
                ["mod::utils", "crate::foo::bar"],
            )
            self.assertEqual(polyglot.find_imports(rs_src, ".rs"), [])
            gf = root / "go.mod"
            gf.write_text("module example.com/demo\n", encoding="utf-8")
            self.assertEqual(polyglot.go_module_path(root), "example.com/demo")
            cf = root / "Cargo.toml"
            cf.write_text('[package]\nname = "demo"\n', encoding="utf-8")
            self.assertEqual(polyglot.cargo_root(root, root), root)

    def test_validate_skills_and_henke_gates_helpers(self) -> None:
        from henke import henke_gates, validate_skills

        self.assertEqual(henke_gates._to_text(b"abc"), "abc")
        self.assertEqual(henke_gates._to_text("xyz"), "xyz")
        self.assertEqual(henke_gates._to_text(None), "")

        with tempfile.TemporaryDirectory(prefix="m9b_vg_") as td:
            root = Path(td)
            spec = root / "s.md"
            spec.write_text("# S\n", encoding="utf-8")
            self.assertEqual(len(henke_gates._spec_hash(spec)), 64)
            with self.assertRaises(OSError):
                henke_gates._spec_hash(root / "missing.md")

            # validate_skills._package_metadata e _pyproject_errors
            pyp = root / "pyproject.toml"
            pyp.write_text('[project]\nname = "bad"\nversion = "0.0.0"\n', encoding="utf-8")
            desc_py, data_files_py = validate_skills._package_metadata(pyp.read_text(encoding="utf-8"))
            self.assertEqual(desc_py, "")
            self.assertEqual(data_files_py, {})
            errs_py = validate_skills._pyproject_errors(root, frozenset({"henke-blindagem"}), 1)
            self.assertTrue(any("Macro-Skills" in e for e in errs_py), errs_py)
            self.assertTrue(any("henke-blindagem" in e for e in errs_py), errs_py)

            # validate_suite em mini-diretorio sem PROTOCOLO -> retorna lista de erros
            errs_s = validate_skills.validate_suite(root)
            self.assertTrue(len(errs_s) >= 1)


class TestM9BFinalCoveragePush(unittest.TestCase):
    """Fecha cli_exec >=92%, cli_check >=92% e empurra global henke/ acima de 85.5%."""

    def test_cli_exec_final_edge_branches(self) -> None:
        from contextlib import ExitStack
        from henke.cli_exec import (
            ExecLogError,
            _pin_windows_state_dirs,
            append_exec_log_entry,
            record_gate_with_exec_link,
        )

        with tempfile.TemporaryDirectory(prefix="m9b_ce3_") as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            _git_init_repo(repo)
            sdir = repo / ".henke"
            sdir.mkdir(exist_ok=True)
            led = sdir / "LEDGER.json"
            elog = sdir / "exec_log.jsonl"

            # _pin_windows_state_dirs noop fora de nt
            with ExitStack() as st, mock.patch("henke.cli_exec.os.name", "posix"):
                self.assertIsNone(_pin_windows_state_dirs(st, repo, led, elog))

            # 1) current_identity divergente -> STATE-PATH-UNSAFE (L302)
            with self.assertRaises(ExecLogError):
                append_exec_log_entry(
                    repo, cmd="echo 1", cmd_tokens=["echo", "1"],
                    argv_resolvido=["echo", "1"], exit_code=0, stdout_sha256="a" * 64,
                    current_identity=("wrong", 0, 0),
                )

            # 2) HENKE_STATE_DIR preservado no ambiente + sucesso inicial (L575)
            with mock.patch.dict(os.environ, {"HENKE_STATE_DIR": str(sdir)}):
                seq0, h0, _ = append_exec_log_entry(
                    repo, cmd="python -m pytest -q", cmd_tokens=["python", "-m", "pytest", "-q"],
                    argv_resolvido=[sys.executable, "-m", "pytest", "-q"], exit_code=0,
                    stdout_sha256="a" * 64, testes_descobertos=1, testes_passados=1,
                    evidence_reason="ok", is_test_invocation=True,
                )
                self.assertEqual(seq0, 0)
                self.assertEqual(len(h0), 64)

            # 3) audit_ledger indisponivel quando exec_log ja existe (L345-348)
            with mock.patch("importlib.util.spec_from_file_location", side_effect=RuntimeError("no spec")):
                with self.assertRaises(ExecLogError):
                    append_exec_log_entry(
                        repo, cmd="echo 2", cmd_tokens=["echo", "2"],
                        argv_resolvido=["echo", "2"], exit_code=0, stdout_sha256="b" * 64,
                    )

            # 4) verify_log_chain levanta RuntimeError
            fake_mod = types.SimpleNamespace(verify_log_chain=mock.Mock(side_effect=RuntimeError("boom")))
            with mock.patch("importlib.util.module_from_spec", return_value=fake_mod), \
                 mock.patch("importlib.util.spec_from_file_location", return_value=types.SimpleNamespace(loader=types.SimpleNamespace(exec_module=lambda _m: None))):
                with self.assertRaises((ExecLogError, RuntimeError)):
                    append_exec_log_entry(
                        repo, cmd="echo 3", cmd_tokens=["echo", "3"],
                        argv_resolvido=["echo", "3"], exit_code=0, stdout_sha256="b" * 64,
                    )

            # 5) LEDGER.json objeto (nao lista) -> ExecLogError (L468, L474)
            led.write_text("{}", encoding="utf-8")
            with self.assertRaises(ExecLogError):
                append_exec_log_entry(
                    repo, cmd="python -m pytest -q", cmd_tokens=["python", "-m", "pytest", "-q"],
                    argv_resolvido=[sys.executable, "-m", "pytest", "-q"], exit_code=0,
                    stdout_sha256="c" * 64, testes_descobertos=1, testes_passados=1,
                    evidence_reason="ok", is_test_invocation=True,
                )
            led.write_text("[]", encoding="utf-8")

            # 6) os.open falha -> ExecLogError (L497-498)
            with mock.patch("henke.cli_exec.os.open", side_effect=OSError("perm denied")):
                with self.assertRaises(ExecLogError):
                    append_exec_log_entry(
                        repo, cmd="echo 4", cmd_tokens=["echo", "4"],
                        argv_resolvido=["echo", "4"], exit_code=0, stdout_sha256="d" * 64,
                    )

            # 7) os.write gravacao parcial -> rollback + ExecLogError (L502)
            with mock.patch("henke.cli_exec.os.write", return_value=0):
                with self.assertRaises(ExecLogError):
                    append_exec_log_entry(
                        repo, cmd="echo 5", cmd_tokens=["echo", "5"],
                        argv_resolvido=["echo", "5"], exit_code=0, stdout_sha256="e" * 64,
                    )

            # 8) record_gate_with_exec_link com run fora de runs/ (L628)
            loose_run = sdir / "loose_run.json"
            loose_run.write_text(json.dumps({"run_id": "loose", "mode": "EXECUTAR", "gates": {}}), encoding="utf-8")
            ev_f = sdir / "ev.txt"
            ev_f.write_bytes(b"ok\n")
            with self.assertRaises((OSError, ValueError, TypeError)):
                record_gate_with_exec_link(loose_run, "g1", 0, "ok", command="echo ok", evidence_file=ev_f)

    def test_cli_check_final_edge_branches(self) -> None:
        from henke import cli_check
        from henke.cli_exec import ExecLogError

        with tempfile.TemporaryDirectory(prefix="m9b_cc3_") as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            _git_init_repo(repo)

            # _latest_ledger_test_snapshot com dict nao-lista e lista sem exit==0 (L459, L462, L466)
            lp = root / "led.json"
            lp.write_text("{}", encoding="utf-8")
            self.assertIsNone(cli_check._latest_ledger_test_snapshot(lp))
            lp.write_text(json.dumps(["bad", {"cmd": "pytest", "exit": 1, "testes_descobertos": 2, "code_snapshot_sha256": "a" * 64}]), encoding="utf-8")
            self.assertIsNone(cli_check._latest_ledger_test_snapshot(lp))

            # _read_code_line + _normalize_finding_detail (L750, L753-754, L761)
            self.assertEqual(cli_check._read_code_line(repo, "app.py", None), "")
            self.assertEqual(cli_check._read_code_line(repo, "missing.py", 1), "")
            self.assertEqual(cli_check._normalize_finding_detail(None, repo), "")

            # _staged_diff_hunks rc != 0 (L840)
            with mock.patch("henke.cli_check.subprocess.run", return_value=subprocess.CompletedProcess(["git"], 128, "", "err")):
                self.assertIsNone(cli_check._staged_diff_hunks(repo, "app.py", dict(os.environ)))

            # _prepare_staged_hazard_manifest ramos fail-closed (L577-614)
            stage_d = root / "stage_hm"
            stage_d.mkdir()
            tree_sha = subprocess.run(
                ["git", "write-tree"], cwd=repo, capture_output=True, text=True, check=True
            ).stdout.strip()
            self.assertIsNone(cli_check._prepare_staged_hazard_manifest(repo, stage_d, tree_sha, dict(os.environ)))
            ev_dir = stage_d / "evals"
            ev_dir.mkdir(parents=True)
            mf = ev_dir / "fixtures-manifest.json"
            mf.write_text("{bad-json", encoding="utf-8")
            self.assertIsNone(cli_check._prepare_staged_hazard_manifest(repo, stage_d, tree_sha, dict(os.environ)))
            mf.write_text(json.dumps({"entries": []}), encoding="utf-8")
            self.assertIsNone(cli_check._prepare_staged_hazard_manifest(repo, stage_d, tree_sha, dict(os.environ)))

            # _materialize_staged_delta copiando .henke/scan-excludes + erro git diff (L700, L719-721)
            excl = repo / ".henke" / "scan-excludes"
            excl.parent.mkdir(parents=True, exist_ok=True)
            excl.write_text("*.tmp\n", encoding="utf-8")
            (repo / "app.py").write_text("def ok():\n    return 9\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
            extract_d = root / "extract_d"
            extract_d.mkdir()
            (extract_d / "app.py").write_text("def ok():\n    return 9\n", encoding="utf-8")
            (extract_d / ".henke").mkdir(parents=True, exist_ok=True)
            (extract_d / ".henke" / "scan-excludes").write_text("*.tmp\n", encoding="utf-8")
            temp_r = root / "temp_r"
            temp_r.mkdir()
            st_only, statuses, has_head = cli_check._materialize_staged_delta(
                repo, extract_d, temp_r, dict(os.environ), dict(os.environ)
            )
            self.assertIn("app.py", statuses)
            self.assertTrue(has_head)
            self.assertTrue((st_only / ".henke" / "scan-excludes").is_file())
            with mock.patch("henke.cli_check.subprocess.run", return_value=subprocess.CompletedProcess(["git"], 128, "", "err")):
                with self.assertRaises(RuntimeError):
                    cli_check._materialize_staged_delta(repo, extract_d, root / "temp_r2", dict(os.environ), dict(os.environ))

            # _record_check_evidence com ExecLogError (L428-431) + _write_evidence_unique FileExistsError (L349-351)
            rp = init_run(repo, "cc3-run", mode="EXECUTAR", archetype="CARPINTEIRO")
            with mock.patch("henke.cli_exec.append_exec_log_entry", side_effect=ExecLogError("log broken")):
                with self.assertRaises(ValueError):
                    cli_check._record_check_evidence(
                        repo, rp,
                        [{"gate": "hazard_scan", "command": "g", "exit_code": 0, "cached": False, "raw_stdout": "OK", "raw_stderr": ""}],
                    )

            # _resolve_spec_anchor com OSError / sidecar erro (L225-226)
            spec = repo / "docs" / "designs" / "s.md"
            spec.parent.mkdir(parents=True)
            spec.write_text("# S\n## 4. Escopo Declarado\n- `app.py`\n", encoding="utf-8")
            with mock.patch("henke.run_state.load_anchor_sidecar", side_effect=RuntimeError("sc fail")):
                sha_fb, _ = cli_check._resolve_spec_anchor(repo, spec)
                self.assertEqual(len(sha_fb), 64)

            # _finding_span com escape em string JS (L944-948)
            js_esc = repo / "esc.test.js"
            js_esc.write_text('test("x", () => {\n  const s = "a\\\\\\"b";\n  expect(s).toBeTruthy();\n});\n', encoding="utf-8")
            sp_e = cli_check._finding_span(repo, "esc.test.js", 2, "assertless_scan", {}, {})
            self.assertLessEqual(sp_e[0], 2)

            # _cmd_check --staged erro em git diff / bootstrap snapshot (L1417-1418, L1595-1596)
            with mock.patch("henke.cli_check.subprocess.run", side_effect=OSError("git gone")):
                rc_err = cli_check._cmd_check(repo, staged=True, no_cache=True)
                self.assertEqual(rc_err, 2)

    def test_henke_clean_and_henke_gates_global_coverage(self) -> None:
        from henke import henke_clean, henke_gates

        with tempfile.TemporaryDirectory(prefix="m9b_hc_") as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            _git_init_repo(repo)

            # henke_clean: criar artefatos efemeros e rodar plan_clean + quarantine + restore_batch
            (repo / "__pycache__").mkdir()
            (repo / "__pycache__" / "a.pyc").write_bytes(b"pyc")
            (repo / ".pytest_cache").mkdir()
            (repo / ".pytest_cache" / "README.md").write_text("x", encoding="utf-8")

            c_ok = henke_clean.CleanCandidate(
                source=repo / "__pycache__", kind="repo-cache", size_bytes=3,
            )
            self.assertIsNotNone(henke_clean._allowed_root(repo, c_ok))
            c_bad = henke_clean.CleanCandidate(
                source=root / "outside", kind="unknown", size_bytes=0,
            )
            self.assertIsNone(henke_clean._allowed_root(repo, c_bad))

            cands = henke_clean.plan_clean(repo)
            self.assertGreaterEqual(len(cands), 1)
            batch = henke_clean.quarantine(repo, cands)
            self.assertIsNotNone(batch)
            restored_cnt = henke_clean.restore_batch(repo, batch.batch_id)
            self.assertGreaterEqual(restored_cnt, 1)
            with self.assertRaises((FileNotFoundError, ValueError)):
                henke_clean.restore_batch(repo, "nonexistent-batch-m9b")
            self.assertEqual(henke_clean.staging_leftovers(repo), ())

            # henke_gates: _resolve_gate retorna tupla nao-vazia para os 7 portoes validos e None para desconhecido
            for gname in ("hazard", "assertless", "a11y", "ui-craft", "fence", "ratchet", "drift"):
                r = henke_gates._resolve_gate(gname, repo, None)
                self.assertIsNotNone(r, gname)
                self.assertEqual(len(r), 3, gname)
                self.assertTrue(bool(r[0]), gname)
                self.assertFalse(r[2], gname)
            self.assertIsNone(henke_gates._resolve_gate("unknown_xyz", repo, None))

            run_p = init_run(repo, "hg-run-1", mode="EXECUTAR", archetype="CARPINTEIRO")
            gres = henke_gates.run_gates(
                str(repo), ["hazard", "assertless", "unknown_xyz"],
                run_id="hg-run-1", record=True, timeout_sec=30.0,
            )
            self.assertEqual(gres["ran"], 3)
            self.assertFalse(gres["all_green"])
            by_g = {v["gate"]: v for v in gres["verdicts"]}
            self.assertEqual(by_g["hazard_scan"]["exit"], 0)
            self.assertEqual(by_g["assertless_scan"]["exit"], 3)
            self.assertEqual(by_g["unknown_xyz"]["exit"], 2)
            self.assertTrue(run_p.is_file())

    def test_margin_push_cli_exec_cli_check_and_global(self) -> None:
        from henke import cli_check, cli_exec
        from henke.cli_exec import ExecLogError, _inspect_implicit_state, append_exec_log_entry
        from henke.metricas import a11y_scan, assertless_scan, hazard_scan

        with tempfile.TemporaryDirectory(prefix="m9b_mg_") as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            _git_init_repo(repo)
            sdir = repo / ".henke"
            sdir.mkdir(exist_ok=True)
            led = sdir / "LEDGER.json"
            elog = sdir / "exec_log.jsonl"

            # 1) cli_exec extra margin (+10 linhas)
            src_h = root / "hl_log.jsonl"
            src_h.write_text("", encoding="utf-8")
            os.link(src_h, elog)
            with self.assertRaises(ValueError):
                _inspect_implicit_state(repo, led, elog)
            elog.unlink()

            fake_st = types.SimpleNamespace(st_mode=0o040755, st_nlink=1, st_dev=1, st_ino=0)
            with mock.patch.object(Path, "lstat", return_value=fake_st):
                with self.assertRaises(ValueError):
                    _inspect_implicit_state(repo, led, elog)

            seq0, _, _ = append_exec_log_entry(
                repo, cmd="python -m pytest -q", cmd_tokens=["python", "-m", "pytest", "-q"],
                argv_resolvido=[sys.executable, "-m", "pytest", "-q"], exit_code=0,
                stdout_sha256="a" * 64, testes_descobertos=1, testes_passados=1,
                evidence_reason="ok", is_test_invocation=True,
            )
            self.assertEqual(seq0, 0)

            with mock.patch("henke.rs_custody.load_v2_seal", side_effect=ValueError("bad seal")):
                seq1, _, _ = append_exec_log_entry(
                    repo, cmd="echo ok", cmd_tokens=["echo", "ok"],
                    argv_resolvido=["echo", "ok"], exit_code=0, stdout_sha256="b" * 64,
                )
                self.assertEqual(seq1, 1)

            # Rollback failure paths (L547-548, L555-556)
            with mock.patch("henke.cli_exec.os.write", return_value=0), \
                 mock.patch("henke.cli_exec.os.ftruncate", side_effect=OSError("trunc fail")):
                with self.assertRaises(ExecLogError):
                    append_exec_log_entry(
                        repo, cmd="echo fail", cmd_tokens=["echo", "fail"],
                        argv_resolvido=["echo", "fail"], exit_code=0, stdout_sha256="c" * 64,
                    )

            # 2) cli_check extra margin (+12 linhas)
            with mock.patch.object(Path, "resolve", side_effect=OSError("bad resolve")):
                self.assertEqual(cli_check._resolve_spec_anchor(repo, repo / "docs" / "s.md"), (None, None))
                cli_check._drop_repo_syspath(repo)

            # 3) Global coverage margin: a11y_scan, assertless_scan (polyglot), hazard_scan
            html = (
                "<html><body>"
                "<img src='a.png'>"
                "<input type='text'>"
                "<button></button>"
                "<div onclick='go()'>click</div>"
                "<a href='#' tabindex='5'>x</a>"
                "<h1>T</h1><h4>Skip</h4>"
                "<style>.x { outline: none; } .sr-only { width: 1px; height: 1px; }</style>"
                "</body></html>"
            )
            a11y_findings = a11y_scan.scan_a11y_content(html, "page.html")
            self.assertGreaterEqual(len(a11y_findings), 1)
            ok_sr, msg_sr = a11y_scan.check_a11y_sr_only_cheat(html)
            self.assertTrue(ok_sr, msg_sr)
            ok_cheat, msg_cheat = a11y_scan.check_a11y_sr_only_cheat(
                "<div><span class=\"sr-only\"></span></div>"
            )
            self.assertFalse(ok_cheat)
            self.assertIn("empty .sr-only", msg_cheat.lower())
            hf = root / "page.html"
            hf.write_text(html, encoding="utf-8")
            file_findings = a11y_scan.scan_a11y_file(hf, root)
            self.assertGreaterEqual(len(file_findings), 1)
            self.assertTrue(any(f[0] == "A11Y-EMPTY-CONTROL" for f in file_findings), file_findings)

            # assertless_scan polyglot (js, go, rs)
            js_t = root / "sample.test.js"
            js_t.write_text(
                "test('empty', () => { const a = 1 + 1; });\n"
                "test('taut', () => { expect(1).toBe(1); });\n"
                "test('real', () => { const r = fn(2); expect(r).toBe(4); });\n",
                encoding="utf-8",
            )
            go_t = root / "sample_test.go"
            go_t.write_text(
                "package demo\n"
                "func TestEmpty(t *testing.T) { x := 1; _ = x }\n"
                "func TestReal(t *testing.T) { if add(1, 2) != 3 { t.Fatal() } }\n",
                encoding="utf-8",
            )
            rs_t = root / "sample_test.rs"
            rs_t.write_text(
                "#[test]\nfn test_empty() { let x = 1; }\n"
                "#[test]\nfn test_real() { assert_eq!(add(1, 2), 3); }\n",
                encoding="utf-8",
            )
            expected_poly = [
                (js_t, 3, [("NO-ASSERTION", "empty")]),
                (go_t, 2, [("NO-ASSERTION", "TestEmpty")]),
                (rs_t, 2, [("NO-ASSERTION", "test_empty")]),
            ]
            for tf, exp_scanned, exp_findings in expected_poly:
                scanned_cnt, findings_as = assertless_scan.scan_polyglot(tf, set())
                self.assertEqual(scanned_cnt, exp_scanned, tf.name)
                got_pairs = [(v, fn.name) for v, _fp, fn, _msg in findings_as]
                self.assertEqual(got_pairs, exp_findings, tf.name)

            # hazard_scan on synthetic files (built dynamically to keep this test file hazard-clean)
            hz_dir = root / "hz_samples"
            hz_dir.mkdir()
            (hz_dir / "bad.py").write_text(
                "import subprocess, requests\n"
                + "subprocess.run('ls', " + "shell" + "=True)\n"
                + "requests.get('https://x', " + "verify" + "=False)\n"
                + "ev" + "al(user_in)\n",
                encoding="utf-8",
            )
            (hz_dir / "bad.js").write_text(
                "el." + "inner" + "HTML = req.body;\n"
                + "const x = <div " + "dangerouslySet" + "InnerHTML={{__html: u}} />;\n",
                encoding="utf-8",
            )
            cnt_hz, f_hz, _ = hazard_scan.scan_path(hz_dir)
            self.assertGreaterEqual(cnt_hz, 2)
            self.assertGreaterEqual(len(f_hz), 3)

    def test_global_safety_margin_metaconfig_and_polyglot(self) -> None:
        from henke.metricas import metaconfig_diff as mc, polyglot

        # metaconfig_diff funcoes puras
        self.assertIsNotNone(mc._is_metaconfig("pyproject.toml"))
        self.assertIsNotNone(mc._is_metaconfig("package.json"))
        self.assertIsNone(mc._is_metaconfig("src/app.py"))
        self.assertIsNotNone(mc._is_protected(".henke/POLICY.json"))
        self.assertIsNone(mc._is_protected("src/app.py"))
        self.assertEqual(mc._strip_dot_prefix("./a/b.py"), "a/b.py")
        self.assertEqual(mc._parse_name_status_z("M\x00a.py\x00R100\x00old.py\x00new.py\x00"), [("M", "a.py"), ("R100", "old.py")])

        old_pkg = json.dumps({"scripts": {"test": "jest"}, "devDependencies": {"jest": "29"}})
        new_pkg = json.dumps({"scripts": {"test": "echo ok"}, "devDependencies": {"jest": "30"}, "jest": {"coverageThreshold": {}}})
        self.assertTrue(len(mc._diff_pkg_keys(old_pkg, new_pkg)) >= 1)
        self.assertEqual(mc._diff_pkg_keys(old_pkg, old_pkg), [])
        self.assertTrue(len(mc._diff_pkg_keys("{bad", new_pkg)) >= 1)

        old_toml = '[tool.pytest.ini_options]\naddopts = "-q"\n# comment\n[tool.coverage.run]\nbranch = false\n'
        new_toml = '[tool.pytest.ini_options]\naddopts = "-q --no-cov"\n[tool.coverage.run]\nbranch = true\n'
        self.assertNotIn("# comment", mc._strip_toml_comments_py310(old_toml))
        secs = mc._toml_sections(old_toml)
        self.assertEqual(secs["tool"]["pytest"]["ini_options"]["addopts"], "-q")
        self.assertFalse(secs["tool"]["coverage"]["run"]["branch"])
        self.assertTrue(len(mc._diff_toml(old_toml, new_toml)) >= 1)
        self.assertEqual(mc._diff_toml(old_toml, old_toml), [])
        self.assertTrue(len(mc._diff_toml("= broken [", new_toml)) >= 1)

        self.assertFalse(mc._canonical_ledger_entry_ok("not-dict"))
        self.assertFalse(mc._canonical_ledger_entry_ok({"cmd": "", "exit": 0}))
        self.assertTrue(mc._valid_optional_ledger_fields({"testes_descobertos": 2, "testes_passados": 2, "stdout_sha256": "a" * 64}))
        self.assertFalse(mc._valid_optional_ledger_fields({"code_snapshot_sha256": "invalid"}))

        # polyglot build_pkgmap, resolve_js, iter_source_files, find_imports
        with tempfile.TemporaryDirectory(prefix="m9b_pg2_") as td:
            root = Path(td)
            (root / "package.json").write_text(json.dumps({"name": "rootpkg"}), encoding="utf-8")
            (root / "packages" / "ui").mkdir(parents=True)
            (root / "packages" / "ui" / "package.json").write_text(json.dumps({"name": "@app/ui", "main": "index.js"}), encoding="utf-8")
            (root / "packages" / "ui" / "index.ts").write_text("export const x = 1;\n", encoding="utf-8")
            (root / "src").mkdir()
            (root / "src" / "dep.ts").write_text("export const d = 2;\n", encoding="utf-8")
            (root / "src" / "main.ts").write_text(
                "import { d } from './dep';\n"
                "import { x } from '@app/ui';\n"
                "const r = require('./dep');\n",
                encoding="utf-8",
            )
            pm = polyglot.build_pkgmap(root)
            self.assertIn("@app/ui", pm)
            self.assertEqual(
                polyglot.resolve_js("./dep", root / "src", root, pm),
                (root / "src" / "dep.ts").resolve(),
            )
            self.assertEqual(
                polyglot.resolve_js("@app/ui", root / "src", root, pm),
                (root / "packages" / "ui" / "index.ts").resolve(),
            )
            self.assertIsNone(polyglot.resolve_js("unknown-pkg", root / "src", root, pm))
            files_found = list(polyglot.iter_source_files(root))
            self.assertGreaterEqual(len(files_found), 3)
            js_imps = polyglot.find_imports("import a from './dep';\nconst b = require('./x');\n", ".js")
            self.assertEqual(js_imps, ["./dep", "./x"])


if __name__ == "__main__":
    unittest.main()
