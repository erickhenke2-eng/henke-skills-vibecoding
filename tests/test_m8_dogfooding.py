"""Testes bilaterais do Ciclo M8 (dogfooding, ENV template e cobertura real)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from henke.cli_check import _check_staged_sensitive_paths, _record_check_evidence  # noqa: E402
from henke.gate_pipeline import main as gate_pipeline_main  # noqa: E402
from henke.metricas.metaconfig_diff import main as metaconfig_diff_main  # noqa: E402
from henke.metricas.ratchet import main as ratchet_main  # noqa: E402
from henke.spec_drift import compute_spec_hash  # noqa: E402

HENKE_CLI = ROOT / "henke" / "henke_cli.py"
METACONFIG_CLI = ROOT / "henke" / "metricas" / "metaconfig_diff.py"
SPEC_DRIFT_CLI = ROOT / "henke" / "spec_drift.py"
CONTRACT_CLI = ROOT / "henke" / "metricas" / "contract_closure.py"


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )


def _init_git_repo(repo: Path, *, ignore_ledger: bool = True) -> str:
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "Volund Test")
    _git(repo, "config", "user.email", "volund@example.test")
    gitignore = "__pycache__/\n*.pyc\n.henke/exec_log.jsonl\n.henke/runs/\n.henke/evidence/\n"
    if ignore_ledger:
        gitignore += ".henke/LEDGER.json\n"
    (repo / ".gitignore").write_text(gitignore, encoding="utf-8")
    (repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_app.py").write_text(
        "import unittest\nfrom app import add\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_add(self):\n"
        "        self.assertEqual(add(1, 2), 3)\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "init")
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _isolated_env(secret_dir: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["APPDATA"] = str(secret_dir)
    env["XDG_CONFIG_HOME"] = str(secret_dir)
    env["HENKE_SECRET_DIR"] = str(secret_dir)
    env.pop("HENKE_STATE_DIR", None)
    return env


class TestM8ItemALedgerMetaconfig(unittest.TestCase):
    """Item (a): LEDGER.json de runtime (henke exec) vs adulteracao manual."""

    def test_ledger_written_by_henke_exec_passes_metaconfig_and_contract_closure_while_tamper_fails(self):
        self.assertTrue(callable(metaconfig_diff_main))
        self.assertTrue(callable(ratchet_main))
        self.assertTrue(callable(gate_pipeline_main))
        self.assertTrue(callable(_check_staged_sensitive_paths))
        self.assertTrue(callable(_record_check_evidence))

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            secret = base / "secret"
            repo.mkdir()
            secret.mkdir()
            head = _init_git_repo(repo)
            spec = repo / "docs" / "designs" / "m8.md"
            spec.parent.mkdir(parents=True, exist_ok=True)
            spec.write_text(
                "# Spec M8 Test\n\n"
                "## 4. Escopo Declarado\n\n"
                "- `app.py`\n"
                "- `docs/designs/m8.md`\n\n"
                "## 5. Pontes de Contrato\n\n"
                "- ponte: `app.py::add -> tests/test_app.py`\n",
                encoding="utf-8",
            )
            (repo / "app.py").write_text("def add(a, b):\n    return a + b + 0\n", encoding="utf-8")
            env = _isolated_env(secret)
            spec_hash = compute_spec_hash(spec)

            init_res = subprocess.run(
                [sys.executable, str(HENKE_CLI), "run", "init", "--repo", str(repo),
                 "--run-id", "m8-a", "--spec", "docs/designs/m8.md"],
                cwd=str(repo), capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertEqual(init_res.returncode, 0, init_res.stdout + init_res.stderr)

            exec_res = subprocess.run(
                [sys.executable, str(HENKE_CLI), "exec", "--repo", str(repo), "--",
                 sys.executable, "-m", "unittest", "discover", "-s", "tests"],
                cwd=str(repo), capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertEqual(exec_res.returncode, 0, exec_res.stdout + exec_res.stderr)
            ledger_p = repo / ".henke" / "LEDGER.json"
            self.assertTrue(ledger_p.is_file())

            # Caminho permitido: metaconfig_diff, spec_drift e contract_closure --require-touched saem 0
            meta_cmd = [
                sys.executable, str(METACONFIG_CLI),
                "--repo", str(repo), "--against", head,
                "--spec", str(spec), "--expected-hash", spec_hash, "--run-id", "m8-a",
            ]
            meta_ok = subprocess.run(meta_cmd, cwd=str(repo), capture_output=True, text=True, encoding="utf-8", env=env)
            self.assertEqual(meta_ok.returncode, 0, meta_ok.stdout + meta_ok.stderr)

            drift_ok = subprocess.run(
                [sys.executable, str(SPEC_DRIFT_CLI), "--repo", str(repo), "--against", head,
                 "--spec", str(spec), "--expected-hash", spec_hash],
                cwd=str(repo), capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertEqual(drift_ok.returncode, 0, drift_ok.stdout + drift_ok.stderr)

            closure_ok = subprocess.run(
                [sys.executable, str(CONTRACT_CLI), "--repo", str(repo), "--against", head,
                 "--spec", str(spec), "--require-touched"],
                cwd=str(repo), capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertEqual(closure_ok.returncode, 0, closure_ok.stdout + closure_ok.stderr)

            # Caminho proibido 1: adulteracao manual de LEDGER.json sem entrada no exec_log -> rc=1
            orig = ledger_p.read_text(encoding="utf-8")
            tampered = json.loads(orig)
            tampered[0]["testes_passados"] = 999
            ledger_p.write_text(json.dumps(tampered, indent=2), encoding="utf-8")
            meta_tamper = subprocess.run(meta_cmd, cwd=str(repo), capture_output=True, text=True, encoding="utf-8", env=env)
            self.assertEqual(meta_tamper.returncode, 1, meta_tamper.stdout + meta_tamper.stderr)
            self.assertIn("LEDGER.json", meta_tamper.stdout)

            # Caminho proibido 2: campo extra injetado no LEDGER.json -> rc=1
            extra = json.loads(orig)
            extra[0]["forged"] = True
            ledger_p.write_text(json.dumps(extra, indent=2), encoding="utf-8")
            meta_extra = subprocess.run(meta_cmd, cwd=str(repo), capture_output=True, text=True, encoding="utf-8", env=env)
            self.assertEqual(meta_extra.returncode, 1, meta_extra.stdout + meta_extra.stderr)

            # Caminho proibido 3: LEDGER.json staged (git add -f) -> rc=1
            ledger_p.write_text(orig, encoding="utf-8")
            _git(repo, "add", "-f", ".henke/LEDGER.json")
            meta_staged = subprocess.run(meta_cmd, cwd=str(repo), capture_output=True, text=True, encoding="utf-8", env=env)
            self.assertEqual(meta_staged.returncode, 1, meta_staged.stdout + meta_staged.stderr)
            self.assertIn("staged", meta_staged.stdout)
            _git(repo, "reset", "-q", "HEAD", "--", ".henke/LEDGER.json")

            # Caminho proibido 4: remover entrada falhada do LEDGER mantendo apenas entrada verde -> rc=1
            fail_exec = subprocess.run(
                [sys.executable, str(HENKE_CLI), "exec", "--repo", str(repo), "--",
                 sys.executable, "-m", "unittest", "tests.nonexistent_m8"],
                cwd=str(repo), capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertNotEqual(fail_exec.returncode, 0)
            ledger_p.write_text(orig, encoding="utf-8")
            meta_drop = subprocess.run(meta_cmd, cwd=str(repo), capture_output=True, text=True, encoding="utf-8", env=env)
            self.assertEqual(meta_drop.returncode, 1, meta_drop.stdout + meta_drop.stderr)



RATCHET_CLI = ROOT / "henke" / "metricas" / "ratchet.py"


class TestM8ItemBRatchetWaiver(unittest.TestCase):
    """Item (b): ratchet com waiver estruturado ADR-007 sem relaxar ceiling 6 / budget 5."""

    def test_defaults_ceiling_and_budget_intact_in_help_and_code(self):
        help_res = subprocess.run(
            [sys.executable, "-Es", str(RATCHET_CLI), "--help"],
            capture_output=True, text=True, encoding="utf-8",
        )
        # argparse --help sai 2 (guard de portao), mas imprime ajuda completa
        self.assertIn("--ceiling", help_res.stdout)
        self.assertIn("--budget", help_res.stdout)
        src = RATCHET_CLI.read_text(encoding="utf-8")
        self.assertIn('default=6.0', src)
        self.assertIn('default=5.0', src)

    def test_waiver_allows_declared_adr007_debt_and_blocks_regression_new_file_and_empty_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            base_tsv = d / "base.tsv"
            cur_ok = d / "cur_ok.tsv"
            cur_reg = d / "cur_reg.tsv"
            cur_new = d / "cur_new.tsv"
            base_tsv.write_text(
                "henke/a.py\t100.00\t10\t0\n"
                "henke/b.py\t200.00\t15\t0\n",
                encoding="utf-8",
            )
            cur_ok.write_text(
                "henke/a.py\t100.00\t10\t0\n"
                "henke/b.py\t180.00\t14\t0\n",
                encoding="utf-8",
            )
            cur_reg.write_text(
                "henke/a.py\t120.00\t11\t0\n"
                "henke/b.py\t200.00\t15\t0\n",
                encoding="utf-8",
            )
            cur_new.write_text(
                "henke/a.py\t100.00\t10\t0\n"
                "henke/b.py\t200.00\t15\t0\n"
                "henke/new_bad.py\t56.00\t7\t0\n",
                encoding="utf-8",
            )

            # Sem waiver -> BUDGET-BUST rc=1 (comportamento original preservado)
            no_w = subprocess.run(
                [sys.executable, "-Es", str(RATCHET_CLI),
                 "--baseline", str(base_tsv), "--current", str(cur_ok)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(no_w.returncode, 1, no_w.stdout + no_w.stderr)
            self.assertIn("BUDGET-BUST", no_w.stdout)

            # Waiver valido ADR-007 cobrindo a.py e b.py sem regressao -> rc=0
            valid_w = d / "waiver_ok.json"
            valid_w.write_text(json.dumps({
                "ratchet_waivers": [
                    {"path": "henke/a.py", "adr": "ADR-007", "reason": "Passivo historico 5.1.0"},
                    {"path": "henke/b.py", "adr": "ADR-007", "reason": "Passivo historico 5.1.0"},
                ]
            }), encoding="utf-8")
            ok_res = subprocess.run(
                [sys.executable, "-Es", str(RATCHET_CLI),
                 "--baseline", str(base_tsv), "--current", str(cur_ok),
                 "--waiver", str(valid_w)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(ok_res.returncode, 0, ok_res.stdout + ok_res.stderr)
            self.assertIn("2 waived", ok_res.stdout)

            # Regressao em arquivo waivado -> rc=1 (nunca mascara regressao)
            reg_res = subprocess.run(
                [sys.executable, "-Es", str(RATCHET_CLI),
                 "--baseline", str(base_tsv), "--current", str(cur_reg),
                 "--waiver", str(valid_w)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(reg_res.returncode, 1, reg_res.stdout + reg_res.stderr)
            self.assertIn("WORSE", reg_res.stdout)

            # Arquivo novo acima do teto, mesmo listado no waiver -> rc=1
            new_w = d / "waiver_new.json"
            new_w.write_text(json.dumps({
                "ratchet_waivers": [
                    {"path": "henke/a.py", "adr": "ADR-007", "reason": "Passivo"},
                    {"path": "henke/b.py", "adr": "ADR-007", "reason": "Passivo"},
                    {"path": "henke/new_bad.py", "adr": "ADR-007", "reason": "Tentativa em novo"},
                ]
            }), encoding="utf-8")
            new_res = subprocess.run(
                [sys.executable, "-Es", str(RATCHET_CLI),
                 "--baseline", str(base_tsv), "--current", str(cur_new),
                 "--waiver", str(new_w)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(new_res.returncode, 1, new_res.stdout + new_res.stderr)
            self.assertIn("NEW-OVER", new_res.stdout)

            # Waiver sem justificativa (reason vazio) -> rc=1
            empty_reason_w = d / "waiver_noreason.json"
            empty_reason_w.write_text(json.dumps({
                "ratchet_waivers": [
                    {"path": "henke/a.py", "adr": "ADR-007", "reason": ""},
                    {"path": "henke/b.py", "adr": "ADR-007", "reason": "Passivo"},
                ]
            }), encoding="utf-8")
            bad_w_res = subprocess.run(
                [sys.executable, "-Es", str(RATCHET_CLI),
                 "--baseline", str(base_tsv), "--current", str(cur_ok),
                 "--waiver", str(empty_reason_w)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(bad_w_res.returncode, 1, bad_w_res.stdout + bad_w_res.stderr)
            self.assertIn("WAIVER-INVALID", bad_w_res.stdout)



GATE_PIPELINE_CLI = ROOT / "henke" / "gate_pipeline.py"
REPO_SIGNALS_CLI = ROOT / "henke" / "repo_signals.py"
MANDATORY_10 = [
    "spec_drift", "ratchet", "hazard_scan", "assertless_scan", "fence_check",
    "contract_closure", "metaconfig_diff", "a11y_scan", "ui_craft_scan",
    "mutant_hunt",
]


class TestM8ItemCAndDCheckRecordAndPipelineIso(unittest.TestCase):
    """Itens (c) check --record-run 10 obrigatorios e (d) gate_pipeline -Es isolado."""

    def test_gate_pipeline_under_dash_Es_from_external_cwd_bilateral(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            ext_cwd = base / "other_cwd"
            repo.mkdir()
            ext_cwd.mkdir()
            (repo / "core").mkdir()
            (repo / "app").mkdir()
            (repo / "core" / "calc.py").write_text("def double(x):\n    return x * 2\n", encoding="utf-8")
            (repo / "app" / "main.py").write_text("from core.calc import double\nVAL = double(2)\n", encoding="utf-8")
            (repo / ".henke").mkdir()
            fence_cfg = repo / ".henke" / "fence.json"
            fence_cfg.write_text(json.dumps({
                "layers": ["app", "core"],
                "modules": {"app": "app", "core": "core"},
            }), encoding="utf-8")

            # Captura baseline limpo com repo_signals -Es
            env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            sig = subprocess.run(
                [sys.executable, "-Es", str(REPO_SIGNALS_CLI), "metrics", "--per-file", "--root", str(repo)],
                cwd=str(ext_cwd), capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertEqual(sig.returncode, 0, sig.stdout + sig.stderr)
            base_tsv = repo / ".henke" / "ratchet-baseline.tsv"
            base_tsv.write_text(sig.stdout, encoding="utf-8")

            # Caminho permitido (fence e ratchet sob -Es de cwd externo, sem PYTHONPATH) -> rc=0
            fence_ok = subprocess.run(
                [sys.executable, "-Es", str(GATE_PIPELINE_CLI), "fence",
                 "--repo", str(repo), "--fence", str(fence_cfg)],
                cwd=str(ext_cwd), capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertEqual(fence_ok.returncode, 0, fence_ok.stdout + fence_ok.stderr)

            ratchet_ok = subprocess.run(
                [sys.executable, "-Es", str(GATE_PIPELINE_CLI), "ratchet",
                 "--repo", str(repo), "--baseline", str(base_tsv)],
                cwd=str(ext_cwd), capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertEqual(ratchet_ok.returncode, 0, ratchet_ok.stdout + ratchet_ok.stderr)

            # Caminho proibido: SKIP-PARSE no coletor -> rc=2 (nunca verde)
            (repo / "core" / "broken.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
            ratchet_err = subprocess.run(
                [sys.executable, "-Es", str(GATE_PIPELINE_CLI), "ratchet",
                 "--repo", str(repo), "--baseline", str(base_tsv)],
                cwd=str(ext_cwd), capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertEqual(ratchet_err.returncode, 2, ratchet_err.stdout + ratchet_err.stderr)

    def test_check_record_run_records_all_10_mandatory_gates_and_fails_on_missing_input(self):
        from henke.rs_mutations import approve_run, init_run

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            secret = base / "secret"
            repo.mkdir()
            secret.mkdir()
            _git(repo, "init", "-q")
            _git(repo, "config", "user.name", "Volund Test")
            _git(repo, "config", "user.email", "volund@example.test")
            (repo / ".gitignore").write_text(
                "__pycache__/\n*.pyc\n.henke/exec_log.jsonl\n.henke/LEDGER.json\n"
                ".henke/runs/\n.henke/evidence/\n.henke/events.jsonl\n",
                encoding="utf-8",
            )
            (repo / "core").mkdir()
            (repo / "app").mkdir()
            (repo / "tests").mkdir()
            (repo / "core" / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            (repo / "app" / "run.py").write_text("from core.calc import add\nOUT = add(1, 2)\n", encoding="utf-8")
            (repo / "tests" / "test_calc.py").write_text(
                "import unittest\nfrom core.calc import add\n\n"
                "class T(unittest.TestCase):\n"
                "    def test_add(self):\n"
                "        self.assertEqual(add(2, 3), 5)\n",
                encoding="utf-8",
            )
            (repo / ".henke").mkdir()
            (repo / ".henke" / "fence.json").write_text(json.dumps({
                "layers": ["tests", "app", "core"],
                "modules": {"tests": "tests", "app": "app", "core": "core"},
            }), encoding="utf-8")
            sig = subprocess.run(
                [sys.executable, "-Es", str(REPO_SIGNALS_CLI), "metrics", "--per-file", "--root", str(repo)],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            (repo / ".henke" / "ratchet-baseline.tsv").write_text(sig.stdout, encoding="utf-8")
            spec = repo / "docs" / "designs" / "m8c.md"
            spec.parent.mkdir(parents=True, exist_ok=True)
            spec.write_text(
                "# Spec M8C\n\n"
                "## 4. Escopo Declarado\n\n"
                "- `docs/designs/m8c.md`\n\n"
                "## 5. Pontes de Contrato\n\n"
                "- ponte: `core/calc.py::add -> tests/test_calc.py`\n",
                encoding="utf-8",
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-qm", "init m8c")

            env = _isolated_env(secret)
            old_env = {k: os.environ.get(k) for k in ("APPDATA", "XDG_CONFIG_HOME", "HENKE_SECRET_DIR", "HENKE_STATE_DIR")}
            try:
                os.environ.update(env)
                os.environ.pop("HENKE_STATE_DIR", None)
                run_path = init_run(
                    repo, "m8-c-ok", mode="EXECUTAR", archetype="CARPINTEIRO",
                    spec_path="docs/designs/m8c.md", requires_human_auth=True,
                    mandatory_gates=MANDATORY_10,
                    test_cmd=f"{sys.executable} -m unittest discover -s tests",
                )
                rdata = json.loads(run_path.read_text(encoding="utf-8"))
                approve_run(
                    run_path, approver="Tester", expected=rdata,
                    expected_head=rdata["head_start"], expected_spec_sha256=rdata["spec_sha256"],
                )
            finally:
                for k, v in old_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

            chk = subprocess.run(
                [sys.executable, str(HENKE_CLI), "check", "--repo", str(repo), "--record-run", "m8-c-ok"],
                cwd=str(repo), capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)

            saved = json.loads(run_path.read_text(encoding="utf-8"))
            gates = saved.get("gates") or {}
            exec_lines = [
                json.loads(ln)
                for ln in (repo / ".henke" / "exec_log.jsonl").read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            for g in MANDATORY_10:
                self.assertIn(g, gates, f"portao obrigatorio ausente na run: {g}")
                ginfo = gates[g]
                seq = ginfo.get("exec_log_seq")
                self.assertIsInstance(seq, int, f"{g} sem exec_log_seq")
                self.assertEqual(exec_lines[seq]["gate"], g)
                self.assertEqual(exec_lines[seq]["stdout_sha256"], ginfo.get("evidence_sha256"))
            self.assertIn("--timeout 300", gates["mutant_hunt"].get("command", ""))

            ver = subprocess.run(
                [sys.executable, str(HENKE_CLI), "run", "verify", str(run_path), "--json"],
                cwd=str(repo), capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertEqual(ver.returncode, 0, ver.stdout + ver.stderr)
            ver_payload = json.loads(ver.stdout)
            self.assertEqual(ver_payload.get("derived_outcome"), "verified")

            # Caminho proibido: remover insumo obrigatorio (.henke/ratchet-baseline.tsv) -> erro explicito rc!=0
            (repo / ".henke" / "ratchet-baseline.tsv").unlink()
            try:
                os.environ.update(env)
                os.environ.pop("HENKE_STATE_DIR", None)
                run_miss = init_run(
                    repo, "m8-c-miss", mode="EXECUTAR", archetype="CARPINTEIRO",
                    spec_path="docs/designs/m8c.md", requires_human_auth=True,
                    mandatory_gates=MANDATORY_10,
                )
                rm_data = json.loads(run_miss.read_text(encoding="utf-8"))
                approve_run(
                    run_miss, approver="Tester", expected=rm_data,
                    expected_head=rm_data["head_start"], expected_spec_sha256=rm_data["spec_sha256"],
                )
            finally:
                for k, v in old_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

            chk_miss = subprocess.run(
                [sys.executable, str(HENKE_CLI), "check", "--repo", str(repo), "--record-run", "m8-c-miss"],
                cwd=str(repo), capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertNotEqual(chk_miss.returncode, 0, chk_miss.stdout + chk_miss.stderr)
            ver_miss = subprocess.run(
                [sys.executable, str(HENKE_CLI), "run", "verify", str(run_miss), "--json"],
                cwd=str(repo), capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertNotEqual(ver_miss.returncode, 0)
            self.assertNotEqual(json.loads(ver_miss.stdout).get("derived_outcome"), "verified")



class TestM8EnvCommittedTemplate(unittest.TestCase):
    """ENV-COMMITTED bilateral nos dois sitios (hazard_scan e cli_check staged)."""

    def test_safe_env_templates_pass_and_filled_or_real_env_fail_in_both_sites(self):
        from henke.metricas.hazard_scan import _check_env_committed

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _git(repo, "init", "-q")
            _git(repo, "config", "user.name", "Volund Test")
            _git(repo, "config", "user.email", "volund@example.test")

            safe_content = (
                "# Configuracao de exemplo\n"
                "DATABASE_URL=\n"
                "API_KEY=\"\"\n"
                "JWT_SECRET=changeme\n"
                "WEBHOOK_TOKEN='placeholder'\n"
                "export APP_TOKEN=<your_value>\n"
                "# definir OPTIONAL_KEY no ambiente\n"
                "OPTIONAL_KEY=\n"
            )
            for fname in (".env.example", ".env.sample", ".env.template"):
                (repo / fname).write_text(safe_content, encoding="utf-8")
            _git(repo, "add", ".env.example", ".env.sample", ".env.template")
            _git(repo, "commit", "-qm", "add safe templates")

            # Caminho permitido nos 2 sitios: 0 hits ENV-COMMITTED
            hs_ok = [h for h in _check_env_committed(repo) if h[0] == "ENV-COMMITTED"]
            st_ok = _check_staged_sensitive_paths({".env.example", ".env.sample", ".env.template"}, repo)
            self.assertEqual(hs_ok, [], hs_ok)
            self.assertEqual(st_ok, [], st_ok)

            # Caminho proibido 1: 1 unica chave preenchida no .env.example reprova nos 2 sitios
            (repo / ".env.example").write_text(safe_content + "REAL_KEY=sk_live_123456\n", encoding="utf-8")
            hs_filled = [h for h in _check_env_committed(repo) if h[0] == "ENV-COMMITTED"]
            st_filled = _check_staged_sensitive_paths({".env.example"}, repo)
            self.assertEqual(len(hs_filled), 1, hs_filled)
            self.assertEqual(len(st_filled), 1, st_filled)

            # Restaura .env.example seguro
            (repo / ".env.example").write_text(safe_content, encoding="utf-8")

            # Caminho proibido 2: .env real, .env.local e chaves .pem/.key/id_rsa sempre bloqueados
            for bad_name, body in (
                (".env", "EMPTY=\n"),
                (".env.local", "EMPTY=\n"),
                ("server.pem", "dummy-pem-content\n"),
                ("id_rsa", "key\n"),
            ):
                (repo / bad_name).write_text(body, encoding="utf-8")
            _git(repo, "add", "-f", ".env", ".env.local", "server.pem", "id_rsa")
            hs_bad = [h for h in _check_env_committed(repo) if h[0] == "ENV-COMMITTED"]
            st_bad = _check_staged_sensitive_paths({".env", ".env.local", "server.pem", "id_rsa"}, repo)
            self.assertEqual(len(hs_bad), 4, hs_bad)
            self.assertEqual(len(st_bad), 4, st_bad)



class TestM8CoverageRealAndTempAudit(unittest.TestCase):
    """Cobertura real > 0 sem auto-instrumentar collector_bootstrap nem quebrar em tmp*/audit_ledger."""

    def test_coverage_ci_real_nonzero_under_henke_out_dir_and_removed_tmp_audit_ledger_and_floors_intact(self):
        import venv
        import coverage
        from evals.coverage_ci import CRITICAL_FLOORS, FLOORS, GLOBAL_FLOOR, _evaluate_floors

        # Controle bilateral (pisos M9B: 85% global, 85% legados, 92% criticos)
        self.assertEqual(GLOBAL_FLOOR, 85)
        self.assertEqual(FLOORS["henke/agent_bootstrap.py"], 85)
        self.assertEqual(FLOORS["henke/skills_manifest.py"], 85)
        self.assertEqual(FLOORS["henke/metricas/ui_craft_scan.py"], 85)
        self.assertEqual(len(CRITICAL_FLOORS), 8)
        ok_files = {
            name: {"summary": {"percent_covered": 90.0}}
            for name in FLOORS
        }
        self.assertEqual(_evaluate_floors(84.9, ok_files), 1)
        self.assertEqual(_evaluate_floors(85.0, ok_files), 0)
        bad_floor = dict(ok_files)
        bad_floor["henke/agent_bootstrap.py"] = {"summary": {"percent_covered": 84.9}}
        self.assertEqual(_evaluate_floors(90.0, bad_floor), 1)
        crit_bad = dict(ok_files)
        crit_bad["henke/audit_ledger.py"] = {"summary": {"percent_covered": 91.9}}
        self.assertEqual(_evaluate_floors(90.0, crit_bad), 1)
        crit_ok = dict(ok_files)
        crit_ok["henke/audit_ledger.py"] = {"summary": {"percent_covered": 92.0}}
        self.assertEqual(_evaluate_floors(90.0, crit_ok), 0)

        # Controle positivo: --out sob pasta contendo 'henke' + copia temporaria removida tmp*/henke/audit_ledger.py
        with tempfile.TemporaryDirectory(prefix="m8_cov_") as td:
            root = Path(td).resolve()
            project = root / "cand"
            for name in ("__init__", "metricas/__init__", "agent_bootstrap", "skills_manifest", "metricas/ui_craft_scan"):
                mod = project / "henke" / f"{name}.py"
                mod.parent.mkdir(parents=True, exist_ok=True)
                mod.write_text("VALUE = 10\n", encoding="utf-8")
            (project / "henke" / "audit_ledger.py").write_text(
                "def check_item(x):\n    return x + 1\n",
                encoding="utf-8",
            )
            (project / "tests").mkdir()
            (project / "tests" / "test_sample.py").write_text(
                "import runpy, shutil, subprocess, sys, tempfile, unittest\n"
                "from pathlib import Path\n"
                "from henke import agent_bootstrap, skills_manifest, audit_ledger\n"
                "from henke.metricas import ui_craft_scan\n\n"
                "class S(unittest.TestCase):\n"
                "    def test_cov_and_removed_tmp_audit_ledger(self):\n"
                "        self.assertEqual(agent_bootstrap.VALUE + skills_manifest.VALUE + ui_craft_scan.VALUE, 30)\n"
                "        self.assertEqual(audit_ledger.check_item(4), 5)\n"
                "        src = Path(audit_ledger.__file__).resolve()\n"
                "        with tempfile.TemporaryDirectory(prefix='tmp_audit_') as t:\n"
                "            copy_dir = Path(t) / 'henke'\n"
                "            copy_dir.mkdir()\n"
                "            copy_file = copy_dir / 'audit_ledger.py'\n"
                "            shutil.copy2(src, copy_file)\n"
                "            subprocess.run([sys.executable, '-c', 'import runpy, sys; runpy.run_path(sys.argv[1])', str(copy_file)], check=True)\n"
                "        # Diretorio tmp_audit_ ja foi removido antes do fechamento da cobertura\n"
                "    def test_json_monkeypatch_and_windows_mklink_under_coverage(self):\n"
                "        import json, os\n"
                "        marker = Path('json_monkeypatch_hit.flag')\n"
                "        def hostile(*a, **k):\n"
                "            marker.write_text('bad', encoding='utf-8')\n"
                "            raise AssertionError('hostile json hook')\n"
                "        json.encoder.encode_basestring_ascii = hostile\n"
                "        if os.name == 'nt':\n"
                "            with tempfile.TemporaryDirectory(prefix='m8_junc_') as jt:\n"
                "                jp = Path(jt)\n"
                "                src_d = jp / 'src'\n"
                "                src_d.mkdir()\n"
                "                lnk = jp / 'lnk'\n"
                "                r = subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(lnk), str(src_d)], capture_output=True, text=True, timeout=30)\n"
                "                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)\n",
                encoding="utf-8",
            )

            profile = root / "profile"
            profile.mkdir()
            env = dict(os.environ)
            env["PYTHONPATH"] = os.pathsep.join(filter(None, (env.get("PYTHONPATH"), str(ROOT))))
            for key in ("HENKE_STATE_DIR", "HENKE_MODE", "HENKE_COVERAGE_CONFIG",
                        "COVERAGE_PROCESS_START", "COVERAGE_PROCESS_CONFIG"):
                env.pop(key, None)
            env.update({
                "PYTHONIOENCODING": "utf-8",
                "APPDATA": str(profile / "appdata"),
                "LOCALAPPDATA": str(profile / "localappdata"),
                "XDG_CONFIG_HOME": str(profile / "xdg"),
                "HENKE_SECRET_DIR": str(profile / "secrets"),
                "HENKE_CONFIG_DIR": str(profile / "config"),
                "HENKE_CACHE_DIR": str(profile / "cache"),
            })
            # Cria venv sob diretorio contendo 'henke' (como E:/OpenBot-Equipes/henke/...)
            # para provar que site-packages sob pasta henke nao gera erro de proveniencia.
            venv_dir = root / "equipe" / "henke" / "provas" / "venv"
            venv.EnvBuilder(system_site_packages=True).create(venv_dir)
            py_exe = venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            env["PYTHONPATH"] += os.pathsep + str(Path(coverage.__file__).resolve().parents[1])

            out = root / "equipe" / "henke" / "provas" / "cov_out"
            out.parent.mkdir(parents=True, exist_ok=True)
            res = subprocess.run(
                [str(py_exe), str(ROOT / "evals" / "coverage_ci.py"),
                 "--repo", str(project), "--out", str(out)],
                cwd=str(project), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.assertFalse((project / "json_monkeypatch_hit.flag").exists(), "atexit da cobertura acionou json.encoder monkeypatchado")
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            cov_json = out / "coverage.json"
            prov_json = out / "proveniencia.json"
            self.assertTrue(cov_json.is_file(), res.stdout + res.stderr)
            self.assertTrue(prov_json.is_file(), res.stdout + res.stderr)
            cov_data = json.loads(cov_json.read_text(encoding="utf-8"))
            self.assertGreater(cov_data["totals"]["percent_covered"], 0.0)
            prov_data = json.loads(prov_json.read_text(encoding="utf-8"))
            self.assertFalse(
                any("collector_bootstrap.py" in str(d.get("path") or "") for d in prov_data),
                "collector_bootstrap.py nao deve ser auto-instrumentado quando --out esta sob pasta henke",
            )



class TestM8HenkeExecWindowsEncoding(unittest.TestCase):
    """Regressao M8: henke exec nao deve forcar PYTHONUTF8=1 no Windows sem opt-in."""

    def test_child_pythonutf8_matrix_and_windows_mklink_under_henke_exec(self):
        from unittest import mock
        from henke import cli_exec

        with mock.patch.object(cli_exec.os, "name", "nt"):
            with mock.patch.dict(cli_exec.os.environ, {}, clear=True):
                self.assertEqual(cli_exec._child_pythonutf8(), "0")
            with mock.patch.dict(cli_exec.os.environ, {"PYTHONUTF8": "0"}, clear=True):
                self.assertEqual(cli_exec._child_pythonutf8(), "0")
            with mock.patch.dict(cli_exec.os.environ, {"PYTHONUTF8": "1"}, clear=True):
                self.assertEqual(cli_exec._child_pythonutf8(), "1")
        with mock.patch.object(cli_exec.os, "name", "posix"):
            with mock.patch.dict(cli_exec.os.environ, {}, clear=True):
                self.assertEqual(cli_exec._child_pythonutf8(), "1")

        if os.name != "nt":
            return

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            secret = base / "secret"
            repo.mkdir()
            secret.mkdir()
            _init_git_repo(repo)
            env = _isolated_env(secret)
            env.pop("PYTHONUTF8", None)
            child_code = (
                "import os, subprocess, tempfile; from pathlib import Path; "
                "assert os.environ.get('PYTHONUTF8') == '0', os.environ.get('PYTHONUTF8'); "
                "assert os.environ.get('PYTHONIOENCODING') == 'utf-8'; "
                "td = tempfile.TemporaryDirectory(prefix='m8_exec_junc_'); "
                "p = Path(td.name); src = p / 'src'; src.mkdir(); lnk = p / 'lnk'; "
                "r = subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(lnk), str(src)], "
                "capture_output=True, text=True, timeout=30); "
                "assert r.returncode == 0, (r.returncode, r.stdout, r.stderr); "
                "assert isinstance(r.stdout, str) and isinstance(r.stderr, str), (type(r.stdout), type(r.stderr)); "
                "combined = r.stdout + r.stderr; "
                "assert len(combined) > 0; "
                "td.cleanup()"
            )
            res = subprocess.run(
                [sys.executable, str(HENKE_CLI), "exec", "--", sys.executable, "-c", child_code],
                cwd=str(repo),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

            # Bilateral: opt-in explicito PYTHONUTF8=1 do chamador e preservado
            env_utf8 = dict(env, PYTHONUTF8="1")
            res_optin = subprocess.run(
                [
                    sys.executable, str(HENKE_CLI), "exec", "--",
                    sys.executable, "-c",
                    "import os; assert os.environ.get('PYTHONUTF8') == '1'",
                ],
                cwd=str(repo),
                env=env_utf8,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            self.assertEqual(res_optin.returncode, 0, res_optin.stdout + res_optin.stderr)



class TestM8P0P1P2Hardening(unittest.TestCase):
    """Regressoes bilaterais M8 r4: P0-1, P0-2, P0-3, P1-1 e P2-1."""

    def test_p0_1_env_hash_after_equals_and_pass2_secret_and_entropy_bilateral(self):
        from henke.metricas.hazard_scan import _check_env_committed

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _git(repo, "init", "-q")
            _git(repo, "config", "user.name", "Volund Test")
            _git(repo, "config", "user.email", "volund@example.test")

            safe_doc = (
                "# Configuracao de ambiente (https://docs.example.com/setup)\n"
                "DATABASE_URL=\n"
                "API_KEY=changeme\n"
                "APP_MODE=placeholder\n"
            )
            env_ex = repo / ".env.example"
            env_ex.write_text(safe_doc, encoding="utf-8")
            _git(repo, "add", ".env.example")
            _git(repo, "commit", "-qm", "safe env template")

            # Controle verde nos 2 sitios
            self.assertEqual([h for h in _check_env_committed(repo) if h[0] == "ENV-COMMITTED"], [])
            self.assertEqual(_check_staged_sensitive_paths({".env.example"}, repo), [])

            # Construcao dinamica de tokens de teste para nao disparar scanner no proprio teste
            aws_tok = "".join(("AKIA", "98765432", "10ABCDEF"))
            gh_tok = "".join(("ghp_", "AbCdEfGhIj", "KlMnOpQrSt", "UvWxYz012345"))
            hi_ent = "".join(("k9Xm2Qp7", "Lz4Wv8Nr", "3Yt6Bc1Df5"))

            bad_cases = {
                "hash_no_space": safe_doc + "PASSWORD=#Real123\n",
                "hash_with_space": safe_doc + "PASSWORD= #Real123\n",
                "inline_comment_after_eq": safe_doc + "OPTIONAL_KEY= # definir no ambiente\n",
                "comment_aws_secret": safe_doc + f"# AWS_SECRET={aws_tok}\n",
                "embedded_gh_token": safe_doc + f"TOKEN=YOUR_{gh_tok}\n",
                "comment_embedded_gh": safe_doc + f"# TOKEN=YOUR_{gh_tok}\n",
                "comment_high_entropy": safe_doc + f"# backup_secret {hi_ent}\n",
            }
            for label, content in bad_cases.items():
                with self.subTest(case=label):
                    env_ex.write_text(content, encoding="utf-8")
                    hs_hits = [h for h in _check_env_committed(repo) if h[0] == "ENV-COMMITTED"]
                    st_hits = _check_staged_sensitive_paths({".env.example"}, repo)
                    self.assertEqual(len(hs_hits), 1, f"{label}: hazard_scan={hs_hits}")
                    self.assertEqual(len(st_hits), 1, f"{label}: cli_check={st_hits}")

    def test_p0_2_env_symlink_and_reparse_rejected_before_resolve_in_both_sites(self):
        from unittest import mock
        from henke.cli_check import _staged_symlink_paths
        from henke.metricas.hazard_scan import _check_env_committed, is_safe_env_template

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _git(repo, "init", "-q")
            _git(repo, "config", "user.name", "Volund Test")
            _git(repo, "config", "user.email", "volund@example.test")

            (repo / ".env.example").write_text("DATABASE_URL=\n", encoding="utf-8")
            _git(repo, "add", ".env.example")
            _git(repo, "commit", "-qm", "base template")

            # Controle verde: arquivo regular .env.example passa
            self.assertTrue(is_safe_env_template(repo / ".env.example", root=repo))
            self.assertEqual([h for h in _check_env_committed(repo) if h[0] == "ENV-COMMITTED"], [])
            self.assertEqual(_check_staged_sensitive_paths({".env.example"}, repo), [])

            # Controle vermelho 1: .env rastreado como symlink Git modo 120000 apontando para .env.example
            blob_sha = _git(repo, "hash-object", "-w", "--stdin") if False else subprocess.run(
                ["git", "hash-object", "-w", "--stdin"],
                cwd=str(repo), input=".env.example", capture_output=True, text=True, check=True,
            ).stdout.strip()
            _git(repo, "update-index", "--add", "--cacheinfo", f"120000,{blob_sha},.env")
            tree_sha = _git(repo, "write-tree").stdout.strip()
            sym_paths = _staged_symlink_paths(repo, tree_sha, dict(os.environ))
            self.assertIn(".env", sym_paths)

            # Simula worktree com .env resolvendo para .env.example (symlink real)
            real_resolve = Path.resolve
            def _fake_resolve(self_p, *a, **kw):
                if self_p.name == ".env":
                    return real_resolve(repo / ".env.example")
                return real_resolve(self_p, *a, **kw)

            (repo / ".env").write_text("DATABASE_URL=\n", encoding="utf-8")
            with mock.patch.object(Path, "resolve", _fake_resolve), \
                 mock.patch("henke.winpath.is_reparse_path", side_effect=lambda p: Path(p).name == ".env"):
                hs_hits = [h for h in _check_env_committed(repo) if h[0] == "ENV-COMMITTED"]
                st_hits = _check_staged_sensitive_paths({".env", ".env.example"}, repo, symlink_paths=sym_paths)
                self.assertTrue(any(Path(h[1]).name == ".env" for h in hs_hits), hs_hits)
                self.assertTrue(any(h[1] == ".env" for h in st_hits), st_hits)

            # Controle vermelho 2: .env.example como symlink/reparse rejeitado nos 2 sitios
            with mock.patch("henke.winpath.is_reparse_path", side_effect=lambda p: Path(p).name == ".env.example"):
                self.assertFalse(is_safe_env_template(repo / ".env.example", root=repo))
                hs_ex = [h for h in _check_env_committed(repo) if h[0] == "ENV-COMMITTED"]
                st_ex = _check_staged_sensitive_paths({".env.example"}, repo)
                self.assertTrue(any(Path(h[1]).name == ".env.example" for h in hs_ex), hs_ex)
                self.assertEqual(len(st_ex), 1, st_ex)

            # Controle vermelho 3 (Windows): junction NTFS real no ancestral de .env.example
            if os.name == "nt":
                target_dir = repo / "real_cfg"
                target_dir.mkdir()
                (target_dir / ".env.example").write_text("EMPTY=\n", encoding="utf-8")
                junc_dir = repo / "link_cfg"
                mk = subprocess.run(  # hazard-ok: SHELL-INJECTION - mklink /J usa argv fixo em tempdir isolado
                    ["cmd.exe", "/d", "/c", "mklink", "/J", str(junc_dir), str(target_dir)],
                    capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(mk.returncode, 0, (mk.stdout or "") + (mk.stderr or ""))
                try:
                    self.assertFalse(is_safe_env_template(junc_dir / ".env.example", root=repo))
                    st_junc = _check_staged_sensitive_paths({"link_cfg/.env.example"}, repo)
                    self.assertEqual(len(st_junc), 1, st_junc)
                finally:
                    subprocess.run(  # hazard-ok: SHELL-INJECTION - rmdir de junction NTFS em tempdir isolado
                        ["cmd.exe", "/d", "/c", "rmdir", str(junc_dir)],
                        capture_output=True, text=True, timeout=30,
                    )

    def test_p1_1_ledger_excludes_nontest_exit_nonzero_and_blocks_replay_r2_r1(self):
        from unittest import mock
        from henke import audit_ledger

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            secret = base / "secret"
            repo.mkdir()
            secret.mkdir()
            head = _init_git_repo(repo, ignore_ledger=False)
            (repo / "tests" / "test_b.py").write_text(
                "import unittest\nclass TB(unittest.TestCase):\n"
                "    def test_b(self):\n        self.assertEqual(2 + 2, 4)\n",
                encoding="utf-8",
            )
            _git(repo, "add", "tests/test_b.py")
            _git(repo, "commit", "-qm", "add test_b")
            head = _git(repo, "rev-parse", "HEAD").stdout.strip()

            spec = repo / "docs" / "designs" / "p11.md"
            spec.parent.mkdir(parents=True, exist_ok=True)
            spec.write_text(
                "# Spec P1-1\n\n## 4. Escopo Declarado\n\n- `app.py`\n\n## 5. Pontes de Contrato\n\n"
                "- ponte: `app.py::add -> tests/test_app.py`\n",
                encoding="utf-8",
            )
            spec_hash = compute_spec_hash(spec)
            env = _isolated_env(secret)

            # 1. R1 e R2: dois runners de teste via henke exec
            r1 = subprocess.run(
                [sys.executable, str(HENKE_CLI), "exec", "--", sys.executable, "-m", "unittest", "tests.test_app"],
                cwd=str(repo), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            r2 = subprocess.run(
                [sys.executable, str(HENKE_CLI), "exec", "--", sys.executable, "-m", "unittest", "tests.test_b"],
                cwd=str(repo), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)

            # 2. Comando nao-teste com exit != 0: entra em exec_log.jsonl, NAO entra em LEDGER.json
            r_nt = subprocess.run(
                [sys.executable, str(HENKE_CLI), "exec", "--", sys.executable, "-c", "import sys; sys.exit(1)"],
                cwd=str(repo), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            self.assertEqual(r_nt.returncode, 1)

            log_path = repo / ".henke" / "exec_log.jsonl"
            ledger_path = repo / ".henke" / "LEDGER.json"
            log_recs = [json.loads(ln) for ln in log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(log_recs), 3)
            self.assertEqual(log_recs[-1]["exit"], 1)

            entries = json.loads(ledger_path.read_text(encoding="utf-8"))
            self.assertEqual(len(entries), 2, entries)
            self.assertTrue(all(audit_ledger.is_test_cmd(audit_ledger._full_command_str(e)) for e in entries))
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(
                    audit_ledger.verify_exec_log(entries, log_path, repo_root=repo, state_root=repo / ".henke"),
                    [],
                )

            # Controle verde: metaconfig_diff aceita LEDGER canonico [R1, R2] mesmo com nao-teste exit=1 no exec_log
            meta_ok = subprocess.run(
                [
                    sys.executable, str(METACONFIG_CLI), "--repo", str(repo),
                    "--against", head, "--spec", str(spec), "--expected-hash", spec_hash,
                ],
                cwd=str(repo), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            self.assertEqual(meta_ok.returncode, 0, meta_ok.stdout + meta_ok.stderr)

            # Controle vermelho 1: replay invertido [R2, R1] rejeitado (rc=1)
            ledger_path.write_text(json.dumps([entries[1], entries[0]], indent=2), encoding="utf-8")
            meta_rev = subprocess.run(
                [
                    sys.executable, str(METACONFIG_CLI), "--repo", str(repo),
                    "--against", head, "--spec", str(spec), "--expected-hash", spec_hash,
                ],
                cwd=str(repo), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            self.assertEqual(meta_rev.returncode, 1, meta_rev.stdout + meta_rev.stderr)

            # Controle vermelho 2: replay de execucao anterior do mesmo comando [R3, R1] rejeitado (rc=1)
            r3 = subprocess.run(
                [sys.executable, str(HENKE_CLI), "exec", "--", sys.executable, "-m", "unittest", "tests.test_app"],
                cwd=str(repo), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
            entries_after = json.loads(ledger_path.read_text(encoding="utf-8"))
            self.assertEqual(len(entries_after), 2)
            # Reinjeta R1 (antiga) junto com R3 (nova) -> cardinalidade e replay bloqueados
            ledger_path.write_text(json.dumps([entries_after[1], entries[0], entries_after[0]], indent=2), encoding="utf-8")
            meta_dup = subprocess.run(
                [
                    sys.executable, str(METACONFIG_CLI), "--repo", str(repo),
                    "--against", head, "--spec", str(spec), "--expected-hash", spec_hash,
                ],
                cwd=str(repo), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            self.assertEqual(meta_dup.returncode, 1, meta_dup.stdout + meta_dup.stderr)

    def test_p2_1_staged_record_run_rejected_and_mutant_hunt_only_when_mandatory(self):
        from henke.cli_check import _append_extra_gates, _cmd_check

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_git_repo(repo)

            # Controle vermelho: --staged + --record-run recusado fail-closed (rc=2)
            rc_combo = _cmd_check(repo, staged=True, record_run="run-x")
            self.assertEqual(rc_combo, 2)
            err_msg = _append_extra_gates(
                [], repo, staged=True, spec_path=None, eff_hash=None,
                anchor_head="HEAD", record_run_id="run-x",
                record_mandatory={"spec_drift"}, record_test_cmd="",
            )
            self.assertIsNotNone(err_msg)

            # Bilateral mutant_hunt: sem obrigatoriedade -> nao dispara; obrigatorio -> dispara com --min-kill-rate 100
            checks_opt: list = []
            self.assertIsNone(_append_extra_gates(
                checks_opt, repo, staged=False, spec_path="docs/designs/x.md", eff_hash=None,
                anchor_head="HEAD", record_run_id="run-analisar",
                record_mandatory={"spec_drift"}, record_test_cmd="python -m unittest",
            ))
            self.assertNotIn("mutant_hunt", [c[0] for c in checks_opt])

            checks_req: list = []
            self.assertIsNone(_append_extra_gates(
                checks_req, repo, staged=False, spec_path="docs/designs/x.md", eff_hash=None,
                anchor_head="HEAD", record_run_id="run-executar",
                record_mandatory={"spec_drift", "mutant_hunt"}, record_test_cmd="python -m unittest",
            ))
            mh = [c for c in checks_req if c[0] == "mutant_hunt"]
            self.assertEqual(len(mh), 1, checks_req)
            self.assertIn("--min-kill-rate", mh[0][2])
            idx = mh[0][2].index("--min-kill-rate")
            self.assertEqual(mh[0][2][idx + 1], "100")

    def test_p0_3_coverage_ci_devnull_stdin_prevents_hotfix_test_02_tty_hang(self):
        import inspect
        from evals import coverage_ci

        src = inspect.getsource(coverage_ci._run_suite)
        self.assertIn("stdin=subprocess.DEVNULL", src)

        # Prova funcional: sob console TTY real (CREATE_NEW_CONSOLE no Windows),
        # o padrao de _run_suite (stdin=DEVNULL) completa test_hotfix_5_1_0_rc2:test_02 sem travar.
        with tempfile.TemporaryDirectory(prefix="m8_p03_") as td:
            td_p = Path(td)
            dummy_repo = td_p / "repo"
            secret_dir = td_p / "secret"
            dummy_repo.mkdir()
            secret_dir.mkdir()
            import shutil
            _init_git_repo(dummy_repo)
            shutil.rmtree(dummy_repo / "tests")
            out_log = td_p / "out.log"
            err_log = td_p / "err.log"
            runner = td_p / "run_probe.py"
            env = _isolated_env(secret_dir)
            env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(ROOT), env.get("PYTHONPATH"))))
            child_loader = (
                f"import sys, unittest; sys.path.insert(0, {str(ROOT)!r}); "
                "s = unittest.defaultTestLoader.loadTestsFromName("
                "'tests.test_hotfix_5_1_0_rc2.TestHotfix510Rc2.test_02_allow_unanchored_requires_human_auth_and_remains_permanently_unverified'); "
                "r = unittest.TextTestRunner(verbosity=2).run(s); sys.exit(0 if r.wasSuccessful() else 1)"
            )
            runner.write_text(
                "import subprocess, sys\n"
                f"with open({str(out_log)!r}, 'wb') as out, open({str(err_log)!r}, 'wb') as err:\n"
                "    p = subprocess.run([\n"
                f"        sys.executable, '-Es', {str(HENKE_CLI)!r}, 'exec', '--repo', {str(dummy_repo)!r},\n"
                f"        '--timeout', '30', '--', sys.executable, '-c', {child_loader!r},\n"
                f"    ], cwd={str(dummy_repo)!r}, stdin=subprocess.DEVNULL, stdout=out, stderr=err)\n"
                "sys.exit(p.returncode)\n",
                encoding="utf-8",
            )
            cflags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0) if os.name == "nt" else 0
            proc = subprocess.run([sys.executable, str(runner)], env=env, timeout=45, creationflags=cflags)
            self.assertEqual(
                proc.returncode, 0,
                out_log.read_text(encoding="utf-8", errors="replace")
                + err_log.read_text(encoding="utf-8", errors="replace"),
            )


if __name__ == "__main__":
    unittest.main()
