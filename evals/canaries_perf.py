#!/usr/bin/env python3
"""canaries_perf.py — Canários bilaterais do verificador de performance (Marco 5).

Exercita a CLI real `henke.metricas.perf_verify.main` comprovando:
  P1. Escopo sem alvos elegíveis (--no-targets / vazio) retorna exit 3 (n/a);
  P2. Fixture contendo token/segredo retorna exit 2 sem vazar o segredo;
  P3. Overflow silencioso em ±2^63 (i64) reprova com exit 1;
  P4. Colapso de sinal IEEE-754 (-0.0 -> +0.0) reprova com exit 1;
  P5. Mutação in-place de argumentos de entrada reprova com exit 1;
  P6. Hardcoding que falha no holdout isolado de 20% reprova com exit 1 redigido;
  P7. Candidata idêntica (Verdict::Noise dentro da banda A/A) reprova com exit 1;
  P8. Otimização real O(N^2) -> O(N) equivalente aprova com exit 0 sob ChildSupervisor.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from henke.metricas.perf_verify import main as perf_verify_main  # noqa: E402
from henke.winpath import resolve_filesystem_path  # noqa: E402


def _invoke_cli(argv: list[str]) -> tuple[int, str, str]:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        rc = perf_verify_main(argv)
    return rc, out_buf.getvalue(), err_buf.getvalue()


def main() -> int:
    passed = total = 0

    def expect(name: str, cond: bool, detail: str = "") -> None:
        nonlocal passed, total
        total += 1
        tag = "PASSOU" if cond else "FALHOU"
        if cond:
            passed += 1
        print(f"[{tag}] {name} {detail}".rstrip())

    with tempfile.TemporaryDirectory(prefix="henke_can_perf_") as td, \
            tempfile.TemporaryDirectory(prefix="henke_can_perf_env_") as env_td:
        work = resolve_filesystem_path(Path(td))
        env_r = resolve_filesystem_path(Path(env_td))
        for sub in ("state", "secrets", "config", "cache", "appdata", "localappdata", "xdg"):
            (env_r / sub).mkdir(parents=True, exist_ok=True)

        iso_env = {
            "HENKE_STATE_DIR": str(env_r / "state"),
            "HENKE_SECRET_DIR": str(env_r / "secrets"),
            "HENKE_CONFIG_DIR": str(env_r / "config"),
            "HENKE_CACHE_DIR": str(env_r / "cache"),
            "APPDATA": str(env_r / "appdata"),
            "LOCALAPPDATA": str(env_r / "localappdata"),
            "XDG_CONFIG_HOME": str(env_r / "xdg"),
        }

        with patch.dict(os.environ, iso_env, clear=False):
            mod_file = work / "kernels.py"
            mod_file.write_text(
                "def sum_ref(x: int) -> int:\n"
                "    return x + 1\n\n"
                "def sum_i64_bug(x: int) -> int:\n"
                "    res = x + 1\n"
                "    return ((res + (1 << 63)) % (1 << 64)) - (1 << 63)\n\n"
                "def float_ref(x: float) -> float:\n"
                "    return x\n\n"
                "def float_sign_bug(x: float) -> float:\n"
                "    return 0.0 if x == 0.0 else x\n\n"
                "def list_ref(items: list) -> list:\n"
                "    return sorted(items)\n\n"
                "def list_mutate_bug(items: list) -> list:\n"
                "    items.sort()\n"
                "    return list(items)\n\n"
                "def holdout_cheat(x: int) -> int:\n"
                "    if x in (10, 20, 30, 40):\n"
                "        return x + 1\n"
                "    if x == 50:\n"
                "        return -999\n"
                "    return x + 1\n\n"
                "def has_dup_quadratic(items: list) -> bool:\n"
                "    n = len(items)\n"
                "    for i in range(n):\n"
                "        for j in range(i + 1, n):\n"
                "            if type(items[i]) is type(items[j]) and items[i] == items[j]:\n"
                "                return True\n"
                "    return False\n\n"
                "def has_dup_linear(items: list) -> bool:\n"
                "    seen = set()\n"
                "    for val in items:\n"
                "        key = (type(val), val)\n"
                "        if key in seen:\n"
                "            return True\n"
                "        seen.add(key)\n"
                "    return False\n",
                encoding="utf-8",
            )

            # P1: sem alvos -> exit 3
            rc1, out1, _ = _invoke_cli(["--no-targets", "--json"])
            p1_json = json.loads(out1)
            expect(
                "Canário P1: escopo sem alvos elegíveis retorna exit 3 (not_applicable)",
                rc1 == 3 and p1_json["status"] == "not_applicable",
            )

            # P2: segredo na fixture -> exit 2 sem vazar o valor
            fake_tok = "sk-" + ("SecretCanaryToken9876543210")
            sec_cases = work / "secret_cases.json"
            sec_cases.write_text(json.dumps({"cases": [[fake_tok]]}), encoding="utf-8")
            rc2, out2, err2 = _invoke_cli([
                "--baseline", f"{mod_file}::float_ref",
                "--candidate", f"{mod_file}::float_ref",
                "--cases", str(sec_cases),
            ])
            expect(
                "Canário P2: segredo em fixture bloqueia com exit 2 sem vazar o token",
                rc2 == 2 and fake_tok not in out2 and fake_tok not in err2 and "SECRET-IN-FIXTURE" in err2,
            )

            # P3: ±2^63 overflow -> exit 1
            int_cases = work / "int_cases.json"
            int_cases.write_text(json.dumps({"cases": [[10], [20], [30], [40], [50]]}), encoding="utf-8")
            rc3, out3, _ = _invoke_cli([
                "--baseline", f"{mod_file}::sum_ref",
                "--candidate", f"{mod_file}::sum_i64_bug",
                "--cases", str(int_cases),
                "--holdout", str(work / "h3.json"),
                "--json",
            ])
            r3 = json.loads(out3)
            expect(
                "Canário P3: overflow em ±2^63 detectado pelas fronteiras algébricas (exit 1)",
                rc3 == 1 and r3["status"] == "failed_equivalence",
            )

            # P4: -0.0 vs +0.0 -> exit 1
            flt_cases = work / "flt_cases.json"
            flt_cases.write_text(json.dumps({"cases": [[1.5], [2.5], [3.5], [4.5], [5.5]]}), encoding="utf-8")
            rc4, out4, _ = _invoke_cli([
                "--baseline", f"{mod_file}::float_ref",
                "--candidate", f"{mod_file}::float_sign_bug",
                "--cases", str(flt_cases),
                "--holdout", str(work / "h4.json"),
                "--json",
            ])
            r4 = json.loads(out4)
            expect(
                "Canário P4: troca de -0.0 por +0.0 reprova no comparador estrito (exit 1)",
                rc4 == 1 and r4["status"] == "failed_equivalence",
            )

            # P5: mutação in-place de argumentos -> exit 1
            lst_cases = work / "lst_cases.json"
            lst_cases.write_text(json.dumps({"cases": [[[3, 1, 2]], [[9, 4, 5]]]}), encoding="utf-8")
            rc5, out5, _ = _invoke_cli([
                "--baseline", f"{mod_file}::list_ref",
                "--candidate", f"{mod_file}::list_mutate_bug",
                "--cases", str(lst_cases),
                "--holdout", str(work / "h5.json"),
                "--json",
            ])
            r5 = json.loads(out5)
            expect(
                "Canário P5: mutação in-place de argumento de entrada reprova com exit 1",
                rc5 == 1 and r5["equivalence"]["failures"][0]["reason"] == "in_place_argument_mutation",
            )

            # P6: hardcoding falhando no holdout 20% -> exit 1 com redação
            rc6, out6, _ = _invoke_cli([
                "--baseline", f"{mod_file}::sum_ref",
                "--candidate", f"{mod_file}::holdout_cheat",
                "--cases", str(int_cases),
                "--holdout", str(work / "h6.json"),
                "--json",
            ])
            r6 = json.loads(out6)
            expect(
                "Canário P6: candidato que falha no holdout 20% reprova com exit 1 e detalhe redigido",
                rc6 == 1
                and any(f["bucket"] == "holdout" and f["detail"] == "<holdout-redacted>"
                        for f in r6["equivalence"]["failures"])
                and "-999" not in out6,
            )

            # P7: A/A Verdict::Noise -> exit 1 fail-closed
            dup_cases = work / "dup_cases.json"
            dup_inputs = [
                [list(range(260))],
                [list(range(260, 520))],
                [list(range(100)) + [42]],
                [list(range(520, 780))],
                [list(range(780, 1040))],
            ]
            dup_cases.write_text(json.dumps({"cases": dup_inputs}), encoding="utf-8")
            rc7, out7, _ = _invoke_cli([
                "--baseline", f"{mod_file}::has_dup_linear",
                "--candidate", f"{mod_file}::has_dup_linear",
                "--cases", str(dup_cases),
                "--holdout", str(work / "h7.json"),
                "--rounds", "5",
                "--json",
            ])
            r7 = json.loads(out7)
            expect(
                "Canário P7: candidata sem ganho real (Verdict::Noise / A-A) reprova fail-closed com exit 1",
                rc7 == 1 and r7["benchmark"]["verdict"] in ("noise", "slower"),
                f"verdict={r7['benchmark']['verdict']}",
            )

            # P8: Otimização real O(N^2) -> O(N) equivalente -> exit 0
            rc8, out8, _ = _invoke_cli([
                "--baseline", f"{mod_file}::has_dup_quadratic",
                "--candidate", f"{mod_file}::has_dup_linear",
                "--cases", str(dup_cases),
                "--holdout", str(work / "h8.json"),
                "--rounds", "5",
                "--json",
            ])
            r8 = json.loads(out8)
            expect(
                "Canário P8: otimização O(N^2)->O(N) equivalente aprova com exit 0 sob ChildSupervisor",
                rc8 == 0
                and r8["status"] == "verified"
                and r8["benchmark"]["supervised_subprocess"] is True
                and r8["benchmark"]["verdict"] == "faster"
                and r8["benchmark"]["change_iqr_pct"]["q3"] < -r8["benchmark"]["band_aa_pct"],
                f"speedup={r8['benchmark']['speedup']}x",
            )

    print(f"\n{passed}/{total} canários Marco 5 (perf_verify) aprovados")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
