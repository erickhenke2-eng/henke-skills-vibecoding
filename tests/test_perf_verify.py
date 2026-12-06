"""Testes unitários e adversariais de henke/metricas/perf_verify.py (Marco 5)."""
from __future__ import annotations

import contextlib
import io
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from henke.henke_router import route_request  # noqa: E402
from henke.metricas import perf_verify as pv  # noqa: E402
from henke.metricas.perf_verify import verify_performance  # noqa: E402
from henke.winpath import resolve_filesystem_path  # noqa: E402


class TestStrictEqualAndEncoding(unittest.TestCase):
    def test_strict_type_distinction_int_bool_float_sequence(self):
        self.assertFalse(pv.strict_equal(1, True))
        self.assertFalse(pv.strict_equal(0, False))
        self.assertFalse(pv.strict_equal(0, 0.0))
        self.assertFalse(pv.strict_equal([1, 2], (1, 2)))
        self.assertTrue(pv.strict_equal([1, 2], [1, 2]))
        self.assertTrue(pv.strict_equal((1, "a"), (1, "a")))

    def test_signed_zero_nan_and_infinity_semantics(self):
        self.assertFalse(pv.strict_equal(-0.0, 0.0))
        self.assertFalse(pv.strict_equal(0.0, -0.0))
        self.assertTrue(pv.strict_equal(-0.0, -0.0))
        self.assertTrue(pv.strict_equal(0.0, 0.0))
        self.assertTrue(pv.strict_equal(float("nan"), float("nan")))
        self.assertFalse(pv.strict_equal(float("nan"), 0.0))
        self.assertFalse(pv.strict_equal(1.0, float("nan")))
        self.assertTrue(pv.strict_equal(float("inf"), float("inf")))
        self.assertFalse(pv.strict_equal(float("inf"), float("-inf")))
        self.assertFalse(pv.strict_equal(1.0, 1.0 + 1e-9, float_rel_tol=0.0))
        self.assertTrue(pv.strict_equal(1.0, 1.0 + 1e-9, float_rel_tol=1e-6))

    def test_dict_and_set_preserve_key_and_element_types(self):
        self.assertTrue(pv.strict_equal({"k": -0.0}, {"k": -0.0}))
        self.assertFalse(pv.strict_equal({"k": -0.0}, {"k": 0.0}))
        self.assertFalse(pv.strict_equal({0: "a"}, {False: "a"}))
        self.assertFalse(pv.strict_equal({"a": 1}, {"a": 1, "b": 2}))
        self.assertTrue(pv.strict_equal({1, 2}, {2, 1}))
        self.assertFalse(pv.strict_equal({0}, {False}))
        self.assertFalse(pv.strict_equal({-0.0}, {0.0}))

    def test_json_safe_codec_roundtrips_special_floats_tuples_and_int64_bounds(self):
        original = {
            "neg_zero": -0.0,
            "pos_zero": 0.0,
            "nan": float("nan"),
            "pos_inf": float("inf"),
            "neg_inf": float("-inf"),
            "tup": (1 << 63, -(1 << 63) - 1, "👩‍💻🏳️‍🌈"),
        }
        encoded = json.loads(json.dumps(pv._encode_json_safe(original)))
        restored = pv._decode_json_safe(encoded)
        self.assertTrue(pv.strict_equal(restored, original))
        self.assertEqual(math.copysign(1.0, restored["neg_zero"]), -1.0)
        self.assertTrue(math.isnan(restored["nan"]))


