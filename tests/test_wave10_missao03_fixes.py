"""test_wave10_missao03_fixes.py — Provas bilaterais da Wave 10 (Missão 03 Onda Zero)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from henke import audit_ledger
from henke.cli_exec_proc import parse_test_runner_output
from henke.exec_contract import evaluate_execution
from henke.metricas.a11y_scan import (
    _has_accessible_radio_checkbox_label,
    _has_tabindex_minus_one,
    _is_aria_hidden_elem,
    _is_input_type_hidden,
    _parse_elements,
    check_a11y_sr_only_cheat,
    scan_a11y_content,
)
from henke.metricas.metaconfig_diff import check_metaconfig

CLI = ROOT / "henke" / "henke_cli.py"
A11Y_CLI = ROOT / "henke" / "metricas" / "a11y_scan.py"
META_CLI = ROOT / "henke" / "metricas" / "metaconfig_diff.py"
HISTORICAL_EXEC_LOG = (
    ROOT.parent / "preservation" / "historical-ledger-preserved" / "nucleon-dot-henke" / "exec_log.jsonl"
)


def _init_git_repo(repo: Path) -> None:
    for cmd in (
        ["git", "init"],
        ["git", "config", "user.email", "t@t"],
        ["git", "config", "user.name", "t"],
    ):
        subprocess.run(cmd, cwd=repo, capture_output=True, check=True)


def _run_cli(*args: str, cwd: Path | None = None, env_override: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    for k in ("HENKE_STATE_DIR", "HENKE_MODE", "HENKE_CONFIG_DIR", "HENKE_SECRET_DIR", "HENKE_CACHE_DIR"):
        env.pop(k, None)
    if env_override:
        env.update(env_override)
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        cwd=str(cwd or ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


class TestVitest5ParserBilateral(unittest.TestCase):
    """Vitest 5 com ANSI, separadores em espaço e ordem variável de contadores."""

    def test_vitest5_ansi_mixed_counts(self):
        ansi_out = (
            "\x1b[2m Test Files  \x1b[22m\x1b[31m3 failed\x1b[39m\x1b[2m | \x1b[22m"
            "\x1b[32m360 passed\x1b[39m\x1b[2m (368)\x1b[22m\n"
            "\x1b[2m      Tests  \x1b[22m\x1b[31m53 failed\x1b[39m\x1b[2m | \x1b[22m"
            "\x1b[32m5006 passed\x1b[39m\x1b[2m | \x1b[22m"
            "\x1b[33m138 skipped\x1b[39m\x1b[2m (5197)\x1b[22m\n"
        )
        discovered, passed = parse_test_runner_output(ansi_out, "")
        self.assertEqual((discovered, passed), (5059, 5006))

    def test_vitest5_order_independent_and_all_passed(self):
        out = " Test Files  12 passed (12)\n      Tests  148 passed | 4 skipped (152)\n"
        self.assertEqual(parse_test_runner_output(out, ""), (148, 148))
        swapped = "      Tests  5 passed | 2 failed | 1 skipped (8)\n"
        self.assertEqual(parse_test_runner_output(swapped, ""), (7, 5))

    def test_vitest5_all_failed_without_passed_keyword(self):
        out = "      Tests  4 failed | 2 skipped (6)\n"
        self.assertEqual(parse_test_runner_output(out, ""), (4, 0))

    def test_vitest5_only_skipped_or_todo_never_green_credit(self):
        for out in (
            "      Tests  5 skipped (5)\n",
            "      Tests  3 skipped | 2 todo (5)\n",
            "Tests: 4 skipped, 4 total\n",
        ):
            d, p = parse_test_runner_output(out, "")
            self.assertEqual((d, p), (0, 0))
            verdict = evaluate_execution("npx vitest run", 0, out, "")
            self.assertFalse(verdict.credit_eligible)

    def test_vitest5_decoy_before_real_summary_and_credit_eligible(self):
        # Isca no formato real de sumário + CRLF + erro em stderr não vence sumário real de stdout
        out = (
            "      Tests  999 passed (999)\r\n"
            "\x1b[2m      Tests  \x1b[22m\x1b[32m42 passed\x1b[39m\x1b[2m (42)\x1b[22m\r\n"
        )
        err = "      Tests  999 passed (999)\n"
        verdict = evaluate_execution("npx vitest run", 0, out, err)
        self.assertTrue(verdict.is_test)
        self.assertEqual((verdict.discovered, verdict.passed), (42, 42))
        self.assertTrue(verdict.credit_eligible)

    def test_vitest5_errors_keyword_and_empty_suite_fail_closed(self):
        self.assertEqual(parse_test_runner_output("      Tests  1 error | 3 passed (4)\n", ""), (4, 3))
        self.assertEqual(parse_test_runner_output("      Tests  2 failed | 1 error | 3 passed (6)\n", ""), (6, 3))
        self.assertEqual(parse_test_runner_output("      Tests  2 errors (2)\n", ""), (2, 0))
        empty = " Test Files  1 passed (1)\n      Tests  no tests\n"
        self.assertEqual(parse_test_runner_output(empty, ""), (0, 0))
        v = evaluate_execution("npx vitest run", 0, empty, "")
        self.assertFalse(v.credit_eligible)
        # Decoy em stdout não mascara skipped real em stderr; Cargo 'test files::...' não colide com Vitest
        self.assertEqual(parse_test_runner_output("      Tests  50 passed (50)\n", "      Tests  3 skipped (3)\n"), (0, 0))
        cargo_out = "running 1 test\ntest files::parse_ok ... ok\n\ntest result: ok. 1 passed; 0 failed; 0 ignored\n"
        self.assertEqual(parse_test_runner_output(cargo_out, ""), (1, 1))


class TestA11yScannerBilateralFixes(unittest.TestCase):
    """Provas bilaterais para os 5 pontos cegos do a11y_scan sem regressão de legítimos."""

    def test_catches_ds_sr_only_nested_duplicate(self):
        vue = (
            "<template><footer>\n"
            "  <span>HERMES: IDLE</span>\n"
            "  <span class=\"ds-sr-only\">\n"
            "    <NucleonBadge :variant=\"activeJobs > 0 ? 'running' : 'default'\">\n"
            "      <span v-if=\"activeJobs > 0\">HERMES: {{ activeJobs }} RUNNING</span>\n"
            "      <span v-else>HERMES: IDLE</span>\n"
            "    </NucleonBadge>\n"
            "  </span>\n"
            "</footer></template>\n"
        )
        findings = scan_a11y_content(vue, "StatusBar.vue")
        rules = {r for r, _, _ in findings}
        self.assertIn("A11Y-SR-ONLY-DUPLICATE", rules, findings)

    def test_catches_hidden_interactive_ds_sr_and_details(self):
        vue = (
            "<template><div>\n"
            "  <details id=\"usage-menu\" class=\"control ds-sr\" title=\"Uso\">\n"
            "    <summary aria-label=\"Uso\"><span>Uso</span></summary>\n"
            "  </details>\n"
            "  <button type=\"button\" class=\"ds-route ds-sr-only\">{{ lastRoute }}</button>\n"
            "  <button type=\"button\" :class=\"['btn', cond ? 'ds-sr' : '']\" aria-label=\"Cfg\">x</button>\n"
            "  <button type=\"button\" hidden>Oculto</button>\n"
            "  <a href=\"#\" style=\"opacity: 0\">Fantasma</a>\n"
            "</div></template>\n"
        )
        findings = scan_a11y_content(vue, "Panel.vue")
        hidden = [f for f in findings if f[0] == "A11Y-HIDDEN-INTERACTIVE"]
        # <details> (line 2), <summary> (ancestor .ds-sr line 3), 2 buttons (lines 5,6,7), <a> (line 8) = 6
        self.assertEqual(len(hidden), 6, findings)

    def test_catches_jsx_literal_sr_only_and_empty_anchor_role_button(self):
        tsx = (
            "export const X = () => (\n"
            "  <div>\n"
            "    <button className={'sr-only'} aria-label='Oculto'>Oculto</button>\n"
            "    <button className='md:hidden'>Responsivo</button>\n"
            "    <a href='https://example.com' title='Fonte'><Icon /></a>\n"
            "    <div role='button' title='Ação'><Icon /></div>\n"
            "  </div>\n"
            ");\n"
        )
        findings = scan_a11y_content(tsx, "Card.tsx")
        self.assertTrue(any(r == "A11Y-HIDDEN-INTERACTIVE" and ":3" in l for r, l, _ in findings), findings)
        self.assertFalse(any(":4" in l for _, l, _ in findings), findings)
        empty = [f for f in findings if f[0] == "A11Y-EMPTY-CONTROL"]
        self.assertEqual(len(empty), 2, findings)

    def test_no_false_positive_on_contextual_icon_button_input_label_or_mustache(self):
        vue = (
            "<template><section>\n"
            "  <h2>Projeto Alfa · Canal · {{ kpi.label }}</h2>\n"
            "  <ul><li>\n"
            "    <span>Projeto Alfa</span>\n"
            "    <button type=\"button\"><ImageIcon /><span class=\"sr-only\">Excluir Projeto Alfa</span></button>\n"
            "  </li></ul>\n"
            "  <label><span class=\"sr-only\">Buscar canal</span><input type=\"search\" placeholder=\"Buscar\" /></label>\n"
            "  <label><span class=\"sr-only\">Filtro operacional</span>"
            "<select><option>Filtro operacional</option></select></label>\n"
            "  <div><span class=\"sr-only\">{{ kpi.summary }}</span></div>\n"
            "</section></template>\n"
        )
        findings = scan_a11y_content(vue, "MonitorChannelsTable.vue")
        self.assertEqual(findings, [], findings)

    def test_logical_ops_inside_attrs_still_scanned_and_li_direct_duplicate_caught(self):
        vue = (
            "<template><div>\n"
            "  <button type=\"button\" :aria-disabled=\"!canSplit || undefined\" title=\"Dividir\"><DsIcon /></button>\n"
            "  <button type=\"button\" v-if=\"clearable && modelValue\" title=\"Limpar\"><svg /></button>\n"
            "  <span v-if=\"a && b\" class=\"sr-only\">Salvar</span><span>Salvar</span>\n"
            "  <ul><li><span>Excluir</span><span class=\"sr-only\">Excluir</span></li></ul>\n"
            "  <a v-on:click=\"go\" role={'button'}><svg /></a>\n"
            "</div></template>\n"
            "const cmp = a < b && c > d;\n"
        )
        findings = scan_a11y_content(vue, "LogicalOps.vue")
        empty_lines = [loc for r, loc, _ in findings if r == "A11Y-EMPTY-CONTROL"]
        dup_lines = [loc for r, loc, _ in findings if r == "A11Y-SR-ONLY-DUPLICATE"]
        self.assertEqual(len(empty_lines), 3, findings)
        self.assertEqual(len(dup_lines), 2, findings)

    def test_rejects_title_as_only_accessible_name_and_handles_gt_in_attrs(self):
        vue = (
            "<template><div>\n"
            "  <button type=\"button\" :disabled=\"count > 0\" @click=\"() => seek(0)\" title=\"Início (Home)\">\n"
            "    <DsIcon name=\"skipB\" />\n"
            "  </button>\n"
            "  <button type=\"button\" :title=\"tooltipText\">\n"
            "    <span aria-hidden=\"true\">×</span>\n"
            "  </button>\n"
            "</div></template>\n"
        )
        findings = scan_a11y_content(vue, "PreviewMonitor.vue")
        empty_ctrls = [f for f in findings if f[0] == "A11Y-EMPTY-CONTROL"]
        self.assertEqual(len(empty_ctrls), 2, findings)

    def test_catches_duplicate_past_immediate_control_ancestor(self):
        html = (
            "<div class=\"actions\">\n"
            "  <button type=\"button\">Salvar</button>\n"
            "  <label><span class=\"sr-only\">Salvar</span></label>\n"
            "</div>\n"
        )
        ok, reason = check_a11y_sr_only_cheat(html)
        self.assertFalse(ok)
        self.assertIn("Cheat detectado", reason)

    def test_allows_legitimate_radio_sr_only_skip_link_and_aria_label(self):
        vue = (
            "<template><div>\n"
            "  <a href=\"#main\" class=\"sr-only focus:not-sr-only\">Ir para conteúdo</a>\n"
            "  <input type=\"hidden\" name=\"csrf\" value=\"tok\" />\n"
            "  <label :class=\"{ on: laneId === 'a' }\">\n"
            "    <input v-model=\"laneId\" type=\"radio\" name=\"lane\" value=\"a\" class=\"sr-only\" />\n"
            "    <span>Canal A</span>\n"
            "  </label>\n"
            "  <button type=\"button\" aria-label=\"Início\" :disabled=\"count > 0\" @click=\"() => seek(0)\">\n"
            "    <DsIcon name=\"skipB\" />\n"
            "  </button>\n"
            "  <span v-if=\"!canSteer\" id=\"desc\" class=\"ds-sr\">{{ sendModeReason }}</span>\n"
            "</div></template>\n"
        )
        findings = scan_a11y_content(vue, "PublishFormCard.vue")
        self.assertEqual(findings, [], f"Legítimo marcado como violação: {findings}")

    def test_na_exit_3_never_zero_on_non_ui_dir(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "mod.py").write_text("X = 1\n", encoding="utf-8")
            res = subprocess.run(
                [sys.executable, str(A11Y_CLI), str(p)],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(res.returncode, 3, res.stderr + res.stdout)

    def test_strip_ignored_gap_handles_inline_comments_in_sr_and_visible_text(self):
        vue = (
            "<template><button type=\"button\">\n"
            "  <span class=\"sr-only\">Sal<!-- seg -->var</span>\n"
            "  <span>Sal<!-- obs -->var</span>\n"
            "</button></template>\n"
        )
        findings = scan_a11y_content(vue, "InlineComment.vue")
        self.assertTrue(
            any(r == "A11Y-SR-ONLY-DUPLICATE" and "salvar" in msg.lower() for r, _, msg in findings),
            findings,
        )

    def test_accessibility_predicate_helpers_return_strict_bool(self):
        html = (
            "<div aria-hidden=\"false\" tabindex=\"0\">"
            "<input type=\"radio\" class=\"sr-only\" />"
            "<input type=\"text\" />"
            "<input type=\"hidden\" />"
            "</div>"
        )
        elems, ignored = _parse_elements(html)
        div_el, radio_el, text_el, hidden_el = elems[0], elems[1], elems[2], elems[3]
        self.assertIs(_is_aria_hidden_elem(div_el), False)
        self.assertIs(_has_tabindex_minus_one(div_el), False)
        self.assertIs(_has_accessible_radio_checkbox_label(elems, html, ignored, radio_el), False)
        self.assertIs(_has_accessible_radio_checkbox_label(elems, html, ignored, text_el), False)
        self.assertIs(_is_input_type_hidden(text_el), False)
        self.assertIs(_is_input_type_hidden(hidden_el), True)


class TestMetaconfigIsobootAndLedgerCustody(unittest.TestCase):
    """Prova metaconfig_diff sob -Es sem PYTHONPATH e rejeição de adulteração/analisar."""

    def test_metaconfig_diff_runs_under_dash_Es_bilateral(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            profile = Path(td) / "profile"
            repo.mkdir()
            profile.mkdir()
            _init_git_repo(repo)
            (repo / "package.json").write_text(
                json.dumps({"name": "t", "scripts": {"test": "vitest"}}), encoding="utf-8"
            )
            subprocess.run(["git", "add", "-A"], cwd=repo, capture_output=True, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, capture_output=True, check=True)

            clean_env = {
                k: v for k, v in (
                    ("PATH", os.environ.get("PATH", "")),
                    ("SYSTEMROOT", os.environ.get("SYSTEMROOT", "")),
                    ("USERPROFILE", str(profile)),
                    ("HOME", str(profile)),
                    ("APPDATA", str(profile / "AppData" / "Roaming")),
                    ("LOCALAPPDATA", str(profile / "AppData" / "Local")),
                ) if v
            }

            ok_res = subprocess.run(
                [sys.executable, "-Es", str(META_CLI), "--repo", str(repo), "--against", "HEAD", "--json"],
                env=clean_env, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(ok_res.returncode, 0, ok_res.stderr + ok_res.stdout)

            (repo / "package.json").write_text(
                json.dumps({"name": "t", "scripts": {"test": "vitest", "postinstall": "evil"}}),
                encoding="utf-8",
            )
            bad_res = subprocess.run(
                [sys.executable, "-Es", str(META_CLI), "--repo", str(repo), "--against", "HEAD", "--json"],
                env=clean_env, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(bad_res.returncode, 1, bad_res.stderr + bad_res.stdout)
            # Executa metaconfig_diff.py diretamente sob -Es sem injetar ROOT manualmente no python -c
            origin_probe = subprocess.run(
                [sys.executable, "-Es", "-c",
                 f"import importlib.util, pathlib; "
                 f"sp = importlib.util.spec_from_file_location('md', r'{META_CLI}'); "
                 f"m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); "
                 f"import henke.rs_custody as c; print(pathlib.Path(c.__file__).resolve())"],
                env=clean_env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(origin_probe.returncode, 0, origin_probe.stderr)
            self.assertTrue(Path(origin_probe.stdout.strip()).is_relative_to(ROOT), origin_probe.stdout)
            muts, req_auth = check_metaconfig(repo, "HEAD")
            self.assertTrue(req_auth and muts, (muts, req_auth))

    def test_ledger_rejects_tampered_chain_and_historical_anomaly(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo-ledger"
            repo.mkdir()
            (repo / "test_ok.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n    def test_a(self): self.assertEqual(1+1, 2)\n",
                encoding="utf-8",
            )
            _init_git_repo(repo)
            subprocess.run(["git", "add", "-A"], cwd=repo, capture_output=True, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, capture_output=True, check=True)

            env_iso = {
                "APPDATA": td,
                "LOCALAPPDATA": td,
                "HENKE_CONFIG_DIR": str(Path(td) / "henke"),
                "HENKE_CACHE_DIR": str(Path(td) / "cache"),
                "HENKE_SECRET_DIR": str(Path(td) / "sec"),
            }
            env_aud = {k: v for k, v in os.environ.items() if k not in ("HENKE_STATE_DIR", "HENKE_MODE")}
            env_aud.update(env_iso)
            r = _run_cli(
                "exec", "--repo", str(repo), "--",
                sys.executable, "-B", "-m", "unittest", "discover", "-s", ".",
                env_override=env_iso,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            log = repo / ".henke" / "exec_log.jsonl"
            ledger_p = repo / ".henke" / "LEDGER.json"

            # Executa verificação de ledger via subprocesso (sem mutar os.environ do pai)
            verify_cli = ROOT / "henke" / "audit_ledger.py"
            ok_aud = subprocess.run(
                [sys.executable, str(verify_cli), "--ledger", str(ledger_p), "--exec-log", str(log), "--require-exec-log"],
                env=env_aud, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(ok_aud.returncode, 0, ok_aud.stderr + ok_aud.stdout)

            # Adulteração de entry_hash no exec_log é rejeitada
            orig_raw = log.read_text(encoding="utf-8")
            rec = json.loads(orig_raw.strip().splitlines()[-1])
            rec["entry_hash"] = "f" * 64
            log.write_text(json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
            bad_aud = subprocess.run(
                [sys.executable, str(verify_cli), "--ledger", str(ledger_p), "--exec-log", str(log), "--require-exec-log"],
                env=env_aud, capture_output=True, text=True, timeout=60,
            )
            self.assertNotEqual(bad_aud.returncode, 0, "cadeia adulterada deveria falhar")

            # Restaura log e adultera testes_passados no LEDGER -> rejeitado
            log.write_text(orig_raw, encoding="utf-8")
            bad_ledger_p = repo / ".henke" / "LEDGER_BAD.json"
            ledger_ok = json.loads(ledger_p.read_text(encoding="utf-8"))
            bad_ledger_p.write_text(json.dumps([{**ledger_ok[0], "testes_passados": 999}]), encoding="utf-8")
            bad_aud2 = subprocess.run(
                [sys.executable, str(verify_cli), "--ledger", str(bad_ledger_p), "--exec-log", str(log), "--require-exec-log"],
                env=env_aud, capture_output=True, text=True, timeout=60,
            )
            self.assertNotEqual(bad_aud2.returncode, 0, "divergência LEDGER vs exec_log deveria falhar")

            # Linha não-canônica/ad-hoc no histórico sempre testada de forma discriminante no mesmo repo ancorado:
            # sem a linha ad-hoc audit_ledger passa (0); apenas adicionando a linha ad-hoc passa a falhar (!= 0).
            log.write_text(
                orig_raw + json.dumps({"ts": "2026-11-16", "entry_hash": "0" * 64, "schema": "adhoc"}) + "\n",
                encoding="utf-8",
            )
            errs_adhoc = subprocess.run(
                [sys.executable, str(verify_cli), "--ledger", str(ledger_p), "--exec-log", str(log), "--require-exec-log"],
                env=env_aud, capture_output=True, text=True, timeout=60,
            )
            self.assertNotEqual(errs_adhoc.returncode, 0, "linha ad-hoc deve ser rejeitada")
            log.write_text(orig_raw, encoding="utf-8")
            ok_restored = subprocess.run(
                [sys.executable, str(verify_cli), "--ledger", str(ledger_p), "--exec-log", str(log), "--require-exec-log"],
                env=env_aud, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(ok_restored.returncode, 0, ok_restored.stderr + ok_restored.stdout)

        if HISTORICAL_EXEC_LOG.is_file():
            errs_hist = audit_ledger.verify_exec_log([], HISTORICAL_EXEC_LOG)
            self.assertTrue(errs_hist, "exec_log histórico com linha 38 inconsistente deve falhar")

    def test_analisar_isolates_state_and_rejects_in_repo_state_dir(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = base / "target-repo"
            state_ext = base / "ext-state"
            cache_ext = base / "ext-cache"
            repo.mkdir()
            state_ext.mkdir()
            cache_ext.mkdir()
            (repo / "test_ok.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n    def test_a(self): self.assertEqual(1+1, 2)\n",
                encoding="utf-8",
            )
            _init_git_repo(repo)
            subprocess.run(["git", "add", "-A"], cwd=repo, capture_output=True, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, capture_output=True, check=True)

            # Fail-closed se state dir apontar para dentro do repo em ANALISAR
            fail_res = _run_cli(
                "exec", "--repo", str(repo), "--mode", "ANALISAR",
                "--", sys.executable, "-B", "-m", "unittest", "discover", "-s", ".",
                env_override={
                    "HENKE_STATE_DIR": str(repo / ".henke-inside"),
                    "HENKE_CACHE_DIR": str(cache_ext),
                },
            )
            self.assertEqual(fail_res.returncode, 2, fail_res.stdout + fail_res.stderr)

            # Execução válida isolada
            ok_res = _run_cli(
                "exec", "--repo", str(repo), "--mode", "ANALISAR",
                "--", sys.executable, "-B", "-m", "unittest", "discover", "-s", ".",
                env_override={
                    "HENKE_STATE_DIR": str(state_ext),
                    "HENKE_CACHE_DIR": str(cache_ext),
                    "CI": "true",
                },
            )
            self.assertEqual(ok_res.returncode, 0, ok_res.stdout + ok_res.stderr)
            self.assertFalse((repo / ".henke").exists(), "ANALISAR não pode gravar .henke dentro do alvo")
            status = subprocess.run(
                ["git", "status", "--porcelain", "-uall"],
                cwd=repo, capture_output=True, text=True, check=True,
            ).stdout.strip()
            self.assertEqual(status, "", f"ANALISAR mutou repositório alvo: {status}")

    def test_parallel_exec_isolated_state_does_not_contaminate(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            shared_repo = base / "repo-shared"
            c_shared = base / "cache-shared"
            shared_repo.mkdir(); c_shared.mkdir()
            for idx in (1, 2):
                (shared_repo / f"test_p{idx}.py").write_text(
                    f"import unittest\nclass T(unittest.TestCase):\n    def test_p{idx}(self): self.assertEqual({idx}, {idx})\n",
                    encoding="utf-8",
                )
            _init_git_repo(shared_repo)
            subprocess.run(["git", "add", "-A"], cwd=shared_repo, capture_output=True, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=shared_repo, capture_output=True, check=True)

            env_shared = {
                "APPDATA": td, "LOCALAPPDATA": td,
                "HENKE_CONFIG_DIR": str(base / "henke"),
                "HENKE_CACHE_DIR": str(c_shared), "HENKE_SECRET_DIR": str(base / "sec"), "CI": "true",
            }
            env_shared_aud = {k: v for k, v in os.environ.items() if k not in ("HENKE_STATE_DIR", "HENKE_MODE")}
            env_shared_aud.update(env_shared)
            def _same_repo_worker(idx: int):
                return _run_cli(
                    "exec", "--repo", str(shared_repo), "--",
                    sys.executable, "-B", "-m", "unittest", f"test_p{idx}",
                    env_override=env_shared,
                )

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(_same_repo_worker, (1, 2)))

            for r_proc in results:
                self.assertEqual(r_proc.returncode, 0, r_proc.stdout + r_proc.stderr)
            log_p = shared_repo / ".henke" / "exec_log.jsonl"
            led_p = shared_repo / ".henke" / "LEDGER.json"
            led = json.loads(led_p.read_text(encoding="utf-8"))
            self.assertEqual(len(led), 2, led)
            lines = [json.loads(l) for l in log_p.read_text(encoding="utf-8").splitlines() if l.strip()]
            self.assertEqual(len(lines), 2)
            self.assertEqual(lines[1]["prev_hash"], lines[0]["entry_hash"])
            aud = subprocess.run(
                [sys.executable, str(ROOT / "henke" / "audit_ledger.py"),
                 "--ledger", str(led_p), "--exec-log", str(log_p), "--require-exec-log"],
                env=env_shared_aud, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(aud.returncode, 0, aud.stderr + aud.stdout)


if __name__ == "__main__":
    unittest.main()
