#!/usr/bin/env python3
"""bench_wave7.py — mede o ganho da Wave 7 com vereditos honestos sob --strict.

Mede:
  A) check sequencial (jobs=1) vs paralelo (jobs=4) para os 3 portões
     universais via processo supervisionado (-Es, com warm-up descartado e
     rotação de ordem nas execuções CLI);
  B) scan a11y integral vs incremental sobre fixture isolada com arquivos de UI
     reais (comprovando exit_codes == [0, 0] e reused > 0 sem remover
     HENKE_STATE_DIR do processo pai);
  C) TIA: custo de discovery+seleção no repositório alvo.

Exit 0 sem --strict; com --strict (modo CI), exit 1 se qualquer invariante
falhar (vereditos divergentes, erro/timeout 124/reprovação em gate, degradação,
manifesto sem reuso ou grafo TIA vazio).
"""
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from henke.process_supervisor import TIMEOUT_RETURNCODE  # noqa: E402
from henke.winpath import resolve_filesystem_path  # noqa: E402


def _ms(t0: float) -> int:
    return round((time.perf_counter() - t0) * 1000)


def bench_gates(repo: Path, *, warmup: bool = False, rounds: int = 1) -> dict:
    from henke.gate_parallel import GateSpec, run_gates_parallel

    mdir = ROOT / "henke" / "metricas"
    specs = [
        GateSpec(
            "hazard_scan",
            (sys.executable, "-Es", str(mdir / "hazard_scan.py"), str(repo)),
            repo,
            timeout_sec=180,
        ),
        GateSpec(
            "assertless_scan",
            (sys.executable, "-Es", str(mdir / "assertless_scan.py"), str(repo / "tests")),
            repo,
            timeout_sec=180,
        ),
        GateSpec(
            "a11y_scan",
            (sys.executable, "-Es", str(mdir / "a11y_scan.py"), str(repo)),
            repo,
            timeout_sec=180,
        ),
    ]
    if warmup:
        run_gates_parallel(specs, max_parallel=4)

    seq_times: list[int] = []
    par_times: list[int] = []
    all_seq = []
    all_par = []
    verdicts_ok = True
    n_rounds = max(1, int(rounds))

    for idx in range(n_rounds):
        # Rotação de ordem entre rodadas para neutralizar viés de cache térmico/FS.
        if idx % 2 == 0:
            t0 = time.perf_counter()
            seq = run_gates_parallel(specs, max_parallel=1)
            seq_times.append(_ms(t0))
            t0 = time.perf_counter()
            par = run_gates_parallel(specs, max_parallel=4)
            par_times.append(_ms(t0))
        else:
            t0 = time.perf_counter()
            par = run_gates_parallel(specs, max_parallel=4)
            par_times.append(_ms(t0))
            t0 = time.perf_counter()
            seq = run_gates_parallel(specs, max_parallel=1)
            seq_times.append(_ms(t0))
        if [r.exit_code for r in seq] != [r.exit_code for r in par]:
            verdicts_ok = False
        all_seq.extend(seq)
        all_par.extend(par)

    seq_ms = round(statistics.median(seq_times))
    par_ms = round(statistics.median(par_times))
    return {
        "sequential_ms": seq_ms,
        "parallel4_ms": par_ms,
        "speedup": round(seq_ms / max(par_ms, 1), 2),
        "verdicts_equal": verdicts_ok,
        # RC-10: qualquer output_error, timeout (TIMEOUT_RETURNCODE=124) ou
        # exit_code fora de (0, 3) na união seq + par invalida o benchmark.
        "gate_errors": sorted({
            r.name
            for r in [*all_seq, *all_par]
            if r.output_error
            or getattr(r, "timed_out", False)
            or r.exit_code == TIMEOUT_RETURNCODE
            or r.exit_code not in (0, 3)
        }),
    }