class TestBoundariesSecretsAndHoldout(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="henke_tpv_")
        self.addCleanup(self.td.cleanup)
        self.base = resolve_filesystem_path(Path(self.td.name))
        for sub in ("state", "secrets", "config", "cache", "appdata", "localappdata", "xdg"):
            (self.base / sub).mkdir(parents=True, exist_ok=True)
        self.env_patch = patch.dict(
            os.environ,
            {
                "HENKE_STATE_DIR": str(self.base / "state"),
                "HENKE_SECRET_DIR": str(self.base / "secrets"),
                "HENKE_CONFIG_DIR": str(self.base / "config"),
                "HENKE_CACHE_DIR": str(self.base / "cache"),
                "APPDATA": str(self.base / "appdata"),
                "LOCALAPPDATA": str(self.base / "localappdata"),
                "XDG_CONFIG_HOME": str(self.base / "xdg"),
            },
            clear=False,
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    def test_synthesize_boundary_cases_includes_i64_ieee754_and_unicode(self):
        bounds_int, oos_int = pv.synthesize_boundary_cases([((5,), {})])
        seen_ints = {args[0] for args, _ in bounds_int}
        for req in (0, 1, -1, (1 << 63) - 1, 1 << 63, -(1 << 63) - 1):
            self.assertIn(req, seen_ints)
        self.assertEqual(len(oos_int), 1)

        bounds_flt, _ = pv.synthesize_boundary_cases([((1.25,), {})])
        flt_vals = [args[0] for args, _ in bounds_flt]
        self.assertTrue(any(v == 0.0 and math.copysign(1.0, v) < 0 for v in flt_vals if not math.isnan(v)))
        self.assertTrue(any(v == 0.0 and math.copysign(1.0, v) > 0 for v in flt_vals if not math.isnan(v)))
        self.assertTrue(any(math.isnan(v) for v in flt_vals))
        self.assertIn(float("inf"), flt_vals)

        bounds_str, _ = pv.synthesize_boundary_cases([(("abc",), {})])
        str_vals = {args[0] for args, _ in bounds_str}
        for s in ("", "漢字テスト", "👩‍💻🏳️‍🌈", "e\u0301", "\u00e9"):
            self.assertIn(s, str_vals)

        bounds_seq, _ = pv.synthesize_boundary_cases([(([1, 2], ("a", "b"), {"k": 1}), {"flag": True})])
        self.assertGreaterEqual(len(bounds_seq), 6)
        self.assertEqual(pv._describe_safe_type(42), "int")
        self.assertEqual(pv._describe_safe_type(-0.0), "float(-0.0)")
        self.assertEqual(pv._describe_safe_type(0.0), "float(+0.0)")
        self.assertEqual(pv._describe_safe_type(float("nan")), "float(nan)")

    def test_secret_detection_blocks_with_exit_2_without_echoing_secret(self):
        fake_sk = "sk-" + "TestSecretValueAlphaBeta123456"
        fake_gh = "ghp_" + ("Z" * 24)
        cases_p = self.base / "sec.json"
        cases_p.write_text(json.dumps({"cases": [[fake_sk], [{"api_key": fake_gh}]]}), encoding="utf-8")

        mod_p = self.base / "m.py"
        mod_p.write_text("def f(x):\n    return x\n", encoding="utf-8")

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = pv.main([
                "--baseline", f"{mod_p}::f",
                "--candidate", f"{mod_p}::f",
                "--cases", str(cases_p),
            ])
        self.assertEqual(rc, 2)
        self.assertNotIn(fake_sk, out.getvalue())
        self.assertNotIn(fake_sk, err.getvalue())
        self.assertNotIn(fake_gh, out.getvalue())
        self.assertNotIn(fake_gh, err.getvalue())
        self.assertIn("SECRET-IN-FIXTURE", err.getvalue())

    def test_equivalence_rejects_int64_overflow_signed_zero_mutation_exception_and_holdout(self):
        hold = self.base / "hold.json"
        # 1) ±2^63 overflow
        r_i64 = verify_performance(
            lambda x: x * 2,
            lambda x: (((x * 2) + (1 << 63)) % (1 << 64)) - (1 << 63),
            cases=[[1], [2], [3], [4], [5]],
            holdout_path=hold,
        )
        self.assertEqual(r_i64["exit_code"], 1)
        self.assertEqual(r_i64["status"], "failed_equivalence")

        # 2) -0.0 vs +0.0
        r_zero = verify_performance(
            lambda x: x,
            lambda x: 0.0 if x == 0.0 else x,
            cases=[[1.0], [2.0], [3.0], [4.0], [5.0]],
            holdout_path=self.base / "hold_zero.json",
        )
        self.assertEqual(r_zero["exit_code"], 1)

        # 3) Mutação in-place de argumento
        def clean_rev(xs):
            return list(reversed(xs))

        def dirty_rev(xs):
            xs.reverse()
            return list(xs)

        r_mut = verify_performance(
            clean_rev,
            dirty_rev,
            cases=[[[1, 2, 3]], [[4, 5, 6]]],
            holdout_path=self.base / "hold_mut.json",
        )
        self.assertEqual(r_mut["exit_code"], 1)
        self.assertEqual(r_mut["equivalence"]["failures"][0]["reason"], "in_place_argument_mutation")

        # 4) Divergência de classe de Exception e rejeição de BaseException
        def raise_val(x):
            if x < 0:
                raise ValueError("neg")
            return x

        def raise_key(x):
            if x < 0:
                raise KeyError("neg")
            return x

        r_exc = verify_performance(
            raise_val,
            raise_key,
            cases=[[1], [2], [3], [4], [5]],
            holdout_path=self.base / "hold_exc.json",
        )
        self.assertEqual(r_exc["exit_code"], 1)
        self.assertTrue(
            any(f["reason"] == "exception_class_mismatch" for f in r_exc["equivalence"]["failures"])
        )

        def raise_sys_exit(x):
            if x == 0:
                raise SystemExit(9)
            return x

        r_base_exc = verify_performance(
            lambda x: x,
            raise_sys_exit,
            cases=[[1], [2]],
            holdout_path=self.base / "hold_bexc.json",
        )
        self.assertEqual(r_base_exc["exit_code"], 1)
        self.assertTrue(
            any(f["reason"] == "non_exception_base_raised" for f in r_base_exc["equivalence"]["failures"])
        )

        # 5) Falha exclusiva no holdout 20% com redação de valor e deduplicação idempotente
        hold_cheat_path = self.base / "hold_cheat.json"
        r_hold = verify_performance(
            lambda x: x + 10,
            lambda x: -77777 if x == 55 else x + 10,
            cases=[[11], [22], [33], [44], [55]],
            holdout_path=hold_cheat_path,
        )
        self.assertEqual(r_hold["exit_code"], 1)
        self.assertTrue(hold_cheat_path.is_file())
        hold_fails = [f for f in r_hold["equivalence"]["failures"] if f["bucket"] == "holdout"]
        self.assertEqual(len(hold_fails), 1)
        self.assertEqual(hold_fails[0]["detail"], "<holdout-redacted>")

        # Re-execução sobre o mesmo --holdout mantém holdout_count=1 (sem inflar duplicatas),
        # mas preserva casos distintos adicionais (incluindo distinção -0.0 vs +0.0).
        _, hold_rerun = pv.partition_and_persist_holdout(
            [((11,), {}), ((22,), {}), ((33,), {}), ((44,), {}), ((55,), {})],
            hold_cheat_path,
        )
        self.assertEqual(len(hold_rerun), 1)
        self.assertEqual(json.loads(hold_cheat_path.read_text(encoding="utf-8"))["holdout_count"], 1)
        _, hold_plus_negz = pv.partition_and_persist_holdout([((1.0,), {}), ((-0.0,), {})], hold_cheat_path)
        self.assertEqual(len(hold_plus_negz), 2)
        _, hold_plus_posz = pv.partition_and_persist_holdout([((1.0,), {}), ((0.0,), {})], hold_cheat_path)
        self.assertEqual(len(hold_plus_posz), 3)


class TestPairedBenchmarkCliAndRouter(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="henke_tpv_bench_")
        self.addCleanup(self.td.cleanup)
        self.base = resolve_filesystem_path(Path(self.td.name))
        for sub in ("state", "secrets", "config", "cache", "appdata", "localappdata", "xdg"):
            (self.base / sub).mkdir(parents=True, exist_ok=True)
        self.env_patch = patch.dict(
            os.environ,
            {
                "HENKE_STATE_DIR": str(self.base / "state"),
                "HENKE_SECRET_DIR": str(self.base / "secrets"),
                "HENKE_CONFIG_DIR": str(self.base / "config"),
                "HENKE_CACHE_DIR": str(self.base / "cache"),
                "APPDATA": str(self.base / "appdata"),
                "LOCALAPPDATA": str(self.base / "localappdata"),
                "XDG_CONFIG_HOME": str(self.base / "xdg"),
            },
            clear=False,
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    def test_cli_exit_3_when_no_targets_and_exit_2_on_invalid_rounds_or_missing_candidate(self):
        self.assertEqual(verify_performance(None, None)["exit_code"], 3)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(pv.main([]), 3)
        out_j = io.StringIO()
        with contextlib.redirect_stdout(out_j):
            self.assertEqual(pv.main(["--no-targets", "--json"]), 3)
        self.assertEqual(json.loads(out_j.getvalue())["exit_code"], 3)

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(pv.main(["--baseline", "x.py::f"]), 2)

        with self.assertRaises(pv.PerfUsageError):
            verify_performance(lambda x: x, lambda x: x, cases=[[1], [2]], rounds=4)

    def test_benchmark_verdicts_noise_slower_cpu_regression_and_real_speedup(self):
        # Determinístico via mock de _measure_inproc_slice para testar fronteiras exatas de quartis/CPU
        cases = [[list(range(40))], [list(range(40, 80))], [list(range(80, 120))],
                 [list(range(120, 160))], [list(range(160, 200))]]

        # 1) Noise: orig=100ms, ctrl=102ms (band=2%), cand=99ms (-1% dentro da banda) -> exit 1
        noise_seq = [(100_000_000, 100_000_000)] * 3  # calibrate + 2 warmups
        for r in range(5):
            rot = r % 3
            order = (["orig", "control_aa", "cand"][rot:] + ["orig", "control_aa", "cand"][:rot])
            mapping = {
                "orig": (100_000_000, 100_000_000),
                "control_aa": (102_000_000, 102_000_000),
                "cand": (99_000_000, 99_000_000),
            }
            for s in order:
                noise_seq.append(mapping[s])
        with patch.object(pv, "_measure_inproc_slice", side_effect=noise_seq):
            r_noise = verify_performance(
                lambda xs: len(xs),
                lambda xs: len(xs),
                cases=cases,
                holdout_path=self.base / "h_noise.json",
                rounds=5,
            )
        self.assertEqual(r_noise["exit_code"], 1)
        self.assertEqual(r_noise["benchmark"]["verdict"], "noise")

        # 2) CPU regression: wall menor mas CPU > max(1.35x, +35ms) sobre piso 35ms -> exit 1
        cpu_seq = [(100_000_000, 100_000_000)] * 3
        for r in range(5):
            rot = r % 3
            order = (["orig", "control_aa", "cand"][rot:] + ["orig", "control_aa", "cand"][:rot])
            mapping = {
                "orig": (100_000_000, 100_000_000),
                "control_aa": (101_000_000, 101_000_000),
                "cand": (50_000_000, 160_000_000),
            }
            for s in order:
                cpu_seq.append(mapping[s])
        with patch.object(pv, "_measure_inproc_slice", side_effect=cpu_seq):
            r_cpu = verify_performance(
                lambda xs: len(xs),
                lambda xs: len(xs),
                cases=cases,
                holdout_path=self.base / "h_cpu.json",
                rounds=5,
            )
        self.assertEqual(r_cpu["exit_code"], 1)
        self.assertEqual(r_cpu["benchmark"]["verdict"], "cpu_regression")
        self.assertTrue(r_cpu["benchmark"]["cpu_regression"])

        # 3) Execução supervisionada real (ChildSupervisor): O(N^2) -> O(N) aprova exit 0
        mod_p = self.base / "real_opt.py"
        mod_p.write_text(
            "def pairs_quad(xs: list) -> int:\n"
            "    total = 0\n"
            "    n = len(xs)\n"
            "    for i in range(n):\n"
            "        for j in range(i + 1, n):\n"
            "            if type(xs[i]) is type(xs[j]) and xs[i] == xs[j]:\n"
            "                total += 1\n"
            "    return total\n\n"
            "def pairs_lin(xs: list) -> int:\n"
            "    counts = {}\n"
            "    total = 0\n"
            "    for v in xs:\n"
            "        k = (type(v), v)\n"
            "        c = counts.get(k, 0)\n"
            "        total += c\n"
            "        counts[k] = c + 1\n"
            "    return total\n",
            encoding="utf-8",
        )
        cases_p = self.base / "real_cases.json"
        cases_p.write_text(
            json.dumps({
                "cases": [
                    [[i % 37 for i in range(280)]],
                    [[i % 53 for i in range(280)]],
                    [[i for i in range(280)]],
                    [[7] * 180],
                    [[i % 19 for i in range(280)]],
                ]
            }),
            encoding="utf-8",
        )
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc_real = pv.main([
                "--baseline", f"{mod_p}::pairs_quad",
                "--candidate", f"{mod_p}::pairs_lin",
                "--cases", str(cases_p),
                "--holdout", str(self.base / "h_real.json"),
                "--rounds", "5",
                "--json",
            ])
        parsed = json.loads(out.getvalue())
        self.assertEqual(rc_real, 0)
        self.assertEqual(parsed["status"], "verified")
        self.assertTrue(parsed["benchmark"]["supervised_subprocess"])
        self.assertEqual(parsed["benchmark"]["verdict"], "faster")
        self.assertLess(parsed["benchmark"]["change_iqr_pct"]["q3"], -parsed["benchmark"]["band_aa_pct"])

    def test_router_separates_audit_perf_analisar_and_refactor_perf_executar(self):
        r_aud = route_request("audita a performance do serviço, tá lenta", scope_paths=[])
        self.assertEqual(r_aud["mode"], "ANALISAR")
        self.assertEqual([s["name"] for s in r_aud["skills"]], ["henke-audit-perf"])

        r_ref = route_request("otimiza esse hot path com perf_verify", scope_paths=[])
        self.assertEqual(r_ref["mode"], "EXECUTAR")
        self.assertEqual([s["name"] for s in r_ref["skills"]], ["henke-refactor-perf"])

        r_q = route_request("como otimizar esse hot path?", scope_paths=[])
        self.assertEqual(r_q["mode"], "ANALISAR")

    def test_low_level_measurement_calibration_and_worker_contracts(self):
        wall_ns, cpu_ns = pv._measure_inproc_slice(lambda x: x + 1, [((10,), {})], 3)
        self.assertIsInstance(wall_ns, int)
        self.assertGreaterEqual(wall_ns, 1)
        self.assertGreaterEqual(cpu_ns, 0)

        iters_fast = pv._calibrate_iters(lambda x: x + 1, [((10,), {})], target_ns=500_000)
        self.assertIsInstance(iters_fast, int)
        self.assertGreaterEqual(iters_fast, 1)
        iters_one = pv._calibrate_iters(lambda x: x + 1, [((10,), {})], target_ns=0)
        self.assertEqual(iters_one, 1)

        mod_p = self.base / "worker_mod.py"
        mod_p.write_text("def double(x: int) -> int:\n    return x * 2\n", encoding="utf-8")
        cases_p = self.base / "worker_cases.json"
        cases_p.write_text(json.dumps({"cases": [[3], [7]]}), encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = pv._run_worker_bench(f"{mod_p}::double", cases_p, 2)
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue().strip())
        self.assertEqual(payload["iters"], 2)
        self.assertGreaterEqual(payload["wall_ns"], 1)


if __name__ == "__main__":
    unittest.main()
