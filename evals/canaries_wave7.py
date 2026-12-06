#!/usr/bin/env python3
"""canaries_wave7.py — canários dos invariantes da Wave 7.

Cada canário prova um comportamento físico: supervisão de árvore, ordem e
agregação dos portões, TIA conservativa, manifesto incremental, watch
foreground-only, staged sem atalhos, higiene (winpath/clean/session) e
vereditos estritos de bench_wave7 (timeout 124 / reused > 0).
Exit 0 somente se TODOS passarem.
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _isolated_env_dict(env_root: Path, state_path: Path | None = None) -> dict[str, str]:
    for sub in ("sec", "cfg", "cache", "appdata", "localappdata", "xdg"):
        (env_root / sub).mkdir(parents=True, exist_ok=True)
    d = {
        "HENKE_SECRET_DIR": str(env_root / "sec"),
        "HENKE_CONFIG_DIR": str(env_root / "cfg"),
        "HENKE_CACHE_DIR": str(env_root / "cache"),
        "APPDATA": str(env_root / "appdata"),
        "LOCALAPPDATA": str(env_root / "localappdata"),
        "XDG_CONFIG_HOME": str(env_root / "xdg"),
    }
    if state_path is not None:
        state_path.mkdir(parents=True, exist_ok=True)
        d["HENKE_STATE_DIR"] = str(state_path)
    return d


def run(script, *args, cwd=None, env=None):
    res = subprocess.run(
        [sys.executable, str(script), *map(str, args)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
        env=env,
        timeout=120,
    )
    return res.returncode, (res.stdout or "") + (res.stderr or "")


def main() -> int:
    passed = total = 0

    def expect(name, cond, detail=""):
        nonlocal passed, total
        total += 1
        tag = "PASSOU" if cond else "FALHOU"
        if cond:
            passed += 1
        print(f"[{tag}] {name} {detail}")

    from henke.process_supervisor import ChildSupervisor, TIMEOUT_RETURNCODE
    from henke.gate_parallel import (
        GateSpec,
        aggregate_exit_code,
        run_gates_parallel,
    )
    import henke.winpath as winpath
    import henke.ephemeral as ephemeral
    import henke.henke_clean as henke_clean
    import henke.henke_session as henke_session
    from henke.metricas.scan_manifest import run_incremental_scan, scanner_specs
    from henke.test_impact import select_tests
    from evals import bench_wave7

    # --- W7-1: supervisor mata a árvore no timeout (124) e limpa filho. ---
    sup = ChildSupervisor()
    try:
        child = sup.start(
            [
                sys.executable,
                "-c",
                "import subprocess,sys,time;"
                "subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)']);"
                "time.sleep(30)",
            ],
            cwd=ROOT,
        )
        res = sup.wait(child, timeout_sec=1.0)
        expect(
            "W7-1: timeout mata árvore supervisionada (rc=124, killed_tree)",
            res.timed_out and res.returncode == 124 and res.killed_tree,
        )
    finally:
        sup.close()

    # --- W7-2: gate_parallel preserva ordem e agrega 2 em erro de saída. ---
    specs = [
        GateSpec(
            "g2",
            (sys.executable, "-c", "import sys;sys.exit(2)"),
            ROOT,
            timeout_sec=15,
        ),
        GateSpec(
            "g0",
            (sys.executable, "-c", "print('x')"),
            ROOT,
            timeout_sec=15,
        ),
    ]
    rs = run_gates_parallel(specs, max_parallel=2)
    expect(
        "W7-2: ordem preservada e agregação=2 em exit 2",
        [r.name for r in rs] == ["g2", "g0"] and aggregate_exit_code(rs) == 2,
    )

    # --- W7-3: run_process público NÃO expõe kill por PID. ---
    import henke.process_runner as pr

    expect(
        "W7-3: fachada sem kill_process_tree/kill público",
        not hasattr(pr, "kill_process_tree")
        and not hasattr(pr, "kill")
        and hasattr(pr, "run_process"),
    )

    # --- W7-4: TIA — mudança em teste seleciona só ele; config → full. ---
    direct = {
        "henke/prod.py": frozenset(),
        "tests/test_prod.py": frozenset({"henke/prod.py"}),
    }
    with tempfile.TemporaryDirectory() as td:
        repo = winpath.resolve_filesystem_path(Path(td))
        for rel in ("henke/prod.py", "tests/test_prod.py"):
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("X=1\n", encoding="utf-8")
        with patch(
            "henke.test_impact._discover",
            return_value=(("tests/test_prod.py",), frozenset()),
        ):
            sel = select_tests(repo, "BASE", direct)
        expect(
            "W7-4a: teste alterado seleciona a si mesmo",
            sel.mode == "selected" and sel.test_files == ("tests/test_prod.py",),
        )
        with patch(
            "henke.test_impact._discover",
            return_value=(("pyproject.toml",), frozenset()),
        ):
            sel = select_tests(repo, "BASE", direct)
        expect("W7-4b: config/lock alterado força full", sel.mode == "full")
        with patch(
            "henke.test_impact._discover",
            return_value=((), frozenset()),
        ):
            sel = select_tests(repo, "BASE", direct)
        expect(
            "W7-4c: no_changes -> selected vazio (nunca full)",
            sel.mode == "selected" and not sel.test_files,
        )

    # --- W7-5: manifesto incremental reusa arquivo intacto em repo externo. ---
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as env_td:
        repo = winpath.resolve_filesystem_path(Path(td))
        env_r = winpath.resolve_filesystem_path(Path(env_td))
        (repo / "p.html").write_text("<html><body>x</body></html>", encoding="utf-8")
        spec = {s.scanner_id: s for s in scanner_specs()}["a11y"]
        with patch.dict(
            os.environ,
            _isolated_env_dict(env_r, state_path=env_r / "state"),
            clear=False,
        ):
            run_incremental_scan(repo, spec, full=True)
            r = run_incremental_scan(repo, spec)
            expect(
                "W7-5: segunda rodada reusa arquivo intacto",
                not r.full_scan and "p.html" in r.reused_files,
                f"reasons={r.reasons}",
            )

    # --- W7-6: 'henke watch' fora de TTY sai 2 (foreground-only). ---
    code, out = run(ROOT / "henke" / "henke_cli.py", "watch", "--repo", ROOT)
    expect("W7-6: watch sem TTY recusa com exit 2", code == 2)

    # --- W7-7: check --staged não grava manifesto nem cache. ---
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as env_td:
        repo = winpath.resolve_filesystem_path(Path(td))
        env_r = winpath.resolve_filesystem_path(Path(env_td))
        child_env = dict(os.environ)
        child_env.update(_isolated_env_dict(env_r))
        child_env.pop("HENKE_STATE_DIR", None)
        subprocess.run(["git", "init"], cwd=str(repo), env=child_env, capture_output=True)
        subprocess.run(["git", "config", "user.email", "c@x"], cwd=str(repo), env=child_env, capture_output=True)
        subprocess.run(["git", "config", "user.name", "c"], cwd=str(repo), env=child_env, capture_output=True)
        (repo / "ok.py").write_text("X=1\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=str(repo), env=child_env, capture_output=True)
        subprocess.run(["git", "commit", "-m", "i"], cwd=str(repo), env=child_env, capture_output=True)
        code, out = run(
            ROOT / "henke" / "henke_cli.py",
            "check",
            "--repo",
            repo,
            "--staged",
            env=child_env,
        )
        henke_dir = repo / ".henke"
        expect(
            "W7-7: staged não cria manifests/cache no worktree",
            not (henke_dir / "scan-manifests").exists()
            and not (henke_dir / "cache").exists(),
            f"exit={code}",
        )

    # --- W7-8: clean dry-run não muta; quarentena registra manifesto. ---
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as env_td:
        repo = winpath.resolve_filesystem_path(Path(td))
        env_r = winpath.resolve_filesystem_path(Path(env_td))
        with patch.dict(os.environ, _isolated_env_dict(env_r), clear=False):
            os.environ.pop("HENKE_STATE_DIR", None)
            cache = repo / "__pycache__"
            cache.mkdir()
            (cache / "x.pyc").write_bytes(b"0")
            plan = henke_clean.plan_clean(repo)
            expect(
                "W7-8a: dry-run lista __pycache__ sem mutar",
                any(c.kind == "repo-cache" for c in plan) and cache.is_dir(),
            )
            batch = henke_clean.quarantine(repo, plan)
            expect(
                "W7-8b: quarentena move candidato com manifesto",
                not cache.is_dir() and batch.items and batch.batch_id,
            )

    # --- W7-9: sentinel de sessão com heartbeat e GC seguro (isolado de HENKE_STATE_DIR externo). ---
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as env_td:
        ws = winpath.resolve_filesystem_path(Path(td))
        env_r = winpath.resolve_filesystem_path(Path(env_td))
        iso = _isolated_env_dict(env_r)
        iso["HENKE_WORKSPACE"] = str(ws)
        with patch.dict(os.environ, iso, clear=False):
            os.environ.pop("HENKE_STATE_DIR", None)
            s = henke_session.start_session("canary", ws, "run-x")
            expect(
                "W7-9a: sentinel criado com schema/PID diagnóstico",
                s.session_id
                and (ws / ".henke" / "sessions" / f"{s.session_id}.sentinel.json").is_file(),
            )
            before = s.heartbeat_expires_at
            time.sleep(0.02)
            henke_session.heartbeat(s.session_id)
            after = henke_session.load_session(s.session_id).heartbeat_expires_at
            henke_session.end_session(s.session_id)
            closed = henke_session.load_session(s.session_id).state == "closed"
            expect(
                "W7-9b: heartbeat renova heartbeat_expires_at e end fecha",
                after > before and closed,
            )

    # --- W7-10: ephemeral workspace com TTL e cleanup idempotente. ---
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as env_td:
        ws_root = winpath.resolve_filesystem_path(Path(td))
        env_r = winpath.resolve_filesystem_path(Path(env_td))
        with patch.dict(os.environ, _isolated_env_dict(env_r), clear=False):
            os.environ.pop("HENKE_STATE_DIR", None)
            cfg = ephemeral.EphemeralConfig(ttl_seconds=3600)
            with ephemeral.ephemeral_workspace(cfg, repo_root=ws_root) as ws:
                marker = ws.path / ".henke-ephemeral.json"
                expect("W7-10a: workspace criado com marker", marker.is_file())
                path = ws.path
            expect("W7-10b: cleanup idempotente remove workspace", not path.exists())

    # --- W7-11: RC-10 — bench_wave7 --strict bilateral (aprova reuso UI real sem
    # fazer pop de HENKE_STATE_DIR; reprova timeout 124 e reused == 0). ---
    with tempfile.TemporaryDirectory() as env_td:
        env_r = winpath.resolve_filesystem_path(Path(env_td))
        ext_state = env_r / "caller_state"
        ext_state.mkdir(parents=True, exist_ok=True)
        with patch.dict(os.environ, _isolated_env_dict(env_r, state_path=ext_state), clear=False):
            man_real = bench_wave7.bench_manifest(ROOT)
            state_preserved = os.environ.get("HENKE_STATE_DIR") == str(ext_state)

            def _run_bw7(gates_r, manifest_r, tia_r):
                out_buf, err_buf = io.StringIO(), io.StringIO()
                with patch.object(sys, "argv", ["bench_wave7", "--strict"]), \
                     patch.object(bench_wave7, "bench_gates", return_value=gates_r), \
                     patch.object(bench_wave7, "bench_manifest", return_value=manifest_r), \
                     patch.object(bench_wave7, "bench_tia", return_value=tia_r), \
                     contextlib.redirect_stdout(out_buf), \
                     contextlib.redirect_stderr(err_buf):
                    return bench_wave7.main()

            rc_ok = _run_bw7(
                {"verdicts_equal": True, "gate_errors": [], "parallel4_ms": 80, "sequential_ms": 100},
                man_real,
                {"nodes": 10, "unresolved": 0},
            )
            expect(
                "W7-11a: bench_wave7 aprova fixture UI com reuso real preservando HENKE_STATE_DIR",
                man_real["exit_codes"] == [0, 0]
                and man_real["reused"] > 0
                and state_preserved
                and rc_ok == 0,
                f"manifest={man_real} preserved={state_preserved} rc={rc_ok}",
            )

            seq_to = [SimpleNamespace(name="hazard_scan", exit_code=TIMEOUT_RETURNCODE, output_error=False)]
            par_to = [SimpleNamespace(name="hazard_scan", exit_code=TIMEOUT_RETURNCODE, output_error=False)]
            with patch("henke.gate_parallel.run_gates_parallel", side_effect=[seq_to, par_to]):
                gates_to = bench_wave7.bench_gates(ROOT)
            rc_timeout = _run_bw7(
                gates_to,
                man_real,
                {"nodes": 10, "unresolved": 0},
            )
            rc_zero_reuse = _run_bw7(
                {"verdicts_equal": True, "gate_errors": [], "parallel4_ms": 80, "sequential_ms": 100},
                {"exit_codes": [0, 0], "reused": 0, "scanned_again": 0, "full_ms": 10, "incremental_ms": 10},
                {"nodes": 10, "unresolved": 0},
            )
            rc_na_manifest = _run_bw7(
                {"verdicts_equal": True, "gate_errors": [], "parallel4_ms": 80, "sequential_ms": 100},
                {"exit_codes": [3, 3], "reused": 0, "scanned_again": 0, "full_ms": 10, "incremental_ms": 10},
                {"nodes": 10, "unresolved": 0},
            )
            expect(
                "W7-11b: bench_wave7 --strict reprova timeout 124, reused==0 e exit_codes=[3,3]",
                "hazard_scan" in gates_to["gate_errors"]
                and rc_timeout == 1
                and rc_zero_reuse == 1
                and rc_na_manifest == 1,
                f"to_errs={gates_to['gate_errors']} rc_to={rc_timeout} rc_zr={rc_zero_reuse} rc_na={rc_na_manifest}",
            )

    print(f"\n{passed}/{total} canários Wave 7 aprovados")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