def bench_manifest(repo: Path) -> dict:
    """Mede scan full vs incremental sobre fixture isolada com UI real.

    Nunca executa os.environ.pop('HENKE_STATE_DIR'); isola estado/cache/segredo
    em diretório temporário dedicado via patch.dict reversível, preservando
    intacto o ambiente do processo pai e exercitando reuso real (reused > 0).
    """
    from henke.metricas.scan_manifest import run_incremental_scan, scanner_specs

    _ = repo  # mantém assinatura pública compatível
    spec = {s.scanner_id: s for s in scanner_specs()}["a11y"]
    with tempfile.TemporaryDirectory(prefix="henke_bench_ui_") as td_repo, \
            tempfile.TemporaryDirectory(prefix="henke_bench_env_") as td_env:
        ui_repo = resolve_filesystem_path(Path(td_repo))
        env_root = resolve_filesystem_path(Path(td_env))
        for sub in ("state", "secrets", "cache", "config"):
            (env_root / sub).mkdir(parents=True, exist_ok=True)
        (ui_repo / "src").mkdir(parents=True, exist_ok=True)
        for idx in range(24):
            (ui_repo / "src" / f"Panel_{idx:02d}.tsx").write_text(
                f"export const Panel{idx:02d} = () => (\n"
                f"  <section aria-labelledby='titulo-{idx}'>\n"
                f"    <h1 id='titulo-{idx}'>Status {idx}</h1>\n"
                "    <p>Resumo operacional do lote verificado.</p>\n"
                "    <button type='button'>Atualizar</button>\n"
                "  </section>\n"
                ");\n",
                encoding="utf-8",
            )
        (ui_repo / "src" / "index.html").write_text(
            "<!doctype html><html lang='pt-BR'><body><main>OK</main></body></html>\n",
            encoding="utf-8",
        )
        bench_env = {
            "HENKE_STATE_DIR": str(env_root / "state"),
            "HENKE_SECRET_DIR": str(env_root / "secrets"),
            "HENKE_CACHE_DIR": str(env_root / "cache"),
            "HENKE_CONFIG_DIR": str(env_root / "config"),
        }
        with patch.dict(os.environ, bench_env, clear=False):
            # Warm-up de módulo/regex antes da medição pareada full vs incremental.
            run_incremental_scan(ui_repo, spec, full=True)
            t0 = time.perf_counter()
            r1 = run_incremental_scan(ui_repo, spec, full=True)
            full_ms = _ms(t0)
            t0 = time.perf_counter()
            r2 = run_incremental_scan(ui_repo, spec)
            inc_ms = _ms(t0)
        return {
            "full_ms": full_ms,
            "incremental_ms": inc_ms,
            "speedup": round(full_ms / max(inc_ms, 1), 2),
            "reused": len(r2.reused_files),
            "scanned_again": len(r2.scanned_files),
            "exit_codes": [r1.exit_code, r2.exit_code],
        }


def bench_tia(repo: Path) -> dict:
    from henke.import_graph import build_import_graph

    t0 = time.perf_counter()
    g = build_import_graph(repo)
    graph_ms = _ms(t0)
    return {
        "graph_build_ms": graph_ms,
        "nodes": len(g.direct),
        "unresolved": len(g.unresolved),
    }


_STRICT_CHECKS = (
    (
        "verdicts_equal",
        "gates paralelos divergiram do sequencial",
        lambda r: r["gates"]["verdicts_equal"] is True,
    ),
    (
        "gates_ran",
        "algum gate falhou ou errou (exit != 0/3, timeout 124 ou drain) — medição inválida",
        lambda r: not r["gates"]["gate_errors"],
    ),
    (
        "parallel_nondegraded",
        "paralelo (jobs=4) degradou >25% vs sequencial",
        lambda r: r["gates"]["parallel4_ms"] <= max(r["gates"]["sequential_ms"] * 1.25, 1),
    ),
    (
        "manifest_incremental_ok",
        "scan incremental a11y não obteve exit [0, 0] com reuso real (reused > 0)",
        lambda r: r["manifest_a11y"].get("exit_codes") == [0, 0]
        and r["manifest_a11y"].get("reused", 1) > 0,
    ),
    (
        "incremental_nondegraded",
        "scan incremental degradou >50% vs full",
        lambda r: r["manifest_a11y"]["incremental_ms"]
        <= max(r["manifest_a11y"]["full_ms"] * 1.5, r["manifest_a11y"]["full_ms"] + 50, 5),
    ),
    (
        "tia_graph_built",
        "grafo TIA veio vazio num repo não-vazio",
        lambda r: r["tia"]["nodes"] > 0,
    ),
)


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, default=ROOT)
    ap.add_argument("--json", action="store_true")
    ap.add_argument(
        "--strict",
        action="store_true",
        help="CI: exit 1 se algum invariante medido violar",
    )
    args = ap.parse_args()
    repo = args.repo.resolve()

    report = {
        "repo": str(repo),
        "gates": bench_gates(repo, warmup=True, rounds=2),
        "manifest_a11y": bench_manifest(repo),
        "tia": bench_tia(repo),
    }
    if args.strict:
        violations = [
            f"{name} — {why}" for name, why, chk in _STRICT_CHECKS if not chk(report)
        ]
        report["strict"] = {
            "verdict": "failed" if violations else "verified",
            "violations": violations,
        }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if args.strict:
        if violations:
            print("--strict: reprovado — " + "; ".join(violations), file=sys.stderr)
            return 1
        print("--strict: nenhum invariante violado — aprovado.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
