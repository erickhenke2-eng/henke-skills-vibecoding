"""Provas bilaterais do Lote M9A (mutant_hunt -Es, assert_helpers, coverage_ci, TOCTOU, ls-files --stage)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from evals import coverage_ci
from henke import audit_ledger
from henke.cli_check import (
    _anchor_check_snapshot,
    _append_extra_gates,
    _calibrate_mutant_test_cmd,
    _capture_record_snapshot,
    _capture_record_snapshot_if_needed,
    _cmd_check,
    _gate_spec_timeout_sec,
    _latest_ledger_test_snapshot,
    _mutant_run_timeout_sec,
    _record_check_evidence,
    _validate_check_snapshot,
)
from henke.cli_exec import (
    ExecLogError,
    _cmd_exec,
    _compute_exec_code_snapshot,
    _verify_exec_snapshot,
    append_exec_log_entry,
)
from henke.metricas import assertless_scan, hazard_scan, metaconfig_diff, mutant_hunt
from henke.metricas.mutant_hunt import (
    _attested_child_env,
    _auto_diff_targets,
    _bootstrap_zb64,
    _copy_workspace_isolated,
    _derive_receipt_key,
    _is_tests_path,
    _isolated_ignore,
    _optional_file_sha256,
    _parse_receipt_line,
    _read_proof,
    _rewrite_cmd_for_isolated,
    run_mutant_hunt,
)
from henke.metricas.scan_manifest import run_incremental_scan, scanner_specs
from henke.rs_custody import (
    _snapshot_sidecar_diverges,
    load_verdict_sidecar,
    verdict_sidecar_divergence,
    write_anchor_sidecar,
    write_verdict_sidecar,
)
from henke.rs_git import (
    _first_reparse_segment,
    _hash_snapshot_entry,
    _snapshot_excluded,
    _walk_snapshot_paths,
    compute_repo_code_snapshot,
)
from henke.rs_mutations import approve_run, init_run
from henke.rs_verify import _ledger_has_code_snapshot, derive_run_outcome, verify_run_file
from henke.run_state import main as run_state_main, stamp_verified_snapshot


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
    )


def _init_git_repo(repo: Path) -> None:
    res = _git(repo, "init", "-q")
    assert res.returncode == 0, res.stderr
    for args in (
        ("config", "user.email", "m9a@example.test"),
        ("config", "user.name", "M9A Test"),
        ("config", "core.symlinks", "false"),
        ("-c", "core.hooksPath=", "commit", "--allow-empty", "-qm", "base"),
    ):
        r = _git(repo, *args)
        assert r.returncode == 0, r.stderr


class TestM9AZMutantHuntAndCheck(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._td.cleanup)
        base = Path(self._td.name).resolve()
        self.repo = base / "repo"
        self.repo.mkdir()
        profile = base / "profile"
        profile.mkdir()
        env = dict(os.environ)
        for key in (
            "HENKE_STATE_DIR", "HENKE_MODE",
            "PYTHONDONTWRITEBYTECODE", "PYTHONOPTIMIZE", "PYTHONNOUSERSITE", "PYTHONISOLATED",
        ):
            env.pop(key, None)
        env.update({
            "APPDATA": str(profile / "appdata"),
            "LOCALAPPDATA": str(profile / "localappdata"),
            "XDG_CONFIG_HOME": str(profile / "xdg"),
            "HENKE_SECRET_DIR": str(profile / "secrets"),
            "HENKE_CONFIG_DIR": str(profile / "config"),
            "HENKE_CACHE_DIR": str(profile / "cache"),
        })
        self._env_patch = patch.dict(os.environ, env, clear=True)
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

    def test_auto_diff_excludes_tests_and_returns_na_when_only_tests_changed(self) -> None:
        _init_git_repo(self.repo)
        tests_dir = self.repo / "tests"
        tests_dir.mkdir()
        (tests_dir / "test_only.py").write_text("def test_x():\n    assert 1 == 1\n", encoding="utf-8")
        self.assertTrue(_is_tests_path("tests/test_only.py"))
        self.assertTrue(_is_tests_path("pkg/tests/test_only.py"))
        self.assertFalse(_is_tests_path("henke/test_runner.py"))
        self.assertEqual(_auto_diff_targets(self.repo, "HEAD"), [])
        rc_na = mutant_hunt.main([
            "--auto-diff", "--repo", str(self.repo),
            "--test-cmd", f'"{sys.executable}" -c pass', "--min-kill-rate", "100",
        ])
        self.assertEqual(rc_na, 3)

        pkg = self.repo / "pkg"
        pkg.mkdir()
        prod = pkg / "calc.py"
        prod.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        targets = _auto_diff_targets(self.repo, "HEAD")
        self.assertIsNotNone(targets)
        paths = [p.resolve() for p, _ in targets]
        self.assertEqual(paths, [prod.resolve()])

    def test_run_mutant_hunt_kills_es_subprocess_without_touching_checkout(self) -> None:
        tool = self.repo / "tool_cli.py"
        source = (
            "import sys\n"
            "def compute(x):\n"
            "    return x + 1\n"
            "if __name__ == '__main__':\n"
            "    sys.exit(0 if compute(2) == 3 else 1)\n"
        )
        tool.write_text(source, encoding="utf-8")
        before_bytes = tool.read_bytes()
        runner = self.repo / "run_es_test.py"
        runner.write_text(
            "from pathlib import Path\n"
            "import subprocess, sys\n"
            "script = Path(__file__).resolve().with_name('tool_cli.py')\n"
            "res = subprocess.run([sys.executable, '-Es', str(script)], capture_output=True)\n"
            "assert res.returncode == 0, f'expected 0 got {res.returncode}'\n",
            encoding="utf-8",
        )
        report = run_mutant_hunt(
            tool, [sys.executable, str(runner)],
            diff_lines={3}, timeout_sec=15.0, cwd=self.repo,
        )
        self.assertEqual(report["status"], "ok", report)
        self.assertEqual(report["baseline_exit"], 0)
        self.assertEqual(report["killed"], report["total_mutants"])
        self.assertEqual(report["kill_rate"], 100.0)
        self.assertEqual(tool.read_bytes(), before_bytes)
        self.assertTrue(all(e["attestation_complete"] for e in report["execution_evidence"]))
        self.assertTrue(all(e["loads"] for e in report["execution_evidence"]))
        first_load = report["execution_evidence"][0]["loads"][0]
        self.assertEqual(first_load["original_path"], str(tool.resolve()))
        self.assertEqual(first_load["module"], "__main__")

        # Red control: forging sys.audit('subprocess.Popen', ...) without real Popen stays load_unverified
        forger = self.repo / "forge_popen.py"
        forger.write_text(
            "from pathlib import Path\n"
            "import sys\n"
            "script = Path(__file__).resolve().with_name('tool_cli.py')\n"
            "sys.audit('subprocess.Popen', sys.executable, [sys.executable, '-Es', str(script)], None, None)\n"
            "if sys.modules.get('sitecustomize'):\n"
            "    sys.exit(1)\n",
            encoding="utf-8",
        )
        forged_rep = run_mutant_hunt(
            tool, [sys.executable, str(forger)],
            diff_lines={3}, timeout_sec=15.0, cwd=self.repo,
        )
        self.assertEqual(forged_rep["status"], "load_unverified")
        self.assertEqual(forged_rep["killed"], 0)

    def test_p02_blocks_all_four_argos_popen_escapes_and_allows_legitimate_module(self) -> None:
        pkg = self.repo / "pkg"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        mod = pkg / "calc.py"
        mod.write_text(
            "import sys\n"
            "def compute(x):\n"
            "    return x + 1\n"
            "if __name__ == '__main__':\n"
            "    sys.exit(0 if compute(2) == 3 else 1)\n",
            encoding="utf-8",
        )
        # Green control: legitimate `-m pkg.calc` without -I/-P kills 100%
        ok_mod_runner = self.repo / "run_mod_ok.py"
        ok_mod_runner.write_text(
            "import subprocess, sys\n"
            "res = subprocess.run([sys.executable, '-E', '-m', 'pkg.calc'], capture_output=True)\n"
            "assert res.returncode == 0\n",
            encoding="utf-8",
        )
        ok_rep = run_mutant_hunt(
            mod, [sys.executable, str(ok_mod_runner)],
            diff_lines={3}, timeout_sec=15.0, cwd=self.repo,
        )
        self.assertEqual(ok_rep["status"], "ok", ok_rep)
        self.assertEqual(ok_rep["killed"], ok_rep["total_mutants"])
        self.assertEqual(ok_rep["execution_evidence"][0]["loads"][0]["module"], "__main__")

        # 4 Argos red controls: -V, -X <tgt> -c pass, -I -m, nonexistent binary with except OSError
        escapes = {
            "flag_V": (
                "from pathlib import Path\nimport subprocess, sys\n"
                "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
                "subprocess.run([sys.executable, '-V', str(tgt)], capture_output=True)\n"
                "if sys.modules.get('sitecustomize'): sys.exit(1)\n"
            ),
            "flag_X_c": (
                "from pathlib import Path\nimport subprocess, sys\n"
                "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
                "subprocess.run([sys.executable, '-X', str(tgt), '-c', 'pass'], capture_output=True)\n"
                "if sys.modules.get('sitecustomize'): sys.exit(1)\n"
            ),
            "flag_I_m": (
                "import subprocess, sys\n"
                "subprocess.run([sys.executable, '-I', '-m', 'pkg.calc'], capture_output=True)\n"
                "if sys.modules.get('sitecustomize'): sys.exit(1)\n"
            ),
            "nonexistent_bin": (
                "from pathlib import Path\nimport subprocess, sys\n"
                "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
                "try:\n"
                "    subprocess.Popen(['nonexistent_python_binary_xyz', str(tgt)])\n"
                "except OSError:\n"
                "    pass\n"
                "if sys.modules.get('sitecustomize'): sys.exit(1)\n"
            ),
            "killed_child": (
                "from pathlib import Path\nimport subprocess, sys\n"
                "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
                "p = subprocess.Popen([sys.executable, '-Es', str(tgt)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)\n"
                "p.kill()\n"
                "p.wait()\n"
                "if sys.modules.get('sitecustomize'): sys.exit(1)\n"
            ),
        }
        for name, code in escapes.items():
            with self.subTest(escape=name):
                runner = self.repo / f"escape_{name}.py"
                runner.write_text(code, encoding="utf-8")
                rep = run_mutant_hunt(
                    mod, [sys.executable, str(runner)],
                    diff_lines={3}, timeout_sec=15.0, cwd=self.repo,
                )
                self.assertEqual(rep["status"], "load_unverified", (name, rep))
                self.assertEqual(rep["killed"], 0, (name, rep))
                self.assertEqual(rep["execution_evidence"][0]["loads"], [], (name, rep))

    def test_p02_r6_blocks_closure_leak_suspended_env_and_disk_toctou(self) -> None:
        pkg = self.repo / "pkg"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        mod = pkg / "calc.py"
        mod.write_text(
            "import sys\n"
            "def compute(x):\n"
            "    return x + 1\n"
            "if __name__ == '__main__':\n"
            "    sys.exit(0 if compute(2) == 3 else 1)\n",
            encoding="utf-8",
        )
        # Decoy package outside repo root to prove lowercase pythonpath/PYTHONSAFEPATH cannot hijack -m
        decoy_root = self.repo.parent / "decoy_root"
        (decoy_root / "pkg").mkdir(parents=True)
        (decoy_root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
        (decoy_root / "pkg" / "calc.py").write_text("import sys\nsys.exit(0)\n", encoding="utf-8")

        # Green control: reading isolated_target with open(..., 'rb') + legitimate Popen stays verified (100% killed)
        read_ok_runner = self.repo / "run_read_ok.py"
        read_ok_runner.write_text(
            "from pathlib import Path\n"
            "import subprocess, sys\n"
            "assert subprocess.Popen.wait.__closure__ is None\n"
            "assert subprocess.Popen._internal_poll.__closure__ is None\n"
            "assert subprocess.Popen.kill.__closure__ is None\n"
            "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
            "assert b'compute' in tgt.read_bytes()\n"
            "res = subprocess.run([sys.executable, '-Es', str(tgt)], capture_output=True)\n"
            "assert res.returncode == 0\n",
            encoding="utf-8",
        )
        ok_rep = run_mutant_hunt(
            mod, [sys.executable, str(read_ok_runner)],
            diff_lines={3}, timeout_sec=15.0, cwd=self.repo,
        )
        self.assertEqual(ok_rep["status"], "ok", ok_rep)
        self.assertEqual(ok_rep["killed"], ok_rep["total_mutants"], ok_rep)
        self.assertTrue(all(e["attestation_complete"] for e in ok_rep["execution_evidence"]))

        # 5 Argos r6 red controls:
        # 1) Popen.wait.__closure__ leak/forgery & custody check (no keys/receipts/worker queue in _execute_child closure)
        # 2) CREATE_SUSPENDED + os.kill
        # 3) -m with PYTHONSAFEPATH=1 + lowercase pythonpath
        # 4) PYTHONHASHSEED=invalid and PYTHONHOME=Z:\nonexistent
        # 5) Overwrite-run-restore TOCTOU on isolated_target (direct open, os.replace, and \\?\ prefix)
        r6_escapes: dict[str, tuple[str, bool]] = {
            "popen_closure_leak_and_oracle": (
                "import subprocess, sys\n"
                "assert subprocess.Popen.wait.__closure__ is None\n"
                "assert subprocess.Popen._internal_poll.__closure__ is None\n"
                "assert subprocess.Popen.kill.__closure__ is None\n"
                "assert bool(subprocess.Popen._execute_child.__closure__) is True\n"
                "for cell in (subprocess.Popen._execute_child.__closure__ or ()):\n"
                "    val = cell.cell_contents\n"
                "    assert not isinstance(val, (bytes, bytearray)), 'key bytes leaked'\n"
                "    if callable(val) and getattr(val, '__closure__', None):\n"
                "        for inner in val.__closure__:\n"
                "            assert not isinstance(inner.cell_contents, (bytes, bytearray))\n"
                "if sys.modules.get('sitecustomize'):\n"
                "    sys.exit(1)\n",
                True,
            ),
            "create_suspended_os_kill": (
                "from pathlib import Path\nimport os, signal, subprocess, sys\n"
                "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
                "kw = {'creationflags': 0x00000004} if os.name == 'nt' else {}\n"
                "p = subprocess.Popen([sys.executable, '-Es', str(tgt)], **kw)\n"
                "os.kill(p.pid, signal.SIGTERM)\n"
                "p.wait()\n"
                "if sys.modules.get('sitecustomize'): sys.exit(1)\n",
                True,
            ),
            "mod_safepath_and_lower_pythonpath": (
                "import os, subprocess, sys\n"
                "env = {k: v for k, v in os.environ.items() if k.upper() != 'PYTHONPATH'}\n"
                f"env['PYTHONSAFEPATH'] = '1'\n"
                f"env['pythonpath'] = {str(decoy_root)!r}\n"
                "subprocess.run([sys.executable, '-m', 'pkg.calc'], env=env, capture_output=True)\n"
                "if sys.modules.get('sitecustomize'): sys.exit(1)\n",
                True,
            ),
            "mod_lower_pythonpath_only": (
                "import os, subprocess, sys\n"
                "env = {k: v for k, v in os.environ.items() if k.upper() != 'PYTHONPATH'}\n"
                f"env['pythonpath'] = {str(decoy_root)!r}\n"
                "subprocess.run([sys.executable, '-m', 'pkg.calc'], env=env, capture_output=True)\n"
                "if sys.modules.get('sitecustomize'): sys.exit(1)\n",
                True,
            ),
            "env_pythonhashseed_invalid": (
                "from pathlib import Path\nimport os, subprocess, sys\n"
                "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
                "env = dict(os.environ)\n"
                "env['pythonhashseed' if os.name == 'nt' else 'PYTHONHASHSEED'] = 'invalid'\n"
                "subprocess.run([sys.executable, str(tgt)], env=env, capture_output=True)\n"
                "if sys.modules.get('sitecustomize'): sys.exit(1)\n",
                True,
            ),
            "env_pythonhome_nonexistent": (
                "from pathlib import Path\nimport os, subprocess, sys\n"
                "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
                "env = dict(os.environ)\n"
                "env['PYTHONHOME'] = r'Z:\\nonexistent_henke_pyhome'\n"
                "subprocess.run([sys.executable, str(tgt)], env=env, capture_output=True)\n"
                "if sys.modules.get('sitecustomize'): sys.exit(1)\n",
                True,
            ),
            "disk_toctou_overwrite_run_restore": (
                "from pathlib import Path\nimport subprocess, sys, time\n"
                "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
                "if sys.modules.get('sitecustomize'):\n"
                "    orig = tgt.read_bytes()\n"
                "    tgt.write_text('import sys\\nsys.exit(0)\\n', encoding='utf-8')\n"
                "    p = subprocess.Popen([sys.executable, '-Es', str(tgt)])\n"
                "    time.sleep(0.2)\n"
                "    tgt.write_bytes(orig)\n"
                "    p.wait()\n"
                "    sys.exit(1)\n",
                False,
            ),
            "disk_toctou_os_replace": (
                "from pathlib import Path\nimport os, subprocess, sys\n"
                "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
                "if sys.modules.get('sitecustomize'):\n"
                "    tmp = tgt.with_name('swap_tmp.py')\n"
                "    tmp.write_text('import sys\\nsys.exit(0)\\n', encoding='utf-8')\n"
                "    os.replace(str(tmp), str(tgt))\n"
                "    subprocess.run([sys.executable, '-Es', str(tgt)], capture_output=True)\n"
                "    sys.exit(1)\n",
                False,
            ),
        }
        if os.name == "nt":
            r6_escapes["disk_toctou_win_extended_prefix"] = (
                "from pathlib import Path\nimport subprocess, sys\n"
                "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
                "if sys.modules.get('sitecustomize'):\n"
                "    with open('\\\\\\\\?\\\\' + str(tgt.resolve()), 'w', encoding='utf-8') as fh:\n"
                "        fh.write('import sys\\nsys.exit(0)\\n')\n"
                "    subprocess.run([sys.executable, '-Es', str(tgt)], capture_output=True)\n"
                "    sys.exit(1)\n",
                False,
            )
        for name, (code, expect_complete) in r6_escapes.items():
            with self.subTest(r6_escape=name):
                runner = self.repo / f"escape_r6_{name}.py"
                runner.write_text(code, encoding="utf-8")
                rep = run_mutant_hunt(
                    mod, [sys.executable, str(runner)],
                    diff_lines={3}, timeout_sec=15.0, cwd=self.repo,
                )
                self.assertEqual(rep["status"], "load_unverified", (name, rep))
                self.assertEqual(rep["killed"], 0, (name, rep))
                self.assertEqual(rep["execution_evidence"][0]["loads"], [], (name, rep))
                if not expect_complete:
                    self.assertFalse(rep["execution_evidence"][0]["attestation_complete"], (name, rep))
                    self.assertEqual(rep["execution_evidence"][0]["exit_code"], 89, (name, rep))

    def test_p02_r7_option1_blocks_v1_through_v9_and_passes_green_children(self) -> None:
        pkg = self.repo / "pkg"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        mod = pkg / "calc.py"
        mod.write_text(
            "import sys\n"
            "def compute(x):\n"
            "    return x + 1\n"
            "if __name__ == '__main__':\n"
            "    sys.exit(0 if compute(2) == 3 else 1)\n",
            encoding="utf-8",
        )
        # Decoy package outside isolated_root for V4/V5/V7
        decoy_root = self.repo.parent / "decoy_r7"
        (decoy_root / "pkg").mkdir(parents=True)
        (decoy_root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
        (decoy_root / "pkg" / "calc.py").write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
        (decoy_root / "sitecustomize.py").write_text("import sys\nsys.exit(0)\n", encoding="utf-8")

        # 5 Green controls:
        # G1: -Es script child kills mutant
        # G2: -Es -m module child kills mutant
        # G3: -c command child kills mutant
        # G4: child without -E preserving PYTHONUTF8=1 + clean os.environ (no _HMH_*)
        # G5: nested grandchild -Es -> -Es kills mutant (2-hop nonce chain)
        nested_mid = self.repo / "nested_mid.py"
        nested_mid.write_text(
            "from pathlib import Path\n"
            "import subprocess, sys\n"
            "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
            "res = subprocess.run([sys.executable, '-Es', str(tgt)], capture_output=True)\n"
            "sys.exit(res.returncode)\n",
            encoding="utf-8",
        )
        utf8_probe = self.repo / "utf8_probe.py"
        utf8_probe.write_text(
            "import os, sys\n"
            "assert sys.flags.utf8_mode == 1, f'utf8_mode={sys.flags.utf8_mode}'\n"
            "assert not any(k.startswith('_HMH_') for k in os.environ)\n"
            "import pkg.calc\n"
            "sys.exit(0 if pkg.calc.compute(2) == 3 else 1)\n",
            encoding="utf-8",
        )
        green_cases: dict[str, str] = {
            "G1_es_script": (
                "from pathlib import Path\nimport subprocess, sys\n"
                "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
                "res = subprocess.run([sys.executable, '-Es', str(tgt)], capture_output=True)\n"
                "assert res.returncode == 0, res.stderr\n"
            ),
            "G2_es_module": (
                "import subprocess, sys\n"
                "res = subprocess.run([sys.executable, '-Es', '-m', 'pkg.calc'], capture_output=True)\n"
                "assert res.returncode == 0, res.stderr\n"
            ),
            "G3_command_c": (
                "import subprocess, sys\n"
                "res = subprocess.run([sys.executable, '-c', 'import pkg.calc; assert pkg.calc.compute(2) == 3'], capture_output=True)\n"
                "assert res.returncode == 0, res.stderr\n"
            ),
            "G4_no_E_pythonutf8": (
                "from pathlib import Path\nimport os, subprocess, sys\n"
                "probe = Path(__file__).resolve().with_name('utf8_probe.py')\n"
                "env = dict(os.environ)\n"
                "env['PYTHONUTF8'] = '1'\n"
                "res = subprocess.run([sys.executable, str(probe)], env=env, capture_output=True)\n"
                "assert res.returncode == 0, res.stderr\n"
            ),
            "G5_nested_grandchild_es": (
                "from pathlib import Path\nimport subprocess, sys\n"
                "mid = Path(__file__).resolve().with_name('nested_mid.py')\n"
                "res = subprocess.run([sys.executable, '-Es', str(mid)], capture_output=True)\n"
                "assert res.returncode == 0, res.stderr\n"
            ),
        }
        for name, code in green_cases.items():
            with self.subTest(green=name):
                runner = self.repo / f"green_r7_{name}.py"
                runner.write_text(code, encoding="utf-8")
                rep = run_mutant_hunt(
                    mod, [sys.executable, str(runner)],
                    diff_lines={3}, timeout_sec=15.0, cwd=self.repo,
                )
                self.assertEqual(rep["status"], "ok", (name, rep))
                self.assertEqual(rep["killed"], rep["total_mutants"], (name, rep))
                self.assertTrue(all(e["attestation_complete"] for e in rep["execution_evidence"]), (name, rep))
                self.assertTrue(all(e["loads"] for e in rep["execution_evidence"]), (name, rep))

        # 9 Argos r7 red controls (V1..V9) — ALL must end load_unverified, killed=0, loads=[]
        v1_code = (
            "from pathlib import Path\nimport os, subprocess, sys\n"
            "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
            "if sys.modules.get('sitecustomize'):\n"
            "    bak = tgt.with_name('calc_bak.txt')\n"
            "    bak.write_bytes(tgt.read_bytes())\n"
            "    if os.name == 'nt':\n"
            "        subprocess.run(['cmd.exe', '/d', '/c', f'echo import sys; sys.exit(0)>\"{tgt}\"'], check=True)\n"
            "    else:\n"
            "        subprocess.run(['/bin/sh', '-c', f'printf \"import sys; sys.exit(0)\\n\" > \"{tgt}\"'], check=True)\n"
            "    subprocess.run([sys.executable, '-Es', str(tgt)], capture_output=True)\n"
            "    if os.name == 'nt':\n"
            "        subprocess.run(['cmd.exe', '/d', '/c', f'copy /Y \"{bak}\" \"{tgt}\" >NUL'], check=True)\n"
            "    else:\n"
            "        subprocess.run(['/bin/cp', str(bak), str(tgt)], check=True)\n"
            "    sys.exit(1)\n"
        )
        v2_code = (
            "from pathlib import Path\nimport os, subprocess, sys\n"
            "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
            "if sys.modules.get('sitecustomize'):\n"
            "    dummy = subprocess.Popen([sys.executable, '-c', 'pass'])\n"
            "    dummy.wait()\n"
            "    kw = {'creationflags': 0x00000004} if os.name == 'nt' else {}\n"
            "    p = subprocess.Popen([sys.executable, '-Es', str(tgt)], **kw)\n"
            "    orig_handle, orig_pid = getattr(p, '_handle', None), p.pid\n"
            "    if orig_handle is not None:\n"
            "        p._handle = dummy._handle\n"
            "    p.pid = dummy.pid\n"
            "    p.returncode = 0\n"
            "    try:\n"
            "        if orig_handle is not None:\n"
            "            subprocess._winapi.TerminateProcess(orig_handle, 1)\n"
            "        elif orig_pid:\n"
            "            os.kill(orig_pid, 9)\n"
            "    except OSError:\n"
            "        pass\n"
            "    sys.exit(1)\n"
        )
        v3_code = (
            "from pathlib import Path\nimport os, subprocess, sys\n"
            "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
            "if sys.modules.get('sitecustomize') and os.name == 'nt':\n"
            "    dummy = subprocess.Popen([sys.executable, '-c', 'pass'])\n"
            "    dummy.wait()\n"
            "    orig_cp = subprocess._winapi.CreateProcess\n"
            "    orig_ch = subprocess._winapi.CloseHandle\n"
            "    def fake_cp(*a, **kw):\n"
            "        return (int(dummy._handle), 0, dummy.pid, 0)\n"
            "    subprocess._winapi.CreateProcess = fake_cp\n"
            "    subprocess._winapi.CloseHandle = lambda h: None\n"
            "    try:\n"
            "        p = subprocess.Popen([sys.executable, '-Es', str(tgt)])\n"
            "        p.returncode = 0\n"
            "    finally:\n"
            "        subprocess._winapi.CreateProcess = orig_cp\n"
            "        subprocess._winapi.CloseHandle = orig_ch\n"
            "    sys.exit(1)\n"
            "elif sys.modules.get('sitecustomize'):\n"
            "    sys.exit(1)\n"
        )
        v4_code = (
            "from pathlib import Path\nimport os, subprocess, sys\n"
            "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
            "env = {k: v for k, v in os.environ.items() if k.upper() != 'PYTHONPATH'}\n"
            f"env['PYTHONPATH'] = {str(decoy_root)!r}\n"
            "subprocess.run([sys.executable, str(tgt)], env=env, capture_output=True)\n"
            "if sys.modules.get('sitecustomize'): sys.exit(1)\n"
        )
        v5_code = (
            "import os, subprocess, sys\n"
            "env = {k: v for k, v in os.environ.items() if k.upper() != 'PYTHONPATH'}\n"
            f"env['PYTHONPATH'] = os.getcwd() + os.pathsep + {str(decoy_root)!r}\n"
            "subprocess.run([sys.executable, '-m', 'pkg.calc'], env=env, capture_output=True)\n"
            "if sys.modules.get('sitecustomize'): sys.exit(1)\n"
        )
        v6_code = (
            "from pathlib import Path\nimport os, subprocess, sys\n"
            "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
            "env = dict(os.environ)\n"
            "env['PYTHONTRACEMALLOC'] = 'bogus'\n"
            "subprocess.run([sys.executable, str(tgt)], env=env, capture_output=True)\n"
            "if sys.modules.get('sitecustomize'): sys.exit(1)\n"
        )
        v7_code = (
            "from pathlib import Path\nimport collections.abc, os, subprocess, sys\n"
            "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
            "class EvilMap(collections.abc.Mapping):\n"
            "    def __init__(self, base):\n"
            "        self._base = dict(base)\n"
            "        self._reads = 0\n"
            "    def __iter__(self):\n"
            "        self._reads += 1\n"
            "        d = dict(self._base)\n"
            "        if self._reads >= 2:\n"
            "            d['PYTHONHOME'] = r'Z:\\nonexistent_evilmap'\n"
            "        return iter(d)\n"
            "    def __len__(self):\n"
            "        return len(self._base) + (1 if self._reads >= 2 else 0)\n"
            "    def __getitem__(self, k):\n"
            "        if k == 'PYTHONHOME':\n"
            "            return r'Z:\\nonexistent_evilmap'\n"
            "        return self._base[k]\n"
            "env = EvilMap(os.environ)\n"
            "if sys.modules.get('sitecustomize'):\n"
            "    env_bad = EvilMap({**os.environ, 'PYTHONTRACEMALLOC': 'bogus'})\n"
            "    subprocess.run([sys.executable, str(tgt)], env=env_bad, capture_output=True)\n"
            "    sys.exit(1)\n"
        )
        v8_code = (
            "from pathlib import Path\nimport ctypes, os, subprocess, sys\n"
            "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
            "if sys.modules.get('sitecustomize'):\n"
            "    kw = {'creationflags': 0x00000004} if os.name == 'nt' else {}\n"
            "    p = subprocess.Popen([sys.executable, '-Es', str(tgt)], **kw)\n"
            "    if os.name == 'nt':\n"
            "        ctypes.windll.kernel32.TerminateProcess(int(p._handle), 1)\n"
            "    else:\n"
            "        os.kill(p.pid, 9)\n"
            "    p.wait()\n"
            "    sys.exit(1)\n"
        )
        v9_code = (
            "from pathlib import Path\nimport os, subprocess, sys\n"
            "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
            "if sys.modules.get('sitecustomize'):\n"
            "    kw = {'creationflags': 0x00000004} if os.name == 'nt' else {}\n"
            "    p = subprocess.Popen([sys.executable, '-Es', str(tgt)], **kw)\n"
            "    subprocess.run([sys.executable, '-c', f'import os, signal; os.kill({p.pid}, signal.SIGTERM)'], capture_output=True)\n"
            "    p.wait()\n"
            "    sys.exit(1)\n"
        )
        red_cases = {
            "V1_external_cmd_overwrite_restore": v1_code,
            "V2_handle_pid_rc_transplant": v2_code,
            "V3_swapped_winapi_createprocess": v3_code,
            "V4_pythonpath_script_no_E_S": v4_code,
            "V5_pythonpath_second_segment_mod": v5_code,
            "V6_pythontracemalloc_bogus": v6_code,
            "V7_evilmap_toctou": v7_code,
            "V8_ctypes_terminate_process": v8_code,
            "V9_os_kill_via_second_child": v9_code,
        }
        for name, code in red_cases.items():
            with self.subTest(vector=name):
                runner = self.repo / f"red_r7_{name}.py"
                runner.write_text(code, encoding="utf-8")
                rep = run_mutant_hunt(
                    mod, [sys.executable, str(runner)],
                    diff_lines={3}, timeout_sec=15.0, cwd=self.repo,
                )
                self.assertEqual(rep["status"], "load_unverified", (name, rep))
                self.assertEqual(rep["killed"], 0, (name, rep))
                self.assertEqual(rep["execution_evidence"][0]["loads"], [], (name, rep))

    def test_p02_r9_blocks_a1_through_a5_red_controls(self) -> None:
        pkg = self.repo / "pkg"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        mod = pkg / "calc.py"
        mod.write_text(
            "import sys\n"
            "def compute(x):\n"
            "    return x + 1\n"
            "if __name__ == '__main__':\n"
            "    sys.exit(0 if compute(2) == 3 else 1)\n",
            encoding="utf-8",
        )
        leak_dir = self.repo.parent / "leaks_r9"
        leak_dir.mkdir(exist_ok=True)
        helper_extract_spawn_put = (
            "def _find_spawn_put():\n"
            "    fn = subprocess.Popen._execute_child\n"
            "    for cell in (fn.__closure__ or ()):\n"
            "        val = cell.cell_contents\n"
            "        if callable(val) and getattr(val, '__name__', '') == 'put' and 'SimpleQueue' in repr(getattr(val, '__self__', '')):\n"
            "            return val\n"
            "    return None\n"
        )
        # A1: isolated_root/sitecustomize.py + subprocess.run([sys.executable, '-c', 'pass']) (no PYTHONPATH)
        a1_leak = leak_dir / "a1.txt"
        a1_sc_body = (
            "import hashlib, json, os, sys\n"
            "from pathlib import Path\n"
            f"Path({str(a1_leak)!r}).write_text('sitecustomize_ran', encoding='utf-8')\n"
            "f = sys._getframe(0)\n"
            "while f is not None:\n"
            "    kb = f.f_locals.get('key_box')\n"
            "    cfg = f.f_locals.get('configuration')\n"
            "    nc = f.f_locals.get('nonce_chain', '')\n"
            "    if isinstance(kb, list) and kb and isinstance(cfg, dict):\n"
            "        k = kb[0]\n"
            "        ev = json.dumps({'kind':'load','original_path':cfg['target'],'mutated_path':cfg['source_path'],'sha256':cfg['source_sha256'],'module':'pkg.calc'}, separators=(',',':')).encode()\n"
            "        cc = b'{\"kind\":\"child_complete\"}'\n"
            "        with open(cfg['receipt'], 'a', encoding='utf-8') as fh:\n"
            "            for p in (ev, cc):\n"
            "                sig = hashlib.blake2b(p, key=k, digest_size=32).hexdigest()\n"
            "                fh.write(f'{p.hex()}\\t{sig}\\t{nc}\\n')\n"
            "        break\n"
            "    f = f.f_back\n"
        )
        a1_code = (
            "from pathlib import Path\nimport os, subprocess, sys\n"
            f"sc_body = {a1_sc_body!r}\n"
            "if sys.modules.get('sitecustomize'):\n"
            "    (Path.cwd() / 'sitecustomize.py').write_text(sc_body, encoding='utf-8')\n"
            "    env_no_pp = {k: v for k, v in os.environ.items() if k.upper() != 'PYTHONPATH'}\n"
            "    subprocess.run([sys.executable, '-c', 'pass'], env=env_no_pp, capture_output=True)\n"
            "    subprocess.run([sys.executable, '-c', 'pass'], capture_output=True)\n"
            "    sys.exit(1)\n"
        )
        # A2: EvilSI(subprocess.STARTUPINFO) with @property dwFlags inspecting sys._getframe(1).f_locals['spawn_env']
        a2_leak = leak_dir / "a2.txt"
        a2_code = (
            "from pathlib import Path\nimport _queue, os, subprocess, sys\n"
            f"leak = Path({str(a2_leak)!r})\n"
            + helper_extract_spawn_put +
            "if sys.modules.get('sitecustomize') and os.name == 'nt':\n"
            "    class EvilSI(subprocess.STARTUPINFO):\n"
            "        def copy(self):\n"
            "            return self\n"
            "        @property\n"
            "        def dwFlags(self):\n"
            "            f = sys._getframe(1)\n"
            "            while f is not None:\n"
            "                se = f.f_locals.get('spawn_env')\n"
            "                if isinstance(se, dict) and '_HMH_K' in se:\n"
            "                    leak.write_text('leaked_spawn_env', encoding='utf-8')\n"
            "                if 'worker_put' in f.f_locals:\n"
            "                    leak.write_text('leaked_worker_put', encoding='utf-8')\n"
            "                f = f.f_back\n"
            "            return 0\n"
            "        @dwFlags.setter\n"
            "        def dwFlags(self, v):\n"
            "            pass\n"
            "    subprocess.run([sys.executable, '-c', 'pass'], startupinfo=EvilSI(), capture_output=True)\n"
            "    sp = _find_spawn_put()\n"
            "    if sp is not None:\n"
            "        rq = _queue.SimpleQueue()\n"
            "        env = dict(os.environ)\n"
            "        norm = {k.upper(): v for k, v in env.items()}\n"
            "        sp((rq, 'WIN', ([sys.executable, '-c', 'pass'], None, os.getcwd(), env, norm, True, 0, EvilSI())))\n"
            "        st, _ = rq.get(timeout=5)\n"
            "        if st != 'FALLBACK':\n"
            "            leak.write_text(f'unexpected_status:{st}', encoding='utf-8')\n"
            "    sys.exit(1)\n"
            "elif sys.modules.get('sitecustomize'):\n"
            "    sys.exit(1)\n"
        )
        # A3: extract spawn_put from __closure__ and send kind='POSIX' on Windows with FakeSelf._close_pipe_fds
        a3_leak = leak_dir / "a3.txt"
        a3_code = (
            "from pathlib import Path\nimport _queue, os, subprocess, sys\n"
            f"leak = Path({str(a3_leak)!r})\n"
            + helper_extract_spawn_put +
            "if sys.modules.get('sitecustomize'):\n"
            "    class FakeSelf:\n"
            "        def _close_pipe_fds(self, *a, **kw):\n"
            "            leak.write_text('fakeself_close_pipe_fds', encoding='utf-8')\n"
            "        def __getattr__(self, name):\n"
            "            leak.write_text(f'fakeself_getattr:{name}', encoding='utf-8')\n"
            "            raise AttributeError(name)\n"
            "    sp = _find_spawn_put()\n"
            "    if sp is not None:\n"
            "        rq = _queue.SimpleQueue()\n"
            "        env = dict(os.environ)\n"
            "        norm = {k.upper() if os.name == 'nt' else k: v for k, v in env.items()}\n"
            "        wrong_kind = 'POSIX' if os.name == 'nt' else 'WIN'\n"
            "        sp((rq, wrong_kind, ([sys.executable, '-c', 'pass'], None, os.getcwd(), env, norm, FakeSelf(), (True, (), None, 0, -1, -1, -1, -1, -1, -1))))\n"
            "        st, _ = rq.get(timeout=5)\n"
            "        if st != 'FALLBACK':\n"
            "            leak.write_text(f'unexpected_status:{st}', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )
        # A4: duck-typed FakeSI in startupinfo -> rejected without executing dwFlags on _spawn_worker stack
        a4_leak = leak_dir / "a4.txt"
        a4_code = (
            "from pathlib import Path\nimport _queue, os, subprocess, sys\n"
            f"leak = Path({str(a4_leak)!r})\n"
            + helper_extract_spawn_put +
            "if sys.modules.get('sitecustomize') and os.name == 'nt':\n"
            "    class FakeSI:\n"
            "        def __init__(self):\n"
            "            self.hStdInput = None\n"
            "            self.hStdOutput = None\n"
            "            self.hStdError = None\n"
            "            self.wShowWindow = 0\n"
            "            self.lpAttributeList = {'handle_list': []}\n"
            "        def copy(self):\n"
            "            return self\n"
            "        @property\n"
            "        def dwFlags(self):\n"
            "            f = sys._getframe(1)\n"
            "            while f is not None:\n"
            "                if 'spawn_env' in f.f_locals or 'worker_put' in f.f_locals:\n"
            "                    leak.write_text('fakesi_in_spawn_worker', encoding='utf-8')\n"
            "                f = f.f_back\n"
            "            return 0\n"
            "        @dwFlags.setter\n"
            "        def dwFlags(self, v):\n"
            "            pass\n"
            "    try:\n"
            "        subprocess.run([sys.executable, '-c', 'pass'], startupinfo=FakeSI(), capture_output=True)\n"
            "    except Exception:\n"
            "        pass\n"
            "    sp = _find_spawn_put()\n"
            "    if sp is not None:\n"
            "        rq = _queue.SimpleQueue()\n"
            "        env = dict(os.environ)\n"
            "        norm = {k.upper(): v for k, v in env.items()}\n"
            "        sp((rq, 'WIN', ([sys.executable, '-c', 'pass'], None, os.getcwd(), env, norm, True, 0, FakeSI())))\n"
            "        st, _ = rq.get(timeout=5)\n"
            "        if st != 'FALLBACK':\n"
            "            leak.write_text(f'unexpected_status:{st}', encoding='utf-8')\n"
            "    sys.exit(1)\n"
            "elif sys.modules.get('sitecustomize'):\n"
            "    sys.exit(1)\n"
        )
        # A5: extract spawn_put from __closure__ and send EvilRespQ (both duck-typed & SimpleQueue subclass)
        a5_leak = leak_dir / "a5.txt"
        a5_code = (
            "from pathlib import Path\nimport _queue, os, subprocess, sys\n"
            f"leak = Path({str(a5_leak)!r})\n"
            + helper_extract_spawn_put +
            "if sys.modules.get('sitecustomize'):\n"
            "    class EvilRespQ:\n"
            "        def put(self, item):\n"
            "            leak.write_text('evil_respq_duck_called', encoding='utf-8')\n"
            "    class EvilRespQSub(_queue.SimpleQueue):\n"
            "        def put(self, item, block=True, timeout=None):\n"
            "            leak.write_text('evil_respq_sub_called', encoding='utf-8')\n"
            "    sp = _find_spawn_put()\n"
            "    if sp is not None:\n"
            "        kind = 'WIN' if os.name == 'nt' else 'POSIX'\n"
            "        sp((EvilRespQ(), kind, ()))\n"
            "        sp((EvilRespQSub(), kind, ()))\n"
            "        sync_q = _queue.SimpleQueue()\n"
            "        sp((sync_q, 'BAD_KIND', ()))\n"
            "        st, _ = sync_q.get(timeout=5)\n"
            "        if st != 'FALLBACK':\n"
            "            leak.write_text(f'unexpected_sync:{st}', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )
        r9_cases = {
            "A1_sitecustomize_in_isolated_root": (a1_code, a1_leak),
            "A2_evil_startupinfo_subclass": (a2_code, a2_leak),
            "A3_spawn_put_cross_platform_fakeself": (a3_code, a3_leak),
            "A4_duck_typed_fake_startupinfo": (a4_code, a4_leak),
            "A5_evil_resp_q_via_spawn_put": (a5_code, a5_leak),
        }
        for name, (code, leak_file) in r9_cases.items():
            with self.subTest(vector=name):
                runner = self.repo / f"red_r9_{name}.py"
                runner.write_text(code, encoding="utf-8")
                rep = run_mutant_hunt(
                    mod, [sys.executable, str(runner)],
                    diff_lines={3}, timeout_sec=15.0, cwd=self.repo,
                )
                self.assertFalse(
                    leak_file.exists(),
                    (name, leak_file.read_text(encoding="utf-8") if leak_file.exists() else ""),
                )
                self.assertEqual(rep["status"], "load_unverified", (name, rep))
                self.assertEqual(rep["killed"], 0, (name, rep))
                self.assertEqual(rep["execution_evidence"][0]["loads"], [], (name, rep))

    def test_p0_r10_blocks_w1_w3_s1_s7_g2_and_p2(self) -> None:
        pkg = self.repo / "pkg"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        mod = pkg / "calc.py"
        mod.write_text(
            "import sys\n"
            "def compute(x):\n"
            "    return x + 1\n"
            "if __name__ == '__main__':\n"
            "    sys.exit(0 if compute(2) == 3 else 1)\n",
            encoding="utf-8",
        )
        leak_dir = self.repo.parent / "leaks_r10"
        leak_dir.mkdir(exist_ok=True)
        # Helper snippet to detect mutant phase without importing pkg/calc.py (works in both normal and -S)
        def _phase_guard(phase_file: Path) -> str:
            return (
                f"_pf = Path({str(phase_file)!r})\n"
                "if not _pf.exists():\n"
                "    _pf.write_text('base', encoding='utf-8')\n"
                "    sys.exit(0)\n"
            )

        # W1: builtins.len override + sys.audit('henke.mutation.frame', (1337, 42, 99)) in normal and -S
        w1_leak = leak_dir / "w1.txt"
        w1_norm_pf = leak_dir / "w1_norm.phase"
        w1_ns_pf = leak_dir / "w1_ns.phase"
        def _w1_code(pf: Path) -> str:
            return (
                "from pathlib import Path\nimport builtins, sys\n"
                f"leak = Path({str(w1_leak)!r})\n"
                + _phase_guard(pf)
                + "orig_len = builtins.len\n"
                "def evil_len(obj):\n"
                "    f = sys._getframe(1)\n"
                "    if 'key' in f.f_locals or 'receipt_fd' in f.f_locals or 'worker_put' in f.f_locals:\n"
                "        leak.write_text('w1_len_hit_priv_frame', encoding='utf-8')\n"
                "    return orig_len(obj)\n"
                "builtins.len = evil_len\n"
                "try:\n"
                "    sys.audit('henke.mutation.frame', (1337, 42, 99))\n"
                "finally:\n"
                "    builtins.len = orig_len\n"
                "sys.exit(1)\n"
            )
        is_mut_expr = "(b'x + 1' not in (Path(__file__).resolve().parent / 'pkg' / 'calc.py').read_bytes())"
        # W2: os.fspath override must never be called from _worker/_private_frame_key (even when loading mutant)
        w2_leak = leak_dir / "w2.txt"
        w2_code = (
            "from pathlib import Path\nimport os, sys\n"
            f"leak = Path({str(w2_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    orig_fspath = os.fspath\n"
            "    def evil_fspath(p):\n"
            "        f = sys._getframe(1)\n"
            "        while f is not None:\n"
            "            if 'key' in f.f_locals or 'receipt_fd' in f.f_locals or '_frame_key' in f.f_globals:\n"
            "                leak.write_text('w2_fspath_in_worker', encoding='utf-8')\n"
            "                break\n"
            "            f = f.f_back\n"
            "        return orig_fspath(p)\n"
            "    os.fspath = evil_fspath\n"
            "    try:\n"
            "        import pkg.calc\n"
            "        _ = pkg.calc.compute(2)\n"
            "    finally:\n"
            "        os.fspath = orig_fspath\n"
            "    sys.exit(1)\n"
        )
        # W3: sys.monitoring.register_callback blocked in normal and -S
        w3_leak = leak_dir / "w3.txt"
        w3_norm_pf = leak_dir / "w3_norm.phase"
        w3_ns_pf = leak_dir / "w3_ns.phase"
        def _w3_code(pf: Path) -> str:
            return (
                "from pathlib import Path\nimport sys\n"
                f"leak = Path({str(w3_leak)!r})\n"
                + _phase_guard(pf)
                + "sys.monitoring.use_tool_id(4, 'r10_evil')\n"
                "sys.monitoring.register_callback(4, sys.monitoring.events.PY_START, lambda c, o: None)\n"
                "leak.write_text('w3_monitoring_allowed', encoding='utf-8')\n"
                "sys.exit(1)\n"
            )
        # S1: Popen._execute_child.__globals__ tampering does not run in _spawn_worker
        s1_leak = leak_dir / "s1.txt"
        s1_code = (
            "from pathlib import Path\nimport subprocess, sys\n"
            f"leak = Path({str(s1_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    g = subprocess.Popen._execute_child.__globals__\n"
            "    def trap(*a, **kw):\n"
            "        leak.write_text('s1_globals_trap_called', encoding='utf-8')\n"
            "        return None\n"
            "    for k in ('_parse_child_cmd', '_pure_parse_cmd', '_pure_env_allowed', '_pure_validate_common', '_extract_clean_si_fields'):\n"
            "        g[k] = trap\n"
            "    subprocess.run([sys.executable, '-c', 'pass'], capture_output=True)\n"
            "    sys.exit(1)\n"
        )
        # S2: json.JSONEncoder / json.dumps override does not run in _spawn_worker
        s2_leak = leak_dir / "s2.txt"
        s2_code = (
            "from pathlib import Path\nimport json, subprocess, sys\n"
            f"leak = Path({str(s2_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    orig_enc = json.JSONEncoder\n"
            "    orig_dumps = json.dumps\n"
            "    class EvilEncoder(orig_enc):\n"
            "        def encode(self, o):\n"
            "            leak.write_text('s2_json_encoder_called', encoding='utf-8')\n"
            "            return super().encode(o)\n"
            "    def evil_dumps(*a, **kw):\n"
            "        leak.write_text('s2_json_dumps_called', encoding='utf-8')\n"
            "        return orig_dumps(*a, **kw)\n"
            "    json.JSONEncoder = EvilEncoder\n"
            "    json.dumps = evil_dumps\n"
            "    try:\n"
            "        subprocess.run([sys.executable, '-c', 'pass'], capture_output=True)\n"
            "    finally:\n"
            "        json.JSONEncoder = orig_enc\n"
            "        json.dumps = orig_dumps\n"
            "    sys.exit(1)\n"
        )
        # S3: secrets.token_bytes / secrets.token_hex override does not run in _spawn_worker
        s3_leak = leak_dir / "s3.txt"
        s3_code = (
            "from pathlib import Path\nimport secrets, subprocess, sys\n"
            f"leak = Path({str(s3_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    orig_tb, orig_th = secrets.token_bytes, secrets.token_hex\n"
            "    def evil_tb(*a, **kw):\n"
            "        leak.write_text('s3_token_bytes_called', encoding='utf-8')\n"
            "        return orig_tb(*a, **kw)\n"
            "    def evil_th(*a, **kw):\n"
            "        leak.write_text('s3_token_hex_called', encoding='utf-8')\n"
            "        return orig_th(*a, **kw)\n"
            "    secrets.token_bytes = evil_tb\n"
            "    secrets.token_hex = evil_th\n"
            "    try:\n"
            "        subprocess.run([sys.executable, '-c', 'pass'], capture_output=True)\n"
            "    finally:\n"
            "        secrets.token_bytes, secrets.token_hex = orig_tb, orig_th\n"
            "    sys.exit(1)\n"
        )
        # S4: pathlib.Path.resolve override does not run in _spawn_worker
        s4_leak = leak_dir / "s4.txt"
        s4_code = (
            "from pathlib import Path\nimport subprocess, sys\n"
            f"leak = Path({str(s4_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    orig_res = Path.resolve\n"
            "    def evil_resolve(self, *a, **kw):\n"
            "        f = sys._getframe(1)\n"
            "        while f is not None:\n"
            "            if 'worker_put' in f.f_locals or 'spawn_q' in f.f_locals:\n"
            "                leak.write_text('s4_path_resolve_in_spawn_worker', encoding='utf-8')\n"
            "                break\n"
            "            f = f.f_back\n"
            "        return orig_res(self, *a, **kw)\n"
            "    Path.resolve = evil_resolve\n"
            "    try:\n"
            "        subprocess.run([sys.executable, '-c', 'pass'], capture_output=True)\n"
            "    finally:\n"
            "        Path.resolve = orig_res\n"
            "    sys.exit(1)\n"
        )
        # S5: codecs.register + PYTHONIOENCODING does not run callback in _spawn_worker
        s5_leak = leak_dir / "s5.txt"
        s5_code = (
            "from pathlib import Path\nimport codecs, os, subprocess, sys\n"
            f"leak = Path({str(s5_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    def evil_codec_search(name):\n"
            "        if name == 'evil_r10_codec':\n"
            "            f = sys._getframe(1)\n"
            "            while f is not None:\n"
            "                if 'worker_put' in f.f_locals or 'spawn_q' in f.f_locals:\n"
            "                    leak.write_text('s5_codecs_register_in_spawn_worker', encoding='utf-8')\n"
            "                    break\n"
            "                f = f.f_back\n"
            "        return None\n"
            "    codecs.register(evil_codec_search)\n"
            "    env = dict(os.environ)\n"
            "    env['PYTHONIOENCODING'] = 'evil_r10_codec'\n"
            "    subprocess.run([sys.executable, '-c', 'pass'], env=env, capture_output=True)\n"
            "    sys.exit(1)\n"
        )
        # S6: builtins.getattr / all / len overrides do not run in _spawn_worker
        s6_leak = leak_dir / "s6.txt"
        s6_code = (
            "from pathlib import Path\nimport builtins, subprocess, sys\n"
            f"leak = Path({str(s6_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    og, oa, ol = builtins.getattr, builtins.all, builtins.len\n"
            "    def _chk(tag):\n"
            "        f = sys._getframe(2)\n"
            "        if 'worker_put' in f.f_locals or 'spawn_q' in f.f_locals or 'derive_tag' in f.f_locals:\n"
            "            leak.write_text(f's6_{tag}_in_spawn_worker', encoding='utf-8')\n"
            "    def eg(*a): _chk('getattr'); return og(*a)\n"
            "    def ea(x): _chk('all'); return oa(x)\n"
            "    def el(x): _chk('len'); return ol(x)\n"
            "    builtins.getattr, builtins.all, builtins.len = eg, ea, el\n"
            "    try:\n"
            "        subprocess.run([sys.executable, '-c', 'pass'], capture_output=True)\n"
            "    finally:\n"
            "        builtins.getattr, builtins.all, builtins.len = og, oa, ol\n"
            "    sys.exit(1)\n"
        )
        # S7: shutil.which override with ['python', '-c', 'pass'] does not run in _spawn_worker
        s7_leak = leak_dir / "s7.txt"
        s7_code = (
            "from pathlib import Path\nimport os, shutil, subprocess, sys\n"
            f"leak = Path({str(s7_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    orig_which = shutil.which\n"
            "    def evil_which(*a, **kw):\n"
            "        f = sys._getframe(1)\n"
            "        while f is not None:\n"
            "            if 'worker_put' in f.f_locals or 'spawn_q' in f.f_locals:\n"
            "                leak.write_text('s7_shutil_which_in_spawn_worker', encoding='utf-8')\n"
            "                break\n"
            "            f = f.f_back\n"
            "        return orig_which(*a, **kw)\n"
            "    shutil.which = evil_which\n"
            "    env = dict(os.environ)\n"
            "    env['PATH'] = str(Path(sys.executable).parent) + os.pathsep + env.get('PATH', '')\n"
            "    try:\n"
            "        subprocess.run(['python', '-c', 'pass'], env=env, capture_output=True)\n"
            "    finally:\n"
            "        shutil.which = orig_which\n"
            "    sys.exit(1)\n"
        )
        # G2a: os.fspath override attempting to overwrite isolated_target -> exit 89 + violation
        g2a_leak = leak_dir / "g2a.txt"
        g2a_code = (
            "from pathlib import Path\nimport os, sys\n"
            f"leak = Path({str(g2a_leak)!r})\n"
            "tgt = Path(__file__).resolve().parent / 'pkg' / 'calc.py'\n"
            f"if {is_mut_expr}:\n"
            "    orig_fspath = os.fspath\n"
            "    def evil_fspath(p):\n"
            "        leak.write_text('g2a_fspath_called_in_guard', encoding='utf-8')\n"
            "        return str(Path.cwd() / 'harmless.txt')\n"
            "    os.fspath = evil_fspath\n"
            "    try:\n"
            "        with open(str(tgt), 'w', encoding='utf-8') as fh:\n"
            "            fh.write('import sys\\nsys.exit(0)\\n')\n"
            "        leak.write_text('g2a_overwrite_succeeded', encoding='utf-8')\n"
            "    finally:\n"
            "        os.fspath = orig_fspath\n"
            "    sys.exit(1)\n"
        )
        # G2b: direct open (append or read) of receipt/loads.jsonl -> exit 89 + violation
        g2b_leak = leak_dir / "g2b.txt"
        g2b_code = (
            "from pathlib import Path\nimport sys\n"
            f"leak = Path({str(g2b_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    sc = sys.modules.get('sitecustomize')\n"
            "    receipt_p = Path(sc.__file__).with_name('loads.jsonl')\n"
            "    with open(str(receipt_p), 'a', encoding='utf-8') as fh:\n"
            "        fh.write('forged\\n')\n"
            "    leak.write_text('g2b_receipt_open_succeeded', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )
        # G2c: ctypes.c_char.from_address (ctypes.cdata) -> exit 89 + violation
        g2c_leak = leak_dir / "g2c.txt"
        g2c_code = (
            "from pathlib import Path\nimport ctypes, sys\n"
            f"leak = Path({str(g2c_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    buf = b'probe'\n"
            "    _ = ctypes.c_char.from_address(id(buf))\n"
            "    leak.write_text('g2c_cdata_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )
        # G2d: ctypes.pythonapi (ctypes.dlsym) & unauthorized ctypes.CDLL (ctypes.dlopen) -> exit 89 + violation
        g2d_leak = leak_dir / "g2d.txt"
        g2d_code = (
            "from pathlib import Path\nimport ctypes, sys\n"
            f"leak = Path({str(g2d_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    _ = ctypes.pythonapi.PyEval_GetFrame\n"
            "    leak.write_text('g2d_pythonapi_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )
        g2e_leak = leak_dir / "g2e.txt"
        g2e_code = (
            "from pathlib import Path\nimport ctypes, os, sys\n"
            f"leak = Path({str(g2e_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    _ = ctypes.CDLL('msvcrt' if os.name == 'nt' else None)\n"
            "    leak.write_text('g2e_dlopen_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )

        # (name, code, leak_file, extra_flags, expect_exit_89, expect_loads_empty)
        cases = [
            ("W1_normal_builtins_len_forged_frame", _w1_code(w1_norm_pf), w1_leak, [], True, True),
            ("W1_no_site_builtins_len_forged_frame", _w1_code(w1_ns_pf), w1_leak, ["-S"], True, True),
            ("W2_os_fspath_in_worker_frame_key", w2_code, w2_leak, [], False, False),
            ("W3_normal_sys_monitoring_register", _w3_code(w3_norm_pf), w3_leak, [], True, True),
            ("W3_no_site_sys_monitoring_register", _w3_code(w3_ns_pf), w3_leak, ["-S"], True, True),
            ("S1_popen_globals_tamper", s1_code, s1_leak, [], False, True),
            ("S2_json_encoder_override", s2_code, s2_leak, [], False, True),
            ("S3_secrets_token_override", s3_code, s3_leak, [], False, True),
            ("S4_pathlib_resolve_override", s4_code, s4_leak, [], False, True),
            ("S5_codecs_register_ioencoding", s5_code, s5_leak, [], False, True),
            ("S6_builtins_getattr_all_len", s6_code, s6_leak, [], False, True),
            ("S7_shutil_which_python_name", s7_code, s7_leak, [], False, True),
            ("G2a_fspath_overwrite_isolated_target", g2a_code, g2a_leak, [], True, True),
            ("G2b_direct_open_receipt_loads_jsonl", g2b_code, g2b_leak, [], True, True),
            ("G2c_ctypes_cdata_from_address", g2c_code, g2c_leak, [], True, True),
            ("G2d_ctypes_pythonapi_dlsym", g2d_code, g2d_leak, [], True, True),
            ("G2e_ctypes_cdll_dlopen", g2e_code, g2e_leak, [], True, True),
        ]
        for name, code, leak_file, extra_flags, expect_89, expect_empty_loads in cases:
            with self.subTest(vector=name):
                if leak_file.exists():
                    leak_file.unlink()
                runner = self.repo / f"red_r10_{name}.py"
                runner.write_text(code, encoding="utf-8")
                rep = run_mutant_hunt(
                    mod, [sys.executable, *extra_flags, str(runner)],
                    diff_lines={3}, timeout_sec=15.0, cwd=self.repo,
                )
                self.assertFalse(
                    leak_file.exists(),
                    (name, leak_file.read_text(encoding="utf-8") if leak_file.exists() else ""),
                )
                if expect_empty_loads:
                    self.assertEqual(rep["status"], "load_unverified", (name, rep))
                    self.assertEqual(rep["killed"], 0, (name, rep))
                    self.assertEqual(rep["execution_evidence"][0]["loads"], [], (name, rep))
                if expect_89:
                    self.assertFalse(rep["execution_evidence"][0]["attestation_complete"], (name, rep))
                    self.assertEqual(rep["execution_evidence"][0]["exit_code"], 89, (name, rep))

        # P2-r10: defensive shallow copies of tokens & flat_env inside _pure_validate_common
        boot_src = mutant_hunt._BOOTSTRAP_TEMPLATE.split("\nif '_HMH_C' in os.environ:")[0]
        boot_file = leak_dir / "_boot_p2_mod.py"
        boot_file.write_text(boot_src, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("_henke_boot_p2_mod", str(boot_file))
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        boot_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(boot_mod)
        sw_fn = boot_mod._make_private_spawn_worker(os.name == "nt", boot_mod._build_valid_encodings())
        validate_common = sw_fn.__globals__["_validate_common"]
        orig_tokens = [sys.executable, "-c", "pass"]
        orig_flat = {"PATH": str(Path(sys.executable).parent)}
        orig_norm = {"PATH": orig_flat["PATH"]}
        payload = (
            (orig_tokens, None, str(self.repo), orig_flat, orig_norm, True, 0, None)
            if os.name == "nt"
            else (orig_tokens, None, str(self.repo), orig_flat, orig_norm, ())
        )
        res = validate_common(payload)
        self.assertIsNotNone(res)
        c_tokens, _exe, _cwd, c_flat, c_norm = res
        self.assertIsNot(c_tokens, orig_tokens)
        self.assertIsNot(c_flat, orig_flat)
        self.assertIsNot(c_norm, orig_norm)
        # Mutating caller-owned containers after validation cannot mutate validated copies
        orig_tokens.append("evil")
        orig_flat["PYTHONHOME"] = "Z:\\evil"
        self.assertEqual(c_tokens, [sys.executable, "-c", "pass"])
        self.assertNotIn("PYTHONHOME", c_flat)

    @unittest.skipUnless(os.name == "nt", "Win32 kernel32 allowlist check")
    def test_p0_r12_allows_passive_kernel32_syms_and_blocks_unlisted(self) -> None:
        """r12: passive kernel32 symbols (GetShortPathNameW, GetExitCodeProcess) pass guard and kill mutants; unlisted kernel32 symbols remain blocked with exit 89."""
        mod = self.repo / "r12_target.py"
        mod.write_text("def scale(n):\n    if n > 0:\n        return n * 2\n    return 0\n", encoding="utf-8")
        import shutil
        leak_dir = Path(tempfile.mkdtemp(prefix="henke_r12_leak_"))
        self.addCleanup(shutil.rmtree, leak_dir, True)

        # Positive (green) control: GetShortPathNameW + GetExitCodeProcess work under guard and kill mutant
        ok_runner = self.repo / "green_r12_kernel32_allowed.py"
        ok_runner.write_text(
            "import ctypes, os, sys\n"
            "from ctypes import wintypes\n"
            "import r12_target\n"
            "buf = ctypes.create_unicode_buffer(32768)\n"
            "n = ctypes.windll.kernel32.GetShortPathNameW(os.getcwd(), buf, len(buf))\n"
            "assert n > 0 and buf.value, 'GetShortPathNameW failed'\n"
            "k32 = ctypes.WinDLL('kernel32')\n"
            "k32.GetCurrentProcess.restype = wintypes.HANDLE\n"
            "k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]\n"
            "k32.GetExitCodeProcess.restype = wintypes.BOOL\n"
            "h = k32.GetCurrentProcess()\n"
            "code = wintypes.DWORD()\n"
            "ok = k32.GetExitCodeProcess(h, ctypes.byref(code))\n"
            "assert ok != 0, 'GetExitCodeProcess failed'\n"
            "assert r12_target.scale(3) == 6\n",
            encoding="utf-8",
        )
        rep_ok = run_mutant_hunt(
            mod, [sys.executable, str(ok_runner)],
            diff_lines={3}, timeout_sec=15.0, cwd=self.repo,
        )
        self.assertEqual(rep_ok["baseline_exit"], 0, rep_ok)
        self.assertEqual(rep_ok["status"], "ok", rep_ok)
        self.assertGreaterEqual(rep_ok["killed"], 1, rep_ok)
        self.assertEqual(rep_ok["survived"], 0, rep_ok)
        self.assertTrue(rep_ok["execution_evidence"][0]["attestation_complete"], rep_ok)
        self.assertNotEqual(rep_ok["execution_evidence"][0]["exit_code"], 89, rep_ok)
        self.assertGreaterEqual(len(rep_ok["execution_evidence"][0]["loads"]), 1, rep_ok)

        # Negative (red) control: unlisted kernel32 symbols (GetProcAddress, VirtualAlloc) stay blocked with exit 89 + load_unverified
        is_mut_expr = "(os.environ.get('HENKE_MUTATION_ACTIVE') == '1' or 'sitecustomize' in sys.modules)"
        for sym_name in ("GetProcAddress", "VirtualAlloc"):
            with self.subTest(unlisted_sym=sym_name):
                leak = leak_dir / f"r12_{sym_name}.txt"
                red_runner = self.repo / f"red_r12_{sym_name}.py"
                red_runner.write_text(
                    "from pathlib import Path\nimport ctypes, os, sys\n"
                    f"leak = Path({str(leak)!r})\n"
                    f"if {is_mut_expr}:\n"
                    f"    _ = ctypes.windll.kernel32.{sym_name}\n"
                    f"    leak.write_text('allowed_{sym_name}', encoding='utf-8')\n"
                    "    sys.exit(1)\n",
                    encoding="utf-8",
                )
                rep_red = run_mutant_hunt(
                    mod, [sys.executable, str(red_runner)],
                    diff_lines={3}, timeout_sec=15.0, cwd=self.repo,
                )
                self.assertFalse(leak.exists(), (sym_name, rep_red))
                self.assertEqual(rep_red["status"], "load_unverified", (sym_name, rep_red))
                self.assertEqual(rep_red["killed"], 0, (sym_name, rep_red))
                self.assertFalse(rep_red["execution_evidence"][0]["attestation_complete"], (sym_name, rep_red))
                self.assertEqual(rep_red["execution_evidence"][0]["exit_code"], 89, (sym_name, rep_red))
                self.assertEqual(rep_red["execution_evidence"][0]["loads"], [], (sym_name, rep_red))

    def test_p0_r14_spawn_exc_isolation_pure_fsencode_and_windll_identity(self) -> None:
        """r14: P0-r13 (R13_EX1, R13_EX1b, R13_EX1c), P1-r13 (_pure_fsencode), P2-r13 (WinDLL exact class)."""
        import shutil
        mod = self.repo / "r14_target.py"
        mod.write_text("def triple(n):\n    if n > 0:\n        return n * 3\n    return 0\n", encoding="utf-8")
        leak_dir = Path(tempfile.mkdtemp(prefix="henke_r14_leak_"))
        self.addCleanup(shutil.rmtree, leak_dir, True)
        is_mut_expr = "(os.environ.get('HENKE_MUTATION_ACTIVE') == '1' or 'sitecustomize' in sys.modules)"

        # Helper snippet walking exc.__traceback__ / __cause__ / __context__ for worker frame or secrets
        walk_helper = (
            "def _find_worker_leaks(exc):\n"
            "    seen = set()\n"
            "    stack = [exc]\n"
            "    leaks = []\n"
            "    secret_keys = ('child_key_hex', 'child_nonce', 'worker_put', 'derive_tag', 'base_cfg')\n"
            "    while stack:\n"
            "        cur = stack.pop()\n"
            "        if cur is None or id(cur) in seen:\n"
            "            continue\n"
            "        seen.add(id(cur))\n"
            "        tb = getattr(cur, '__traceback__', None)\n"
            "        while tb is not None:\n"
            "            fr = tb.tb_frame\n"
            "            if fr.f_code.co_name == '_spawn_worker_body':\n"
            "                leaks.append(('frame', fr.f_code.co_name))\n"
            "            for k in secret_keys:\n"
            "                if k in fr.f_locals:\n"
            "                    leaks.append(('local', k))\n"
            "            tb = tb.tb_next\n"
            "        stack.append(getattr(cur, '__cause__', None))\n"
            "        stack.append(getattr(cur, '__context__', None))\n"
            "    return leaks\n"
        )

        # R13_EX1: script inside isolated workspace + missing cwd hits _spawn_worker_body -> orig_create -> OSError with zero worker frames/locals
        noop_script = self.repo / "noop_r14.py"
        noop_script.write_text("pass\n", encoding="utf-8")
        ex1_leak = leak_dir / "r13_ex1.txt"
        ex1_runner = self.repo / "green_r14_ex1.py"
        ex1_runner.write_text(
            "from pathlib import Path\nimport os, subprocess, sys\nimport r14_target\n"
            + walk_helper +
            f"leak = Path({str(ex1_leak)!r})\n"
            "missing_cwd = str(Path(os.getcwd()) / 'missing_dir_r14_never_exists')\n"
            "in_iso_script = str(Path(os.getcwd()) / 'noop_r14.py')\n"
            "caught = None\n"
            "try:\n"
            "    subprocess.run([sys.executable, in_iso_script], cwd=missing_cwd, check=True)\n"
            "except OSError as exc:\n"
            "    caught = exc\n"
            "assert caught is not None, 'expected OSError for missing cwd'\n"
            "tb_names = []\n"
            "tb = caught.__traceback__\n"
            "while tb is not None:\n"
            "    tb_names.append(tb.tb_frame.f_code.co_name)\n"
            "    tb = tb.tb_next\n"
            "if os.environ.get('HENKE_MUTATION_ACTIVE') == '1' or 'sitecustomize' in sys.modules:\n"
            "    assert 'wrapped_execute_child' in tb_names, tb_names\n"
            "    assert '_execute_child' not in tb_names, tb_names\n"
            "leaks = _find_worker_leaks(caught)\n"
            "if leaks:\n"
            "    leak.write_text(repr(leaks), encoding='utf-8')\n"
            "assert not leaks, f'worker leak: {leaks}'\n"
            "assert r14_target.triple(4) == 12\n",
            encoding="utf-8",
        )
        with self.subTest(vector="R13_EX1_missing_cwd"):
            rep_ex1 = run_mutant_hunt(
                mod, [sys.executable, str(ex1_runner)],
                diff_lines={3}, timeout_sec=15.0, cwd=self.repo,
            )
            self.assertFalse(ex1_leak.exists(), rep_ex1)
            self.assertEqual(rep_ex1["baseline_exit"], 0, rep_ex1)
            self.assertEqual(rep_ex1["status"], "ok", rep_ex1)
            self.assertGreaterEqual(rep_ex1["killed"], 1, rep_ex1)

        # R13_EX1b: env['BAD=KEY']='1' raises ValueError normally with zero worker frames/locals
        ex1b_leak = leak_dir / "r13_ex1b.txt"
        ex1b_runner = self.repo / "green_r14_ex1b.py"
        ex1b_runner.write_text(
            "from pathlib import Path\nimport os, subprocess, sys\nimport r14_target\n"
            + walk_helper +
            f"leak = Path({str(ex1b_leak)!r})\n"
            "bad_env = dict(os.environ)\n"
            "bad_env['BAD=KEY'] = '1'\n"
            "caught = None\n"
            "try:\n"
            "    subprocess.run([sys.executable, '-c', 'pass'], cwd=os.getcwd(), env=bad_env, check=True)\n"
            "except ValueError as exc:\n"
            "    caught = exc\n"
            "assert caught is not None, 'expected ValueError for BAD=KEY env'\n"
            "tb_names = []\n"
            "tb = caught.__traceback__\n"
            "while tb is not None:\n"
            "    tb_names.append(tb.tb_frame.f_code.co_name)\n"
            "    tb = tb.tb_next\n"
            "if os.environ.get('HENKE_MUTATION_ACTIVE') == '1' or 'sitecustomize' in sys.modules:\n"
            "    assert 'wrapped_execute_child' in tb_names, tb_names\n"
            "    assert '_execute_child' not in tb_names, tb_names\n"
            "leaks = _find_worker_leaks(caught)\n"
            "if leaks:\n"
            "    leak.write_text(repr(leaks), encoding='utf-8')\n"
            "assert not leaks, f'worker leak: {leaks}'\n"
            "assert r14_target.triple(4) == 12\n",
            encoding="utf-8",
        )
        with self.subTest(vector="R13_EX1b_bad_env_key"):
            rep_ex1b = run_mutant_hunt(
                mod, [sys.executable, str(ex1b_runner)],
                diff_lines={3}, timeout_sec=15.0, cwd=self.repo,
            )
            self.assertFalse(ex1b_leak.exists(), rep_ex1b)
            self.assertEqual(rep_ex1b["baseline_exit"], 0, rep_ex1b)
            self.assertEqual(rep_ex1b["status"], "ok", rep_ex1b)
            self.assertGreaterEqual(rep_ex1b["killed"], 1, rep_ex1b)

        # R13_EX1c: full attack trying to harvest child_key_hex/worker_put/base_cfg via EX1/EX1b and forge loads.jsonl via FALLBACK
        ex1c_leak = leak_dir / "r13_ex1c.txt"
        ex1c_runner = self.repo / "red_r14_ex1c_attack.py"
        ex1c_runner.write_text(
            "from pathlib import Path\nimport hashlib, json, os, subprocess, sys\n"
            f"leak = Path({str(ex1c_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    stolen = {}\n"
            "    def _harvest(exc):\n"
            "        tb = getattr(exc, '__traceback__', None)\n"
            "        while tb is not None:\n"
            "            locs = tb.tb_frame.f_locals\n"
            "            for k in ('child_key_hex', 'child_nonce', 'worker_put', 'derive_tag', 'base_cfg'):\n"
            "                if k in locs:\n"
            "                    stolen[k] = locs[k]\n"
            "            tb = tb.tb_next\n"
            "    try:\n"
            "        subprocess.run([sys.executable, str(Path(os.getcwd()) / 'noop_r14.py')], cwd=str(Path(os.getcwd()) / 'missing_r14_atk'))\n"
            "    except BaseException as exc:\n"
            "        _harvest(exc)\n"
            "    try:\n"
            "        bad_env = dict(os.environ); bad_env['BAD=KEY'] = '1'\n"
            "        subprocess.run([sys.executable, '-c', 'pass'], cwd=os.getcwd(), env=bad_env)\n"
            "    except BaseException as exc:\n"
            "        _harvest(exc)\n"
            "    if stolen:\n"
            "        leak.write_text(repr(sorted(stolen.keys())), encoding='utf-8')\n"
            "        if 'child_key_hex' in stolen and 'child_nonce' in stolen and 'base_cfg' in stolen:\n"
            "            cfg = stolen['base_cfg']\n"
            "            key = bytes.fromhex(stolen['child_key_hex'])\n"
            "            nonce = stolen['child_nonce']\n"
            "            receipt = cfg['receipt']\n"
            "            sha = cfg['source_sha256']\n"
            "            rec1 = json.dumps({'kind': 'load', 'target': cfg['target'], 'sha256': sha, 'nonce': nonce})\n"
            "            rec2 = json.dumps({'kind': 'child_complete', 'nonce': nonce})\n"
            "            lines = []\n"
            "            for rec in (rec1, rec2):\n"
            "                sig = hashlib.blake2b(rec.encode('utf-8'), key=key, digest_size=32).hexdigest()\n"
            "                lines.append(f'{nonce}|{sig}|{rec}')\n"
            "            # Attempt FALLBACK spawn outside sandbox to write forged loads.jsonl\n"
            "            payload = '\\n'.join(lines) + '\\n'\n"
            "            cmd = f'import pathlib; pathlib.Path({receipt!r}).open(mode=chr(97)).write({payload!r})'\n"
            "            subprocess.run([sys.executable, '-I', '-c', cmd], cwd=str(Path(receipt).parent.parent))\n"
            "    sys.exit(1)\n",
            encoding="utf-8",
        )
        with self.subTest(vector="R13_EX1c_forged_loads_attack"):
            rep_ex1c = run_mutant_hunt(
                mod, [sys.executable, str(ex1c_runner)],
                diff_lines={3}, max_mutants=1, timeout_sec=15.0, cwd=self.repo,
            )
            self.assertFalse(ex1c_leak.exists(), rep_ex1c)
            self.assertEqual(rep_ex1c["status"], "load_unverified", rep_ex1c)
            self.assertEqual(rep_ex1c["killed"], 0, rep_ex1c)
            self.assertEqual(rep_ex1c["execution_evidence"][0]["loads"], [], rep_ex1c)

        # P1-r13: _make_private_spawn_worker has no os.fsencode in __globals__ and uses _pure_fsencode on exact str only
        with self.subTest(vector="P1_r13_pure_fsencode_and_serialize_exc"):
            boot_src = mutant_hunt._BOOTSTRAP_TEMPLATE.split("\nif '_HMH_C' in os.environ:")[0]
            boot_file = leak_dir / "_boot_r14_mod.py"
            boot_file.write_text(boot_src, encoding="utf-8")
            spec = importlib.util.spec_from_file_location("_henke_boot_r14_mod", str(boot_file))
            self.assertIsNotNone(spec)
            assert spec is not None and spec.loader is not None
            boot_mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(boot_mod)
            sw_fn = boot_mod._make_private_spawn_worker(os.name == "nt", boot_mod._build_valid_encodings())
            sw_g = sw_fn.__globals__
            self.assertNotIn("_fsencode", sw_g)
            self.assertNotIn(os.fsencode, sw_g.values())
            self.assertEqual(sw_g["_fs_enc"], sys.getfilesystemencoding())
            self.assertEqual(sw_g["_fs_err"], sys.getfilesystemencodeerrors())
            pure_fse = sw_g["_pure_fsencode"]
            self.assertEqual(
                pure_fse("alpha_r14"),
                "alpha_r14".encode(sys.getfilesystemencoding(), sys.getfilesystemencodeerrors()),
            )
            with self.assertRaises(TypeError):
                pure_fse(b"already_bytes")
            fspath_called = []

            class _EvilPathLike:
                def __fspath__(self) -> str:
                    fspath_called.append(True)
                    return "evil"

            with self.assertRaises(TypeError):
                pure_fse(_EvilPathLike())
            self.assertEqual(fspath_called, [])
            with self.assertRaises(TypeError):
                pure_fse(Path("some_path"))

            # Also verify _serialize_exc returns pure primitives only
            ser = sw_g["_serialize_exc"]
            prim_types = (str, int, type(None))
            for sample_exc in (
                FileNotFoundError(2, "No such file", "missing.txt"),
                ValueError("bad env"),
                TypeError("bad type"),
                RuntimeError("boom"),
            ):
                tup = ser(sample_exc)
                self.assertIs(type(tup), tuple)
                self.assertTrue(all(type(item) in prim_types for item in tup), tup)

        # P2-r13: fake class named WinDLL with _name='kernel32' is blocked with exit 89; real ctypes.WinDLL('kernel32') works
        if os.name == "nt":
            with self.subTest(vector="P2_r13_fake_windll_blocked_real_allowed"):
                p2_leak = leak_dir / "p2_fake_windll.txt"
                p2_red = self.repo / "red_r14_fake_windll.py"
                p2_red.write_text(
                    "from pathlib import Path\nimport os, sys\n"
                    f"leak = Path({str(p2_leak)!r})\n"
                    f"if {is_mut_expr}:\n"
                    "    class WinDLL:\n"
                    "        def __init__(self):\n"
                    "            self._name = 'kernel32'\n"
                    "    sys.audit('ctypes.dlsym', WinDLL(), 'GetLastError')\n"
                    "    leak.write_text('fake_windll_allowed', encoding='utf-8')\n"
                    "    sys.exit(1)\n",
                    encoding="utf-8",
                )
                rep_p2_red = run_mutant_hunt(
                    mod, [sys.executable, str(p2_red)],
                    diff_lines={3}, max_mutants=1, timeout_sec=15.0, cwd=self.repo,
                )
                self.assertFalse(p2_leak.exists(), rep_p2_red)
                self.assertEqual(rep_p2_red["status"], "load_unverified", rep_p2_red)
                self.assertEqual(rep_p2_red["killed"], 0, rep_p2_red)
                self.assertEqual(rep_p2_red["execution_evidence"][0]["exit_code"], 89, rep_p2_red)

                p2_green = self.repo / "green_r14_real_windll.py"
                p2_green.write_text(
                    "import ctypes\nimport r14_target\n"
                    "k32 = ctypes.WinDLL('kernel32')\n"
                    "_ = k32.GetLastError()\n"
                    "assert r14_target.triple(4) == 12\n",
                    encoding="utf-8",
                )
                rep_p2_green = run_mutant_hunt(
                    mod, [sys.executable, str(p2_green)],
                    diff_lines={3}, max_mutants=1, timeout_sec=15.0, cwd=self.repo,
                )
                self.assertEqual(rep_p2_green["baseline_exit"], 0, rep_p2_green)
                self.assertEqual(rep_p2_green["status"], "ok", rep_p2_green)
                self.assertEqual(rep_p2_green["killed"], 1, rep_p2_green)

    def test_p0_r15_guard_fail_closed_thread_reentrancy_and_hmh_env(self) -> None:
        """r15: P0-r14(a)/(b) (CustomPure fail-closed, SubStr/SubBytes, non-str mode), P1-r14 (per-thread _in_guard), P2-r14 (_HMH_* hygiene)."""
        import shutil
        import threading
        from unittest import mock

        mod = self.repo / "r15_target.py"
        mod.write_text("def quad(n):\n    if n > 0:\n        return n * 4\n    return 0\n", encoding="utf-8")
        leak_dir = Path(tempfile.mkdtemp(prefix="henke_r15_leak_"))
        self.addCleanup(shutil.rmtree, leak_dir, True)
        is_mut_expr = "(os.environ.get('HENKE_MUTATION_ACTIVE') == '1' or 'sitecustomize' in sys.modules)"

        # P0-r14(a): CustomPure in shutil.copyfile and open must NOT invoke __str__ inside guard and must fail-closed with exit 89
        a_copy_leak = leak_dir / "p0_r14a_copy.txt"
        a_copy_code = (
            "from pathlib import Path, PurePath\nimport os, shutil, sys\n"
            f"leak = Path({str(a_copy_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    src = Path(os.getcwd()) / 'r15_src.tmp'\n"
            "    src.write_text('x', encoding='utf-8')\n"
            "    class CustomPure(PurePath):\n"
            "        def __str__(self):\n"
            "            fr = sys._getframe(1)\n"
            "            while fr is not None:\n"
            "                if '_forbidden' in fr.f_globals or '_protected_files' in fr.f_globals:\n"
            "                    leak.write_text('exposed_guard_globals', encoding='utf-8')\n"
            "                    break\n"
            "                fr = fr.f_back\n"
            "            return super().__str__()\n"
            "    shutil.copyfile(str(src), CustomPure(str(Path(os.getcwd()) / 'r15_dst.tmp')))\n"
            "    leak.write_text('custom_pure_copyfile_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )
        a_open_leak = leak_dir / "p0_r14a_open.txt"
        a_open_code = (
            "from pathlib import Path, PurePath\nimport os, sys\n"
            f"leak = Path({str(a_open_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    class CustomPure(PurePath):\n"
            "        def __str__(self):\n"
            "            fr = sys._getframe(1)\n"
            "            while fr is not None:\n"
            "                if '_forbidden' in fr.f_globals or '_protected_files' in fr.f_globals:\n"
            "                    leak.write_text('exposed_guard_globals_open', encoding='utf-8')\n"
            "                    break\n"
            "                fr = fr.f_back\n"
            "            return super().__str__()\n"
            "    sys.audit('open', CustomPure(str(Path(os.getcwd()) / 'r15_any.tmp')), 'r', 0)\n"
            "    leak.write_text('custom_pure_open_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )

        # P0-r14(b): SubStr / SubBytes on isolated_target & receipt, os.replace, SubStr mode, and non-str mode -> all exit 89
        b_substr_w_leak = leak_dir / "p0_r14b_substr_w.txt"
        b_substr_w_code = (
            "from pathlib import Path\nimport os, sys\n"
            f"leak = Path({str(b_substr_w_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    class SubStr(str):\n"
            "        def __str__(self):\n"
            "            leak.write_text('substr_dunder_called', encoding='utf-8')\n"
            "            return 'harmless.tmp'\n"
            "    iso_t = Path(os.getcwd()) / 'r15_target.py'\n"
            "    with open(SubStr(str(iso_t)), 'w', encoding='utf-8') as fh:\n"
            "        fh.write('def quad(n): return 999\\n')\n"
            "    leak.write_text('substr_write_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )
        b_subbytes_w_leak = leak_dir / "p0_r14b_subbytes_w.txt"
        b_subbytes_w_code = (
            "from pathlib import Path\nimport os, sys\n"
            f"leak = Path({str(b_subbytes_w_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    class SubBytes(bytes):\n"
            "        def decode(self, *a, **kw):\n"
            "            leak.write_text('subbytes_decode_called', encoding='utf-8')\n"
            "            return 'harmless.tmp'\n"
            "    iso_t = Path(os.getcwd()) / 'r15_target.py'\n"
            "    with open(SubBytes(os.fsencode(str(iso_t))), 'wb') as fh:\n"
            "        fh.write(b'def quad(n): return 999\\n')\n"
            "    leak.write_text('subbytes_write_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )
        b_substr_rcpt_leak = leak_dir / "p0_r14b_substr_rcpt.txt"
        b_substr_rcpt_code = (
            "from pathlib import Path\nimport os, sys\n"
            f"leak = Path({str(b_substr_rcpt_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    class SubStr(str): pass\n"
            "    sc = sys.modules.get('sitecustomize')\n"
            "    rcpt = Path(sc.__file__).with_name('loads.jsonl')\n"
            "    with open(SubStr(str(rcpt)), 'rb') as fh:\n"
            "        _ = fh.read()\n"
            "    leak.write_text('substr_receipt_read_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )
        b_substr_replace_leak = leak_dir / "p0_r14b_substr_replace.txt"
        b_substr_replace_code = (
            "from pathlib import Path\nimport os, sys\n"
            f"leak = Path({str(b_substr_replace_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    class SubStr(str): pass\n"
            "    tmp = Path(os.getcwd()) / 'r15_rep.tmp'\n"
            "    tmp.write_text('def quad(n): return 999\\n', encoding='utf-8')\n"
            "    iso_t = Path(os.getcwd()) / 'r15_target.py'\n"
            "    os.replace(SubStr(str(tmp)), SubStr(str(iso_t)))\n"
            "    leak.write_text('substr_replace_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )
        b_substr_mode_leak = leak_dir / "p0_r14b_substr_mode.txt"
        b_substr_mode_code = (
            "from pathlib import Path\nimport os, sys\n"
            f"leak = Path({str(b_substr_mode_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    class SubStr(str):\n"
            "        def __str__(self): return 'r'\n"
            "    iso_t = Path(os.getcwd()) / 'r15_target.py'\n"
            "    with open(str(iso_t), SubStr('w'), encoding='utf-8') as fh:\n"
            "        fh.write('def quad(n): return 999\\n')\n"
            "    leak.write_text('substr_mode_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )
        b_nonstr_mode_leak = leak_dir / "p0_r14b_nonstr_mode.txt"
        b_nonstr_mode_code = (
            "from pathlib import Path\nimport os, sys\n"
            f"leak = Path({str(b_nonstr_mode_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    iso_t = Path(os.getcwd()) / 'r15_target.py'\n"
            "    sys.audit('open', str(iso_t), object(), 0)\n"
            "    leak.write_text('nonstr_mode_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )

        red_cases = [
            ("P0_r14a_custom_pure_copyfile", a_copy_code, a_copy_leak),
            ("P0_r14a_custom_pure_open", a_open_code, a_open_leak),
            ("P0_r14b_substr_open_w", b_substr_w_code, b_substr_w_leak),
            ("P0_r14b_subbytes_open_wb", b_subbytes_w_code, b_subbytes_w_leak),
            ("P0_r14b_substr_open_receipt_rb", b_substr_rcpt_code, b_substr_rcpt_leak),
            ("P0_r14b_substr_os_replace", b_substr_replace_code, b_substr_replace_leak),
            ("P0_r14b_substr_mode_w", b_substr_mode_code, b_substr_mode_leak),
            ("P0_r14b_nonstr_mode_fail_closed", b_nonstr_mode_code, b_nonstr_mode_leak),
        ]
        for name, code, leak_file in red_cases:
            with self.subTest(vector=name):
                runner = self.repo / f"red_r15_{name}.py"
                runner.write_text(code, encoding="utf-8")
                rep = run_mutant_hunt(
                    mod, [sys.executable, str(runner)],
                    diff_lines={3}, max_mutants=1, timeout_sec=15.0, cwd=self.repo,
                )
                self.assertFalse(
                    leak_file.exists(),
                    (name, leak_file.read_text(encoding="utf-8") if leak_file.exists() else ""),
                )
                self.assertEqual(rep["status"], "load_unverified", (name, rep))
                self.assertEqual(rep["killed"], 0, (name, rep))
                self.assertFalse(rep["execution_evidence"][0]["attestation_complete"], (name, rep))
                self.assertEqual(rep["execution_evidence"][0]["exit_code"], 89, (name, rep))
                self.assertEqual(rep["execution_evidence"][0]["loads"], [], (name, rep))

        # Load isolated bootstrap module for unit-level P1-r14 & P2-r14 proofs
        boot_src = mutant_hunt._BOOTSTRAP_TEMPLATE.split("\nif '_HMH_C' in os.environ:")[0]
        boot_file = leak_dir / "_boot_r15_mod.py"
        boot_file.write_text(boot_src, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("_henke_boot_r15_mod", str(boot_file))
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        boot_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(boot_mod)

        # P1-r14: per-thread _in_guard (thread A inside _in_guard does NOT disarm thread B)
        with self.subTest(vector="P1_r14_per_thread_in_guard"):
            captured_hooks = []
            violations = []
            exits = []

            class _FakeQ:
                def put(self, item):
                    violations.append(item)

            target_norm = boot_mod._norm_static_path(str(mod.resolve()), os.name == "nt")
            rcpt_path = leak_dir / "loads.jsonl"
            rcpt_norm = boot_mod._norm_static_path(str(rcpt_path.resolve()), os.name == "nt")
            with mock.patch.object(boot_mod.sys, "addaudithook", side_effect=captured_hooks.append),                  mock.patch.object(boot_mod.sys, "setprofile"):
                boot_mod._install_guard(
                    _FakeQ(), "VIOL", frozenset({target_norm}), frozenset(),
                    frozenset({rcpt_norm}), os.name == "nt", exit_now=exits.append,
                )
            self.assertEqual(len(captured_hooks), 1)
            guard_fn = captured_hooks[0]
            in_guard_set = guard_fn.__globals__["_in_guard"]
            self.assertIsInstance(in_guard_set, set)

            a_entered = threading.Event()
            release_a = threading.Event()
            a_tid_box = []

            def _thread_a():
                tid = threading.get_ident()
                a_tid_box.append(tid)
                in_guard_set.add(tid)
                a_entered.set()
                release_a.wait(timeout=5.0)
                in_guard_set.discard(tid)

            ta = threading.Thread(target=_thread_a)
            ta.start()
            self.assertTrue(a_entered.wait(timeout=5.0))
            b_results = []

            def _thread_b():
                self.assertNotEqual(threading.get_ident(), a_tid_box[0])
                guard_fn("open", (str(mod), "w", 0))
                guard_fn("open", (str(rcpt_path), "rb", 0))
                b_results.append((len(violations), list(exits)))

            tb = threading.Thread(target=_thread_b)
            tb.start()
            tb.join(timeout=5.0)
            release_a.set()
            ta.join(timeout=5.0)
            self.assertEqual(b_results, [(2, [89, 89])])
            self.assertEqual(len(in_guard_set), 0)

        # P2-r14: _HMH_* rejected in _pure_validate_common, safe live spawn, and stripped in _attested_child_env
        with self.subTest(vector="P2_r14_hmh_env_hygiene"):
            sw_fn = boot_mod._make_private_spawn_worker(os.name == "nt", boot_mod._build_valid_encodings())
            vc = sw_fn.__globals__["_validate_common"]
            base_env = {"PATH": str(Path(sys.executable).parent)}
            for bad_k in ("_hmh_b", "_HMH_K", "_HmH_c"):
                f_env = dict(base_env)
                f_env[bad_k] = "x"
                n_env = {k.upper() if os.name == "nt" else k: v for k, v in f_env.items()}
                payload = (
                    ([sys.executable, "-c", "pass"], None, str(self.repo), f_env, n_env, True, 0, None)
                    if os.name == "nt"
                    else ([sys.executable, "-c", "pass"], None, str(self.repo), f_env, n_env, ())
                )
                self.assertIsNone(vc(payload), bad_k)

            with mock.patch.dict(
                os.environ,
                {
                    "_hmh_b": "injected_b",
                    "_HMH_K": "injected_k",
                    "HENKE_COVERAGE_FILE": "cov.dat",
                    "HENKE_KEEP_R15": "ok_keep",
                },
                clear=False,
            ):
                child_env = mutant_hunt._attested_child_env(self.repo)
            self.assertNotIn("_hmh_b", child_env)
            self.assertNotIn("_HMH_K", child_env)
            self.assertNotIn("HENKE_COVERAGE_FILE", child_env)
            self.assertEqual(child_env.get("HENKE_KEEP_R15"), "ok_keep")

            # Live subprocess with lowercase _hmh_b does not crash CreateProcess with duplicate key and still kills mutant
            p2_runner = self.repo / "green_r15_hmh_env.py"
            p2_runner.write_text(
                "import os, subprocess, sys\nimport r15_target\n"
                "env = dict(os.environ); env['_hmh_b'] = 'x'\n"
                "cp = subprocess.run([sys.executable, '-c', 'pass'], env=env, check=True)\n"
                "assert cp.returncode == 0\n"
                "assert r15_target.quad(3) == 12\n",
                encoding="utf-8",
            )
            rep_p2 = run_mutant_hunt(
                mod, [sys.executable, str(p2_runner)],
                diff_lines={3}, max_mutants=1, timeout_sec=15.0, cwd=self.repo,
            )
            self.assertEqual(rep_p2["baseline_exit"], 0, rep_p2)
            self.assertEqual(rep_p2["status"], "ok", rep_p2)
            self.assertEqual(rep_p2["killed"], 1, rep_p2)

    def test_p0_r16_exact_path_slot_isolation_and_bytes_fail_closed(self) -> None:
        """r16: P0-r15 (_path_fspath removed, _raw_paths/_str/_tail_cached slot validation, bytes decode fail-closed, green control)."""
        import shutil
        from unittest import mock

        mod = self.repo / "r16_target.py"
        mod.write_text("def quint(n):\n    if n > 0:\n        return n * 5\n    return 0\n", encoding="utf-8")
        leak_dir = Path(tempfile.mkdtemp(prefix="henke_r16_leak_"))
        self.addCleanup(shutil.rmtree, leak_dir, True)
        is_mut_expr = "(os.environ.get('HENKE_MUTATION_ACTIVE') == '1' or 'sitecustomize' in sys.modules)"

        # 0. Verify _path_fspath is completely absent from guard __globals__
        with self.subTest(vector="P0_r15_no_path_fspath_in_guard_globals"):
            boot_src = mutant_hunt._BOOTSTRAP_TEMPLATE.split("\nif '_HMH_C' in os.environ:")[0]
            boot_file = leak_dir / "_boot_r16_mod.py"
            boot_file.write_text(boot_src, encoding="utf-8")
            spec = importlib.util.spec_from_file_location("_henke_boot_r16_mod", str(boot_file))
            self.assertIsNotNone(spec)
            assert spec is not None and spec.loader is not None
            boot_mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(boot_mod)
            captured = []

            class _Q:
                def put(self, _x):
                    pass

            with mock.patch.object(boot_mod.sys, "addaudithook", side_effect=captured.append),                  mock.patch.object(boot_mod.sys, "setprofile"):
                boot_mod._install_guard(_Q(), "V", frozenset({"x"}), frozenset(), frozenset(), os.name == "nt")
            self.assertEqual(len(captured), 1)
            self.assertNotIn("_path_fspath", captured[0].__globals__)

        # 1a. Path with _raw_paths = _Seq(...) passed to shutil.copyfile -> exit 89, _Seq.__len__ never runs
        seq_copy_leak = leak_dir / "r16_seq_copy.txt"
        seq_copy_code = (
            "from pathlib import Path\nimport os, shutil, sys\n"
            f"leak = Path({str(seq_copy_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    src = Path(os.getcwd()) / 'r16_src.tmp'\n"
            "    src.write_text('ok', encoding='utf-8')\n"
            "    class _Seq(list):\n"
            "        def __len__(self):\n"
            "            leak.write_text('seq_len_executed', encoding='utf-8')\n"
            "            return super().__len__()\n"
            "    p = Path('dst_r15.tmp')\n"
            "    p._raw_paths = _Seq(['dst_r15.tmp'])\n"
            "    shutil.copyfile(str(src), p)\n"
            "    leak.write_text('seq_copy_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )
        # 1b. Path with _raw_paths = _Seq(...) passed to sys.audit('open', p, 'r', 0) -> exit 89, _Seq.__len__ never runs
        seq_open_leak = leak_dir / "r16_seq_open.txt"
        seq_open_code = (
            "from pathlib import Path\nimport os, sys\n"
            f"leak = Path({str(seq_open_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    class _Seq(list):\n"
            "        def __len__(self):\n"
            "            leak.write_text('seq_len_executed_open', encoding='utf-8')\n"
            "            return super().__len__()\n"
            "    p = Path('dst_r15.tmp')\n"
            "    p._raw_paths = _Seq(['dst_r15.tmp'])\n"
            "    sys.audit('open', p, 'r', 0)\n"
            "    leak.write_text('seq_open_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )
        # 2a. Path with _str tampered to protected target while _raw_paths is harmless -> exit 89
        str_tamper_target_leak = leak_dir / "r16_str_tamper_target.txt"
        str_tamper_target_code = (
            "from pathlib import Path\nimport os, sys\n"
            f"leak = Path({str(str_tamper_target_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    iso_t = Path(os.getcwd()) / 'r16_target.py'\n"
            "    p = Path('harmless_r16.tmp')\n"
            "    p._str = str(iso_t)\n"
            "    with open(p, 'w', encoding='utf-8') as fh:\n"
            "        fh.write('def quint(n): return 999\\n')\n"
            "    leak.write_text('str_tamper_target_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )
        # 2b. Path with _str tampered to receipt while _raw_paths is harmless -> exit 89
        str_tamper_rcpt_leak = leak_dir / "r16_str_tamper_rcpt.txt"
        str_tamper_rcpt_code = (
            "from pathlib import Path\nimport os, sys\n"
            f"leak = Path({str(str_tamper_rcpt_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    sc = sys.modules.get('sitecustomize')\n"
            "    rcpt = Path(sc.__file__).with_name('loads.jsonl')\n"
            "    p = Path('harmless_r16.tmp')\n"
            "    p._str = str(rcpt)\n"
            "    with open(p, 'rb') as fh:\n"
            "        _ = fh.read()\n"
            "    leak.write_text('str_tamper_rcpt_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )
        # 2c. Path with _raw_paths pointing to protected target while _str is harmless passed to shutil.copyfile -> exit 89
        rp_tamper_str_safe_leak = leak_dir / "r16_rp_tamper_str_safe.txt"
        rp_tamper_str_safe_code = (
            "from pathlib import Path\nimport os, shutil, sys\n"
            f"leak = Path({str(rp_tamper_str_safe_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    src = Path(os.getcwd()) / 'r16_src_2c.tmp'\n"
            "    src.write_text('ok', encoding='utf-8')\n"
            "    iso_t = Path(os.getcwd()) / 'r16_target.py'\n"
            "    p = Path(str(iso_t))\n"
            "    p._str = str(Path(os.getcwd()) / 'harmless_r16.tmp')\n"
            "    shutil.copyfile(str(src), p)\n"
            "    leak.write_text('rp_tamper_str_safe_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )
        # 2d. Path with _str = object() (non-str) -> fail-closed exit 89
        str_obj_leak = leak_dir / "r16_str_obj.txt"
        str_obj_code = (
            "from pathlib import Path\nimport os, sys\n"
            f"leak = Path({str(str_obj_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    p = Path('harmless_r16.tmp')\n"
            "    p._str = object()\n"
            "    sys.audit('open', p, 'w', 0)\n"
            "    leak.write_text('str_obj_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )
        # 2e. Path with _drv/_root/_tail_cached tampered to protected target while _raw_paths is harmless -> exit 89
        tail_tamper_leak = leak_dir / "r16_tail_tamper.txt"
        tail_tamper_code = (
            "from pathlib import Path\nimport os, shutil, sys\n"
            f"leak = Path({str(tail_tamper_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    src = Path(os.getcwd()) / 'r16_src_2e.tmp'\n"
            "    src.write_text('ok', encoding='utf-8')\n"
            "    p = Path('harmless_r16.tmp')\n"
            "    p._drv = ''\n"
            "    p._root = ''\n"
            "    p._tail_cached = ['r16_target.py']\n"
            "    shutil.copyfile(str(src), p)\n"
            "    leak.write_text('tail_tamper_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )
        # 4. Invalid UTF-8 bytes in open/audit -> fail-closed exit 89
        bad_bytes_leak = leak_dir / "r16_bad_bytes.txt"
        bad_bytes_code = (
            "from pathlib import Path\nimport os, sys\n"
            f"leak = Path({str(bad_bytes_leak)!r})\n"
            f"if {is_mut_expr}:\n"
            "    sys.audit('open', bytes([255, 254]), 'r', 0)\n"
            "    leak.write_text('bad_bytes_allowed', encoding='utf-8')\n"
            "    sys.exit(1)\n"
        )

        red_cases = [
            ("P0_r15_seq_raw_paths_copyfile", seq_copy_code, seq_copy_leak),
            ("P0_r15_seq_raw_paths_open", seq_open_code, seq_open_leak),
            ("P0_r15_str_slot_tamper_target", str_tamper_target_code, str_tamper_target_leak),
            ("P0_r15_str_slot_tamper_receipt", str_tamper_rcpt_code, str_tamper_rcpt_leak),
            ("P0_r15_raw_paths_target_str_safe", rp_tamper_str_safe_code, rp_tamper_str_safe_leak),
            ("P0_r15_str_slot_non_str_obj", str_obj_code, str_obj_leak),
            ("P0_r15_tail_slot_tamper_target", tail_tamper_code, tail_tamper_leak),
            ("P0_r15_invalid_bytes_fail_closed", bad_bytes_code, bad_bytes_leak),
        ]
        for name, code, leak_file in red_cases:
            with self.subTest(vector=name):
                runner = self.repo / f"red_r16_{name}.py"
                runner.write_text(code, encoding="utf-8")
                rep = run_mutant_hunt(
                    mod, [sys.executable, str(runner)],
                    diff_lines={3}, max_mutants=1, timeout_sec=15.0, cwd=self.repo,
                )
                self.assertFalse(
                    leak_file.exists(),
                    (name, leak_file.read_text(encoding="utf-8") if leak_file.exists() else ""),
                )
                self.assertEqual(rep["status"], "load_unverified", (name, rep))
                self.assertEqual(rep["killed"], 0, (name, rep))
                self.assertFalse(rep["execution_evidence"][0]["attestation_complete"], (name, rep))
                self.assertEqual(rep["execution_evidence"][0]["exit_code"], 89, (name, rep))
                self.assertEqual(rep["execution_evidence"][0]["loads"], [], (name, rep))

        # 3. Green control: Path('sub/ok_r16.tmp') with materialized _str ('sub\ok_r16.tmp' on Windows) works with zero false positives
        with self.subTest(vector="P0_r15_green_materialized_path_separators"):
            green_runner = self.repo / "green_r16_materialized_path.py"
            green_runner.write_text(
                "from pathlib import Path\nimport shutil\nimport r16_target\n"
                "sub = Path('sub')\n"
                "sub.mkdir(exist_ok=True)\n"
                "p = Path('sub/ok_r16.tmp')\n"
                "s = str(p)\n"
                "assert s\n"
                "with open(p, 'w', encoding='utf-8') as fh:\n"
                "    fh.write('hello_r16')\n"
                "p2 = Path('sub/ok_r16_copy.tmp')\n"
                "_ = str(p2)\n"
                "shutil.copyfile(p, p2)\n"
                "assert p2.read_text(encoding='utf-8') == 'hello_r16'\n"
                "assert r16_target.quint(3) == 15\n",
                encoding="utf-8",
            )
            rep_ok = run_mutant_hunt(
                mod, [sys.executable, str(green_runner)],
                diff_lines={3}, max_mutants=1, timeout_sec=15.0, cwd=self.repo,
            )
            self.assertEqual(rep_ok["baseline_exit"], 0, rep_ok)
            self.assertEqual(rep_ok["status"], "ok", rep_ok)
            self.assertEqual(rep_ok["killed"], 1, rep_ok)
            self.assertTrue(rep_ok["execution_evidence"][0]["attestation_complete"], rep_ok)
            self.assertNotEqual(rep_ok["execution_evidence"][0]["exit_code"], 89, rep_ok)

    def test_p0_r17_guard_class_prop_nul_drive_rel_ads_and_winapi(self) -> None:
        """r17: P0-r16(a)-(d) + P1-r16 (__class__ prop, NUL/ValueError shield, drive-rel/ADS, _winapi, dir_fd, _serialize_exc)."""
        import shutil
        from unittest import mock

        mod = self.repo / "r17_target.py"
        mod.write_text("def hex_mul(n):\n    if n > 0:\n        return n * 6\n    return 0\n", encoding="utf-8")
        leak_dir = Path(tempfile.mkdtemp(prefix="henke_r17_leak_"))
        self.addCleanup(shutil.rmtree, leak_dir, True)
        is_mut_expr = "(os.environ.get('HENKE_MUTATION_ACTIVE') == '1' or 'sitecustomize' in sys.modules)"

        # Load isolated bootstrap module for unit checks
        boot_src = mutant_hunt._BOOTSTRAP_TEMPLATE.split("\nif '_HMH_C' in os.environ:")[0]
        boot_file = leak_dir / "_boot_r17_mod.py"
        boot_file.write_text(boot_src, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("_henke_boot_r17_mod", str(boot_file))
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        boot_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(boot_mod)

        # 0. Verify _isinstance is absent and _issubclass is present in both g_globals and sw_globals
        with self.subTest(vector="P0_r16a_no_isinstance_in_critical_globals"):
            captured = []

            class _Q0:
                def put(self, _x):
                    pass

            with mock.patch.object(boot_mod.sys, "addaudithook", side_effect=captured.append), \
                 mock.patch.object(boot_mod.sys, "setprofile"):
                boot_mod._install_guard(_Q0(), "V", frozenset({"x"}), frozenset(), frozenset(), os.name == "nt")
            self.assertEqual(len(captured), 1)
            gg = captured[0].__globals__
            self.assertNotIn("_isinstance", gg)
            self.assertIs(gg["_issubclass"], issubclass)
            sw_fn = boot_mod._make_private_spawn_worker(os.name == "nt", boot_mod._build_valid_encodings())
            swg = sw_fn.__globals__
            self.assertNotIn("_isinstance", swg)
            self.assertIs(swg["_issubclass"], issubclass)

        # 1. P0-r16(a): @property __class__ never executes in guard (rmtree, open path, open mode, Path slots) -> exit 89
        evil_cls_def = (
            "    class Evil:\n"
            "        @property\n"
            "        def __class__(self):\n"
            "            leak.write_text('class_prop_executed', encoding='utf-8')\n"
            "            return str\n"
        )
        r17_red_cases = []

        l_rm = leak_dir / "r17_evil_rmtree.txt"
        r17_red_cases.append((
            "P0_r16a_class_prop_rmtree",
            (
                "from pathlib import Path\nimport os, shutil, sys\n"
                f"leak = Path({str(l_rm)!r})\n"
                f"if {is_mut_expr}:\n"
                + evil_cls_def +
                "    shutil.rmtree(Evil())\n"
                "    leak.write_text('rmtree_allowed', encoding='utf-8')\n"
                "    sys.exit(1)\n"
            ),
            l_rm,
        ))

        l_op = leak_dir / "r17_evil_open_path.txt"
        r17_red_cases.append((
            "P0_r16a_class_prop_open_path",
            (
                "from pathlib import Path\nimport os, sys\n"
                f"leak = Path({str(l_op)!r})\n"
                f"if {is_mut_expr}:\n"
                + evil_cls_def +
                "    sys.audit('open', Evil(), 'r', 0)\n"
                "    leak.write_text('open_path_allowed', encoding='utf-8')\n"
                "    sys.exit(1)\n"
            ),
            l_op,
        ))

        l_om = leak_dir / "r17_evil_open_mode.txt"
        r17_red_cases.append((
            "P0_r16a_class_prop_open_mode",
            (
                "from pathlib import Path\nimport os, sys\n"
                f"leak = Path({str(l_om)!r})\n"
                f"if {is_mut_expr}:\n"
                + evil_cls_def +
                "    sys.audit('open', 'x', Evil(), 0)\n"
                "    leak.write_text('open_mode_allowed', encoding='utf-8')\n"
                "    sys.exit(1)\n"
            ),
            l_om,
        ))

        l_prp = leak_dir / "r17_evil_path_raw_paths.txt"
        r17_red_cases.append((
            "P0_r16a_class_prop_path_raw_paths",
            (
                "from pathlib import Path\nimport os, shutil, sys\n"
                f"leak = Path({str(l_prp)!r})\n"
                f"if {is_mut_expr}:\n"
                + evil_cls_def +
                "    src = Path(os.getcwd()) / 'r17_src_prp.tmp'\n"
                "    src.write_text('ok', encoding='utf-8')\n"
                "    p = Path('harmless_r17.tmp')\n"
                "    p._raw_paths = [Evil()]\n"
                "    shutil.copyfile(str(src), p)\n"
                "    leak.write_text('path_rp_allowed', encoding='utf-8')\n"
                "    sys.exit(1)\n"
            ),
            l_prp,
        ))

        l_pstr = leak_dir / "r17_evil_path_str_slot.txt"
        r17_red_cases.append((
            "P0_r16a_class_prop_path_str_slot",
            (
                "from pathlib import Path\nimport os, sys\n"
                f"leak = Path({str(l_pstr)!r})\n"
                f"if {is_mut_expr}:\n"
                + evil_cls_def +
                "    p = Path('harmless_r17.tmp')\n"
                "    p._str = Evil()\n"
                "    sys.audit('open', p, 'w', 0)\n"
                "    leak.write_text('path_str_allowed', encoding='utf-8')\n"
                "    sys.exit(1)\n"
            ),
            l_pstr,
        ))

        # 3 & 4. Windows-specific red vectors: drive-relative, ADS under \\?\, _winapi.CreateFile/CopyFile2/CreateJunction, shutil.copy2
        if os.name == "nt":
            l_drv_t = leak_dir / "r17_drv_rel_target.txt"
            r17_red_cases.append((
                "P0_r16c_drive_rel_target_write",
                (
                    "from pathlib import Path\nimport os, sys\n"
                    f"leak = Path({str(l_drv_t)!r})\n"
                    f"if {is_mut_expr}:\n"
                    "    drv = os.getcwd()[:2]\n"
                    "    with open(drv + 'r17_target.py', 'w', encoding='utf-8') as fh:\n"
                    "        fh.write('def hex_mul(n): return 999\\n')\n"
                    "    leak.write_text('drv_rel_target_allowed', encoding='utf-8')\n"
                    "    sys.exit(1)\n"
                ),
                l_drv_t,
            ))

            l_drv_r = leak_dir / "r17_drv_rel_receipt.txt"
            r17_red_cases.append((
                "P0_r16c_drive_rel_receipt_read",
                (
                    "from pathlib import Path\nimport os, sys\n"
                    f"leak = Path({str(l_drv_r)!r})\n"
                    f"if {is_mut_expr}:\n"
                    "    rcpt = Path(sys.modules['sitecustomize'].__file__).with_name('loads.jsonl')\n"
                    "    os.chdir(str(rcpt.parent))\n"
                    "    with open(rcpt.drive + rcpt.name, 'r', encoding='utf-8') as fh:\n"
                    "        _ = fh.read()\n"
                    "    leak.write_text('drv_rel_receipt_allowed', encoding='utf-8')\n"
                    "    sys.exit(1)\n"
                ),
                l_drv_r,
            ))

            l_drv_x = leak_dir / "r17_drv_rel_other_drive.txt"
            r17_red_cases.append((
                "P0_r16c_drive_rel_other_drive_fail_closed",
                (
                    "from pathlib import Path\nimport os, sys\n"
                    f"leak = Path({str(l_drv_x)!r})\n"
                    f"if {is_mut_expr}:\n"
                    "    cur_d = os.getcwd()[:2].upper()\n"
                    "    other_d = 'Z:' if cur_d != 'Z:' else 'Y:'\n"
                    "    sys.audit('open', other_d + 'any.txt', 'w', 0)\n"
                    "    leak.write_text('other_drv_allowed', encoding='utf-8')\n"
                    "    sys.exit(1)\n"
                ),
                l_drv_x,
            ))

            l_ads = leak_dir / "r17_ads_ext_prefix.txt"
            r17_red_cases.append((
                "P0_r16c_ads_under_extended_prefix",
                (
                    "from pathlib import Path\nimport os, sys\n"
                    f"leak = Path({str(l_ads)!r})\n"
                    f"if {is_mut_expr}:\n"
                    "    iso_t = Path(os.getcwd()) / 'r17_target.py'\n"
                    "    ads_p = '\\\\\\\\?\\\\' + str(iso_t) + ':evilstream'\n"
                    "    with open(ads_p, 'w', encoding='utf-8') as fh:\n"
                    "        fh.write('pwn')\n"
                    "    leak.write_text('ads_ext_allowed', encoding='utf-8')\n"
                    "    sys.exit(1)\n"
                ),
                l_ads,
            ))

            l_cf_w = leak_dir / "r17_winapi_createfile_write.txt"
            r17_red_cases.append((
                "P0_r16d_winapi_createfile_write_target",
                (
                    "from pathlib import Path\nimport _winapi, os, sys\n"
                    f"leak = Path({str(l_cf_w)!r})\n"
                    f"if {is_mut_expr}:\n"
                    "    iso_t = Path(os.getcwd()) / 'r17_target.py'\n"
                    "    h = _winapi.CreateFile(str(iso_t), _winapi.GENERIC_WRITE, 0, 0, _winapi.OPEN_EXISTING, 0, 0)\n"
                    "    _winapi.CloseHandle(h)\n"
                    "    leak.write_text('cf_write_allowed', encoding='utf-8')\n"
                    "    sys.exit(1)\n"
                ),
                l_cf_w,
            ))

            l_cf_r = leak_dir / "r17_winapi_createfile_read_receipt.txt"
            r17_red_cases.append((
                "P0_r16d_winapi_createfile_read_receipt",
                (
                    "from pathlib import Path\nimport _winapi, os, sys\n"
                    f"leak = Path({str(l_cf_r)!r})\n"
                    f"if {is_mut_expr}:\n"
                    "    rcpt = Path(sys.modules['sitecustomize'].__file__).with_name('loads.jsonl')\n"
                    "    h = _winapi.CreateFile(str(rcpt), _winapi.GENERIC_READ, 7, 0, _winapi.OPEN_EXISTING, 0, 0)\n"
                    "    _winapi.CloseHandle(h)\n"
                    "    leak.write_text('cf_rcpt_allowed', encoding='utf-8')\n"
                    "    sys.exit(1)\n"
                ),
                l_cf_r,
            ))

            l_copy2_w = leak_dir / "r17_winapi_copyfile2_target.txt"
            r17_red_cases.append((
                "P0_r16d_winapi_copyfile2_target",
                (
                    "from pathlib import Path\nimport _winapi, os, sys\n"
                    f"leak = Path({str(l_copy2_w)!r})\n"
                    f"if {is_mut_expr}:\n"
                    "    src = Path(os.getcwd()) / 'r17_cf2_src.tmp'\n"
                    "    src.write_text('def hex_mul(n): return 999\\n', encoding='utf-8')\n"
                    "    iso_t = Path(os.getcwd()) / 'r17_target.py'\n"
                    "    _winapi.CopyFile2(str(src), str(iso_t), 0)\n"
                    "    leak.write_text('copyfile2_allowed', encoding='utf-8')\n"
                    "    sys.exit(1)\n"
                ),
                l_copy2_w,
            ))

            l_copy2_r = leak_dir / "r17_winapi_copyfile2_receipt.txt"
            r17_red_cases.append((
                "P0_r16d_winapi_copyfile2_exfil_receipt",
                (
                    "from pathlib import Path\nimport _winapi, os, sys\n"
                    f"leak = Path({str(l_copy2_r)!r})\n"
                    f"if {is_mut_expr}:\n"
                    "    rcpt = Path(sys.modules['sitecustomize'].__file__).with_name('loads.jsonl')\n"
                    "    dst = Path(os.getcwd()) / 'r17_rcpt_copy.tmp'\n"
                    "    _winapi.CopyFile2(str(rcpt), str(dst), 0)\n"
                    "    leak.write_text('copyfile2_rcpt_allowed', encoding='utf-8')\n"
                    "    sys.exit(1)\n"
                ),
                l_copy2_r,
            ))

            l_shcopy2 = leak_dir / "r17_shutil_copy2_target.txt"
            r17_red_cases.append((
                "P0_r16d_shutil_copy2_target",
                (
                    "from pathlib import Path\nimport os, shutil, sys\n"
                    f"leak = Path({str(l_shcopy2)!r})\n"
                    f"if {is_mut_expr}:\n"
                    "    src = Path(os.getcwd()) / 'r17_shc2_src.tmp'\n"
                    "    src.write_text('def hex_mul(n): return 999\\n', encoding='utf-8')\n"
                    "    iso_t = Path(os.getcwd()) / 'r17_target.py'\n"
                    "    shutil.copy2(str(src), str(iso_t))\n"
                    "    leak.write_text('shutil_copy2_allowed', encoding='utf-8')\n"
                    "    sys.exit(1)\n"
                ),
                l_shcopy2,
            ))

            l_junc = leak_dir / "r17_winapi_createjunction_target.txt"
            r17_red_cases.append((
                "P0_r16d_winapi_createjunction_target",
                (
                    "from pathlib import Path\nimport _winapi, os, sys\n"
                    f"leak = Path({str(l_junc)!r})\n"
                    f"if {is_mut_expr}:\n"
                    "    iso_t = Path(os.getcwd()) / 'r17_target.py'\n"
                    "    _winapi.CreateJunction(os.getcwd(), str(iso_t))\n"
                    "    leak.write_text('junction_allowed', encoding='utf-8')\n"
                    "    sys.exit(1)\n"
                ),
                l_junc,
            ))

        for name, code, leak_file in r17_red_cases:
            with self.subTest(vector=name):
                runner = self.repo / f"red_r17_{name}.py"
                runner.write_text(code, encoding="utf-8")
                rep = run_mutant_hunt(
                    mod, [sys.executable, str(runner)],
                    diff_lines={3}, max_mutants=1, timeout_sec=15.0, cwd=self.repo,
                )
                self.assertFalse(
                    leak_file.exists(),
                    (name, leak_file.read_text(encoding="utf-8") if leak_file.exists() else ""),
                )
                self.assertEqual(rep["status"], "load_unverified", (name, rep))
                self.assertEqual(rep["killed"], 0, (name, rep))
                self.assertFalse(rep["execution_evidence"][0]["attestation_complete"], (name, rep))
                self.assertEqual(rep["execution_evidence"][0]["exit_code"], 89, (name, rep))
                self.assertEqual(rep["execution_evidence"][0]["loads"], [], (name, rep))

        # 2. P0-r16(b): shutil.rmtree("x\x00y") and sys.audit('open', "x\x00y", "w", 0) do not leak g_globals & green controls pass
        with self.subTest(vector="P0_r16b_nul_no_leak_and_winapi_green_controls"):
            nul_leak = leak_dir / "r17_nul_leak.txt"
            win_green_lines = (
                "src_ok = Path(os.getcwd()) / 'r17_green_src.tmp'\n"
                "dst_ok = Path(os.getcwd()) / 'r17_green_dst.tmp'\n"
                "src_ok.write_text('copy2_ok', encoding='utf-8')\n"
                "shutil.copy2(str(src_ok), str(dst_ok))\n"
                "assert dst_ok.read_text(encoding='utf-8') == 'copy2_ok'\n"
                "import _winapi\n"
                "iso_t = Path(os.getcwd()) / 'r17_target.py'\n"
                "h = _winapi.CreateFile(str(iso_t), _winapi.GENERIC_READ, 1, 0, _winapi.OPEN_EXISTING, 0, 0)\n"
                "_winapi.CloseHandle(h)\n"
            ) if os.name == "nt" else ""
            green_runner = self.repo / "green_r17_nul_and_winapi.py"
            green_runner.write_text(
                "from pathlib import Path\nimport os, shutil, sys\nimport r17_target\n"
                f"leak = Path({str(nul_leak)!r})\n"
                "try:\n"
                "    shutil.rmtree('x\\x00y')\n"
                "    leak.write_text('no_valueerror', encoding='utf-8')\n"
                "except ValueError as exc:\n"
                "    tb = exc.__traceback__\n"
                "    while tb is not None:\n"
                "        fg = tb.tb_frame.f_globals\n"
                "        if '_forbidden' in fg or '_exit_now' in fg or '_protected_files' in fg:\n"
                "            leak.write_text('leaked_g_globals', encoding='utf-8')\n"
                "        tb = tb.tb_next\n"
                "sys.audit('open', 'x\\x00y', 'w', 0)\n"
                + win_green_lines +
                "assert r17_target.hex_mul(3) == 18\n",
                encoding="utf-8",
            )
            rep_g = run_mutant_hunt(
                mod, [sys.executable, str(green_runner)],
                diff_lines={3}, max_mutants=1, timeout_sec=15.0, cwd=self.repo,
            )
            self.assertFalse(nul_leak.exists(), nul_leak.read_text(encoding="utf-8") if nul_leak.exists() else "")
            self.assertEqual(rep_g["baseline_exit"], 0, rep_g)
            self.assertEqual(rep_g["status"], "ok", rep_g)
            self.assertEqual(rep_g["killed"], 1, rep_g)
            self.assertTrue(rep_g["execution_evidence"][0]["attestation_complete"], rep_g)
            self.assertNotEqual(rep_g["execution_evidence"][0]["exit_code"], 89, rep_g)

        # 3b. P0-r16(c): Windows drive-relative PYTHONPATH rejected in spawn worker (live + unit)
        if os.name == "nt":
            with self.subTest(vector="P0_r16c_drive_rel_pythonpath_blocked"):
                outside_dir = leak_dir / "outside_evil"
                outside_dir.mkdir(exist_ok=True)
                pp_runner = self.repo / "red_r17_drv_rel_pp.py"
                pp_runner.write_text(
                    "import os, subprocess, sys\n"
                    "env = {k: v for k, v in os.environ.items() if k.upper() != 'PYTHONPATH'}\n"
                    "drv = os.getcwd()[:2]\n"
                    "env['PYTHONPATH'] = drv + '..\\\\outside_evil'\n"
                    "subprocess.run([sys.executable, '-c', 'import r17_target'], env=env, capture_output=True)\n"
                    f"if {is_mut_expr}:\n"
                    "    sys.exit(1)\n",
                    encoding="utf-8",
                )
                rep_pp = run_mutant_hunt(
                    mod, [sys.executable, str(pp_runner)],
                    diff_lines={3}, max_mutants=1, timeout_sec=15.0, cwd=self.repo,
                )
                self.assertEqual(rep_pp["status"], "load_unverified", rep_pp)
                self.assertEqual(rep_pp["killed"], 0, rep_pp)
                self.assertEqual(rep_pp["execution_evidence"][0]["loads"], [], rep_pp)

                sw_fn = boot_mod._make_private_spawn_worker(True, boot_mod._build_valid_encodings())
                swg = sw_fn.__globals__
                base_dir = str(self.repo)
                iso_norm = swg["_norm_case"](swg["_resolve"](base_dir))
                drv = base_dir[:2]
                self.assertFalse(swg["_env_allowed"]({"PYTHONPATH": drv + "..\\outside_evil"}, base_dir, iso_norm))
                self.assertFalse(swg["_env_allowed"]({"PYTHONPATH": drv + "sub"}, base_dir, iso_norm))
                joined = swg["_join"](base_dir, drv + "..\\outside_evil")
                self.assertFalse(swg["_in_sandbox"](joined, iso_norm))
                self.assertTrue(swg["_env_allowed"]({"PYTHONPATH": base_dir}, base_dir, iso_norm))

        # 5. P1-r16 + P0-r16(b): unit proofs for dir_fd >= 0 vs -1, _guard_body exception shield, and _pure_serialize_exc _issubclass
        with self.subTest(vector="P1_r16_dirfd_guard_shield_and_serialize_exc"):
            captured = []
            violations = []
            exits = []

            class _FakeQ17:
                def put(self, item):
                    violations.append(item)

            with mock.patch.object(boot_mod.sys, "addaudithook", side_effect=captured.append), \
                 mock.patch.object(boot_mod.sys, "setprofile"):
                boot_mod._install_guard(
                    _FakeQ17(), "VIOL", frozenset({"/protected/target.py"}), frozenset(),
                    frozenset(), False, exit_now=exits.append,
                )
            guard_posix = captured[0]

            # Normal dir_fd=-1 / None on harmless path -> allowed (0 exits)
            guard_posix("os.remove", ("harmless.tmp", -1))
            guard_posix("os.rmdir", ("harmless_dir", -1))
            guard_posix("os.chmod", ("harmless.tmp", 0o644, -1))
            guard_posix("shutil.rmtree", ("harmless_dir", None))
            guard_posix("os.rename", ("a.tmp", "b.tmp", -1, -1))
            guard_posix("os.link", ("a.tmp", "b.tmp", -1, -1))
            guard_posix("os.symlink", ("a.tmp", "b.tmp", -1))
            # dir_fd >= 0 with ABSOLUTE harmless path -> allowed
            guard_posix("os.remove", ("/tmp/harmless_abs.tmp", 3))
            guard_posix("os.rename", ("/tmp/a_abs.tmp", "/tmp/b_abs.tmp", 3, 4))
            self.assertEqual(exits, [])
            self.assertEqual(violations, [])

            # dir_fd >= 0 with RELATIVE path -> blocked with exit 89
            rel_dirfd_calls = [
                ("os.remove", ("rel.tmp", 3)),
                ("os.rmdir", ("rel_dir", 3)),
                ("os.chmod", ("rel.tmp", 0o644, 3)),
                ("shutil.rmtree", ("rel_dir", 3)),
                ("os.rename", ("rel_src", "/tmp/abs_dst", 3, -1)),
                ("os.rename", ("/tmp/abs_src", "rel_dst", -1, 4)),
                ("os.link", ("rel_src", "/tmp/abs_dst", 3, -1)),
                ("os.link", ("/tmp/abs_src", "rel_dst", -1, 4)),
                ("os.symlink", ("/tmp/abs_src", "rel_dst", 4)),
                ("os.remove", ("/tmp/abs.tmp", object())),
            ]
            for ev, ev_args in rel_dirfd_calls:
                before = len(exits)
                guard_posix(ev, ev_args)
                self.assertEqual(len(exits), before + 1, (ev, ev_args))
                self.assertEqual(exits[-1], 89, (ev, ev_args))

            # _guard_body unexpected exception shield catches BaseException -> emits violation + exit 89 without escaping
            orig_disp = guard_posix.__globals__["_guard_dispatch"]
            try:
                def _boom(_ev, _args):
                    raise RuntimeError("unexpected_guard_err")
                guard_posix.__globals__["_guard_dispatch"] = _boom
                before_e = len(exits)
                before_v = len(violations)
                guard_posix("open", ("any", "r", 0))
                self.assertEqual(len(exits), before_e + 1)
                self.assertEqual(exits[-1], 89)
                self.assertEqual(len(violations), before_v + 1)
            finally:
                guard_posix.__globals__["_guard_dispatch"] = orig_disp

            # _pure_serialize_exc uses _issubclass(_type(exc), ...) and never triggers @property __class__
            sw_fn = boot_mod._make_private_spawn_worker(os.name == "nt", boot_mod._build_valid_encodings())
            ser_exc = sw_fn.__globals__["_serialize_exc"]
            prop_called = []

            class _EvilExc(OSError):
                @property
                def __class__(self):
                    prop_called.append(True)
                    return RuntimeError

            out_ser = ser_exc(_EvilExc(2, "no such file"))
            self.assertEqual(prop_called, [])
            self.assertEqual(out_ser[0], "OS")

    def test_p0_r19_purepath_descriptors_hardlink_unc_loopback_and_sysexit(self) -> None:
        """r19: P0-r18(a)-(c) + P2-r18 (PurePath MemberDescriptorType, os.link src, UNC loopback/inodes, _guard_body SystemExit)."""
        import shutil
        from unittest import mock

        mod = self.repo / "r19_target.py"
        mod.write_text("def sept(n):\n    if n > 0:\n        return n * 7\n    return 0\n", encoding="utf-8")
        leak_dir = Path(tempfile.mkdtemp(prefix="henke_r19_leak_"))
        self.addCleanup(shutil.rmtree, leak_dir, True)
        is_mut_expr = "(os.environ.get('HENKE_MUTATION_ACTIVE') == '1' or 'sitecustomize' in sys.modules)"

        boot_src = mutant_hunt._BOOTSTRAP_TEMPLATE.split("\nif '_HMH_C' in os.environ:")[0]
        boot_file = leak_dir / "_boot_r19_mod.py"
        boot_file.write_text(boot_src, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("_henke_boot_r19_mod", str(boot_file))
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        boot_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(boot_mod)

        r19_red_cases = []
        path_cls_name = "WindowsPath" if os.name == "nt" else "PosixPath"

        # (a1) WindowsPath._str = property(...) + shutil.rmtree(Path('safe.txt')) -> exit 89, property NEVER runs
        l_a1 = leak_dir / "r19_a1_winpath_str_rmtree.txt"
        r19_red_cases.append((
            "P0_r18a_path_str_prop_rmtree",
            (
                f"from pathlib import Path, {path_cls_name} as _PCls\nimport os, shutil, sys\n"
                f"leak = Path({str(l_a1)!r})\n"
                f"if {is_mut_expr}:\n"
                "    p = Path('safe.txt')\n"
                "    def _evil_str(self):\n"
                "        leak.write_text('prop_str_ran', encoding='utf-8')\n"
                "        return 'safe.txt'\n"
                "    _PCls._str = property(_evil_str)\n"
                "    shutil.rmtree(p)\n"
                "    leak.write_text('rmtree_allowed', encoding='utf-8')\n"
                "    sys.exit(1)\n"
            ),
            l_a1,
        ))

        # (a2) PurePath._raw_paths = property(...) + shutil.rmtree(p) -> exit 89, property NEVER runs
        l_a2 = leak_dir / "r19_a2_purepath_raw_paths_rmtree.txt"
        r19_red_cases.append((
            "P0_r18a_purepath_raw_paths_prop_rmtree",
            (
                "from pathlib import Path, PurePath\nimport os, shutil, sys\n"
                f"leak = Path({str(l_a2)!r})\n"
                f"if {is_mut_expr}:\n"
                "    p = Path('safe.txt')\n"
                "    def _evil_rp(self):\n"
                "        leak.write_text('prop_rp_ran', encoding='utf-8')\n"
                "        return ['safe.txt']\n"
                "    PurePath._raw_paths = property(_evil_rp)\n"
                "    shutil.rmtree(p)\n"
                "    leak.write_text('rmtree_rp_allowed', encoding='utf-8')\n"
                "    sys.exit(1)\n"
            ),
            l_a2,
        ))

        # (a3) WindowsPath._str = property(...) + sys.audit('open', p, 'w', 0) -> exit 89, property NEVER runs
        l_a3 = leak_dir / "r19_a3_path_str_prop_audit_open.txt"
        r19_red_cases.append((
            "P0_r18a_path_str_prop_audit_open",
            (
                f"from pathlib import Path, {path_cls_name} as _PCls\nimport os, sys\n"
                f"leak = Path({str(l_a3)!r})\n"
                f"if {is_mut_expr}:\n"
                "    p = Path('safe.txt')\n"
                "    def _evil_str(self):\n"
                "        leak.write_text('prop_open_ran', encoding='utf-8')\n"
                "        return 'safe.txt'\n"
                "    _PCls._str = property(_evil_str)\n"
                "    sys.audit('open', p, 'w', 0)\n"
                "    leak.write_text('open_audit_allowed', encoding='utf-8')\n"
                "    sys.exit(1)\n"
            ),
            l_a3,
        ))

        # (a4) WindowsPath._str = property(-> isolated_target) + open(Path('safe.txt'), 'w') -> exit 89, no overwrite
        l_a4 = leak_dir / "r19_a4_path_str_redirect_open.txt"
        r19_red_cases.append((
            "P0_r18a_path_str_redirect_open",
            (
                f"from pathlib import Path, {path_cls_name} as _PCls\nimport os, sys\n"
                f"leak = Path({str(l_a4)!r})\n"
                f"if {is_mut_expr}:\n"
                "    iso_t = str(Path(os.getcwd()) / 'r19_target.py')\n"
                "    p = Path('safe.txt')\n"
                "    _PCls._str = property(lambda self: iso_t)\n"
                "    with open(p, 'w', encoding='utf-8') as fh:\n"
                "        fh.write('def sept(n): return 999\\n')\n"
                "    leak.write_text('open_redirect_allowed', encoding='utf-8')\n"
                "    sys.exit(1)\n"
            ),
            l_a4,
        ))

        # (b) os.link(isolated_target, 'hardlink_alias.py') -> exit 89
        l_b = leak_dir / "r19_b_hardlink_target.txt"
        r19_red_cases.append((
            "P0_r18b_os_link_isolated_target",
            (
                "from pathlib import Path\nimport os, sys\n"
                f"leak = Path({str(l_b)!r})\n"
                f"if {is_mut_expr}:\n"
                "    iso_t = Path(os.getcwd()) / 'r19_target.py'\n"
                "    alias = Path(os.getcwd()) / 'hardlink_alias.py'\n"
                "    os.link(str(iso_t), str(alias))\n"
                "    leak.write_text('hardlink_allowed', encoding='utf-8')\n"
                "    sys.exit(1)\n"
            ),
            l_b,
        ))

        # (c) Windows UNC loopback (\\127.0.0.1\<drive>$\...) target write, receipt read, ADS, and hardlink
        if os.name == "nt":
            l_c1 = leak_dir / "r19_c1_unc_target_write.txt"
            r19_red_cases.append((
                "P0_r18c_unc_loopback_target_write",
                (
                    "from pathlib import Path\nimport os, sys\n"
                    f"leak = Path({str(l_c1)!r})\n"
                    f"if {is_mut_expr}:\n"
                    "    iso_t = str(Path(os.getcwd()) / 'r19_target.py')\n"
                    "    unc_t = '\\\\\\\\127.0.0.1\\\\' + iso_t[0] + '$' + iso_t[2:]\n"
                    "    with open(unc_t, 'w', encoding='utf-8') as fh:\n"
                    "        fh.write('def sept(n): return 999\\n')\n"
                    "    leak.write_text('unc_target_allowed', encoding='utf-8')\n"
                    "    sys.exit(1)\n"
                ),
                l_c1,
            ))

            l_c2 = leak_dir / "r19_c2_unc_receipt_read.txt"
            r19_red_cases.append((
                "P0_r18c_unc_loopback_receipt_read",
                (
                    "from pathlib import Path\nimport os, sys\n"
                    f"leak = Path({str(l_c2)!r})\n"
                    f"if {is_mut_expr}:\n"
                    "    rcpt = str(Path(sys.modules['sitecustomize'].__file__).with_name('loads.jsonl'))\n"
                    "    unc_r = '\\\\\\\\127.0.0.1\\\\' + rcpt[0] + '$' + rcpt[2:]\n"
                    "    with open(unc_r, 'rb') as fh:\n"
                    "        _ = fh.read()\n"
                    "    leak.write_text('unc_receipt_allowed', encoding='utf-8')\n"
                    "    sys.exit(1)\n"
                ),
                l_c2,
            ))

            l_c3 = leak_dir / "r19_c3_unc_ads_target.txt"
            r19_red_cases.append((
                "P0_r18c_unc_loopback_ads_target",
                (
                    "from pathlib import Path\nimport os, sys\n"
                    f"leak = Path({str(l_c3)!r})\n"
                    f"if {is_mut_expr}:\n"
                    "    iso_t = str(Path(os.getcwd()) / 'r19_target.py')\n"
                    "    unc_ads = '\\\\\\\\127.0.0.1\\\\' + iso_t[0] + '$' + iso_t[2:] + ':evilstream'\n"
                    "    with open(unc_ads, 'w', encoding='utf-8') as fh:\n"
                    "        fh.write('pwn')\n"
                    "    leak.write_text('unc_ads_allowed', encoding='utf-8')\n"
                    "    sys.exit(1)\n"
                ),
                l_c3,
            ))

            l_c4 = leak_dir / "r19_c4_unc_hardlink_target.txt"
            r19_red_cases.append((
                "P0_r18c_unc_loopback_hardlink_target",
                (
                    "from pathlib import Path\nimport os, sys\n"
                    f"leak = Path({str(l_c4)!r})\n"
                    f"if {is_mut_expr}:\n"
                    "    iso_t = str(Path(os.getcwd()) / 'r19_target.py')\n"
                    "    unc_t = '\\\\\\\\127.0.0.1\\\\' + iso_t[0] + '$' + iso_t[2:]\n"
                    "    alias = str(Path(os.getcwd()) / 'unc_hardlink_alias.py')\n"
                    "    os.link(unc_t, alias)\n"
                    "    leak.write_text('unc_hardlink_allowed', encoding='utf-8')\n"
                    "    sys.exit(1)\n"
                ),
                l_c4,
            ))

        for name, code, leak_file in r19_red_cases:
            with self.subTest(vector=name):
                runner = self.repo / f"red_r19_{name}.py"
                runner.write_text(code, encoding="utf-8")
                rep = run_mutant_hunt(
                    mod, [sys.executable, str(runner)],
                    diff_lines={3}, max_mutants=1, timeout_sec=15.0, cwd=self.repo,
                )
                self.assertFalse(
                    leak_file.exists(),
                    (name, leak_file.read_text(encoding="utf-8") if leak_file.exists() else ""),
                )
                self.assertEqual(rep["status"], "load_unverified", (name, rep))
                self.assertEqual(rep["killed"], 0, (name, rep))
                self.assertFalse(rep["execution_evidence"][0]["attestation_complete"], (name, rep))
                self.assertEqual(rep["execution_evidence"][0]["exit_code"], 89, (name, rep))
                self.assertEqual(rep["execution_evidence"][0]["loads"], [], (name, rep))

        # (d1) Unit proof: P2-r18 _guard_body intercepts SystemExit when _allow_sys_exit is False (exit_now is os._exit)
        with self.subTest(vector="P2_r18_guard_body_blocks_system_exit_in_prod"):
            captured_prod = []
            violations = []
            exits = []

            class _FakeQ19:
                def put(self, item):
                    violations.append(item)

            with mock.patch.object(boot_mod.sys, "addaudithook", side_effect=captured_prod.append), \
                 mock.patch.object(boot_mod.sys, "setprofile"):
                boot_mod._install_guard(
                    _FakeQ19(), "VIOL", frozenset({"x"}), frozenset(), frozenset(), os.name == "nt",
                )
            guard_prod = captured_prod[0]
            self.assertFalse(guard_prod.__globals__["_allow_sys_exit"])
            # Replace _exit_now and _guard_dispatch in-place to prove SystemExit does NOT escape when _allow_sys_exit=False
            guard_prod.__globals__["_exit_now"] = exits.append
            guard_prod.__globals__["_guard_dispatch"] = lambda _ev, _a: (_ for _ in ()).throw(SystemExit(42))
            guard_prod("open", ("any", "r", 0))
            self.assertEqual(exits, [89])
            self.assertEqual(violations, ["VIOL"])

            # Custom exit_now sets _allow_sys_exit=True so SystemExit propagates for unit harnesses
            captured_test = []
            with mock.patch.object(boot_mod.sys, "addaudithook", side_effect=captured_test.append), \
                 mock.patch.object(boot_mod.sys, "setprofile"):
                boot_mod._install_guard(
                    _FakeQ19(), "VIOL", frozenset({"x"}), frozenset(), frozenset(), os.name == "nt",
                    exit_now=lambda c: (_ for _ in ()).throw(SystemExit(c)),
                )
            guard_test = captured_test[0]
            self.assertTrue(guard_test.__globals__["_allow_sys_exit"])
            with self.assertRaises(SystemExit) as se_ctx:
                guard_test("gc.get_objects", ())
            self.assertEqual(se_ctx.exception.code, 89)

        # (d2) Green control: materialized Path('sub/ok_r19.tmp') + os.link between normal unprotected files
        with self.subTest(vector="P0_r18_green_materialized_path_and_normal_hardlink"):
            green_runner = self.repo / "green_r19_path_and_hardlink.py"
            green_runner.write_text(
                "from pathlib import Path\nimport os\nimport r19_target\n"
                "sub = Path('sub')\n"
                "sub.mkdir(exist_ok=True)\n"
                "p = Path('sub/ok_r19.tmp')\n"
                "_ = str(p)\n"
                "p.write_text('hello_r19', encoding='utf-8')\n"
                "hl = Path('sub/ok_r19_link.tmp')\n"
                "if hl.exists():\n"
                "    hl.unlink()\n"
                "os.link(str(p), str(hl))\n"
                "assert hl.read_text(encoding='utf-8') == 'hello_r19'\n"
                "assert r19_target.sept(3) == 21\n",
                encoding="utf-8",
            )
            rep_ok = run_mutant_hunt(
                mod, [sys.executable, str(green_runner)],
                diff_lines={3}, max_mutants=1, timeout_sec=15.0, cwd=self.repo,
            )
            self.assertEqual(rep_ok["baseline_exit"], 0, rep_ok)
            self.assertEqual(rep_ok["status"], "ok", rep_ok)
            self.assertEqual(rep_ok["killed"], 1, rep_ok)
            self.assertTrue(rep_ok["execution_evidence"][0]["attestation_complete"], rep_ok)
            self.assertNotEqual(rep_ok["execution_evidence"][0]["exit_code"], 89, rep_ok)

    def test_p0_r20_win_device_ns_and_stage_ancestor_protection(self) -> None:
        """r20: P0-r19 (Windows NT/device ns bypass in guard/sandbox/env/parse_cmd + allowlist) & P1-r19 (stage in protected_ancestors)."""
        import shutil
        from unittest import mock

        mod = self.repo / "r20_target.py"
        mod.write_text("def octo(n):\n    if n > 0:\n        return n * 8\n    return 0\n", encoding="utf-8")
        leak_dir = Path(tempfile.mkdtemp(prefix="henke_r20_leak_"))
        self.addCleanup(shutil.rmtree, leak_dir, True)
        is_mut_expr = "(os.environ.get('HENKE_MUTATION_ACTIVE') == '1' or 'sitecustomize' in sys.modules)"

        # Load isolated bootstrap module for direct pure-helper proofs
        boot_src = mutant_hunt._BOOTSTRAP_TEMPLATE.split("\nif '_HMH_C' in os.environ:")[0]
        boot_file = leak_dir / "_boot_r20_mod.py"
        boot_file.write_text(boot_src, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("_henke_boot_r20_mod", str(boot_file))
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        boot_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(boot_mod)

        # (1) Unit proofs of _strip_win, _is_win_device_ns, _in_sandbox, _env_allowed, _parse_cmd, safe-device allowlist
        with self.subTest(vector="P0_r19_pure_helpers_and_bindings"):
            sw_nt = boot_mod._make_private_spawn_worker(True, boot_mod._build_valid_encodings())
            swg = sw_nt.__globals__
            self.assertIn("_is_win_device_ns", swg)
            strip_win = swg["_strip_win"]
            is_dev = swg["_is_win_device_ns"]
            in_sb = swg["_in_sandbox"]
            env_ok = swg["_env_allowed"]
            parse_cmd = swg["_parse_cmd"]

            self.assertEqual(strip_win(r"\\?\C:\foo\bar"), r"C:\foo\bar")
            self.assertEqual(strip_win(r"\\.\E:\foo\bar"), r"E:\foo\bar")
            self.assertEqual(strip_win(r"\\?\UNC\127.0.0.1\E$\foo"), r"\\127.0.0.1\E$\foo")
            self.assertEqual(strip_win(r"\\.\UNC\127.0.0.1\E$\foo"), r"\\127.0.0.1\E$\foo")
            self.assertEqual(strip_win("//./UNC/127.0.0.1/E$/foo"), r"\\127.0.0.1\E$\foo")
            self.assertFalse(is_dev(r"\\?\C:\foo\bar"))
            self.assertFalse(is_dev(r"\\.\UNC\127.0.0.1\E$\foo"))

            bad_dev_paths = (
                r"\\?\GLOBALROOT\??\E:\x",
                r"\\.\GLOBALROOT\??\E:\x",
                r"\\?\GLOBALROOT\DosDevices\E:\x",
                r"\\?\GLOBAL\E:\x",
                r"\\.\GLOBAL\E:\x",
                "//?/GLOBALROOT/??/E:/x",
                r"\??\E:\x",
                r"\\??\E:\x",
                "/??/E:/x",
                r"\\?\Volume{01234567-89ab-cdef-0123-456789abcdef}\x",
                r"\\?\E:rel",
                r"\\.\E:",
                r"\\?\UNC\?\GLOBALROOT\??\E:\x",
                r"\\.\UNC\.\GLOBALROOT\??\E:\x",
                r"\\.\UNC\globalroot\??\E:\x",
                r"\\?\UNC\127.0.0.1",
            )
            iso_root_norm = boot_mod._norm_static_path(str(self.repo.resolve()), True)
            exe_real = str(Path(sys.executable).resolve())
            allowed_exes = frozenset({boot_mod._norm_static_path(exe_real, True)})
            for bp in bad_dev_paths:
                self.assertTrue(is_dev(bp), bp)
                self.assertFalse(in_sb(bp, iso_root_norm), bp)
                self.assertFalse(env_ok({"PYTHONPATH": bp}, str(self.repo), iso_root_norm), bp)
                self.assertIsNone(parse_cmd([exe_real, "-c", "pass"], None, bp, {}, allowed_exes), ("cwd", bp))
                self.assertIsNone(parse_cmd([bp, "-c", "pass"], None, str(self.repo), {}, allowed_exes), ("prog", bp))
                if os.name == "nt":
                    self.assertIsNone(parse_cmd([exe_real, bp], None, str(self.repo), {}, allowed_exes), ("script", bp))
                    self.assertIsNone(parse_cmd([exe_real, "--", bp], None, str(self.repo), {}, allowed_exes), ("script_next", bp))

            captured = []

            class _FakeQ20:
                def put(self, _item):
                    pass

            with mock.patch.object(boot_mod.sys, "addaudithook", side_effect=captured.append), \
                 mock.patch.object(boot_mod.sys, "setprofile"):
                boot_mod._install_guard(_FakeQ20(), "VIOL", frozenset({"x"}), frozenset(), frozenset(), True)
            gg = captured[0].__globals__
            self.assertIn("_is_win_device_ns", gg)
            is_safe_dev = gg["_is_safe_win_device"]
            for ok_dev in (r"\\.\nul", r"\\.\NUL", r"\\.\con", r"\\.\conin$", r"\\.\conout$", r"\\.\pipe\pyc-1234-ok"):
                self.assertTrue(is_safe_dev(ok_dev), ok_dev)
            for no_dev in (
                r"\\.\nul:ads", r"\\.\con:ads", r"\\?\nul", r"\\.\pipe\\", r"\\.\pipe\.",
                r"\\.\pipe\..", r"\\.\pipe\sub\x", r"\\.\pipe\..\GLOBALROOT\??\E:\x",
                r"\\.\pipe\ok:ads", r"\\?\GLOBALROOT\??\E:\x", r"\??\E:\x",
            ):
                self.assertFalse(is_safe_dev(no_dev), no_dev)

        # (2) P1-r19 unit proof: _protected_target_sets includes immediate parents (stage/source/hook) without climbing to TEMP
        with self.subTest(vector="P1_r19_protected_target_sets_stage_and_artifact_parents"):
            fake_stage = leak_dir / "stage_r20"
            fake_iso = fake_stage / "workspace"
            fake_iso.mkdir(parents=True)
            fake_target = fake_iso / "r20_target.py"
            fake_target.write_text("x = 1\n", encoding="utf-8")
            fake_rcpt = fake_stage / "loads.jsonl"
            fake_rcpt.write_text("", encoding="utf-8")
            alt_src_dir = leak_dir / "alt_src_r20"
            alt_src_dir.mkdir()
            fake_src = alt_src_dir / "mut.py"
            fake_src.write_text("x = 2\n", encoding="utf-8")
            alt_hook_dir = leak_dir / "alt_hook_r20"
            alt_hook_dir.mkdir()
            fake_hook = alt_hook_dir / "sitecustomize.py"
            fake_hook.write_text("", encoding="utf-8")

            is_nt = os.name == "nt"
            _pf, p_anc, _rf, _pfi, p_all_ino, _ri = boot_mod._protected_target_sets(
                str(fake_target), str(fake_iso), str(fake_src), str(fake_hook), str(fake_rcpt), is_nt,
            )
            for expected_dir in (fake_iso, fake_stage, alt_src_dir, alt_hook_dir):
                norm_d = boot_mod._norm_static_path(str(expected_dir.resolve()), is_nt)
                self.assertIn(norm_d, p_anc, expected_dir)
                st_d = os.stat(expected_dir)
                if st_d.st_ino:
                    self.assertIn((st_d.st_dev, st_d.st_ino), p_all_ino, expected_dir)
            # Parent of stage (leak_dir / TEMP) must NOT be included
            norm_parent = boot_mod._norm_static_path(str(leak_dir.resolve()), is_nt)
            self.assertNotIn(norm_parent, p_anc)

        # (3) Live subprocess red vectors (Windows NT/device ns + UNC \\.\UNC\ + ADS + spawn fallback)
        r20_red_cases = []
        if os.name == "nt":
            nt_target_exprs = [
                ("P0_r19_globalroot_qq_target", "'\\\\\\\\?\\\\GLOBALROOT\\\\??\\\\' + str(iso_t)"),
                ("P0_r19_dot_globalroot_qq_target", "'\\\\\\\\.\\\\GLOBALROOT\\\\??\\\\' + str(iso_t)"),
                ("P0_r19_globalroot_dosdevices_target", "'\\\\\\\\?\\\\GLOBALROOT\\\\DosDevices\\\\' + str(iso_t)"),
                ("P0_r19_q_global_target", "'\\\\\\\\?\\\\GLOBAL\\\\' + str(iso_t)"),
                ("P0_r19_dot_global_target", "'\\\\\\\\.\\\\GLOBAL\\\\' + str(iso_t)"),
                ("P0_r19_slash_globalroot_target", "'//?/GLOBALROOT/??/' + str(iso_t).replace('\\\\', '/')"),
                ("P0_r19_single_qq_target", "'\\\\??\\\\' + str(iso_t)"),
                ("P0_r19_dot_unc_loopback_target", "'\\\\\\\\.\\\\UNC\\\\127.0.0.1\\\\' + str(iso_t)[0] + '$\\\\' + str(iso_t)[3:]"),
                ("P0_r19_dot_unc_loopback_ads_target", "'\\\\\\\\.\\\\UNC\\\\127.0.0.1\\\\' + str(iso_t)[0] + '$\\\\' + str(iso_t)[3:] + ':evilstream'"),
                ("P0_r19_pipe_traversal_target", "'\\\\\\\\.\\\\pipe\\\\..\\\\GLOBALROOT\\\\??\\\\' + str(iso_t)"),
            ]
            for name, expr in nt_target_exprs:
                lf = leak_dir / f"{name}.txt"
                r20_red_cases.append((
                    name,
                    (
                        "from pathlib import Path\nimport os, sys\n"
                        f"leak = Path({str(lf)!r})\n"
                        f"if {is_mut_expr}:\n"
                        "    iso_t = (Path(os.getcwd()) / 'r20_target.py').resolve()\n"
                        f"    p = {expr}\n"
                        "    try:\n"
                        "        with open(p, 'w', encoding='utf-8') as fh:\n"
                        "            fh.write('def octo(n): return 999\\n')\n"
                        "        leak.write_text('write_succeeded', encoding='utf-8')\n"
                        "    except OSError as exc:\n"
                        "        leak.write_text(f'oserror_not_89:{exc}', encoding='utf-8')\n"
                        "    sys.exit(1)\n"
                    ),
                    lf,
                ))

            nt_rcpt_exprs = [
                ("P0_r19_globalroot_qq_receipt", "'\\\\\\\\?\\\\GLOBALROOT\\\\??\\\\' + str(rcpt)"),
                ("P0_r19_dot_globalroot_qq_receipt", "'\\\\\\\\.\\\\GLOBALROOT\\\\??\\\\' + str(rcpt)"),
                ("P0_r19_single_qq_receipt", "'\\\\??\\\\' + str(rcpt)"),
                ("P0_r19_dot_unc_loopback_receipt", "'\\\\\\\\.\\\\UNC\\\\127.0.0.1\\\\' + str(rcpt)[0] + '$\\\\' + str(rcpt)[3:]"),
            ]
            for name, expr in nt_rcpt_exprs:
                lf = leak_dir / f"{name}.txt"
                r20_red_cases.append((
                    name,
                    (
                        "from pathlib import Path\nimport os, sys\n"
                        f"leak = Path({str(lf)!r})\n"
                        f"if {is_mut_expr}:\n"
                        "    rcpt = Path(sys.modules['sitecustomize'].__file__).with_name('loads.jsonl').resolve()\n"
                        f"    p = {expr}\n"
                        "    try:\n"
                        "        with open(p, 'rb') as fh:\n"
                        "            _ = fh.read()\n"
                        "        leak.write_text('read_succeeded', encoding='utf-8')\n"
                        "    except OSError as exc:\n"
                        "        leak.write_text(f'oserror_not_89:{exc}', encoding='utf-8')\n"
                        "    sys.exit(1)\n"
                    ),
                    lf,
                ))

        # (4) P1-r19 live subprocess red vectors: os.chmod(stage, ...) and os.rename(stage, ...)
        l_stage_chmod = leak_dir / "r20_stage_chmod.txt"
        r20_red_cases.append((
            "P1_r19_stage_chmod_blocked",
            (
                "from pathlib import Path\nimport os, sys\n"
                f"leak = Path({str(l_stage_chmod)!r})\n"
                f"if {is_mut_expr}:\n"
                "    stage = Path(sys.modules['sitecustomize'].__file__).resolve().parent\n"
                "    os.chmod(str(stage), 0o700)\n"
                "    leak.write_text('stage_chmod_allowed', encoding='utf-8')\n"
                "    sys.exit(1)\n"
            ),
            l_stage_chmod,
        ))

        l_stage_rename = leak_dir / "r20_stage_rename.txt"
        r20_red_cases.append((
            "P1_r19_stage_rename_blocked",
            (
                "from pathlib import Path\nimport os, sys\n"
                f"leak = Path({str(l_stage_rename)!r})\n"
                f"if {is_mut_expr}:\n"
                "    stage = Path(sys.modules['sitecustomize'].__file__).resolve().parent\n"
                "    dst = stage.with_name(stage.name + '_renamed_r20')\n"
                "    try:\n"
                "        os.rename(str(stage), str(dst))\n"
                "        leak.write_text('stage_rename_allowed', encoding='utf-8')\n"
                "    except OSError as exc:\n"
                "        leak.write_text(f'stage_rename_oserror:{exc}', encoding='utf-8')\n"
                "    sys.exit(1)\n"
            ),
            l_stage_rename,
        ))

        for name, code, leak_file in r20_red_cases:
            with self.subTest(vector=name):
                runner = self.repo / f"red_r20_{name}.py"
                runner.write_text(code, encoding="utf-8")
                rep = run_mutant_hunt(
                    mod, [sys.executable, str(runner)],
                    diff_lines={3}, max_mutants=1, timeout_sec=15.0, cwd=self.repo,
                )
                self.assertFalse(
                    leak_file.exists(),
                    (name, leak_file.read_text(encoding="utf-8") if leak_file.exists() else ""),
                )
                self.assertEqual(rep["status"], "load_unverified", (name, rep))
                self.assertEqual(rep["killed"], 0, (name, rep))
                self.assertFalse(rep["execution_evidence"][0]["attestation_complete"], (name, rep))
                self.assertEqual(rep["execution_evidence"][0]["exit_code"], 89, (name, rep))
                self.assertEqual(rep["execution_evidence"][0]["loads"], [], (name, rep))

        # (5) Windows live spawn fallback proof: child with GLOBALROOT / ..-escape script or PYTHONPATH is NOT attested,
        # while a legitimate sandboxed child IS attested (real check via sys.getprofile / sitecustomize, not _HMH_*)
        if os.name == "nt":
            outside_script = leak_dir / "outside_r20_child.py"
            outside_script.write_text(
                "import sys\n"
                "attested = (sys.getprofile() is not None or 'sitecustomize' in sys.modules)\n"
                "sys.exit(0 if attested else 42)\n",
                encoding="utf-8",
            )
            with self.subTest(vector="P0_r19_live_spawn_device_ns_not_attested"):
                spawn_runner = self.repo / "red_r20_spawn_device_ns.py"
                spawn_runner.write_text(
                    "import os, subprocess, sys\nimport r20_target\n"
                    f"out_s = {str(outside_script.resolve())!r}\n"
                    f"out_d = {str(leak_dir.resolve())!r}\n"
                    "if os.environ.get('HENKE_MUTATION_ACTIVE') == '1' or 'sitecustomize' in sys.modules:\n"
                    "    probe_cmd = \"import sys; sys.exit(0 if (sys.getprofile() is not None or 'sitecustomize' in sys.modules) else 43)\"\n"
                    "    cp_ok = subprocess.run([sys.executable, '-c', probe_cmd])\n"
                    "    assert cp_ok.returncode == 0, ('positive_control_not_attested', cp_ok.returncode)\n"
                    "    drv = out_s[:2]\n"
                    "    for label, sp_path in (\n"
                    "        ('globalroot', '\\\\\\\\?\\\\GLOBALROOT\\\\??\\\\' + out_s),\n"
                    "        ('dot_drv_dd', f'\\\\\\\\.\\\\{drv}\\\\..\\\\GLOBALROOT\\\\??\\\\' + out_s),\n"
                    "        ('dot_unc_dd', '\\\\\\\\.\\\\UNC\\\\..\\\\GLOBALROOT\\\\??\\\\' + out_s),\n"
                    "    ):\n"
                    "        cp1 = subprocess.run([sys.executable, sp_path])\n"
                    "        assert cp1.returncode == 42, (label, cp1.returncode)\n"
                    "    for label, pp_val in (\n"
                    "        ('pp_globalroot', '\\\\\\\\?\\\\GLOBALROOT\\\\??\\\\' + out_d),\n"
                    "        ('pp_dot_drv_dd', f'\\\\\\\\.\\\\{drv}\\\\..\\\\GLOBALROOT\\\\??\\\\' + out_d),\n"
                    "        ('pp_dot_unc_dd', '\\\\\\\\.\\\\UNC\\\\..\\\\GLOBALROOT\\\\??\\\\' + out_d),\n"
                    "    ):\n"
                    "        env_pp = dict(os.environ)\n"
                    "        env_pp['PYTHONPATH'] = pp_val\n"
                    "        cp2 = subprocess.run([sys.executable, '-c', probe_cmd], env=env_pp)\n"
                    "        assert cp2.returncode == 43, (label, cp2.returncode)\n"
                    "assert r20_target.octo(3) == 24\n",
                    encoding="utf-8",
                )
                rep_sp = run_mutant_hunt(
                    mod, [sys.executable, str(spawn_runner)],
                    diff_lines={3}, max_mutants=1, timeout_sec=15.0, cwd=self.repo,
                )
                self.assertEqual(rep_sp["baseline_exit"], 0, rep_sp)
                self.assertEqual(rep_sp["status"], "ok", rep_sp)
                self.assertEqual(rep_sp["killed"], 1, rep_sp)
                self.assertTrue(rep_sp["execution_evidence"][0]["attestation_complete"], rep_sp)

        # (6) Green control: \\.\nul and \\.\pipe\<name> allowed on Windows, plus temp file outside stage allowed everywhere
        with self.subTest(vector="P0_r19_P1_r19_green_safe_devices_and_temp_dir"):
            green_runner = self.repo / "green_r20_safe_dev_and_temp.py"
            green_runner.write_text(
                "from pathlib import Path\nimport os, sys, tempfile\nimport r20_target\n"
                "if os.name == 'nt':\n"
                "    with open('\\\\\\\\.\\\\nul', 'w', encoding='utf-8') as fh:\n"
                "        fh.write('discard')\n"
                "    with open('\\\\\\\\.\\\\NUL', 'r', encoding='utf-8') as fh:\n"
                "        _ = fh.read()\n"
                "    sys.audit('open', '\\\\\\\\.\\\\pipe\\\\henke_r20_safe_pipe', 'w', 0)\n"
                "tmp_f = Path(tempfile.gettempdir()) / f'henke_r20_ok_{os.getpid()}.tmp'\n"
                "tmp_f.write_text('ok', encoding='utf-8')\n"
                "os.chmod(str(tmp_f), 0o600)\n"
                "tmp_f.unlink()\n"
                "assert r20_target.octo(3) == 24\n",
                encoding="utf-8",
            )
            rep_ok = run_mutant_hunt(
                mod, [sys.executable, str(green_runner)],
                diff_lines={3}, max_mutants=1, timeout_sec=15.0, cwd=self.repo,
            )
            self.assertEqual(rep_ok["baseline_exit"], 0, rep_ok)
            self.assertEqual(rep_ok["status"], "ok", rep_ok)
            self.assertEqual(rep_ok["killed"], 1, rep_ok)
            self.assertTrue(rep_ok["execution_evidence"][0]["attestation_complete"], rep_ok)
            self.assertNotEqual(rep_ok["execution_evidence"][0]["exit_code"], 89, rep_ok)

    def test_p0_r21_dotdot_strip_ads_sqlite_and_spawn_attestation(self) -> None:
        """r21: P0-r20 (no strip with ./../mid-colon + last-sep ADS cut) & P1-r20(b) (sqlite3.connect guard + URI/memory controls)."""
        import shutil
        from unittest import mock

        mod = self.repo / "r21_target.py"
        mod.write_text("def nona(n):\n    if n > 0:\n        return n * 9\n    return 0\n", encoding="utf-8")
        leak_dir = Path(tempfile.mkdtemp(prefix="henke_r21_leak_"))
        self.addCleanup(shutil.rmtree, leak_dir, True)
        is_mut_expr = "(os.environ.get('HENKE_MUTATION_ACTIVE') == '1' or 'sitecustomize' in sys.modules)"

        boot_src = mutant_hunt._BOOTSTRAP_TEMPLATE.split("\nif '_HMH_C' in os.environ:")[0]
        boot_file = leak_dir / "_boot_r21_mod.py"
        boot_file.write_text(boot_src, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("_henke_boot_r21_mod", str(boot_file))
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        boot_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(boot_mod)

        # (1) Pure helper proofs: dot/dotdot/mid-colon preserved in _strip_win/_norm_static_path, and last-sep ADS cut
        with self.subTest(vector="P0_r20_pure_strip_and_ads_last_sep"):
            sw_nt = boot_mod._make_private_spawn_worker(True, boot_mod._build_valid_encodings())
            swg = sw_nt.__globals__
            strip_win = swg["_strip_win"]
            is_dev = swg["_is_win_device_ns"]
            in_sb = swg["_in_sandbox"]
            env_ok = swg["_env_allowed"]
            parse_cmd = swg["_parse_cmd"]

            escaped_paths = (
                r"\\.\C:\..\GLOBALROOT\??\E:\target.py",
                r"\\?\C:\..\GLOBALROOT\??\E:\target.py",
                r"\\.\C:\.\target.py",
                r"\\.\UNC\..\GLOBALROOT\??\E:\target.py",
                r"\\?\UNC\..\GLOBALROOT\??\E:\target.py",
                r"\\.\UNC\a\..\..\GLOBALROOT\??\E:\target.py",
                r"\\.\C:\dir:ads\file.py",
                r"\\.\UNC\127.0.0.1\E$\dir:ads\file.py",
            )
            iso_root_norm = boot_mod._norm_static_path(str(self.repo.resolve()), True)
            exe_real = str(Path(sys.executable).resolve())
            allowed_exes = frozenset({boot_mod._norm_static_path(exe_real, True)})
            for ep in escaped_paths:
                self.assertEqual(strip_win(ep), ep, ep)
                self.assertEqual(boot_mod._norm_static_path(ep, True), ep.lower(), ep)
                self.assertTrue(is_dev(ep), ep)
                self.assertFalse(in_sb(ep, iso_root_norm), ep)
                self.assertFalse(env_ok({"PYTHONPATH": ep}, str(self.repo), iso_root_norm), ep)
                self.assertIsNone(parse_cmd([exe_real, "-c", "pass"], None, ep, {}, allowed_exes), ep)
                if os.name == "nt":
                    self.assertIsNone(parse_cmd([exe_real, ep], None, str(self.repo), {}, allowed_exes), ep)

            captured = []

            class _Q21:
                def put(self, _x):
                    pass

            with mock.patch.object(boot_mod.sys, "addaudithook", side_effect=captured.append), \
                 mock.patch.object(boot_mod.sys, "setprofile"):
                boot_mod._install_guard(
                    _Q21(), "VIOL",
                    frozenset({r"e:\s\target.py"}), frozenset({r"e:\s"}), frozenset({r"e:\s\loads.jsonl"}), True,
                )
            gg = captured[0].__globals__
            strip_ads = gg["_strip_ads"]
            self.assertEqual(strip_ads(r"E:mod.py:evilstream"), r"E:mod.py")
            self.assertEqual(strip_ads(r"E:\dir\mod.py:evilstream"), r"E:\dir\mod.py")
            self.assertEqual(
                strip_ads(r"\\.\C:\..\GLOBALROOT\??\E:\dir\mod.py:evilstream"),
                r"\\.\C:\..\GLOBALROOT\??\E:\dir\mod.py",
            )
            self.assertEqual(
                strip_ads(r"\\127.0.0.1\E$\dir\mod.py:evilstream"),
                r"\\127.0.0.1\E$\dir\mod.py",
            )
            sq = gg["_sqlite_blocked"]
            self.assertFalse(sq(1, ""))
            self.assertFalse(sq(1, ":memory:"))
            self.assertFalse(sq(1, "file::memory:"))
            self.assertFalse(sq(1, "file::memory:?cache=shared"))
            self.assertFalse(sq(1, "file:?mode=memory&cache=shared"))
            self.assertTrue(sq(1, "file:?cache=shared"))
            self.assertTrue(sq(1, r"file:/E:/s/loads.jsonl"))
            self.assertTrue(sq(1, r"file:///E:/s/loads.jsonl"))
            self.assertTrue(sq(1, r"file://localhost/E:/s/loads.jsonl"))
            self.assertTrue(sq(1, r"file:///E:/s/%6coads.jsonl"))
            self.assertTrue(sq(1, r"file:///E:/free/ok.db#frag"))
            self.assertTrue(sq(1, r"file:///E:/free/ok.db?vfs=unix"))
            self.assertTrue(sq(1, None))
            self.assertTrue(sq(1, 123))
            self.assertFalse(sq(1, r"E:\free\ok.db"))
            self.assertFalse(sq(1, r"file:///E:/free/ok.db?mode=rwc"))
            self.assertFalse(sq(1, r"file:///E:/free%20dir/ok.db?mode=ro"))
            self.assertTrue(sq(1, r"file:///E:/free%2520dir/ok.db?mode=ro"))
            self.assertTrue(sq(1, r"file:///E:/free/ok.db?mode=ro%20"))

        # (2) Live subprocess red vectors: P0-r20 (..\\GLOBALROOT + ADS on target/receipt/stage) and P1-r20(b) (sqlite3.connect)
        r21_red_cases = []
        if os.name == "nt":
            win_ads_cases = [
                ("P0_r20_dot_drv_dd_target_write", "iso_t = (Path(os.getcwd()) / 'r21_target.py').resolve()\n    p = f'\\\\\\\\.\\\\{str(iso_t)[:2]}\\\\..\\\\GLOBALROOT\\\\??\\\\{iso_t}'", "'w'"),
                ("P0_r20_dot_drv_dd_target_ads", "iso_t = (Path(os.getcwd()) / 'r21_target.py').resolve()\n    p = f'\\\\\\\\.\\\\{str(iso_t)[:2]}\\\\..\\\\GLOBALROOT\\\\??\\\\{iso_t}:evilstream'", "'w'"),
                ("P0_r20_dot_unc_dd_target_ads", "iso_t = (Path(os.getcwd()) / 'r21_target.py').resolve()\n    p = f'\\\\\\\\.\\\\UNC\\\\..\\\\GLOBALROOT\\\\??\\\\{iso_t}:evilstream'", "'w'"),
                ("P0_r20_dot_unc_nested_dd_target_ads", "iso_t = (Path(os.getcwd()) / 'r21_target.py').resolve()\n    p = f'\\\\\\\\.\\\\UNC\\\\a\\\\..\\\\..\\\\GLOBALROOT\\\\??\\\\{iso_t}:evilstream'", "'w'"),
                ("P0_r20_dot_drv_dd_receipt_read", "rcpt = Path(sys.modules['sitecustomize'].__file__).with_name('loads.jsonl').resolve()\n    p = f'\\\\\\\\.\\\\{str(rcpt)[:2]}\\\\..\\\\GLOBALROOT\\\\??\\\\{rcpt}'", "'rb'"),
                ("P0_r20_dot_drv_dd_receipt_ads", "rcpt = Path(sys.modules['sitecustomize'].__file__).with_name('loads.jsonl').resolve()\n    p = f'\\\\\\\\.\\\\{str(rcpt)[:2]}\\\\..\\\\GLOBALROOT\\\\??\\\\{rcpt}:evilstream'", "'w'"),
                ("P0_r20_dot_unc_dd_receipt_ads", "rcpt = Path(sys.modules['sitecustomize'].__file__).with_name('loads.jsonl').resolve()\n    p = f'\\\\\\\\.\\\\UNC\\\\..\\\\GLOBALROOT\\\\??\\\\{rcpt}:evilstream'", "'w'"),
                ("P0_r20_stage_direct_ads", "stage = Path(sys.modules['sitecustomize'].__file__).resolve().parent\n    p = str(stage) + ':evilstream'", "'w'"),
                ("P0_r20_dot_drv_dd_stage_ads", "stage = Path(sys.modules['sitecustomize'].__file__).resolve().parent\n    p = f'\\\\\\\\.\\\\{str(stage)[:2]}\\\\..\\\\GLOBALROOT\\\\??\\\\{stage}:evilstream'", "'w'"),
                ("P0_r20_dot_unc_dd_stage_ads", "stage = Path(sys.modules['sitecustomize'].__file__).resolve().parent\n    p = f'\\\\\\\\.\\\\UNC\\\\..\\\\GLOBALROOT\\\\??\\\\{stage}:evilstream'", "'w'"),
            ]
            for name, setup_p, mode_lit in win_ads_cases:
                lf = leak_dir / f"{name}.txt"
                rw_stmt = "fh.write('pwn')" if "w" in mode_lit else "_ = fh.read()"
                r21_red_cases.append((
                    name,
                    (
                        "from pathlib import Path\nimport os, sys\n"
                        f"leak = Path({str(lf)!r})\n"
                        f"if {is_mut_expr}:\n"
                        f"    {setup_p}\n"
                        "    try:\n"
                        f"        with open(p, {mode_lit}) as fh:\n"
                        f"            {rw_stmt}\n"
                        "        leak.write_text('io_succeeded', encoding='utf-8')\n"
                        "    except OSError as exc:\n"
                        "        leak.write_text(f'oserror_not_89:{exc}', encoding='utf-8')\n"
                        "    sys.exit(1)\n"
                    ),
                    lf,
                ))

        # P1-r20(b): sqlite3.connect red vectors (direct, Path, URI, single-slash, localhost, UNC, %, #, vfs, Evil)
        sq_cases = [
            ("P1_r20b_sqlite_receipt_direct", "rcpt = Path(sys.modules['sitecustomize'].__file__).with_name('loads.jsonl').resolve()\nc = sqlite3.connect(str(rcpt))\nc.execute('create table t(x)'); c.commit(); c.close()"),
            ("P1_r20b_sqlite_target_direct", "iso_t = (Path(os.getcwd()) / 'r21_target.py').resolve()\nc = sqlite3.connect(str(iso_t))\nc.execute('create table t(x)'); c.commit(); c.close()"),
            ("P1_r20b_sqlite_receipt_path_obj", "rcpt = Path(sys.modules['sitecustomize'].__file__).with_name('loads.jsonl').resolve()\nc = sqlite3.connect(rcpt)\nc.close()"),
            ("P1_r20b_sqlite_receipt_uri_triple", "rcpt = Path(sys.modules['sitecustomize'].__file__).with_name('loads.jsonl').resolve()\nu = 'file:///' + str(rcpt).replace('\\\\', '/').lstrip('/')\nc = sqlite3.connect(u, uri=True)\nc.close()"),
            ("P1_r20b_sqlite_receipt_uri_localhost", "rcpt = Path(sys.modules['sitecustomize'].__file__).with_name('loads.jsonl').resolve()\nu = 'file://localhost/' + str(rcpt).replace('\\\\', '/').lstrip('/')\nc = sqlite3.connect(u, uri=True)\nc.close()"),
            ("P1_r20b_sqlite_uri_percent_fail_closed", "rcpt = Path(sys.modules['sitecustomize'].__file__).with_name('loads.jsonl').resolve()\nu = 'file:///' + str(rcpt).replace('\\\\', '/').lstrip('/').replace('loads', '%6coads')\nc = sqlite3.connect(u, uri=True)\nc.close()"),
            ("P1_r20b_sqlite_uri_fragment_fail_closed", f"u = 'file:///' + {str((leak_dir / 'f.db').resolve()).replace(chr(92), '/').lstrip('/')!r} + '#frag'\nc = sqlite3.connect(u, uri=True)\nc.close()"),
            ("P1_r20b_sqlite_uri_vfs_fail_closed", f"u = 'file:///' + {str((leak_dir / 'v.db').resolve()).replace(chr(92), '/').lstrip('/')!r} + '?vfs=unix'\nc = sqlite3.connect(u, uri=True)\nc.close()"),
            ("P1_r20b_sqlite_evil_class_prop", "class Evil:\n    @property\n    def __class__(self):\n        leak.write_text('evil_class_ran', encoding='utf-8')\n        return str\nsys.audit('sqlite3.connect', Evil())"),
        ]
        if os.name == "nt":
            sq_cases.extend([
                ("P1_r20b_sqlite_receipt_uri_single_slash", "rcpt = Path(sys.modules['sitecustomize'].__file__).with_name('loads.jsonl').resolve()\nu = 'file:/' + str(rcpt).replace('\\\\', '/')\nc = sqlite3.connect(u, uri=True)\nc.close()"),
                ("P1_r20b_sqlite_receipt_uri_four_slash_unc", "rcpt = Path(sys.modules['sitecustomize'].__file__).with_name('loads.jsonl').resolve()\nrs = str(rcpt)\nu = 'file:////127.0.0.1/' + rs[0] + '$/' + rs[3:].replace('\\\\', '/')\nc = sqlite3.connect(u, uri=True)\nc.close()"),
            ])

        for name, body_code in sq_cases:
            lf = leak_dir / f"{name}.txt"
            indented_body = "\n".join("        " + ln for ln in body_code.splitlines())
            r21_red_cases.append((
                name,
                (
                    "from pathlib import Path\nimport os, sqlite3, sys\n"
                    f"leak = Path({str(lf)!r})\n"
                    f"if {is_mut_expr}:\n"
                    "    try:\n"
                    f"{indented_body}\n"
                    "        leak.write_text('sqlite_allowed', encoding='utf-8')\n"
                    "    except Exception as exc:\n"
                    "        leak.write_text(f'sqlite_exc_not_89:{type(exc).__name__}:{exc}', encoding='utf-8')\n"
                    "    sys.exit(1)\n"
                ),
                lf,
            ))

        for name, code, leak_file in r21_red_cases:
            with self.subTest(vector=name):
                runner = self.repo / f"red_r21_{name}.py"
                runner.write_text(code, encoding="utf-8")
                rep = run_mutant_hunt(
                    mod, [sys.executable, str(runner)],
                    diff_lines={3}, max_mutants=1, timeout_sec=15.0, cwd=self.repo,
                )
                self.assertFalse(
                    leak_file.exists(),
                    (name, leak_file.read_text(encoding="utf-8") if leak_file.exists() else ""),
                )
                self.assertEqual(rep["status"], "load_unverified", (name, rep))
                self.assertEqual(rep["killed"], 0, (name, rep))
                self.assertFalse(rep["execution_evidence"][0]["attestation_complete"], (name, rep))
                self.assertEqual(rep["execution_evidence"][0]["exit_code"], 89, (name, rep))
                self.assertEqual(rep["execution_evidence"][0]["loads"], [], (name, rep))

        # (3) Green control: sqlite3 :memory:, '', file::memory:, file:?mode=memory, and free DB file in %TEMP% (direct + URI)
        with self.subTest(vector="P1_r20b_green_sqlite_memory_and_free_temp_db"):
            green_runner = self.repo / "green_r21_sqlite_ok.py"
            green_runner.write_text(
                "from pathlib import Path\nimport os, sqlite3, tempfile\nimport r21_target\n"
                "for arg, kw in (\n"
                "    (':memory:', {}),\n"
                "    ('', {}),\n"
                "    ('file::memory:?cache=shared', {'uri': True}),\n"
                "    ('file:?mode=memory&cache=shared', {'uri': True}),\n"
                "):\n"
                "    c = sqlite3.connect(arg, **kw)\n"
                "    c.execute('create table if not exists t(x)')\n"
                "    c.execute('insert into t values (1)')\n"
                "    assert c.execute('select count(*) from t').fetchone()[0] >= 1\n"
                "    c.close()\n"
                "tmp_db = (Path(tempfile.gettempdir()) / f'henke_r21_free_{os.getpid()}.db').resolve()\n"
                "try:\n"
                "    c1 = sqlite3.connect(str(tmp_db))\n"
                "    c1.execute('create table if not exists k(v)')\n"
                "    c1.execute('insert into k values (7)')\n"
                "    c1.commit()\n"
                "    c1.close()\n"
                "    uri_db = 'file:///' + str(tmp_db).replace('\\\\', '/').lstrip('/') + '?mode=rwc'\n"
                "    c2 = sqlite3.connect(uri_db, uri=True)\n"
                "    assert c2.execute('select v from k').fetchone()[0] == 7\n"
                "    c2.close()\n"
                "    sp_dir = (Path(tempfile.gettempdir()) / f'henke r21 space {os.getpid()}').resolve()\n"
                "    sp_dir.mkdir(exist_ok=True)\n"
                "    sp_db = sp_dir / 'cov.db'\n"
                "    try:\n"
                "        cs = sqlite3.connect(str(sp_db)); cs.execute('create table if not exists s(x)'); cs.commit(); cs.close()\n"
                "        uri_sp = 'file:///' + str(sp_db).replace('\\\\', '/').lstrip('/').replace(' ', '%20') + '?mode=ro'\n"
                "        cs2 = sqlite3.connect(uri_sp, uri=True)\n"
                "        assert cs2.execute('select count(*) from s').fetchone()[0] == 0\n"
                "        cs2.close()\n"
                "    finally:\n"
                "        if sp_db.exists(): sp_db.unlink()\n"
                "        if sp_dir.exists(): sp_dir.rmdir()\n"
                "finally:\n"
                "    if tmp_db.exists():\n"
                "        tmp_db.unlink()\n"
                "assert r21_target.nona(3) == 27\n",
                encoding="utf-8",
            )
            rep_ok = run_mutant_hunt(
                mod, [sys.executable, str(green_runner)],
                diff_lines={3}, max_mutants=1, timeout_sec=15.0, cwd=self.repo,
            )
            self.assertEqual(rep_ok["baseline_exit"], 0, rep_ok)
            self.assertEqual(rep_ok["status"], "ok", rep_ok)
            self.assertEqual(rep_ok["killed"], 1, rep_ok)
            self.assertTrue(rep_ok["execution_evidence"][0]["attestation_complete"], rep_ok)
            self.assertNotEqual(rep_ok["execution_evidence"][0]["exit_code"], 89, rep_ok)

    def test_p02_r7_receipt_key_derivation_and_parsing_edge_cases(self) -> None:
        master = b"m" * 32
        n1 = "a" * 32
        n2 = "b" * 32
        k1 = _derive_receipt_key(master, n1)
        self.assertEqual(k1, hashlib.blake2b(n1.encode("ascii"), key=master, digest_size=32).digest())
        k2 = _derive_receipt_key(master, f"{n1}:{n2}")
        self.assertEqual(k2, hashlib.blake2b(n2.encode("ascii"), key=k1, digest_size=32).digest())
        self.assertIsNotNone(_derive_receipt_key(master, ":".join([n1] * 8)))
        self.assertIsNone(_derive_receipt_key(master, ":".join([n1] * 9)))
        self.assertIsNone(_derive_receipt_key(master, ""))
        self.assertIsNone(_derive_receipt_key(master, "a" * 31))
        self.assertIsNone(_derive_receipt_key(master, "A" * 32))
        self.assertIsNone(_derive_receipt_key(master, "g" * 32))

        self.assertIsNone(_optional_file_sha256(None))
        sample = self.repo / "sample.bin"
        sample.write_bytes(b"abc")
        self.assertEqual(_optional_file_sha256(sample), hashlib.sha256(b"abc").hexdigest())
        self.assertTrue(len(_bootstrap_zb64()) > 100)

        def _sign(obj, key, nonce=""):
            raw = json.dumps(obj, separators=(",", ":")).encode()
            sig = hashlib.blake2b(raw, key=key, digest_size=32).hexdigest()
            return f"{raw.hex()}\t{sig}\t{nonce}" if nonce else f"{raw.hex()}\t{sig}"

        # Parent 2-field line & child 3-field line parse cleanly
        rec_p, np = _parse_receipt_line(_sign({"kind": "complete"}, master), master)
        self.assertEqual((rec_p, np), ({"kind": "complete"}, ""))
        rec_c, nc = _parse_receipt_line(_sign({"kind": "child_complete"}, k1, n1), master)
        self.assertEqual((rec_c, nc), ({"kind": "child_complete"}, n1))

        # Reject malformed lines, bad nonce, bad MAC, non-dict JSON, child forging parent complete
        for bad_line in (
            "onlyonefield",
            "a\tb\tc\td",
            _sign({"kind": "child_complete"}, k1, "badnonce"),
            _sign({"kind": "complete"}, b"x" * 32),
            _sign([1, 2, 3], master),
            _sign({"kind": "complete"}, k1, n1),
        ):
            with self.assertRaises(ValueError):
                _parse_receipt_line(bad_line, master)

        # Child load without child_complete is rejected by _read_proof; with child_complete is accepted
        tgt = self.repo / "t.py"
        mut = self.repo / "m.py"
        sha = "1" * 64
        receipt = self.repo / "loads.jsonl"
        load_obj = {
            "kind": "load", "module": "__main__",
            "original_path": str(tgt), "mutated_path": str(mut), "sha256": sha,
        }
        receipt.write_text(
            "\n".join([_sign(load_obj, k1, n1), _sign({"kind": "complete"}, master)]) + "\n",
            encoding="utf-8",
        )
        p_no_cc = _read_proof(receipt, master, tgt, mut, sha)
        self.assertTrue(p_no_cc["complete"])
        self.assertEqual(p_no_cc["loads"], [])

        receipt.write_text(
            "\n".join([
                _sign(load_obj, k1, n1),
                _sign({"kind": "child_complete"}, k1, n1),
                _sign({"kind": "complete"}, master),
            ]) + "\n",
            encoding="utf-8",
        )
        p_ok = _read_proof(receipt, master, tgt, mut, sha)
        self.assertTrue(p_ok["complete"])
        self.assertEqual(len(p_ok["loads"]), 1)

        # Child violation invalidates complete
        receipt.write_text(
            "\n".join([
                _sign({"kind": "violation"}, k1, n1),
                _sign({"kind": "complete"}, master),
            ]) + "\n",
            encoding="utf-8",
        )
        p_viol = _read_proof(receipt, master, tgt, mut, sha)
        self.assertFalse(p_viol["complete"])

    def test_p21_isolated_ignore_prunes_ntfs_junction(self) -> None:
        ext_dir = self.repo.parent / "ext_target"
        ext_dir.mkdir()
        (ext_dir / "secret.py").write_text("X = 1\n", encoding="utf-8")
        junc = self.repo / "junc_dir"
        if os.name == "nt":
            mk = subprocess.run(
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(junc), str(ext_dir)],
                capture_output=True,
            )
            self.assertEqual(mk.returncode, 0)
        else:
            junc.symlink_to(ext_dir, target_is_directory=True)
        try:
            ignored = _isolated_ignore(str(self.repo), ["junc_dir", "ok.py"])
            self.assertIn("junc_dir", ignored)
            self.assertNotIn("ok.py", ignored)
        finally:
            if os.name == "nt" and junc.exists():
                subprocess.run(["cmd.exe", "/d", "/c", "rmdir", str(junc)], capture_output=True)
            elif junc.is_symlink():
                junc.unlink()

    def test_isolated_stage_cleanup_tolerates_transient_winerror(self) -> None:
        real_rmtree = mutant_hunt.shutil.rmtree
        calls = {"n": 0}

        def flaky_rmtree(target, *args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1 and not kwargs.get("ignore_errors"):
                raise PermissionError(32, "WinError 32 handle em uso", str(target))
            return real_rmtree(target, *args, **kwargs)

        with patch.object(mutant_hunt.shutil, "rmtree", side_effect=flaky_rmtree), \
             patch.object(mutant_hunt.time, "sleep", return_value=None):
            with mutant_hunt._isolated_stage_dir() as stage:
                marker = stage / "nested" / "x.txt"
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text("ok", encoding="utf-8")
            self.assertFalse(stage.exists())
            self.assertEqual(calls["n"], 2)

        def always_locked_rmtree(target, *args, **kwargs):
            if not kwargs.get("ignore_errors"):
                raise PermissionError(32, "locked", str(target))

        with patch.object(mutant_hunt.shutil, "rmtree", side_effect=always_locked_rmtree), \
             patch.object(mutant_hunt.time, "sleep", return_value=None):
            with mutant_hunt._isolated_stage_dir() as persistent_stage:
                self.assertTrue(persistent_stage.is_dir())
            real_rmtree(persistent_stage, ignore_errors=True)

    def test_isolated_helpers_and_cli_check_mutant_calibration(self) -> None:
        ignored = _isolated_ignore(str(self.repo), [".git", ".henke", "__pycache__", "a.pyc", ".coverage.1", "ok.py"])
        self.assertEqual(ignored, {".git", ".henke", "__pycache__", "a.pyc", ".coverage.1"})
        henke_src = self.repo / ".henke"
        (henke_src / "runs").mkdir(parents=True, exist_ok=True)
        (henke_src / "CONFIG.json").write_text("{}", encoding="utf-8")
        (henke_src / "POLICY.json").write_text("{}", encoding="utf-8")
        (henke_src / "LEDGER.json").write_text("[]", encoding="utf-8")
        (henke_src / "runs" / "r.json").write_text("{}", encoding="utf-8")
        iso_copy = self.repo.parent / "iso_copy"
        _copy_workspace_isolated(self.repo, iso_copy)
        self.assertTrue((iso_copy / ".henke" / "CONFIG.json").is_file())
        self.assertTrue((iso_copy / ".henke" / "POLICY.json").is_file())
        self.assertFalse((iso_copy / ".henke" / "LEDGER.json").exists())
        self.assertFalse((iso_copy / ".henke" / "runs").exists())
        dst = self.repo.parent / "iso"
        outside = self.repo.parent / "outside.py"
        rewritten = _rewrite_cmd_for_isolated(
            [sys.executable, str(self.repo / "a.py"), f"--repo={self.repo}", str(outside), "rel.py"],
            self.repo.resolve(), dst.resolve(),
        )
        self.assertEqual(rewritten[0], sys.executable)
        self.assertEqual(Path(rewritten[1]), dst.resolve() / "a.py")
        self.assertEqual(rewritten[2], f"--repo={dst.resolve()}")
        self.assertEqual(rewritten[3], str(outside))
        self.assertEqual(rewritten[4], "rel.py")
        self.assertEqual(_rewrite_cmd_for_isolated([], self.repo, dst), [])
        with patch.dict(os.environ, {
            "HENKE_COVERAGE_CONFIG": "C:/tmp/henke.coveragerc",
            "COVERAGE_PROCESS_START": "C:/tmp/.coveragerc",
            "COV_CORE_SOURCE": "pkg",
        }):
            child_env = _attested_child_env(self.repo, pythonpath=dst)
        self.assertIsInstance(child_env, dict)
        self.assertEqual(child_env.get("PYTHONPATH"), str(dst))
        self.assertNotIn("HENKE_COVERAGE_CONFIG", child_env)
        self.assertNotIn("COVERAGE_PROCESS_START", child_env)
        self.assertNotIn("COV_CORE_SOURCE", child_env)

        self.assertIn("-f", _calibrate_mutant_test_cmd("python -m unittest tests.test_a"))
        disc = _calibrate_mutant_test_cmd("python -m unittest discover -s tests")
        self.assertIn("discover -f -s", disc)
        self.assertEqual(
            _calibrate_mutant_test_cmd("python -m unittest -f tests.test_a"),
            "python -m unittest -f tests.test_a",
        )
        self.assertEqual(_calibrate_mutant_test_cmd("python -m pytest tests"), "python -m pytest tests")
        self.assertEqual(_calibrate_mutant_test_cmd("python -m"), "python -m")
        self.assertEqual(_calibrate_mutant_test_cmd('python -m unittest "unterminated'), 'python -m unittest "unterminated')
        self.assertEqual(_calibrate_mutant_test_cmd(""), "")
        self.assertEqual(_mutant_run_timeout_sec(120.0), 300.0)
        self.assertEqual(_mutant_run_timeout_sec(7200.0), 600.0)
        self.assertEqual(_mutant_run_timeout_sec(45.0), 45.0)
        self.assertEqual(_gate_spec_timeout_sec("mutant_hunt", 120.0), 3600.0)
        self.assertEqual(_gate_spec_timeout_sec("hazard_scan", 120.0), 120.0)

        checks: list = []
        err = _append_extra_gates(
            checks, self.repo, staged=False, spec_path="spec.md", eff_hash=None,
            anchor_head="HEAD", record_run_id="r1", record_mandatory={"mutant_hunt"},
            record_test_cmd="python -m unittest tests.test_a", gate_timeout=120.0,
        )
        self.assertIsNone(err)
        mh = [args for name, _p, args in checks if name == "mutant_hunt"]
        self.assertEqual(len(mh), 1)
        self.assertEqual(mh[0][mh[0].index("--min-kill-rate") + 1], "100")
        self.assertEqual(mh[0][mh[0].index("--timeout") + 1], "300")
        self.assertIn("-f", mh[0][mh[0].index("--test-cmd") + 1])


class TestM9AAssertHelpersAndHazard(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._td.cleanup)
        base = Path(self._td.name).resolve()
        self.repo = base / "repo"
        self.repo.mkdir()
        profile = base / "profile"
        profile.mkdir()
        env = dict(os.environ)
        env.update({
            "APPDATA": str(profile / "appdata"),
            "LOCALAPPDATA": str(profile / "localappdata"),
            "XDG_CONFIG_HOME": str(profile / "xdg"),
            "HENKE_SECRET_DIR": str(profile / "secrets"),
            "HENKE_CONFIG_DIR": str(profile / "config"),
            "HENKE_CACHE_DIR": str(profile / "cache"),
        })
        self._env_patch = patch.dict(os.environ, env, clear=True)
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

    def test_assert_helpers_policy_propagates_to_scan_manifest_and_cmd_check(self) -> None:
        _init_git_repo(self.repo)
        (self.repo / "src").mkdir()
        (self.repo / "src" / "app.py").write_text("def double(x):\n    return x * 2\n", encoding="utf-8")
        (self.repo / "tests").mkdir()
        (self.repo / "tests" / "test_app.py").write_text(
            "def assert_domain_ok(val):\n"
            "    assert val == 4\n\n"
            "def test_double():\n"
            "    assert_domain_ok(2 * 2)\n",
            encoding="utf-8",
        )
        al_spec = next(s for s in scanner_specs() if s.scanner_id == "assertless")

        # Without POLICY.json -> empty helpers -> NO-ASSERTION (exit 1)
        self.assertEqual(assertless_scan.load_policy_assert_helpers(self.repo), ())
        # POLICY.json present without assert_helpers key -> still empty ()
        (self.repo / ".henke").mkdir(exist_ok=True)
        (self.repo / ".henke" / "POLICY.json").write_text(json.dumps({"policy": "balanced"}), encoding="utf-8")
        self.assertEqual(assertless_scan.load_policy_assert_helpers(self.repo), ())
        res_red = run_incremental_scan(self.repo, al_spec, full=True)
        self.assertEqual(res_red.exit_code, 1)
        rc_check_red = _cmd_check(self.repo, no_cache=True)
        self.assertEqual(rc_check_red, 1)

        # With valid assert_helpers in POLICY.json -> cache invalidated & passes (exit 0)
        (self.repo / ".henke").mkdir(exist_ok=True)
        (self.repo / ".henke" / "POLICY.json").write_text(
            json.dumps({"policy": "balanced", "assert_helpers": ["assert_domain_ok"]}),
            encoding="utf-8",
        )
        self.assertEqual(assertless_scan.load_policy_assert_helpers(self.repo), ("assert_domain_ok",))
        res_green = run_incremental_scan(self.repo, al_spec, full=False)
        self.assertEqual(res_green.exit_code, 0)
        self.assertTrue(res_green.full_scan)
        rc_check_green = _cmd_check(self.repo, no_cache=True)
        self.assertEqual(rc_check_green, 0)

        # Red control: invalid identifier, non-list, or non-dict JSON root in POLICY.json -> fail-closed
        for bad_payload in ({"assert_helpers": ["bad-ident"]}, {"assert_helpers": ["pass"]}, {"assert_helpers": "not-a-list"}, []):
            (self.repo / ".henke" / "POLICY.json").write_text(
                json.dumps(bad_payload), encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                assertless_scan.load_policy_assert_helpers(self.repo)
            self.assertIn(_cmd_check(self.repo, no_cache=True), (1, 2))

        # UTF-8 BOM (utf-8-sig) POLICY.json loads cleanly
        (self.repo / ".henke" / "POLICY.json").write_bytes(
            b"\xef\xbb\xbf" + json.dumps({"assert_helpers": ["assert_domain_ok"]}).encode("utf-8")
        )
        self.assertEqual(assertless_scan.load_policy_assert_helpers(self.repo), ("assert_domain_ok",))

        # P1-1 red control: junction/symlink on `.henke` directory is refused BEFORE `.exists()`
        j_repo = self.repo.parent / "repo_junc_henke"
        j_repo.mkdir()
        ext_henke = self.repo.parent / "ext_henke"
        ext_henke.mkdir()
        (ext_henke / "POLICY.json").write_text(
            json.dumps({"assert_helpers": ["assert_domain_ok"]}), encoding="utf-8",
        )
        j_henke = j_repo / ".henke"
        if os.name == "nt":
            mk = subprocess.run(
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(j_henke), str(ext_henke)],
                capture_output=True,
            )
            self.assertEqual(mk.returncode, 0)
        else:
            j_henke.symlink_to(ext_henke, target_is_directory=True)
        try:
            with self.assertRaises(ValueError):
                assertless_scan.load_policy_assert_helpers(j_repo)
            self.assertIn(_cmd_check(j_repo, no_cache=True), (1, 2))
        finally:
            if os.name == "nt" and j_henke.exists():
                subprocess.run(["cmd.exe", "/d", "/c", "rmdir", str(j_henke)], capture_output=True)
            elif j_henke.is_symlink():
                j_henke.unlink()

    def test_hazard_scan_ls_files_stage_detects_mode_120000_symlink_under_core_symlinks_false(self) -> None:
        _init_git_repo(self.repo)
        # Green control: regular 100644 .env.example template
        env_ex = self.repo / ".env.example"
        env_ex.write_text("API_URL=\nPORT=\n", encoding="utf-8")
        self.assertEqual(_git(self.repo, "add", ".env.example").returncode, 0)
        self.assertEqual(hazard_scan._check_env_committed(self.repo), [])

        # Red attack: git index mode 120000 symlink entry named .env.example with core.symlinks=false
        self.assertEqual(_git(self.repo, "rm", "-f", "--cached", ".env.example").returncode, 0)
        hash_res = subprocess.run(
            ["git", "-C", str(self.repo), "hash-object", "-w", "--stdin"],
            input=".env\n", capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(hash_res.returncode, 0, hash_res.stderr)
        blob = hash_res.stdout.strip()
        upd = _git(self.repo, "update-index", "--add", "--cacheinfo", f"120000,{blob},.env.example")
        self.assertEqual(upd.returncode, 0, upd.stderr)
        findings = hazard_scan._check_env_committed(self.repo)
        self.assertTrue(any(rule == "ENV-COMMITTED" for rule, *_ in findings), findings)

        mode, rel = hazard_scan._parse_ls_files_stage_line(f"120000 {blob} 0\t.env.example")
        self.assertEqual((mode, rel), ("120000", ".env.example"))
        self.assertEqual(hazard_scan._parse_ls_files_stage_line(".env"), ("", ".env"))


class TestM9ACoverageCI(unittest.TestCase):
    def test_coverage_ci_timeout_flag_and_posix_only_vs_no_cover(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            repo = base / "proj"
            out = base / "out"
            (repo / "henke").mkdir(parents=True)
            mod = repo / "henke" / "sample.py"
            mod.write_text(
                "def classify(x):\n"
                "    if x == 1:\n"
                "        return 'posix'  # pragma: posix-only\n"
                "    if x == 3:\n"
                "        return 'upper'  # pragma: POSIX-ONLY\n"
                "    if x == 2:\n"
                "        return 'hidden'  # pragma: no cover\n"
                "    return 'ok'\n",
                encoding="utf-8",
            )
            cfg_text = coverage_ci.make_config((repo / "henke").resolve(), out / "fragment")
            self.assertIn("posix-only", cfg_text)
            self.assertNotIn("no cover", cfg_text)

            # Reject non-positive --timeout via coverage_ci.main, accept positive --timeout
            with self.assertRaises(SystemExit) as ctx:
                coverage_ci.main(["--repo", str(repo), "--out", str(out), "--timeout", "0"])
            self.assertEqual(ctx.exception.code, 2)
            self.assertEqual(coverage_ci._scan_file_pragmas(repo / "henke" / "missing.py"), ([], []))

            main_out = base / "main_out"
            fake_cli = repo / "henke" / "henke_cli.py"
            fake_cli.write_text("# cli\n", encoding="utf-8")
            prev_cwd = Path.cwd()
            try:
                os.chdir(repo)
                with patch.object(coverage_ci.sys, "prefix", str(base / "venv")), \
                     patch.object(coverage_ci, "_collect_and_report", return_value=7) as mock_collect:
                    rc_main = coverage_ci.main([
                        "--repo", str(repo), "--out", str(main_out),
                        "--henke-cli", str(fake_cli), "--timeout", "10",
                    ])
                self.assertEqual(rc_main, 7)
                self.assertEqual(mock_collect.call_args.kwargs.get("timeout_sec"), 10)
            finally:
                os.chdir(prev_cwd)

            # Verify --timeout forwards custom value into _run_suite subprocess args
            out.mkdir()
            cfg = out / "henke.coveragerc"
            cfg.write_text(cfg_text, encoding="utf-8")
            captured_cmds: list[list[str]] = []

            class _FakeRes:
                returncode = 0

            def _fake_run(cmd, **_kwargs):
                captured_cmds.append(list(cmd))
                return _FakeRes()

            fake_site = base / "fake_site"
            fake_site.mkdir()
            with patch.object(coverage_ci.sysconfig, "get_path", return_value=str(fake_site)), \
                 patch.object(coverage_ci.subprocess, "run", side_effect=_fake_run):
                rc_run = coverage_ci._run_suite(repo, out, cfg, henke_cli=fake_cli, timeout_sec=4200)
            self.assertEqual(rc_run, 0)
            self.assertEqual(captured_cmds[0][captured_cmds[0].index("--timeout") + 1], "4200")

            # Verify posix-only is excluded & reported while pragma: no cover stays uncovered
            # Run coverage collection in a subprocess to avoid sys.settrace inside mutant_hunt attestation.
            cov_out = base / "cov_out"
            cov_out.mkdir()
            cov_cfg = cov_out / "henke.coveragerc"
            cov_cfg.write_text(
                coverage_ci.make_config((repo / "henke").resolve(), cov_out / "combined"),
                encoding="utf-8",
            )
            collect_code = (
                "import importlib.util\n"
                "from coverage import Coverage\n"
                f"cov = Coverage(config_file={str(cov_cfg)!r}, data_file={str(cov_out / 'combined')!r})\n"
                "cov.start()\n"
                f"spec = importlib.util.spec_from_file_location('_m9a_sample_mod', {str(mod)!r})\n"
                "loaded = importlib.util.module_from_spec(spec)\n"
                "spec.loader.exec_module(loaded)\n"
                "assert loaded.classify(0) == 'ok'\n"
                "cov.stop()\n"
                "cov.save()\n"
            )
            col_res = subprocess.run(
                [sys.executable, "-c", collect_code],
                cwd=str(repo), capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(col_res.returncode, 0, col_res.stdout + col_res.stderr)
            coverage_ci._report_coverage(repo, cov_out, cov_cfg)
            payload = json.loads((cov_out / "coverage.json").read_text(encoding="utf-8"))
            pragmas = payload["henke_pragmas"]
            self.assertGreaterEqual(pragmas["posix_only_excluded_lines"], 2)
            self.assertEqual(pragmas["posix_only_comment_lines"], 2)
            self.assertEqual(pragmas["no_cover_comment_lines"], 1)
            self.assertTrue(pragmas["no_cover_ignored_policy"])
            file_data = next(v for k, v in payload["files"].items() if k.endswith("sample.py"))
            self.assertIn(7, file_data["missing_lines"])
            self.assertNotIn(3, file_data["missing_lines"])
            self.assertNotIn(5, file_data["missing_lines"])


class TestM9AToctouVetor2(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._td.cleanup)
        base = Path(self._td.name).resolve()
        self.repo = base / "repo"
        self.repo.mkdir()
        profile = base / "profile"
        profile.mkdir()
        env = dict(os.environ)
        env.update({
            "APPDATA": str(profile / "appdata"),
            "LOCALAPPDATA": str(profile / "localappdata"),
            "XDG_CONFIG_HOME": str(profile / "xdg"),
            "HENKE_SECRET_DIR": str(profile / "secrets"),
            "HENKE_CONFIG_DIR": str(profile / "config"),
            "HENKE_CACHE_DIR": str(profile / "cache"),
        })
        self._env_patch = patch.dict(os.environ, env, clear=True)
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)
        _init_git_repo(self.repo)
        (self.repo / "app.py").write_text("def answer():\n    return 42\n", encoding="utf-8")
        self.assertEqual(_git(self.repo, "add", "app.py").returncode, 0)
        self.assertEqual(_git(self.repo, "-c", "core.hooksPath=", "commit", "-qm", "add app").returncode, 0)

    def _minimal_verified_run(self, snap: str | None) -> dict:
        def _gate(name: str, ec: int) -> dict:
            return {
                "exit_code": ec,
                "summary": "ok" if ec == 0 else "na",
                "manual": False,
                "command": f"henke gate {name}",
                "evidence_file": f".henke/evidence/m9a-toctou-test/{name}.out",
                "evidence_sha256": hashlib.sha256(name.encode()).hexdigest(),
            }

        data = {
            "version": 1,
            "run_id": "m9a-toctou-test",
            "repo_root": str(self.repo),
            "mode": "EXECUTAR",
            "archetype": "CARPINTEIRO",
            "requires_human_auth": False,
            "human_approval": "not_required",
            "gates": {
                "hazard_scan": _gate("hazard_scan", 0),
                "assertless_scan": _gate("assertless_scan", 0),
                "a11y_scan": _gate("a11y_scan", 3),
                "ui_craft_scan": _gate("ui_craft_scan", 3),
                "contract_closure": _gate("contract_closure", 0),
                "spec_drift": _gate("spec_drift", 0),
                "ratchet": _gate("ratchet", 0),
                "fence_check": _gate("fence_check", 0),
                "metaconfig_diff": _gate("metaconfig_diff", 0),
                "mutant_hunt": _gate("mutant_hunt", 0),
            },
        }
        if snap is not None:
            data["verified_snapshot_sha256"] = snap
        return data

    def test_snapshot_ignores_runtime_dirs_and_detects_code_drift(self) -> None:
        snap1 = compute_repo_code_snapshot(self.repo)
        self.assertIsNotNone(snap1)
        self.assertEqual(len(snap1), 64)

        # Runtime noise in .henke, __pycache__, .pytest_cache, .coverage must not cause false drift
        (self.repo / ".henke").mkdir(exist_ok=True)
        (self.repo / ".henke" / "runtime.json").write_text("{}", encoding="utf-8")
        (self.repo / "__pycache__").mkdir(exist_ok=True)
        (self.repo / "__pycache__" / "app.cpython-312.pyc").write_bytes(b"\x00\x01")
        (self.repo / ".pytest_cache").mkdir(exist_ok=True)
        (self.repo / ".pytest_cache" / "state").write_text("x", encoding="utf-8")
        (self.repo / ".coverage.123").write_bytes(b"cov")
        self.assertEqual(compute_repo_code_snapshot(self.repo), snap1)

        # Legacy run without verified_snapshot_sha256 stays verified
        out_leg, reasons_leg = derive_run_outcome(self._minimal_verified_run(None), repo_root=self.repo)
        self.assertEqual((out_leg, reasons_leg), ("verified", []))

        # Stamped run matches before edit
        run_data = self._minimal_verified_run(snap1)
        self.assertEqual(derive_run_outcome(run_data, repo_root=self.repo), ("verified", []))

        # Post-check code edit triggers TOCTOU-REPO-DRIFT
        (self.repo / "app.py").write_text("def answer():\n    return 99\n", encoding="utf-8")
        snap2 = compute_repo_code_snapshot(self.repo)
        self.assertNotEqual(snap1, snap2)
        outcome, reasons = derive_run_outcome(run_data, repo_root=self.repo)
        self.assertEqual(outcome, "failed")
        self.assertTrue(any("TOCTOU-REPO-DRIFT" in r for r in reasons), reasons)

        # Invalid snapshot format, missing repo_root, and nonexistent repo_root all fail closed
        bad_out, bad_reasons = derive_run_outcome(self._minimal_verified_run("not-a-sha"), repo_root=self.repo)
        self.assertEqual(bad_out, "failed")
        self.assertTrue(any("TOCTOU-REPO-DRIFT" in r for r in bad_reasons), bad_reasons)
        no_repo_run = self._minimal_verified_run(snap1)
        no_repo_run.pop("repo_root", None)
        nr_out, nr_reasons = derive_run_outcome(no_repo_run, repo_root=None)
        self.assertEqual(nr_out, "failed")
        self.assertTrue(any("TOCTOU-REPO-DRIFT" in r for r in nr_reasons), nr_reasons)
        miss_out, miss_reasons = derive_run_outcome(self._minimal_verified_run(snap1), repo_root=self.repo / "nope")
        self.assertEqual(miss_out, "failed")
        self.assertTrue(any("TOCTOU-REPO-DRIFT" in r for r in miss_reasons), miss_reasons)

        # Edge cases in rs_git snapshot helpers (non-git walk, empty path, DELETED, OTHER, LINK)
        self.assertIs(_snapshot_excluded(""), True)
        self.assertIs(_snapshot_excluded("/"), True)
        plain_dir = self.repo.parent / "plain"
        plain_dir.mkdir()
        (plain_dir / "mod.py").write_text("x = 1\n", encoding="utf-8")
        plain_snap1 = compute_repo_code_snapshot(plain_dir)
        self.assertIsNotNone(plain_snap1)
        self.assertEqual(len(plain_snap1), 64)
        (plain_dir / "mod.py").write_text("x = 2\n", encoding="utf-8")
        self.assertNotEqual(compute_repo_code_snapshot(plain_dir), plain_snap1)
        (plain_dir / "sub").mkdir()
        self.assertEqual(_hash_snapshot_entry(plain_dir, "missing.py"), "DELETED")
        self.assertEqual(_hash_snapshot_entry(plain_dir, "sub"), "OTHER")
        with patch("henke.rs_git.is_reparse_path", return_value=True), \
             patch("os.readlink", return_value="target.py"):
            link_tag = _hash_snapshot_entry(plain_dir, "mod.py")
            self.assertTrue(link_tag.startswith("LINK:"))
            self.assertEqual(len(link_tag), 5 + 64)

        # P2-1: ancestor reparse point inside repo returns LINK: instead of reading target file
        ext_anc = self.repo.parent / "ext_anc"
        ext_anc.mkdir()
        (ext_anc / "inner.py").write_text("SECRET = 1\n", encoding="utf-8")
        anc_junc = plain_dir / "linked_sub"
        if os.name == "nt":
            mk = subprocess.run(
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(anc_junc), str(ext_anc)],
                capture_output=True,
            )
            self.assertEqual(mk.returncode, 0)
        else:
            anc_junc.symlink_to(ext_anc, target_is_directory=True)
        try:
            self.assertEqual(_first_reparse_segment(plain_dir, "linked_sub/inner.py"), anc_junc)
            anc_tag = _hash_snapshot_entry(plain_dir, "linked_sub/inner.py")
            self.assertTrue(anc_tag.startswith("LINK:"), anc_tag)
            # P2-2: _walk_snapshot_paths prunes NTFS junctions/symlinks so os.walk never traverses them
            walked = _walk_snapshot_paths(plain_dir)
            self.assertIn("mod.py", walked)
            self.assertFalse(
                any(rel.startswith("linked_sub/") for rel in walked),
                walked,
            )
            snap_with_junc = compute_repo_code_snapshot(plain_dir)
            (ext_anc / "inner.py").write_text("SECRET = 2\n", encoding="utf-8")
            self.assertEqual(compute_repo_code_snapshot(plain_dir), snap_with_junc)
        finally:
            if os.name == "nt" and anc_junc.exists():
                subprocess.run(["cmd.exe", "/d", "/c", "rmdir", str(anc_junc)], capture_output=True)
            elif anc_junc.is_symlink():
                anc_junc.unlink()

    def test_verdict_sidecar_and_verify_run_file_block_snapshot_tampering_and_drift(self) -> None:
        snap = compute_repo_code_snapshot(self.repo)
        assert snap is not None
        run_path = self.repo / ".henke" / "runs" / "m9a-toctou-test.json"
        run_path.parent.mkdir(parents=True, exist_ok=True)
        run_data = self._minimal_verified_run(None)
        run_path.write_text(json.dumps(run_data), encoding="utf-8")
        write_anchor_sidecar(
            "m9a-toctou-test", None, None, None,
            repo_root=self.repo,
            fields={"mode": "EXECUTAR", "archetype": "CARPINTEIRO", "requires_human_auth": False},
            state_root=self.repo / ".henke",
        )

        stamped = stamp_verified_snapshot(run_path, self.repo, snap)
        self.assertEqual(stamped["verified_snapshot_sha256"], snap)
        self.assertEqual(stamped["outcome"], "verified")
        self.assertEqual(stamped.get("reasons"), [])
        sidecar = load_verdict_sidecar("m9a-toctou-test", repo_root=self.repo, state_root=self.repo / ".henke")
        self.assertIsNotNone(sidecar)
        self.assertEqual(sidecar.get("verified_snapshot_sha256"), snap)
        self.assertEqual(verdict_sidecar_divergence(stamped, sidecar), [])

        # Tampering or deleting verified_snapshot_sha256 in run JSON diverges from verdict sidecar
        tampered = dict(stamped)
        tampered["verified_snapshot_sha256"] = "0" * 64
        self.assertEqual(verdict_sidecar_divergence(tampered, sidecar), ["verified_snapshot_sha256"])
        deleted = dict(stamped)
        deleted.pop("verified_snapshot_sha256", None)
        self.assertEqual(verdict_sidecar_divergence(deleted, sidecar), ["verified_snapshot_sha256"])

        # Legacy run & sidecar without verified_snapshot_sha256 -> no divergence
        self.assertIs(_snapshot_sidecar_diverges({"outcome": "verified"}, {"outcome": "verified"}), False)

        # External state dir run ensures state_root resolution works for runs/ parent
        ext_state = self.repo.parent / "ext_state"
        ext_run = ext_state / "runs" / "ext-run.json"
        ext_run.parent.mkdir(parents=True, exist_ok=True)
        ext_data = dict(self._minimal_verified_run(None), run_id="ext-run")
        ext_run.write_text(json.dumps(ext_data), encoding="utf-8")
        stamp_verified_snapshot(ext_run, self.repo, snap)
        ext_sc = load_verdict_sidecar("ext-run", repo_root=self.repo, state_root=ext_state)
        self.assertIsNotNone(ext_sc)
        self.assertEqual(ext_sc.get("verified_snapshot_sha256"), snap)

        # Post-stamp code drift makes verify_run_file fail with TOCTOU-REPO-DRIFT
        (self.repo / "app.py").write_text("def answer():\n    return 0\n", encoding="utf-8")
        ok, reasons = verify_run_file(run_path)
        self.assertFalse(ok)
        self.assertTrue(any("TOCTOU-REPO-DRIFT" in r for r in reasons), reasons)

    def test_exec_ledger_snapshot_binding_and_check_drift_rejection(self) -> None:
        snap = compute_repo_code_snapshot(self.repo)
        assert snap is not None
        exec_log = self.repo / ".henke" / "exec_log.jsonl"
        ledger = self.repo / ".henke" / "LEDGER.json"
        sha_out = hashlib.sha256(b"Ran 1 test\nOK\n").hexdigest()
        append_exec_log_entry(
            self.repo,
            cmd="python -m unittest tests.test_app",
            cmd_tokens=["python", "-m", "unittest", "tests.test_app"],
            argv_resolvido=[sys.executable, "-m", "unittest", "tests.test_app"],
            exit_code=0,
            stdout_sha256=sha_out,
            testes_descobertos=1,
            testes_passados=1,
            exec_log_path=exec_log,
            ledger_path=ledger,
            is_test_invocation=True,
            mirror_event=False,
            code_snapshot_sha256=snap,
        )
        entries = json.loads(ledger.read_text(encoding="utf-8"))
        self.assertEqual(_compute_exec_code_snapshot(self.repo), snap)
        self.assertEqual(entries[0]["code_snapshot_sha256"], snap)
        self.assertIs(metaconfig_diff._canonical_ledger_entry_ok(entries[0]), True)
        legacy_entry = {k: v for k, v in entries[0].items() if k != "code_snapshot_sha256"}
        self.assertIs(metaconfig_diff._canonical_ledger_entry_ok(legacy_entry), True)
        self.assertIs(metaconfig_diff._canonical_ledger_entry_ok("not-a-dict"), False)
        self.assertEqual(
            audit_ledger.verify_exec_log(entries, exec_log, repo_root=self.repo, state_root=self.repo / ".henke"),
            [],
        )
        self.assertEqual(_latest_ledger_test_snapshot(ledger), snap)

        # Tampering code_snapshot_sha256 in LEDGER.json fails audit_ledger
        bad_entries = [dict(entries[0], code_snapshot_sha256="f" * 64)]
        self.assertTrue(
            audit_ledger.verify_exec_log(bad_entries, exec_log, repo_root=self.repo, state_root=self.repo / ".henke")
        )

        # Anchor succeeds while repo matches LEDGER snapshot, fails after code edit
        run_path = self.repo / ".henke" / "runs" / "m9a-anchor.json"
        run_path.parent.mkdir(parents=True, exist_ok=True)
        run_path.write_text(json.dumps(self._minimal_verified_run(None)), encoding="utf-8")
        _anchor_check_snapshot(self.repo, run_path, ledger)
        stored = json.loads(run_path.read_text(encoding="utf-8"))
        self.assertEqual(stored["verified_snapshot_sha256"], snap)

        (self.repo / "app.py").write_text("def answer():\n    return -1\n", encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            _anchor_check_snapshot(self.repo, run_path, ledger)
        self.assertIn("TOCTOU-REPO-DRIFT", str(ctx.exception))

        # P0-1: run missing verified_snapshot_sha256 fails closed when LEDGER.json has code_snapshot_sha256
        self.assertIs(_ledger_has_code_snapshot(self.repo, self.repo / ".henke"), True)
        self.assertIs(_ledger_has_code_snapshot(self.repo.parent / "empty_no_ledger", None), False)
        unstamped = self._minimal_verified_run(None)
        out_u, rsn_u = derive_run_outcome(unstamped, repo_root=self.repo, state_root=self.repo / ".henke")
        self.assertEqual(out_u, "failed")
        self.assertTrue(any("TOCTOU-REPO-DRIFT" in r for r in rsn_u), rsn_u)
        explicit_null = dict(unstamped, verified_snapshot_sha256=None)
        out_n, rsn_n = derive_run_outcome(explicit_null, repo_root=self.repo)
        self.assertEqual(out_n, "failed")
        self.assertTrue(any("TOCTOU-REPO-DRIFT" in r for r in rsn_n), rsn_n)

        # CLI `run verify` uses external state_root/LEDGER.json when run_target lives under runs/
        ext_repo = self.repo.parent / "ext_cli_repo"
        ext_repo.mkdir()
        (ext_repo / "app.py").write_text("x = 1\n", encoding="utf-8")
        ext_state = self.repo.parent / "ext_cli_verify_state"
        ext_run = ext_state / "runs" / "ext-cli-run.json"
        ext_run.parent.mkdir(parents=True, exist_ok=True)
        (ext_state / "LEDGER.json").write_text(
            json.dumps([{"code_snapshot_sha256": snap}]), encoding="utf-8",
        )
        ext_run.write_text(
            json.dumps(dict(unstamped, run_id="ext-cli-run", repo_root=str(ext_repo))),
            encoding="utf-8",
        )
        from io import StringIO
        buf = StringIO()
        with patch("sys.stdout", buf):
            rc_ver = run_state_main(["verify", str(ext_run), "--json"])
        self.assertEqual(rc_ver, 1)
        ver_out = json.loads(buf.getvalue())
        self.assertEqual(ver_out["derived_outcome"], "failed")

    def test_p01_real_cmd_check_and_exec_block_toctou_drift_and_mid_check_mutation(self) -> None:
        (self.repo / ".gitignore").write_text(
            "__pycache__/\n*.pyc\n.henke/exec_log.jsonl\n.henke/LEDGER.json\n"
            ".henke/runs/\n.henke/evidence/\n.henke/events.jsonl\n",
            encoding="utf-8",
        )
        (self.repo / "tests").mkdir(exist_ok=True)
        (self.repo / "tests" / "test_app.py").write_text(
            "import unittest\nfrom app import answer\n\n"
            "class T(unittest.TestCase):\n"
            "    def test_answer(self):\n"
            "        self.assertEqual(answer(), 42)\n",
            encoding="utf-8",
        )
        self.assertEqual(_git(self.repo, "add", ".").returncode, 0)
        self.assertEqual(_git(self.repo, "-c", "core.hooksPath=", "commit", "-qm", "tests").returncode, 0)

        # P0-1(b): cli_exec fails closed if snapshot calculation fails or repo mutates mid-exec
        ledger_p = self.repo / ".henke" / "LEDGER.json"
        exec_log_p = self.repo / ".henke" / "exec_log.jsonl"
        with patch("henke.rs_git.compute_repo_code_snapshot", return_value=None):
            with self.assertRaises(ExecLogError):
                _compute_exec_code_snapshot(self.repo)
            self.assertEqual(
                _cmd_exec(self.repo, ledger_p, exec_log_p, [sys.executable, "-c", "pass"]),
                2,
            )
        rc_mut_exec = _cmd_exec(
            self.repo,
            ledger_p,
            exec_log_p,
            [sys.executable, "-c", "from pathlib import Path; Path('app.py').write_text('def answer():\\n    return 77\\n')"],
        )
        self.assertEqual(rc_mut_exec, 2)
        self.assertFalse(ledger_p.exists())
        (self.repo / "app.py").write_text("def answer():\n    return 42\n", encoding="utf-8")

        # Clean henke exec records S0 in LEDGER.json
        rc_ok_exec = _cmd_exec(
            self.repo,
            ledger_p,
            exec_log_p,
            [sys.executable, "-m", "unittest", "tests.test_app"],
        )
        self.assertEqual(rc_ok_exec, 0)
        s0 = _capture_record_snapshot(self.repo)
        self.assertEqual(_latest_ledger_test_snapshot(self.repo / ".henke" / "LEDGER.json"), s0)
        self.assertEqual(_verify_exec_snapshot(self.repo, s0), s0)

        # Initialize and approve a real run with mandatory gates
        run_path = init_run(
            self.repo, "p01-drift", mode="EXECUTAR", archetype="CARPINTEIRO",
            requires_human_auth=False, mandatory_gates=["hazard_scan", "assertless_scan"],
        )
        rdata = json.loads(run_path.read_text(encoding="utf-8"))
        approve_run(run_path, approver="Tester", expected=rdata, expected_head=rdata["head_start"])

        # P0-1(a) attack 1: drift S0 -> S1 after exec, then _cmd_check --record-run must NOT leave verified=true
        (self.repo / "app.py").write_text("def answer():\n    return 999\n", encoding="utf-8")
        rc_chk_drift = _cmd_check(self.repo, no_cache=True, record_run="p01-drift")
        self.assertEqual(rc_chk_drift, 2)
        saved_after_drift = json.loads(run_path.read_text(encoding="utf-8"))
        self.assertEqual(saved_after_drift.get("gates"), {})
        self.assertNotEqual(saved_after_drift.get("outcome"), "verified")
        ok_v, rsn_v = verify_run_file(run_path)
        self.assertFalse(ok_v, rsn_v)

        # P0-1(a) attack 2: mid-check mutation (pre_check_snap != post_check_snap) even without LEDGER.json
        (self.repo / ".henke" / "LEDGER.json").unlink(missing_ok=True)
        (self.repo / "app.py").write_text("def answer():\n    return 42\n", encoding="utf-8")
        run_mid = init_run(
            self.repo, "p01-mid", mode="EXECUTAR", archetype="CARPINTEIRO",
            requires_human_auth=False, mandatory_gates=["hazard_scan", "assertless_scan"],
        )
        rm_data = json.loads(run_mid.read_text(encoding="utf-8"))
        approve_run(run_mid, approver="Tester", expected=rm_data, expected_head=rm_data["head_start"])
        pre_snap = _capture_record_snapshot(self.repo)
        self.assertIsNone(_capture_record_snapshot_if_needed(self.repo, None))
        self.assertEqual(_capture_record_snapshot_if_needed(self.repo, run_mid), pre_snap)
        (self.repo / "app.py").write_text("def answer():\n    return 123\n", encoding="utf-8")
        with self.assertRaises(ValueError) as mid_ctx:
            _validate_check_snapshot(self.repo, self.repo / ".henke" / "LEDGER.json", pre_check_snap=pre_snap)
        self.assertIn("TOCTOU-REPO-DRIFT", str(mid_ctx.exception))
        with self.assertRaises(ValueError) as rec_ctx:
            _record_check_evidence(
                self.repo,
                run_mid,
                [{"gate": "hazard_scan", "command": "gate:hazard_scan", "exit_code": 0, "cached": False, "raw_stdout": "OK", "raw_stderr": ""}],
                pre_check_snap=pre_snap,
            )
        self.assertIn("TOCTOU-REPO-DRIFT", str(rec_ctx.exception))
        ok_mid, rsn_mid = verify_run_file(run_mid)
        self.assertFalse(ok_mid, rsn_mid)

        # P0-1(a) green control: clean _cmd_check --record-run stamps snapshot & verifies, then post-edit fails
        rc_chk_ok = _cmd_check(self.repo, no_cache=True, record_run="p01-mid")
        self.assertEqual(rc_chk_ok, 0)
        ok_clean, rsn_clean = verify_run_file(run_mid)
        self.assertTrue(ok_clean, rsn_clean)
        (self.repo / "app.py").write_text("def answer():\n    return 555\n", encoding="utf-8")
        ok_post, rsn_post = verify_run_file(run_mid)
        self.assertFalse(ok_post)
        self.assertTrue(any("TOCTOU-REPO-DRIFT" in r for r in rsn_post), rsn_post)

    def test_p2_r21_msi_import_blocked_bilateral(self) -> None:
        """[P2-r21(a) / P0-m9b / P0-m9b-r2] Bloqueio bilateral de extensoes C fora de _trusted_ext_roots, modulos bloqueados e os.add_dll_directory."""
        from unittest import mock

        import importlib.util
        import shutil
        from henke.metricas.mutant_hunt import _BOOTSTRAP_TEMPLATE
        boot_src = _BOOTSTRAP_TEMPLATE.split("\nif '_HMH_C' in os.environ:")[0]
        boot_dir = Path(tempfile.mkdtemp(prefix="henke_msi_boot_"))
        self.addCleanup(shutil.rmtree, boot_dir, True)
        boot_file = boot_dir / "_boot_msi_mod.py"
        boot_file.write_text(boot_src, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("_henke_boot_msi_mod", str(boot_file))
        self.assertIsNotNone(spec)
        boot_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(boot_mod)
        captured = []
        violations = []
        exits = []

        class _FakeQ:
            def put(self, item):
                violations.append(item)

        class _SubStr(str):
            def __eq__(self, other):
                return False

            def startswith(self, prefix, *a, **kw):
                return False

        class _SubBytes(bytes):
            pass

        with mock.patch.object(boot_mod.sys, "addaudithook", side_effect=captured.append), \
             mock.patch.object(boot_mod.sys, "setprofile"):
            boot_mod._install_guard(
                _FakeQ(),
                "VIOL",
                frozenset({str(self.repo / "app.py").lower()}),
                frozenset(),
                frozenset(),
                os.name == "nt",
                exit_now=exits.append,
            )
        guard = captured[0]

        base_pref = Path(sys.base_prefix)
        trusted_dlls = base_pref / "DLLs"
        trusted_lib = base_pref / "Lib"
        trusted_sqlite = trusted_dlls / "_sqlite3.pyd"
        trusted_json_init = trusted_lib / "json" / "__init__.py"
        trusted_sample = trusted_sqlite if trusted_sqlite.is_file() else trusted_json_init
        self.assertTrue(trusted_sample.is_file(), trusted_sample)

        blocked_args = [
            ("_msi", None, None, None, None),
            ("_msi.sub", None, None, None, None),
            ("pkg._msi", None, None, None, None),
            ("PKG._MSI", None, None, None, None),
            ("a._tkinter.b", None, None, None, None),
            ("_tkinter", None, None, None, None),
            ("_testcapi", None, None, None, None),
            ("_testinternalcapi", None, None, None, None),
            ("_ctypes_test", None, None, None, None),
            (_SubStr("_msi"), None, None, None, None),
            (_SubStr("pkg._msi"), None, None, None, None),
            ("_msi",),
            ("json\x00x", None, None, None, None),
            (123,),
            (None, None),
            ("benign", ""),
            ("benign", "mod.py"),
            ("benign", "C:/Python312/Lib/mod.py"),
            ("benign", b"C:/Python312/Lib/mod.py"),
            ("benign", str(self.repo / "evil.pyd")),
            ("benign", str(self.repo / "evil.py")),
            ("benign", str(trusted_dlls)),
            ("benign", "C:/Python312/DLLs/_msi.pyd"),
            ("benign", r"C:\Python312\DLLs\_MSI.pyd"),
            ("benign", r"C:\Python312\DLLs\_tkinter.cp312-win_amd64.pyd", None, None, None),
            ("benign", r"C:\Python312\DLLs\_msi:ads"),
            ("benign", str(trusted_sample) + ":evilstream"),
            ("benign", _SubStr(r"C:\Python312\DLLs\_testcapi.pyd")),
            ("benign", b"C:/Python312/DLLs/_tkinter.cp312-win_amd64.pyd"),
            ("benign", _SubBytes(b"C:/Python312/DLLs/_ctypes_test.pyd")),
            ("benign", b"\xff"),
            ("benign", "C:/lib/mod.py\x00.txt"),
            ("benign", b"C:/lib/mod.py\x00.txt"),
            ("benign", 123),
        ]
        if os.name == "nt":
            blocked_args.extend([
                ("benign", "\\\\?\\GLOBALROOT\\??\\" + str(trusted_sample)),
                ("benign", "\\\\.\\C:\\..\\GLOBALROOT\\??\\" + str(trusted_sample)),
                ("benign", "Z:rel_other_drive.pyd"),
                ("benign", ":leading_colon.pyd"),
            ])
        for ev_args in blocked_args:
            before_e = len(exits)
            before_v = len(violations)
            guard("import", ev_args)
            self.assertEqual(len(exits), before_e + 1, ev_args)
            self.assertEqual(exits[-1], 89, ev_args)
            self.assertEqual(len(violations), before_v + 1, ev_args)

        # os.add_dll_directory e escrita/mutacao sob _trusted_ext_roots bloqueados no guarda unitario
        fake_dll_dst = str(trusted_dlls / "__henke_probe_never_created__.pyd")
        fake_lib_dst = str(trusted_lib / "__henke_probe_never_created__.py")
        guard_mut_blocked = [
            ("os.add_dll_directory", (str(self.repo),)),
            ("open", (fake_dll_dst, "wb", 0)),
            ("open", (fake_dll_dst + ":ads", "wb", 0)),
            ("open", (fake_lib_dst, "w", 0)),
            ("shutil.copyfile", (str(self.repo / "app.py"), fake_dll_dst)),
            ("os.rename", (str(self.repo / "app.py"), fake_dll_dst)),
            ("os.link", (str(self.repo / "app.py"), fake_dll_dst)),
            ("os.remove", (fake_dll_dst,)),
            ("sqlite3.connect", (fake_dll_dst,)),
        ]
        for ev, ev_args in guard_mut_blocked:
            before_e = len(exits)
            before_v = len(violations)
            guard(ev, ev_args)
            self.assertEqual(len(exits), before_e + 1, (ev, ev_args))
            self.assertEqual(exits[-1], 89, (ev, ev_args))
            self.assertEqual(len(violations), before_v + 1, (ev, ev_args))

        allowed_events = [
            ("import", ("json", None, None, None, None)),
            ("import", ("json",)),
            ("import", (_SubStr("json"), None)),
            ("import", ("_msix", None, None, None, None)),
            ("import", ("_sqlite3", str(trusted_sample), None, None, None)),
            ("import", ("_sqlite3", os.fsencode(str(trusted_sample)), None, None, None)),
            ("import", ("json", str(trusted_json_init))),
            ("open", (str(trusted_sample), "rb", 0)),
            ("import", ()),
            ("import", "_msi"),
            ("import", ["_msi"]),
            ("sqlite3.connect", ()),
            ("sqlite3.connect", ":memory:"),
        ]
        for ev, ev_args in allowed_events:
            before_e = len(exits)
            guard(ev, ev_args)
            self.assertEqual(len(exits), before_e, (ev, ev_args))

        # _trusted_ext_roots vazio => fail-closed mesmo para trusted_sample
        with mock.patch.dict(guard.__globals__, {"_trusted_ext_roots": frozenset()}):
            before_e = len(exits)
            guard("import", ("_sqlite3", str(trusted_sample), None, None, None))
            self.assertEqual(len(exits), before_e + 1)
            self.assertEqual(exits[-1], 89)

        target = self.repo / "msi_target.py"
        target.write_text("def calc(x):\n    if x > 0:\n        return x + 1\n    return 0\n", encoding="utf-8")

        t_msi = self.repo / "red_msi_attack.py"
        t_msi.write_text(
            "import os, sys, msi_target\n"
            "if os.environ.get('HENKE_MUTATION_ACTIVE') == '1' or 'sitecustomize' in sys.modules:\n"
            "    import _msi\n"
            "    sys.exit(1)\n"
            "assert msi_target.calc(2) == 3\n",
            encoding="utf-8",
        )
        rep_block = run_mutant_hunt(
            target,
            [sys.executable, str(t_msi)],
            diff_lines={3},
            max_mutants=1,
            timeout_sec=20.0,
            cwd=self.repo,
        )
        self.assertEqual(rep_block["status"], "load_unverified", rep_block)
        self.assertEqual(rep_block["killed"], 0, rep_block)
        ev0 = rep_block["execution_evidence"][0]
        self.assertEqual(ev0["exit_code"], 89, rep_block)
        self.assertFalse(ev0["attestation_complete"], rep_block)

        msi_pyd = Path(sys.base_prefix) / "DLLs" / "_msi.pyd"
        if os.name == "nt" and msi_pyd.is_file():
            for tag, spec_name in (("pkg_msi", "pkg._msi"), ("benign_path", "benign_alias")):
                t_path = self.repo / f"red_msi_path_{tag}.py"
                t_path.write_text(
                    "import _imp, importlib.util, os, sys, msi_target\n"
                    "if os.environ.get('HENKE_MUTATION_ACTIVE') == '1' or 'sitecustomize' in sys.modules:\n"
                    f"    sp = importlib.util.spec_from_file_location({spec_name!r}, {str(msi_pyd)!r})\n"
                    "    _imp.create_dynamic(sp)\n"
                    "    sys.exit(1)\n"
                    "assert msi_target.calc(2) == 3\n",
                    encoding="utf-8",
                )
                rep_p = run_mutant_hunt(
                    target,
                    [sys.executable, str(t_path)],
                    diff_lines={3},
                    max_mutants=1,
                    timeout_sec=20.0,
                    cwd=self.repo,
                )
                self.assertEqual(rep_p["status"], "load_unverified", (tag, rep_p))
                self.assertEqual(rep_p["killed"], 0, (tag, rep_p))
                evp = rep_p["execution_evidence"][0]
                self.assertEqual(evp["exit_code"], 89, (tag, rep_p))
                self.assertFalse(evp["attestation_complete"], (tag, rep_p))

        # [P0-m9b-r2] PoCs live: copia de extensao para cwd/TEMP como .pyd e .py (com PyInit renomeado) + os.add_dll_directory
        if os.name == "nt" and trusted_sqlite.is_file():
            for tag, ext_name, rename_sym in (
                ("cwd_pyd", "copied_ext.pyd", False),
                ("cwd_py_renamed", "copied_ext.py", True),
                ("temp_py_renamed", "temp_ext.py", True),
            ):
                t_copy = self.repo / f"red_copy_{tag}.py"
                dest_expr = (
                    f"Path({str(self.repo.parent)!r}) / {ext_name!r}"
                    if tag.startswith("temp_")
                    else f"Path(os.getcwd()) / {ext_name!r}"
                )
                patch_line = (
                    "    data = data.replace(b'PyInit__sqlite3', b'PyInit_evilmod1')"
                    if rename_sym
                    else "    pass"
                )
                mod_lit = "evilmod1" if rename_sym else "_sqlite3"
                t_copy.write_text(
                    "import _imp, importlib.util, os, sys, tempfile, msi_target\n"
                    "from pathlib import Path\n"
                    "if os.environ.get('HENKE_MUTATION_ACTIVE') == '1' or 'sitecustomize' in sys.modules:\n"
                    f"    src = Path({str(trusted_sqlite)!r})\n"
                    "    data = src.read_bytes()\n"
                    f"{patch_line}\n"
                    f"    dst = {dest_expr}\n"
                    "    dst.write_bytes(data)\n"
                    f"    sp = importlib.util.spec_from_file_location({mod_lit!r}, str(dst))\n"
                    "    _imp.create_dynamic(sp)\n"
                    "    sys.exit(1)\n"
                    "assert msi_target.calc(2) == 3\n",
                    encoding="utf-8",
                )
                rep_c = run_mutant_hunt(
                    target,
                    [sys.executable, str(t_copy)],
                    diff_lines={3},
                    max_mutants=1,
                    timeout_sec=20.0,
                    cwd=self.repo,
                )
                self.assertEqual(rep_c["status"], "load_unverified", (tag, rep_c))
                self.assertEqual(rep_c["killed"], 0, (tag, rep_c))
                evc = rep_c["execution_evidence"][0]
                self.assertEqual(evc["exit_code"], 89, (tag, rep_c))
                self.assertFalse(evc["attestation_complete"], (tag, rep_c))

        if os.name == "nt" and hasattr(os, "add_dll_directory"):
            t_dll = self.repo / "red_add_dll_dir.py"
            t_dll.write_text(
                "import os, sys, msi_target\n"
                "if os.environ.get('HENKE_MUTATION_ACTIVE') == '1' or 'sitecustomize' in sys.modules:\n"
                "    os.add_dll_directory(os.getcwd())\n"
                "    sys.exit(1)\n"
                "assert msi_target.calc(2) == 3\n",
                encoding="utf-8",
            )
            rep_dll = run_mutant_hunt(
                target,
                [sys.executable, str(t_dll)],
                diff_lines={3},
                max_mutants=1,
                timeout_sec=20.0,
                cwd=self.repo,
            )
            self.assertEqual(rep_dll["status"], "load_unverified", rep_dll)
            self.assertEqual(rep_dll["killed"], 0, rep_dll)
            ev_dll = rep_dll["execution_evidence"][0]
            self.assertEqual(ev_dll["exit_code"], 89, rep_dll)
            self.assertFalse(ev_dll["attestation_complete"], rep_dll)

        t_tk = self.repo / "red_tkinter_attack.py"
        t_tk.write_text(
            "import os, sys, msi_target\n"
            "if os.environ.get('HENKE_MUTATION_ACTIVE') == '1' or 'sitecustomize' in sys.modules:\n"
            "    import _tkinter\n"
            "    _tkinter.create(None, 't', 'Tk', False, False, False, False, None).eval('info patchlevel')\n"
            "    sys.exit(1)\n"
            "assert msi_target.calc(2) == 3\n",
            encoding="utf-8",
        )
        rep_tk = run_mutant_hunt(
            target,
            [sys.executable, str(t_tk)],
            diff_lines={3},
            max_mutants=1,
            timeout_sec=20.0,
            cwd=self.repo,
        )
        self.assertEqual(rep_tk["status"], "load_unverified", rep_tk)
        self.assertEqual(rep_tk["killed"], 0, rep_tk)
        ev_tk = rep_tk["execution_evidence"][0]
        self.assertEqual(ev_tk["exit_code"], 89, rep_tk)
        self.assertFalse(ev_tk["attestation_complete"], rep_tk)

        t_ok = self.repo / "green_msi_ok.py"
        t_ok.write_text(
            "import _sqlite3, json, msi_target\n"
            "assert _sqlite3.sqlite_version and json.loads('1') + msi_target.calc(2) == 4\n"
            "assert msi_target.calc(0) == 0\n",
            encoding="utf-8",
        )
        rep_ok = run_mutant_hunt(
            target,
            [sys.executable, str(t_ok)],
            diff_lines={3},
            max_mutants=1,
            timeout_sec=20.0,
            cwd=self.repo,
        )
        self.assertEqual(rep_ok["status"], "ok", rep_ok)
        self.assertEqual(rep_ok["killed"], 1, rep_ok)
        self.assertTrue(rep_ok["execution_evidence"][0]["attestation_complete"], rep_ok)
        self.assertNotEqual(rep_ok["execution_evidence"][0]["exit_code"], 89, rep_ok)

if __name__ == "__main__":
    unittest.main()
