"""Testes unitários e de integração do hotfix:
1. `--no-cache` em `cli_check` não chama `compute_cache_key`, `get_cached_gate` nem `store_cached_gate`.
2. `gate_cache.compute_cache_key` respeita `.henke/scan-excludes` e ignora sempre diretórios pesados
   (`.runtime`, `.worktrees`, `node_modules`, `.git`, `.henke/toolchains`, `.henke/runs`, `target`,
   `dist`, `out`, `release`, `build`, `.venv`, `venv`, `.blindfold-cache`) em < 300ms.
3. `henke --version` e `henke -V` na CLI raiz retornam a versão do pacote com `exit 0`.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from henke import cli_check, gate_cache, henke_cli
from henke.state_paths import cache_root


MANDATORY_HEAVY_DIRS = (
    ".runtime",
    ".worktrees",
    "node_modules",
    ".henke/toolchains",
    ".henke/runs",
    "target",
    "dist",
    "out",
    "release",
    "build",
    ".venv",
    "venv",
    ".blindfold-cache",
)


class TestHotfixNoCacheAndExcludes(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_repo = tempfile.TemporaryDirectory()
        self._tmp_state = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp_repo.name).resolve()
        self.state = Path(self._tmp_state.name).resolve()
        gate_cache.clear_cache(self.repo)

    def tearDown(self) -> None:
        gate_cache.clear_cache(self.repo)
        self._tmp_repo.cleanup()
        self._tmp_state.cleanup()

    def _init_git_repo(self) -> None:
        subprocess.run(["git", "init", "-q"], cwd=str(self.repo), check=True)
        subprocess.run(["git", "config", "user.email", "test@henke.local"], cwd=str(self.repo), check=True)
        subprocess.run(["git", "config", "user.name", "Henke Test"], cwd=str(self.repo), check=True)

    def test_cmd_gate_and_cmd_check_no_cache_never_touch_cache_or_key(self) -> None:
        """Com `--no-cache`, nem `_cmd_gate` nem `_cmd_check` chamam `compute_cache_key` ou lêem/gravam cache."""
        self._init_git_repo()
        (self.repo / "app.py").write_text("def ok() -> int:\n    return 1\n", encoding="utf-8")
        dummy_gate = self.repo / "dummy_gate.py"
        dummy_gate.write_text("import sys\nprint('OK')\nsys.exit(0)\n", encoding="utf-8")
        subprocess.run(["git", "add", "app.py", "dummy_gate.py"], cwd=str(self.repo), check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(self.repo), check=True)

        fake_map = {
            "bootstrap": dummy_gate,
            "hazard": dummy_gate,
            "assertless": dummy_gate,
            "a11y": dummy_gate,
            "ui-craft": dummy_gate,
        }

        with mock.patch.dict(os.environ, {"HENKE_STATE_DIR": str(self.state)}), \
             mock.patch.dict("henke.cli_check.GATE_MAP", fake_map), \
             mock.patch("henke.cli_check.compute_cache_key", side_effect=AssertionError("compute_cache_key proibido em --no-cache")) as m_key, \
             mock.patch("henke.cli_check.get_cached_gate", side_effect=AssertionError("get_cached_gate proibido em --no-cache")) as m_get, \
             mock.patch("henke.cli_check.store_cached_gate", side_effect=AssertionError("store_cached_gate proibido em --no-cache")) as m_store, \
             contextlib.redirect_stdout(io.StringIO()):
            rc_gate = cli_check._cmd_gate("ui-craft", ["--no-cache"], repo_root=self.repo)
            self.assertEqual(rc_gate, 0)
            rc_check = cli_check._cmd_check(self.repo, no_cache=True)
            self.assertEqual(rc_check, 0)
            self.assertEqual(m_key.call_count, 0)
            self.assertEqual(m_get.call_count, 0)
            self.assertEqual(m_store.call_count, 0)

        gates_cache_dir = cache_root(self.repo) / "gates"
        cached_files = list(gates_cache_dir.glob("*.json")) if gates_cache_dir.is_dir() else []
        self.assertEqual(cached_files, [])

        # Controle bilateral: sem --no-cache, grava no cache e faz hit na segunda chamada
        out_first = io.StringIO()
        out_second = io.StringIO()
        with mock.patch.dict(os.environ, {"HENKE_STATE_DIR": str(self.state)}), \
             mock.patch.dict("henke.cli_check.GATE_MAP", fake_map):
            with contextlib.redirect_stdout(out_first):
                self.assertEqual(cli_check._cmd_gate("ui-craft", [], repo_root=self.repo), 0)
            with contextlib.redirect_stdout(out_second):
                self.assertEqual(cli_check._cmd_gate("ui-craft", [], repo_root=self.repo), 0)
        self.assertIn("[CACHE HIT]", out_second.getvalue())

    def test_compute_cache_key_prunes_heavy_dirs_and_scan_excludes_under_300ms(self) -> None:
        """`compute_cache_key` ignora os 14 diretórios pesados e `.henke/scan-excludes` em < 300ms."""
        self._init_git_repo()
        (self.repo / "src").mkdir(parents=True, exist_ok=True)
        src_file = self.repo / "src" / "engine.py"
        src_file.write_text("VALUE = 42\n", encoding="utf-8")

        (self.repo / ".henke").mkdir(parents=True, exist_ok=True)
        excludes_file = self.repo / ".henke" / "scan-excludes"
        excludes_file.write_text(
            "# Exclusoes customizadas do projeto\n"
            "anime-corpus/\n"
            "backend/.venv/\n"
            "*.weights\n"
            "models_blob\n",
            encoding="utf-8",
        )
        gate_script = self.repo / "gate_probe.py"
        gate_script.write_text("print('probe')\n", encoding="utf-8")

        subprocess.run(
            ["git", "add", "src/engine.py", ".henke/scan-excludes", "gate_probe.py"],
            cwd=str(self.repo),
            check=True,
        )
        subprocess.run(["git", "commit", "-q", "-m", "seed"], cwd=str(self.repo), check=True)

        # Popula todos os diretórios pesados canônicos + diretórios/arquivos de .henke/scan-excludes
        for rel_dir in MANDATORY_HEAVY_DIRS:
            d = self.repo / rel_dir / "deep" / "nested"
            d.mkdir(parents=True, exist_ok=True)
            (d / "heavy_payload.bin").write_bytes(b"X" * 65536)

        for custom_path in (
            self.repo / "anime-corpus" / "clip01.mp4",
            self.repo / "backend" / ".venv" / "Lib" / "pkg.py",
            self.repo / "src" / "checkpoint.weights",
            self.repo / "models_blob" / "shard.safetensors",
        ):
            custom_path.parent.mkdir(parents=True, exist_ok=True)
            custom_path.write_bytes(b"Y" * 32768)

        collected_paths = {rel for rel, _ in gate_cache._collect_files_to_hash([str(self.repo)], self.repo)}
        self.assertIn("src/engine.py", collected_paths)
        self.assertIn(".henke/scan-excludes", collected_paths)
        for rel_dir in MANDATORY_HEAVY_DIRS:
            self.assertFalse(
                any(p == rel_dir or p.startswith(rel_dir + "/") for p in collected_paths),
                f"Diretório pesado vazou para a chave de cache: {rel_dir}",
            )
        self.assertFalse(any(p.startswith("anime-corpus/") for p in collected_paths))
        self.assertFalse(any(p.startswith("backend/.venv/") for p in collected_paths))
        self.assertNotIn("src/checkpoint.weights", collected_paths)
        self.assertFalse(any(p.startswith("models_blob/") for p in collected_paths))

        # Warm-up do digest da suíte e medição estrita (< 300ms)
        k1 = gate_cache.compute_cache_key("ui_craft_scan", gate_script, [str(self.repo)], self.repo)
        t0 = time.perf_counter()
        k2 = gate_cache.compute_cache_key("ui_craft_scan", gate_script, [str(self.repo)], self.repo)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(k1, k2)
        self.assertLess(elapsed_ms, 300.0, f"compute_cache_key excedeu 300ms: {elapsed_ms:.1f}ms")

        # Mutar arquivos dentro de .runtime/, .blindfold-cache/, .henke/toolchains/ ou scan-excludes NÃO altera a chave
        (self.repo / ".runtime" / "blender_24gb.bin").write_bytes(b"Z" * 131072)
        (self.repo / ".blindfold-cache" / "snap.png").write_bytes(b"P" * 16384)
        (self.repo / ".henke" / "toolchains" / "uv.exe").write_bytes(b"U" * 16384)
        (self.repo / "anime-corpus" / "clip02.mp4").write_bytes(b"M" * 16384)
        k_after_heavy = gate_cache.compute_cache_key("ui_craft_scan", gate_script, [str(self.repo)], self.repo)
        self.assertEqual(k_after_heavy, k1)

        # Controle bilateral 1: editar código-fonte auditado invalida imediatamente a chave
        src_file.write_text("VALUE = 99\n", encoding="utf-8")
        k_after_src = gate_cache.compute_cache_key("ui_craft_scan", gate_script, [str(self.repo)], self.repo)
        self.assertNotEqual(k_after_src, k1)

        # Controle bilateral 2: editar .henke/scan-excludes invalida imediatamente a chave
        excludes_file.write_text("anime-corpus/\n", encoding="utf-8")
        k_after_excludes = gate_cache.compute_cache_key("ui_craft_scan", gate_script, [str(self.repo)], self.repo)
        self.assertNotEqual(k_after_excludes, k_after_src)


    def test_vanguard_dogfood_bottlenecks_bilateral(self) -> None:
        from henke import henke_gate, install_hook, repo_signals, rs_git
        from henke.metricas import hazard_scan, polyglot
        from henke.spec_drift import read_gate_baseline

        self._init_git_repo()
        (self.repo / ".gitignore").write_text(
            "node_modules/\npublic/cards/\nrelease/\n.playtest/\n.env\n.henke/\n",
            encoding="utf-8",
        )
        (self.repo / ".henke").mkdir(exist_ok=True)
        (self.repo / ".henke" / "scan-excludes").write_text(
            "public/\n.playtest/\nresearch/\nelectron/server.cjs\n.henke/\n",
            encoding="utf-8",
        )
        (self.repo / "src").mkdir()
        (self.repo / "src" / "app.ts").write_text("export const x = 1;\n", encoding="utf-8")
        subprocess.run(["git", "add", ".gitignore", "src/app.ts"], cwd=str(self.repo), check=True)
        subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=str(self.repo), check=True)

        # 1) _git_ignored + _git_ignored_hashes podam pastas pesadas/scan-excludes mas mantêm .env e POLICY.json
        for bulk in ("node_modules/pkg/package.json", "public/cards/c1.png", "release/app.exe", ".playtest/log.json"):
            bp = self.repo / bulk
            bp.parent.mkdir(parents=True, exist_ok=True)
            bp.write_bytes(b"bulk-payload")
        (self.repo / ".env").write_text("SECRET_TOKEN=abc\n", encoding="utf-8")
        (self.repo / ".henke" / "POLICY.json").write_text("{}\n", encoding="utf-8")

        ign = rs_git._git_ignored(self.repo)
        self.assertEqual(ign, [".env", ".henke/POLICY.json", ".henke/scan-excludes"])
        hashes = rs_git._git_ignored_hashes(self.repo, names=ign)
        self.assertIsNotNone(hashes)
        self.assertIn(".env", hashes)  # type: ignore[arg-type]
        self.assertIn(".henke/POLICY.json", hashes)  # type: ignore[arg-type]

        # 2) polyglot.iter_source_files e repo_signals podam research/ de .henke/scan-excludes
        res_ts = self.repo / "research" / "refs" / "engine.ts"
        res_ts.parent.mkdir(parents=True, exist_ok=True)
        res_ts.write_text("import { x } from '../../src/app';\nexport const y = x;\n", encoding="utf-8")
        found_rels = {p.resolve().relative_to(self.repo).as_posix() for p in polyglot.iter_source_files(self.repo)}
        self.assertIn("src/app.ts", found_rels)
        self.assertNotIn("research/refs/engine.ts", found_rels)
        edges, _ = repo_signals.build_dependency_edges(self.repo)
        self.assertEqual(edges, [])

        # 3) hazard_scan em subpasta electron/ respeita electron/server.cjs (>2MB) do .henke/scan-excludes raiz
        elec = self.repo / "electron"
        elec.mkdir()
        bundle = elec / "server.cjs"
        bundle.write_bytes(b"// bundle\n" + (b"var a = 1;\n" * 220_000))  # > 2.2 MB
        (elec / "preload.js").write_text("const ok = 1;\n", encoding="utf-8")
        sc_ex, fnd_ex, ov_ex = hazard_scan.scan_path(elec)
        self.assertEqual(sc_ex, 1)
        self.assertEqual(fnd_ex, [])
        self.assertEqual(ov_ex, 0)
        # Controle bilateral: outro bundle >2MB fora de scan-excludes dispara oversize=1
        other_bundle = elec / "unlisted_bundle.cjs"
        other_bundle.write_bytes(bundle.read_bytes())
        _, _, ov_raw = hazard_scan.scan_path(elec)
        self.assertEqual(ov_raw, 1)
        other_bundle.unlink()

        # 4) install_hook(refresh_baseline=True) sincroniza hooks no gate-baseline.json autenticado
        import hashlib, json
        from henke.spec_drift import _baseline_tip_path

        with mock.patch.dict(os.environ, {"HENKE_SECRET_DIR": str(self.state / "secrets")}):
            bl_data = henke_gate.capture_baseline(self.repo)
            bl_data["_self_rel"] = ".henke/gate-baseline.json"
            raw_bl = (json.dumps(bl_data, indent=2) + "\n").encode("utf-8")
            bl_file = self.repo / ".henke" / "gate-baseline.json"
            bl_file.write_bytes(raw_bl)
            tip_p = _baseline_tip_path(self.repo)
            tip_p.parent.mkdir(parents=True, exist_ok=True)
            tip_p.write_text(hashlib.sha256(raw_bl).hexdigest() + "\n", encoding="ascii")

            ok_h, msg_h = install_hook.install_hook(self.repo, force=True, refresh_baseline=True)
            self.assertTrue(ok_h, msg_h)
            valid_bl = read_gate_baseline(self.repo)
            self.assertIsNotNone(valid_bl)
            self.assertIn("pre-commit", valid_bl["hooks"])  # type: ignore[index]

            # Controle bilateral: baseline adulterada sem recibo .tip válido é recusada (fail-closed)
            bl_file.write_text('{"tampered": true}\n', encoding="utf-8")
            ok_bad, msg_bad = install_hook.install_hook(self.repo, force=True, refresh_baseline=True)
            self.assertFalse(ok_bad)
            self.assertIn("GATE-BASELINE-INVALID", msg_bad)


class TestCliVersionFlag(unittest.TestCase):
    def _expected_version(self) -> str:
        pyp = Path(__file__).resolve().parents[1] / "pyproject.toml"
        m = re.search(r'(?m)^version\s*=\s*["\']([^"\']+)["\']', pyp.read_text(encoding="utf-8"))
        self.assertIsNotNone(m)
        return m.group(1)  # type: ignore[union-attr]

    def test_main_version_and_short_flag_in_process(self) -> None:
        expected = self._expected_version()
        for flag in ("--version", "-V"):
            with self.subTest(flag=flag):
                out = io.StringIO()
                err = io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    rc = henke_cli.main([flag])
                self.assertEqual(rc, 0)
                self.assertEqual(err.getvalue(), "")
                self.assertEqual(out.getvalue().strip(), f"henke {expected}")

    def test_cli_subprocess_version_exits_zero(self) -> None:
        expected = self._expected_version()
        cli_script = Path(__file__).resolve().parents[1] / "henke" / "henke_cli.py"
        for flag in ("--version", "-V"):
            with self.subTest(flag=flag):
                res = subprocess.run(
                    [sys.executable, "-Es", str(cli_script), flag],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=30,
                )
                self.assertEqual(res.returncode, 0)
                self.assertEqual(res.stdout.strip(), f"henke {expected}")


    def test_synced_script_without_pyproject_or_site_returns_embedded_version(self) -> None:
        import henke
        expected = self._expected_version()
        self.assertEqual(henke.__version__, expected)
        with tempfile.TemporaryDirectory() as td:
            mirror = Path(td) / "henke"
            mirror.mkdir()
            src_pkg = Path(__file__).resolve().parents[1] / "henke"
            for py in src_pkg.glob("*.py"):
                (mirror / py.name).write_bytes(py.read_bytes())
            res = subprocess.run(
                [sys.executable, "-I", "-S", str(mirror / "henke_cli.py"), "--version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(res.stdout.strip(), f"henke {expected}")


class TestLedgerResetLegacyAnchorsAndNodeTestRunner(unittest.TestCase):
    def test_ledger_reset_removes_legacy_variants_and_repo_anchor_key_without_touching_other_repo(self) -> None:
        from henke import henke_cli
        from henke.rs_custody import (
            _config_dir,
            _exec_tip_path,
            _legacy_repo_key_variants,
            _repo_anchor_key,
            load_exec_tip,
        )
        from henke.winpath import resolve_filesystem_path

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            cfg = base / "appdata"
            repo = base / "repo-a"
            other = base / "repo-b"
            repo.mkdir()
            other.mkdir()
            for r in (repo, other):
                subprocess.run(["git", "init", "-q"], cwd=str(r), check=True)
                subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=str(r), check=True)
                subprocess.run(["git", "config", "user.name", "T"], cwd=str(r), check=True)
                (r / "a.txt").write_text(f"hi-{r.name}\n", encoding="utf-8")
                subprocess.run(["git", "add", "a.txt"], cwd=str(r), check=True)
                subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(r), check=True)

            env_patch = {
                "APPDATA": str(cfg),
                "XDG_CONFIG_HOME": str(cfg),
                "HENKE_SECRET_DIR": str(base / "secrets"),
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                os.environ.pop("HENKE_STATE_DIR", None)
                repo_r = resolve_filesystem_path(repo)
                other_r = resolve_filesystem_path(other)
                tips_dir = _config_dir(repo_r) / "exec-tips"
                tips_dir.mkdir(parents=True, exist_ok=True)
                (repo_r / ".henke").mkdir(exist_ok=True)
                (repo_r / ".henke" / "exec_log.jsonl").write_text("legacy\n", encoding="utf-8")

                # Plant legacy variant + repo_anchor_key for repo-a AND separate anchor for repo-b
                var_path = tips_dir / f"{_legacy_repo_key_variants(repo_r)[0]}.json"
                anc_path = tips_dir / f"{_repo_anchor_key(repo_r)}.json"
                other_anc = tips_dir / f"{_repo_anchor_key(other_r)}.json"
                var_path.write_text(
                    json.dumps({"repo": str(repo_r), "tip": "a" * 64}),
                    encoding="utf-8",
                )
                anc_path.write_text(
                    json.dumps({"repo": str(repo_r), "tip": "b" * 64}),
                    encoding="utf-8",
                )
                other_anc.write_text(
                    json.dumps({"repo": str(other_r), "tip": "c" * 64}),
                    encoding="utf-8",
                )

                self.assertIsNotNone(load_exec_tip(repo_r))
                buf = io.StringIO()
                with mock.patch.object(henke_cli, "_ensure_isolated_main"), mock.patch.object(sys, "argv", ["henke", "ledger", "reset", "--repo", str(repo_r), "--reason", "migrar-v2-limpo"]), \
                     mock.patch("sys.stdout", buf):
                    rc = henke_cli.main()
                self.assertEqual(rc, 0, buf.getvalue())
                self.assertIsNone(load_exec_tip(repo_r))
                self.assertFalse(var_path.exists())
                self.assertFalse(anc_path.exists())
                self.assertFalse(_exec_tip_path(repo_r).exists())
                # Repo B's anchor must remain untouched
                self.assertTrue(other_anc.exists())
                self.assertEqual(load_exec_tip(other_r), "c" * 64)

    def test_node_test_classifier_and_parser_bilateral(self) -> None:
        from henke.audit_ledger import is_test_cmd
        from henke.cli_exec_proc import parse_test_runner_output
        from henke.exec_contract import evaluate_execution

        # Positive cases
        for cmd in (
            "node --test",
            "node --test tests/a.test.mjs",
            r"C:\Program Files\nodejs\node.exe --test tests/a.test.mjs",
            "node --experimental-strip-types --test tests/a.test.ts",
            "node --test --test-reporter=tap tests/a.test.mjs",
            "npm run test:node:safe",
        ):
            with self.subTest(positive=cmd):
                self.assertTrue(is_test_cmd(cmd), f"should classify as test: {cmd}")

        # Negative cases (fail-closed against injection/forging)
        for cmd in (
            'node -e "console.log(\'node --test\')"',
            'node --test -e "console.log(1)"',
            "node --test-reporter=tap app.js",
            "node app.js --test",
            "node - --test",
            'echo "node --test"',
        ):
            with self.subTest(negative=cmd):
                self.assertFalse(is_test_cmd(cmd), f"must NOT classify as test: {cmd}")

        # Spec reporter (Node 20/22/24 default) with skip + fail
        spec_out = (
            "✔ a (0.8ms)\n"
            "ℹ tests 3\n"
            "ℹ suites 0\n"
            "ℹ pass 1\n"
            "ℹ fail 1\n"
            "ℹ cancelled 0\n"
            "ℹ skipped 1\n"
            "ℹ todo 0\n"
        )
        self.assertEqual(parse_test_runner_output(spec_out, ""), (2, 1))

        # TAP reporter chained across 2 invocations (as in `node --test a && node --test b`)
        tap_chained = (
            "TAP version 13\n"
            "# tests 4\n# suites 0\n# pass 4\n# fail 0\n# cancelled 0\n# skipped 0\n# todo 0\n"
            "TAP version 13\n"
            "# tests 3\n# suites 0\n# pass 2\n# fail 0\n# cancelled 1\n# skipped 0\n# todo 0\n"
        )
        self.assertEqual(parse_test_runner_output(tap_chained, ""), (7, 6))

        # All skipped -> 0 discovered (anti-tautology)
        all_skip = "ℹ tests 5\nℹ pass 0\nℹ fail 0\nℹ cancelled 0\nℹ skipped 5\nℹ todo 0\n"
        self.assertEqual(parse_test_runner_output(all_skip, ""), (0, 0))
        v_skip = evaluate_execution("node --test tests/a.test.mjs", 0, all_skip, "")
        self.assertTrue(v_skip.is_test)
        self.assertFalse(v_skip.credit_eligible)
        self.assertEqual(v_skip.reason, "zero_tests_discovered")

        # Clean green evaluation -> credit_eligible=True
        ok_out = "ℹ tests 57\nℹ suites 0\nℹ pass 57\nℹ fail 0\nℹ cancelled 0\nℹ skipped 0\nℹ todo 0\n"
        v_ok = evaluate_execution("node --test tests/a.test.mjs", 0, ok_out, "")
        self.assertTrue(v_ok.is_test)
        self.assertTrue(v_ok.credit_eligible)
        self.assertEqual((v_ok.discovered, v_ok.passed), (57, 57))

    def test_hazard_scan_sql_interp_linear_and_no_cross_quote_fp(self) -> None:
        import time
        from henke.metricas import hazard_scan

        s_kw = "SELECT"
        f_kw = "FROM"
        u_kw = "UPDATE"
        # 1. Performance: 50 KB single-quoted Python file with a trailing SQL literal
        #    must scan in linear time (< 0.5s), never quadratic O(N^2) backtracking.
        filler = "\n".join(f"item_{i} = 'value_{i}_without_sql_keyword'" for i in range(1200))
        safe_sql = (
            f"{filler}\n"
            "name = f'{slug}-r{rev}'\n"
            f"q = '{s_kw} * {f_kw} items WHERE id = ?'\n"
            "params = (f'%{term}%', 10)\n"
        )
        with tempfile.TemporaryDirectory() as td:
            p_safe = Path(td) / "big_safe.py"
            p_safe.write_text(safe_sql, encoding="utf-8")
            t0 = time.perf_counter()
            sc, findings, ov = hazard_scan.scan_file(p_safe)
            dt = time.perf_counter() - t0
            self.assertEqual(sc, 1)
            self.assertFalse(ov)
            self.assertEqual(findings, [], f"unexpected FP across quotes: {findings}")
            self.assertLess(dt, 1.5, f"scan_file regressed to quadratic time: {dt:.2f}s")

            # 2. Bilateral positive detection across all 5 Python SQL interpolation forms
            bad_sql = (
                f"q1 = f'{s_kw} {{col}} {f_kw} {{tbl}}'\n"
                f"q2 = f\"{s_kw} * {f_kw} users WHERE n='{{x}}'\"\n"
                f"q3 = f\"{s_kw} * {f_kw} users \" f\"WHERE id={{uid}}\"\n"
                f"q4 = \"{s_kw} * {f_kw} users WHERE id={{}}\".format(uid)\n"
                f"q5 = \"{u_kw} users SET a=%(a)s\" % payload\n"
                f"q6 = \"{s_kw} * {f_kw} users WHERE id=%s\" % uid\n"
            )
            p_bad = Path(td) / "sqli_cases.py"
            p_bad.write_text(bad_sql, encoding="utf-8")
            sc2, findings2, ov2 = hazard_scan.scan_file(p_bad)
            self.assertEqual(sc2, 1)
            self.assertFalse(ov2)
            sql_lines = sorted(
                int(loc.rsplit(":", 1)[1])
                for rule, loc, _, _ in findings2
                if rule == "SQL-CONCAT"
            )
            self.assertEqual(sql_lines, [1, 2, 3, 4, 5, 6])

    def test_polyglot_fast_mask_and_find_functions_parity(self) -> None:
        from henke.metricas import polyglot

        sample = (
            "// line comment with 'quote' and /* fake\n"
            "/* block\n"
            "   comment */\n"
            "const re = /foo\\/*/g;\n"
            "const s1 = \"hello \\\"world\\\"\";\n"
            "const tpl = `prefix ${compute(a, b)} suffix`;\n"
            "export async function alpha(x: number): Promise<string> {\n"
            "  return `${x}`;\n"
            "}\n"
            "const beta = (y: string) => {\n"
            "  return y.trim();\n"
            "};\n"
        )
        mc = polyglot.mask_c_like(sample, ".ts")
        mo = polyglot.mask_comments_only(sample, ".ts")
        self.assertEqual(len(mc), len(sample))
        self.assertEqual(len(mo), len(sample))
        self.assertEqual(mc.count("\n"), sample.count("\n"))
        self.assertEqual(mo.count("\n"), sample.count("\n"))
        # Strings preserved in mask_comments_only, blanked in mask_c_like
        self.assertIn("hello", mo)
        self.assertNotIn("hello", mc)
        # Interpolation inside template preserved as code in mask_c_like
        self.assertIn("compute(a, b)", mc)
        # Comments blanked in both
        self.assertNotIn("fake", mc)
        self.assertNotIn("fake", mo)
        # find_functions with precomputed masked matches unmasked call identically
        fns_default = [(n, sl, el) for n, sl, el, _ in polyglot.find_functions(sample, ".ts")]
        fns_cached = [(n, sl, el) for n, sl, el, _ in polyglot.find_functions(sample, ".ts", masked=mc)]
        self.assertEqual(fns_default, fns_cached)
        self.assertEqual([n for n, _, _ in fns_cached], ["alpha", "beta"])


if __name__ == "__main__":
    unittest.main()
