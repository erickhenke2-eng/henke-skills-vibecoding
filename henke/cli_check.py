"""cli_check.py — `henke check`/`gate`: bateria de portões com cache, manifesto e agregação."""
from __future__ import annotations

import ast
from collections import Counter
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from henke.cli_kernel import (
    GATE_MAP,
    SCRIPTS_DIR,
    SUITE_ROOT,
)
from henke.gate_cache import (
    clear_cache,
    compute_cache_key,
    enforce_ram_limit,
    get_cached_gate,
    store_cached_gate,
)
from henke.process_runner import run_process
from henke.process_supervisor import TIMEOUT_RETURNCODE
from henke.winpath import resolve_filesystem_path


def _cmd_gate(gate_name: str, extra_args: list[str], repo_root: Path = Path(".")) -> int:
    repo_root = resolve_filesystem_path(repo_root)
    if extra_args and extra_args[0] == "--":
        extra_args = extra_args[1:]
    script_path = GATE_MAP.get(gate_name)
    if not script_path or not script_path.is_file():
        print(
            f"ERRO: portão desconhecido '{gate_name}'. Disponíveis: {', '.join(sorted(GATE_MAP))}",
            file=sys.stderr,
        )
        return 2

    no_cache = gate_name == "bootstrap"
    args: list[str] = []
    for a in extra_args:
        if a == "--no-cache":
            no_cache = True
        elif a == "--clear-cache":
            clear_cache(repo_root)
            no_cache = True
            print("[OK] Cache de portões limpo — executando portão.")
        else:
            args.append(a)

    if not args and gate_name in ("hazard", "a11y", "assertless", "ui-craft", "bootstrap"):
        if gate_name == "assertless" and (repo_root / "tests").is_dir():
            args = [str(repo_root / "tests")]
        elif gate_name == "bootstrap":
            args = ["--repo", str(repo_root)]
        else:
            args = [str(repo_root)]

    cache_key: str | None = None
    if not no_cache:
        cache_key = compute_cache_key(gate_name, script_path, args, repo_root)
        cached = get_cached_gate(cache_key, repo_root=repo_root)
        if cached is not None:
            code = cached.get("exit_code", cached.get("returncode", 0))
            if code in (0, 1):
                print(f"[CACHE HIT] {gate_name} (exit {code})")
                if cached.get("stdout"):
                    sys.stdout.write(cached["stdout"])
                    if not cached["stdout"].endswith("\n"):
                        sys.stdout.write("\n")
                if cached.get("stderr"):
                    sys.stderr.write(cached["stderr"])
                    if not cached["stderr"].endswith("\n"):
                        sys.stderr.write("\n")
                return code

    res = run_process([sys.executable, "-Es", str(script_path), *args], cwd=str(repo_root), timeout_sec=120.0)
    out_text = res.stdout or ""
    err_text = res.stderr or ""
    if out_text:
        sys.stdout.write(out_text)
    if err_text:
        sys.stderr.write(err_text)

    if (
        cache_key is not None
        and res.returncode in (0, 1)
        and not res.timed_out
        and not getattr(res, "capture_incomplete", False)
    ):
        store_cached_gate(
            cache_key,
            {
                "gate": gate_name,
                "exit_code": res.returncode,
                "returncode": res.returncode,
                "stdout": out_text,
                "stderr": err_text,
                "passed": res.returncode == 0,
            },
            repo_root=repo_root,
        )
    enforce_ram_limit(500.0, repo_root=repo_root)
    return TIMEOUT_RETURNCODE if res.timed_out else res.returncode


def _format_manifest_output(scanner_id: str, res, repo_root: Path) -> str:
    lines = []
    for f in res.findings:
        loc = f.get("location", "?")
        scope = f.get("scope", "")
        lines.append(f"{f.get('rule','?'):<26} {loc}  [{scope}]  {f.get('message','')}")
    for r in res.reasons:
        lines.append(f"note: {r}")
    if scanner_id == "hazard":
        stored_supps = getattr(res, "suppressions", None)
        if stored_supps is not None:
            for rule, path, ln, motivo in stored_supps:
                lines.append(f"SUPPRESSED {rule} {path}:{ln} — {motivo}")
        else:
            try:
                import henke.metricas.hazard_scan as _hz
                supp_log: list = []
                for rel in list(res.scanned_files) + list(res.reused_files):
                    p = Path(repo_root) / rel
                    try:
                        raw = p.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        continue
                    _hz._extract_suppressions(raw, rel, p.suffix, supp_log)
                for rule, path, ln, motivo in supp_log:
                    lines.append(f"SUPPRESSED {rule} {path}:{ln} — {motivo}")
            except Exception as exc:
                lines.append(f"note: suppression_scan_error:{type(exc).__name__}")
    lines.append(
        f"{len(res.scanned_files)} file(s) scanned this round, "
        f"{len(res.reused_files)} reused, {len(res.findings)} finding(s)"
    )
    return "\n".join(lines)


def _mirror_event(repo_root: Path, kind: str, payload: dict) -> None:
    """P1-03: espelha veredito no event store v2 — SOMENTE se o state dir já
    existe. `henke check` em repo sem `.henke/` (ANALISAR) não pode criar
    arquivos; com HENKE_STATE_DIR/--state-dir o espelho vai p/ fora do repo."""
    try:
        from henke.state_paths import state_dir
        sdir = state_dir(repo_root)
        if not sdir.is_dir():
            if not os.environ.get("HENKE_STATE_DIR"):
                return
            sdir.mkdir(parents=True, exist_ok=True)
        from henke.event_store import append_event
        append_event(repo_root, kind, payload)
    except Exception as exc:
        print(f"AVISO: event_store mirror falhou: {exc}", file=sys.stderr)


def _resolve_spec_anchor(repo_root: Path, spec_path: str) -> tuple[str | None, str | None]:
    """Âncora de aprovação da spec: (spec_sha256, head_start) da run mais
    recente que declarou ESTE spec_path — sidecar local (fora do repo) é a
    fonte preferida, o run file é mutável. Quando invocado de forma avulsa
    (`henke check --spec <spec.md>` sem run ativa), calcula o hash canônico
    da spec em disco e usa gate-baseline.json ou HEAD para que o diff de
    escopo execute."""
    try:
        spec_abs = Path(spec_path)
        if not spec_abs.is_absolute():
            spec_abs = repo_root / spec_abs
        spec_abs = spec_abs.resolve()
    except OSError:
        return None, None

    def _matches_spec(sp: object) -> bool:
        if not sp or not isinstance(sp, str):
            return False
        try:
            sp_abs = Path(sp)
            if not sp_abs.is_absolute():
                sp_abs = repo_root / sp_abs
            return sp_abs.resolve() == spec_abs
        except OSError:
            return False

    from henke.state_paths import state_dir
    run_dirs = []
    for d in (state_dir(repo_root) / "runs", repo_root / ".henke" / "runs"):
        try:
            dr = d.resolve()
        except OSError:
            continue
        if dr not in run_dirs and dr.is_dir():
            run_dirs.append(dr)
    candidates: list[Path] = []
    for rd in run_dirs:
        try:
            candidates.extend(
                p for p in rd.glob("*.json")
                if not p.name.endswith((".envelope.json", ".goldfish.json"))
            )
        except OSError:
            continue
    candidates.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True)
    for rp in candidates:
        data: dict = {}
        try:
            raw = json.loads(rp.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = raw
        except (OSError, ValueError):
            pass
        sc: dict | None = None
        try:
            from henke.run_state import load_anchor_sidecar
            sc = load_anchor_sidecar(
                rp.stem, repo_root=repo_root, state_root=state_dir(repo_root)
            )
        except Exception:
            sc = None
        sc_fields = sc.get("fields") if isinstance(sc, dict) and isinstance(sc.get("fields"), dict) else {}
        sp = (sc.get("spec_path") if isinstance(sc, dict) else None) or sc_fields.get("spec_path") or data.get("spec_path")
        if not _matches_spec(sp):
            continue
        spec_sha = (sc.get("spec_sha256") if isinstance(sc, dict) else None) or data.get("spec_sha256") or None
        head_start = (sc.get("head_start") if isinstance(sc, dict) else None) or data.get("head_start") or None
        return spec_sha, head_start

    # Defesa contra deleção do run file: inspeciona sidecars locais fora do repo.
    try:
        from henke.rs_custody import _anchor_prefix_candidates
        from henke.rs_io import _config_dir
        from henke.run_state import load_anchor_sidecar
        # F-03/§2.4: a custódia é validada contra o repo AUDITADO (não o CWD).
        anchors_d = _config_dir(repo_root) / "anchors"
        if anchors_d.is_dir():
            sdir = state_dir(repo_root)
            sidecars: list[tuple[str, Path]] = []
            seen_paths: set[Path] = set()
            for tag in _anchor_prefix_candidates(repo_root, sdir):
                for ap in anchors_d.glob(f"{tag}-*.json"):
                    if ap not in seen_paths:
                        seen_paths.add(ap)
                        sidecars.append((tag, ap))
            sidecars.sort(
                key=lambda item: item[1].stat().st_mtime if item[1].exists() else 0.0,
                reverse=True,
            )
            for tag, ap in sidecars:
                run_id = ap.stem[len(tag) + 1:]
                sc = load_anchor_sidecar(run_id, repo_root=repo_root, state_root=sdir)
                if not isinstance(sc, dict):
                    continue
                sc_fields = sc.get("fields") if isinstance(sc.get("fields"), dict) else {}
                sp = sc.get("spec_path") or sc_fields.get("spec_path")
                if _matches_spec(sp):
                    return sc.get("spec_sha256") or None, sc.get("head_start") or None
    except Exception:
        pass

    # Sem run ativa para esta spec: modo standalone (`henke check --spec`)
    fallback_sha: str | None = None
    if spec_abs.is_file():
        try:
            try:
                from henke.spec_drift import compute_spec_hash
            except ImportError:
                from spec_drift import compute_spec_hash  # type: ignore[no-redef]
            fallback_sha = compute_spec_hash(spec_abs)
        except Exception:
            pass
    fallback_head: str | None = None
    has_valid_baseline = False
    bp = repo_root / ".henke" / "gate-baseline.json"
    if bp.is_file():
        try:
            bdata = json.loads(bp.read_text(encoding="utf-8"))
            if isinstance(bdata, dict) and (bdata.get("head_commit") or bdata.get("head")):
                has_valid_baseline = True
        except (OSError, ValueError):
            pass
    if not has_valid_baseline and (repo_root / ".git").exists():
        fallback_head = "HEAD"
    return fallback_sha, fallback_head


def _drop_repo_syspath(repo_root: Path) -> None:
    """PT-6: PYTHONPATH/sys.path apontando para dentro do repo auditado fazia
    `import henke.metricas.*` no PROCESSO PAI carregar código hostil
    (sitecustomize/meta-path finder) antes de qualquer sandbox. Remove toda
    entrada que resolve dentro do alvo, preservando a raiz instalada da própria
    suíte quando o Henke audita o próprio repositório Henke."""
    try:
        rr = resolve_filesystem_path(repo_root)
        pkg_root = resolve_filesystem_path(SCRIPTS_DIR.parent)
    except OSError:
        return
    kept = []
    for entry in sys.path:
        if not entry:
            continue
        try:
            resolved = resolve_filesystem_path(Path(entry))
        except OSError:
            continue
        if resolved == pkg_root:
            kept.append(entry)
            continue
        if resolved == rr or rr in resolved.parents:
            continue
        kept.append(entry)
    sys.path[:] = kept


def _command_tokens(command: str) -> list[str]:
    """Tokens do comando gravados no `exec_log.jsonl` (verbatim, sem display)."""
    try:
        tokens = shlex.split(str(command))
    except ValueError:
        tokens = []
    return tokens or [str(command)]


def _write_check_evidence(ev_root: Path, gate: str, data: bytes) -> Path:
    """Grava a evidência do portão sem seguir reparse (F-02 / §2.12).

    Nome exclusivo (equivalente ao `tempfile.NamedTemporaryFile` antigo) e
    escrita pelo handle: `O_NOFOLLOW` no POSIX, verificação de reparse no
    HANDLE no Windows. Um destino reparse é recusado ANTES de escrever —
    a validação tardia do `record_gate` não impediria o overwrite externo.
    """
    from henke.winpath import write_bytes_confined

    safe_gate = "".join(
        c if c.isalnum() or c in ("-", "_", ".") else "_" for c in str(gate)
    ).strip("._") or "gate"
    for _ in range(64):
        candidate = ev_root / (
            f"{safe_gate}.{os.getpid()}.{time.monotonic_ns()}.check.out"
        )
        try:
            return write_bytes_confined(candidate, data, exclusive=True)
        except FileExistsError:
            continue
    raise ValueError(
        f"não foi possível criar arquivo de evidência exclusivo em {ev_root}"
    )


def _record_check_evidence(
    repo_root: Path,
    run_path: Path,
    results: list[dict],
    *,
    pre_check_snap: str | None = None,
) -> None:
    """Grava stdout/stderr/exit de cada portão executado e registra a tríade.

    E2 §2.14.2: `henke check` é quem EXECUTOU o portão, então é quem produz o
    vínculo de execução — a linha canônica do `exec_log.jsonl` nasce aqui
    (escritor canônico), nunca dentro de `record_gate` (seria prova circular).
    A linha carrega os cinco campos (`run_id`, `gate`, `command`, `exit_code`,
    `stdout_sha256`) e `record_gate` os confere; divergência/ausência →
    `GATE-EXEC-UNLINKED` (fail-closed, nunca verde).
    """
    from henke.cli_exec import ExecLogError, append_exec_log_entry
    from henke.rs_mutations import record_gate as internal_record_gate
    from henke.run_state import stamp_verified_snapshot
    from henke.winpath import ensure_confined_dir

    _validate_check_run_path(repo_root, run_path)
    run_res = resolve_filesystem_path(run_path)
    run_id = run_res.stem
    state_root = run_res.parent.parent
    # `record_gate` resolve o log a partir do caminho CRU da run — mesma raiz.
    exec_root = Path(run_path).parent.parent
    ledger_path = exec_root / "LEDGER.json"
    target_snap = _validate_check_snapshot(repo_root, ledger_path, pre_check_snap=pre_check_snap)
    ev_root = state_root / "evidence" / run_id
    for directory in (ev_root.parent, ev_root):
        # F-02 (§2.12.1): valida o diretório de evidência ANTES do `mkdir`.
        # Symlink/junction/reparse ou diretório ilegível é recusado SEM
        # criar nada — `mkdir` antes da checagem já criava o caminho hostil.
        ensure_confined_dir(directory)
        if resolve_filesystem_path(directory) != directory:
            raise ValueError(f"diretório de evidência fora do confinamento: {directory}")
    stamp_verified_snapshot(run_res, repo_root, target_snap)
    for item in results:
        gate = item["gate"]
        command = item["command"]
        stdout_text = item["raw_stdout"]
        stderr_text = item["raw_stderr"]
        payload = (
            f"command: {command}\n"
            f"exit_code: {int(item.get('exit_code', 2))}\n"
            f"cached: {bool(item.get('cached'))}\n"
            "--- stdout ---\n" + stdout_text +
            ("\n" if stdout_text and not stdout_text.endswith("\n") else "") +
            "--- stderr ---\n" + stderr_text +
            ("\n" if stderr_text and not stderr_text.endswith("\n") else "")
        )
        # Evidência = BYTES: o hash confere com `stdout_sha256` da linha
        # canônica (e com `evidence_sha256` calculado por `record_gate`).
        evidence_bytes = payload.encode("utf-8")
        evidence_sha = hashlib.sha256(evidence_bytes).hexdigest()
        # F-02 (§2.12.2): escrita confinada — nome exclusivo + handle, sem
        # seguir reparse. Um destino reparse é recusado ANTES de escrever.
        evidence = _write_check_evidence(ev_root, gate, evidence_bytes)
        try:
            seq, _entry_hash, _entry = append_exec_log_entry(
                repo_root,
                cmd=command,
                cmd_tokens=_command_tokens(command),
                argv_resolvido=_command_tokens(command),
                exit_code=int(item.get("exit_code", 2)),
                stdout_sha256=evidence_sha,
                run_id=run_id,
                gate=gate,
                exec_log_path=exec_root / "exec_log.jsonl",
                ledger_path=ledger_path,
            )
        except ExecLogError as exc:
            # Sem vínculo o portão NÃO vira verde: `henke check` falha com
            # diagnóstico explícito (exit 2) em vez de atestar sem prova.
            raise ValueError(f"EXEC-LOG-UNLINKED: {exc}") from exc
        _waiver = item.get("waiver_evidence")
        internal_record_gate(
            run_res,
            gate,
            int(item.get("exit_code", 2)),
            f"henke check --record-run;cached={bool(item.get('cached'))}",
            command=command,
            evidence_file=evidence,
            manual=False,
            exec_log_seq=seq,
            waiver_evidence=_waiver if isinstance(_waiver, dict) and _waiver else None,
        )
    try:
        _anchor_check_snapshot(repo_root, run_res, ledger_path, pre_check_snap=target_snap)
    except ValueError:
        stamp_verified_snapshot(run_res, repo_root, target_snap)
        raise


def _latest_ledger_test_snapshot(ledger_path: Path) -> str | None:
    if not ledger_path.is_file():
        return None
    try:
        entries = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(entries, list):
        return None
    for entry in reversed(entries):
        if not isinstance(entry, dict):
            continue
        snap = entry.get("code_snapshot_sha256")
        if entry.get("exit") == 0 and int(entry.get("testes_descobertos") or 0) > 0 and isinstance(snap, str) and len(snap) == 64:
            return snap
    return None


def _capture_record_snapshot(repo_root: Path) -> str:
    from henke.rs_git import compute_repo_code_snapshot

    snap = compute_repo_code_snapshot(repo_root)
    if snap is None:
        raise ValueError("TOCTOU-REPO-DRIFT: falha ao calcular snapshot do repositório em --record-run")
    return snap


def _capture_record_snapshot_if_needed(repo_root: Path, record_run_path: Path | None) -> str | None:
    if record_run_path is None:
        return None
    return _capture_record_snapshot(repo_root)


def _validate_check_snapshot(
    repo_root: Path,
    ledger_path: Path,
    pre_check_snap: str | None = None,
) -> str:
    current = _capture_record_snapshot(repo_root)
    if pre_check_snap is not None and pre_check_snap != current:
        raise ValueError(
            f"TOCTOU-REPO-DRIFT: código/testes alterados durante --record-run "
            f"(antes={pre_check_snap[:12]}, depois={current[:12]})"
        )
    ledger_snap = _latest_ledger_test_snapshot(ledger_path)
    if ledger_snap is not None and ledger_snap != current:
        raise ValueError(
            f"TOCTOU-REPO-DRIFT: snapshot atual ({current[:12]}) diverge do último teste verde no LEDGER.json ({ledger_snap[:12]})"
        )
    return current


def _anchor_check_snapshot(
    repo_root: Path,
    run_res: Path,
    ledger_path: Path,
    pre_check_snap: str | None = None,
) -> None:
    from henke.run_state import stamp_verified_snapshot

    current = _validate_check_snapshot(repo_root, ledger_path, pre_check_snap=pre_check_snap)
    stamp_verified_snapshot(run_res, repo_root, current)


def _validate_check_run_path(repo_root: Path, run_path: Path) -> None:
    from henke.state_paths import state_dir
    from henke.winpath import is_reparse_path

    raw_repo = Path(repo_root)
    raw_state = state_dir(raw_repo)
    if any(is_reparse_path(path) for path in (raw_repo, raw_state, run_path.parent, run_path)):
        raise ValueError("run inexistente ou fora do layout seguro de estado")
    repo_res = resolve_filesystem_path(raw_repo)
    state_root = resolve_filesystem_path(state_dir(repo_res))
    if os.environ.get("HENKE_MODE", "").strip().upper() == "ANALISAR" and (
        state_root == repo_res or repo_res in state_root.parents
    ):
        raise ValueError("modo ANALISAR não pode gravar evidência dentro do repo auditado")
    run_abs = resolve_filesystem_path(Path(os.path.abspath(run_path)))
    if (run_abs.parent != state_root / "runs" or not run_abs.is_file()
            or resolve_filesystem_path(run_path.resolve()) != run_abs):
        raise ValueError("run inexistente ou fora do layout seguro de runs")


def _load_bootstrap_index_files(
    repo: Path, snapshot: Path, tree: str, paths: tuple[str, ...], env: dict,
) -> None:
    """Use bytes e tipos da árvore Git para os arquivos que regem o bootstrap."""
    entries = subprocess.run(
        ["git", "ls-tree", "-rz", "--full-tree", tree, "--", *paths],
        cwd=repo, env=env, capture_output=True, check=True, timeout=30,
    )
    for entry in entries.stdout.split(b"\0"):
        if not entry:
            continue
        metadata, relative = entry.decode("utf-8").split("\t", 1)
        if relative not in paths:
            continue
        mode, kind, object_id = metadata.split()
        if kind != "blob" or mode not in {"100644", "100755"}:
            raise ValueError(f"arquivo regular exigido no índice: {relative}")
        blob = subprocess.run(
            ["git", "cat-file", "blob", object_id],
            cwd=repo, env=env, capture_output=True, check=True, timeout=30,
        )
        (snapshot / relative).write_bytes(blob.stdout)


def _prepare_staged_hazard_manifest(
    repo: Path, snapshot: Path, tree: str, env: dict,
) -> Path | None:
    """Materialize fixture exemptions only from a regular blob in our index.

    The ZIP extractor may turn a Git symlink entry into a regular Windows
    file, so filesystem metadata after extraction cannot establish trust.
    External repositories never supply exemptions to this suite's scanner.
    """
    relative = "evals/hazard_fixtures_manifest.json"
    try:
        if repo.resolve() != SUITE_ROOT.resolve():
            return None
        listed = subprocess.run(
            ["git", "ls-tree", "-rz", "--full-tree", tree, "--", relative],
            cwd=repo, env=env, capture_output=True, timeout=30,
        )
        if listed.returncode != 0:
            return None
        entries: list[tuple[str, str, str]] = []
        for raw in listed.stdout.split(b"\0"):
            if not raw:
                continue
            metadata, path = raw.decode("utf-8").split("\t", 1)
            mode, kind, object_id = metadata.split()
            if path == relative:
                entries.append((mode, kind, object_id))
        if len(entries) != 1:
            return None
        mode, kind, object_id = entries[0]
        if kind != "blob" or mode not in {"100644", "100755"}:
            return None

        parent = snapshot / "evals"
        snapshot_root = snapshot.resolve()
        if (not parent.is_dir() or parent.is_symlink()
                or not parent.resolve().is_relative_to(snapshot_root)):
            return None
        manifest = parent / "hazard_fixtures_manifest.json"
        if manifest.is_symlink():
            manifest.unlink()
        elif manifest.exists() and not manifest.is_file():
            return None
        blob = subprocess.run(
            ["git", "cat-file", "blob", object_id],
            cwd=repo, env=env, capture_output=True, check=True, timeout=30,
        )
        manifest.write_bytes(blob.stdout)
        if (manifest.is_symlink()
                or not manifest.resolve().is_relative_to(snapshot_root)):
            return None
        return manifest
    except (OSError, RuntimeError, UnicodeDecodeError, ValueError,
            subprocess.SubprocessError):
        # No exemption is safer than trusting an unreadable or ambiguous entry.
        return None


_STAGED_DEBT_SCANNERS = frozenset({
    "hazard_scan", "assertless_scan", "a11y_scan", "ui_craft_scan",
})
_DIFF_HUNK_FULL_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_DIFF_HUNK_NEW_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def _staged_symlink_paths(repo_root: Path, tree: str, git_env: dict[str, str]) -> set[str]:
    """Coleta caminhos modo 120000 (symlink) do tree Git antes da extracao ZIP."""
    sym_paths: set[str] = set()
    lt_modes = subprocess.run(
        ["git", "ls-tree", "-rz", tree],
        cwd=str(repo_root), capture_output=True, env=git_env,
    )
    if lt_modes.returncode == 0:
        for entry in lt_modes.stdout.split(b"\0"):
            if not entry or b"\t" not in entry:
                continue
            meta, path_b = entry.split(b"\t", 1)
            if meta.startswith(b"120000 "):
                sym_paths.add(path_b.decode("utf-8", errors="replace").replace("\\", "/"))
    return sym_paths


def _check_staged_sensitive_paths(
    listed_paths: set[str],
    extract_dir: Path,
    *,
    symlink_paths: set[str] | None = None,
) -> list[tuple[str, str, str, str]]:
    """Detecta arquivos secretos em todo o índice staged sem depender de `.git` em extract_dir."""
    from henke.metricas.hazard_scan import (
        SAFE_ENV_TEMPLATE_NAMES,
        _is_untrusted_env_link,
        is_safe_env_template,
    )

    hits: list[tuple[str, str, str, str]] = []
    for rel in sorted(listed_paths):
        rel_clean = rel.strip().strip('"').replace("\\", "/")
        while rel_clean.startswith("./"):
            rel_clean = rel_clean[2:]
        if not rel_clean:
            continue
        raw_path = extract_dir / rel_clean
        name = raw_path.name.lower()
        is_sym = (symlink_paths is not None and rel_clean in symlink_paths) or _is_untrusted_env_link(
            raw_path, root=extract_dir
        )
        if not is_sym and name in SAFE_ENV_TEMPLATE_NAMES and is_safe_env_template(raw_path, root=extract_dir):
            continue
        if (
            name.startswith(".env") or name.endswith(".env")
            or name in ("id_rsa", "id_ed25519", "id_dsa", "id_ecdsa", "credentials.json")
            or name.startswith(("id_rsa", "id_ed25519", "id_dsa", "id_ecdsa"))
            or name.endswith((".pem", ".key", ".p12", ".pfx", ".kubeconfig", ".env"))
            or fnmatch.fnmatch(name, "*service*account*.json")
        ):
            hits.append((
                "ENV-COMMITTED",
                rel_clean,
                "git-index",
                f"sensitive file '{rel_clean}' is tracked by git",
            ))
    return hits


def _materialize_staged_delta(
    repo_root: Path,
    extract_dir: Path,
    temp_root: Path,
    index_env: dict[str, str],
    git_env: dict[str, str],
) -> tuple[Path, dict[str, str], bool]:
    """Extrai apenas arquivos staged alterados/adicionados + metadata de exclude e status."""
    staged_only = temp_root / "staged_only"
    staged_only.mkdir(parents=True, exist_ok=True)
    ns_res = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "diff", "--cached",
         "--no-renames", "--diff-filter=ACMRTUXB", "--name-status", "-z"],
        cwd=str(repo_root), capture_output=True, env=index_env,
    )
    if ns_res.returncode != 0:
        raise RuntimeError("falha ao consultar git diff --cached --name-status")
    tokens = ns_res.stdout.decode("utf-8").split("\0")
    statuses: dict[str, str] = {}
    i = 0
    while i + 1 < len(tokens):
        code = tokens[i].strip()
        rel = tokens[i + 1].replace("\\", "/")
        while rel.startswith("./"):
            rel = rel[2:]
        i += 2
        if code and rel:
            statuses[rel] = code[0]
            src = extract_dir / rel
            if src.is_file() and not src.is_symlink():
                dst = staged_only / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
    excludes_src = extract_dir / ".henke" / "scan-excludes"
    if excludes_src.is_file() and not excludes_src.is_symlink():
        excl_dst = staged_only / ".henke" / "scan-excludes"
        excl_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(excludes_src, excl_dst)
    has_head = subprocess.run(
        ["git", "rev-parse", "--verify", "-q", "HEAD"],
        cwd=str(repo_root), capture_output=True, env=git_env,
    ).returncode == 0
    return staged_only, statuses, has_head


def _split_finding_location(raw_loc: str, root_dir: Path) -> tuple[str | None, int | None]:
    """Normaliza localização '<caminho>[:linha]' para (rel_posix, linha_1_based)."""
    text = str(raw_loc or "").strip()
    lineno: int | None = None
    if ":" in text:
        head, tail = text.rsplit(":", 1)
        if tail.isdigit():
            lineno = int(tail)
            text = head
    cand = Path(text)
    root_res = root_dir.resolve()
    try:
        resolved = cand.resolve() if cand.is_absolute() else (root_res / cand).resolve()
        rel = resolved.relative_to(root_res).as_posix()
        return rel, lineno
    except (OSError, ValueError):
        return None, lineno


def _read_code_line(root_dir: Path, rel_path: str, lineno: int | None) -> str:
    if lineno is None or lineno <= 0:
        return ""
    try:
        lines = (root_dir / rel_path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return lines[lineno - 1].strip() if lineno <= len(lines) else ""


def _normalize_finding_detail(raw_detail: object, root_dir: Path) -> str:
    text = str(raw_detail or "").strip()
    if not text:
        return ""
    for prefix in {str(root_dir), str(root_dir.resolve())}:
        for variant in (prefix, prefix.replace("\\", "/")):
            if variant:
                text = text.replace(variant, "<ROOT>")
    return text


def _parse_scanner_findings(
    gate_name: str,
    script_path: Path,
    scan_root: Path,
    base_args: list[str],
    child_env: dict[str, str],
    timeout_sec: float,
) -> tuple[int, list[tuple[str, str, int | None, str, str]] | None]:
    """Executa scanner em root alvo e devolve (exit_code, [(rel, rule, lineno, line_strip, detail)])."""
    cmd_args = [str(scan_root)]
    for tok in base_args[1:]:
        cmd_args.append(tok)
    use_json = gate_name in ("hazard_scan", "a11y_scan", "ui_craft_scan")
    if use_json and "--json" not in cmd_args:
        cmd_args.append("--json")
    proc = run_process(
        [sys.executable, "-Es", str(script_path), *cmd_args],
        cwd=scan_root, timeout_sec=timeout_sec, env=child_env,
    )
    if proc.timed_out or proc.returncode not in (0, 1, 3):
        return proc.returncode, None
    if proc.returncode == 0 or proc.returncode == 3:
        return proc.returncode, []
    records: list[tuple[str, str, int | None, str, str]] = []
    if use_json:
        try:
            data = json.loads(proc.stdout or "{}")
        except ValueError:
            return proc.returncode, None
        raw_findings = data.get("findings")
        if not isinstance(raw_findings, list) or not raw_findings:
            return proc.returncode, None
        for entry in raw_findings:
            if not isinstance(entry, dict):
                return proc.returncode, None
            rule = str(entry.get("rule") or "")
            rel, lineno = _split_finding_location(str(entry.get("location") or ""), scan_root)
            if not rel or not rule:
                return proc.returncode, None
            detail = _normalize_finding_detail(entry.get("message"), scan_root)
            records.append((rel, rule, lineno, _read_code_line(scan_root, rel, lineno), detail))
        return proc.returncode, records
    for line in (proc.stdout or "").splitlines():
        stripped = line.rstrip()
        m4 = re.match(r"^(\S+)\s+(.+?:\d+)\s{2,}(.+?)\s{2,}(.+)$", stripped)
        if m4:
            verdict, raw_loc = m4.group(1), m4.group(2)
            detail = _normalize_finding_detail(f"{m4.group(3).strip()} | {m4.group(4).strip()}", scan_root)
        else:
            m3 = re.match(r"^(\S+)\s+(.+?)\s{2,}(.+)$", stripped)
            if not m3:
                continue
            verdict, raw_loc = m3.group(1), m3.group(2)
            detail = _normalize_finding_detail(m3.group(3), scan_root)
        rel, lineno = _split_finding_location(raw_loc, scan_root)
        if not rel:
            return proc.returncode, None
        records.append((rel, verdict, lineno, _read_code_line(scan_root, rel, lineno), detail))
    return (proc.returncode, records) if records else (proc.returncode, None)


def _staged_diff_hunks(
    repo_root: Path, rel_path: str, index_env: dict[str, str],
) -> list[tuple[int, int, int, int]] | None:
    """Lista hunks `(old_start, old_count, new_start, new_count)` em `git diff --cached -U0`."""
    res = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "diff", "--cached", "-U0", "--", rel_path],
        cwd=str(repo_root), capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=index_env,
    )
    if res.returncode != 0:
        return None
    hunks: list[tuple[int, int, int, int]] = []
    for line in res.stdout.splitlines():
        m = _DIFF_HUNK_FULL_RE.match(line)
        if not m:
            continue
        old_s = int(m.group(1))
        old_c = 1 if m.group(2) is None else int(m.group(2))
        new_s = int(m.group(3))
        new_c = 1 if m.group(4) is None else int(m.group(4))
        hunks.append((old_s, old_c, new_s, new_c))
    return hunks


def _staged_added_hunk_lines(repo_root: Path, rel_path: str, index_env: dict[str, str]) -> set[int] | None:
    """Linhas 1-based adicionadas/modificadas no índice contra HEAD para `rel_path`."""
    hunks = _staged_diff_hunks(repo_root, rel_path, index_env)
    if hunks is None:
        return None
    touched: set[int] = set()
    for _old_s, _old_c, new_s, new_c in hunks:
        if new_c > 0:
            touched.update(range(new_s, new_s + new_c))
    return touched


def _map_staged_to_head_line(
    hunks: list[tuple[int, int, int, int]], staged_ln: int,
) -> int | None:
    """Mapeia linha staged para sua linha original em HEAD; retorna None se estiver dentro de hunk."""
    offset = 0
    for _old_s, old_c, new_s, new_c in hunks:
        if new_c == 0:
            if staged_ln <= new_s:
                return staged_ln - offset
            offset -= old_c
            continue
        if staged_ln < new_s:
            return staged_ln - offset
        if staged_ln < new_s + new_c:
            return None
        offset += new_c - old_c
    return staged_ln - offset


def _finding_span(
    scan_root: Path,
    rel_path: str,
    lineno: int,
    gate_name: str,
    ast_cache: dict[str, ast.AST | None],
    lines_cache: dict[str, list[str]],
) -> tuple[int, int]:
    """Calcula extensão sintática `(start, end)` 1-based do achado para detectar edições multilinha."""
    if rel_path not in lines_cache:
        try:
            lines_cache[rel_path] = (scan_root / rel_path).read_text(
                encoding="utf-8", errors="replace",
            ).splitlines()
        except OSError:
            lines_cache[rel_path] = []
    lines = lines_cache[rel_path]
    if not lines or lineno < 1 or lineno > len(lines):
        return (lineno, lineno)
    end_ln = lineno
    if rel_path.lower().endswith(".py"):
        if rel_path not in ast_cache:
            try:
                ast_cache[rel_path] = ast.parse("\n".join(lines), filename=rel_path)
            except SyntaxError:
                ast_cache[rel_path] = None
        tree = ast_cache[rel_path]
        if tree is not None:
            if gate_name == "assertless_scan":
                best: tuple[int, int] | None = None
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        n_end = getattr(node, "end_lineno", node.lineno) or node.lineno
                        if node.lineno <= lineno <= n_end:
                            if best is None or (n_end - node.lineno) < (best[1] - best[0]):
                                best = (node.lineno, n_end)
                if best is not None:
                    return best
            else:
                stmt_types = (
                    ast.Call, ast.Expr, ast.Assign, ast.AnnAssign, ast.AugAssign,
                    ast.Return, ast.Raise, ast.Assert, ast.Delete, ast.Import, ast.ImportFrom,
                )
                for node in ast.walk(tree):
                    if isinstance(node, stmt_types):
                        n_start = getattr(node, "lineno", 0) or 0
                        n_end = getattr(node, "end_lineno", n_start) or n_start
                        if n_start == lineno or (isinstance(node, ast.Call) and n_start <= lineno <= n_end):
                            end_ln = max(end_ln, n_end)
                if end_ln > lineno:
                    return (lineno, end_ln)
    depth = 0
    in_quote: str | None = None
    max_idx = min(len(lines), lineno + 120)
    for idx in range(lineno - 1, max_idx):
        ln_txt = lines[idx]
        esc = False
        for ch in ln_txt:
            if esc:
                esc = False
                continue
            if ch == "\\" and in_quote is not None:
                esc = True
                continue
            if in_quote is not None:
                if ch == in_quote:
                    in_quote = None
                continue
            if ch in ("'", '"', "`"):
                in_quote = ch
            elif ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth = max(0, depth - 1)
        end_ln = idx + 1
        if depth == 0 and in_quote is None:
            break
    return (lineno, end_ln)


def _span_touched_by_hunks(
    hunks: list[tuple[int, int, int, int]], span_start: int, span_end: int,
) -> bool:
    for _old_s, _old_c, new_s, new_c in hunks:
        if new_c > 0:
            if not (new_s + new_c - 1 < span_start or new_s > span_end):
                return True
        elif span_start <= new_s < span_end:
            return True
    return False


def _materialize_head_subset(
    repo_root: Path,
    head_dir: Path,
    rel_paths: set[str],
    git_env: dict[str, str],
    use_suite_manifest: bool,
) -> Path | None:
    """Extrai de HEAD apenas os arquivos modificados que apresentaram achados."""
    head_dir.mkdir(parents=True, exist_ok=True)
    for rel in sorted(rel_paths):
        blob = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "cat-file", "blob", f"HEAD:{rel}"],
            cwd=str(repo_root), capture_output=True, env=git_env,
        )
        if blob.returncode != 0:
            return None
        dst = head_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(blob.stdout)
    excl = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "cat-file", "blob", "HEAD:.henke/scan-excludes"],
        cwd=str(repo_root), capture_output=True, env=git_env,
    )
    if excl.returncode == 0:
        excl_dst = head_dir / ".henke" / "scan-excludes"
        excl_dst.parent.mkdir(parents=True, exist_ok=True)
        excl_dst.write_bytes(excl.stdout)
    manifest_path: Path | None = None
    if use_suite_manifest:
        head_tree = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD^{tree}"],
            cwd=str(repo_root), capture_output=True, text=True, env=git_env,
        )
        if head_tree.returncode == 0 and head_tree.stdout.strip():
            (head_dir / "evals").mkdir(parents=True, exist_ok=True)
            manifest_path = _prepare_staged_hazard_manifest(
                repo_root, head_dir, head_tree.stdout.strip(), git_env,
            )
    return manifest_path


def _evaluate_historical_debt(
    repo_root: Path,
    gate_name: str,
    script_path: Path,
    staged_only_root: Path,
    staged_args: list[str],
    staged_statuses: dict[str, str],
    has_head: bool,
    temp_root: Path,
    index_env: dict[str, str],
    git_env: dict[str, str],
    timeout_sec: float,
) -> tuple[str, dict] | None:
    """Verifica se 100% dos achados do scanner vêm inalterados de HEAD (nunca aprova regressões).

    Devolve ``(nota, waiver_evidence)``: a evidência é o que ``rs_verify._exit_ok``
    exige para aceitar o ``exit 3`` da dispensa (um booleano não é prova).
    """
    if not has_head or gate_name not in _STAGED_DEBT_SCANNERS:
        return None
    staged_rc, staged_records = _parse_scanner_findings(
        gate_name, script_path, staged_only_root, staged_args, git_env, timeout_sec,
    )
    if staged_rc != 1 or not staged_records:
        return None
    affected_rels = {rel for rel, _rule, _ln, _txt, _det in staged_records}
    if any(staged_statuses.get(rel) != "M" for rel in affected_rels):
        return None
    hunks_by_rel: dict[str, list[tuple[int, int, int, int]]] = {}
    for rel in affected_rels:
        hunks = _staged_diff_hunks(repo_root, rel, index_env)
        if hunks is None:
            return None
        hunks_by_rel[rel] = hunks

    ast_cache: dict[str, ast.AST | None] = {}
    lines_cache: dict[str, list[str]] = {}
    mapped_staged: list[tuple[str, str, int, str, str]] = []
    for rel, rule, ln, txt, det in staged_records:
        if ln is None:
            return None
        head_ln = _map_staged_to_head_line(hunks_by_rel[rel], ln)
        if head_ln is None:
            return None
        s_start, s_end = _finding_span(staged_only_root, rel, ln, gate_name, ast_cache, lines_cache)
        if _span_touched_by_hunks(hunks_by_rel[rel], s_start, s_end):
            return None
        mapped_staged.append((rel, rule, head_ln, txt, det))

    head_dir = temp_root / f"head_{gate_name}"
    use_suite_manifest = (
        gate_name == "hazard_scan"
        and "--fixtures-manifest" in staged_args
        and repo_root.resolve() == SUITE_ROOT.resolve()
    )
    try:
        head_manifest = _materialize_head_subset(
            repo_root, head_dir, affected_rels, git_env, use_suite_manifest,
        )
    except OSError:
        return None
    if not all((head_dir / rel).is_file() for rel in affected_rels):
        return None

    head_args = [str(head_dir)]
    if gate_name == "hazard_scan":
        head_args.append("--na-on-empty")
        if head_manifest is not None:
            head_args += ["--fixtures-manifest", str(head_manifest)]
    head_rc, head_records = _parse_scanner_findings(
        gate_name, script_path, head_dir, head_args, git_env, timeout_sec,
    )
    if head_records is None or head_rc not in (0, 1, 3):
        return None

    st_exact = Counter(mapped_staged)
    hd_exact = Counter(
        (rel, rule, ln, txt, det)
        for rel, rule, ln, txt, det in head_records
        if ln is not None
    )
    if any(cnt > hd_exact[key] for key, cnt in st_exact.items()):
        return None

    head_res = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "rev-parse", "--verify", "HEAD"],
        cwd=str(repo_root), capture_output=True, text=True, env=git_env,
    )
    head_sha = head_res.stdout.strip() if head_res.returncode == 0 else ""
    if not head_sha:
        return None

    note = (
        f"[HISTORICAL-DEBT] {len(staged_records)} achado(s) pré-existente(s) inalterado(s) "
        "em arquivo(s) modificado(s); 0 novos achados, duplicações ou agravamentos."
    )

    def _serial(records) -> list[dict]:
        return [
            {"path": rel, "rule": rule, "line": ln, "text": txt, "detail": det}
            for rel, rule, ln, txt, det in sorted(records, key=repr)
        ]

    from henke.rs_verify import _canonical_sha256

    findings = _serial(mapped_staged)
    baseline = {"head": head_sha, "records": _serial(head_records)}
    evidence = {
        "gate": gate_name,
        "staged_rc": staged_rc,
        "findings": findings,
        "findings_count": len(findings),
        "findings_sha256": _canonical_sha256(findings),
        "baseline": baseline,
        "baseline_sha256": _canonical_sha256(baseline),
        "waiver_proof": note,
        "waiver_proof_sha256": hashlib.sha256(note.encode("utf-8")).hexdigest(),
        "head": head_sha,
    }
    return note, evidence


def _capture_staged_index(repo_root: Path, snapshot: Path) -> tuple[Path, bool, bytes | None]:
    from henke.spec_drift import canonical_index_path, read_staged_index
    from henke.winpath import is_reparse_path

    repo_res = resolve_filesystem_path(repo_root)
    canonical = resolve_filesystem_path(canonical_index_path(repo_res))
    native_lock = canonical.with_suffix(".lock")
    requested = os.environ.get("GIT_INDEX_FILE")
    if requested is not None:
        raw_req = Path(requested) if Path(requested).is_absolute() else (repo_res / requested)
        if is_reparse_path(raw_req) or is_reparse_path(raw_req.parent):
            raise ValueError("use o índice canônico do worktree ou git commit --all")
        index_path = resolve_filesystem_path(Path(os.path.abspath(raw_req)))
    else:
        index_path = canonical
    if index_path not in (canonical, native_lock):
        raise ValueError("use o índice canônico do worktree ou git commit --all")
    locked = index_path == native_lock
    data = read_staged_index(index_path, missing_ok=not locked)
    if data is not None:
        snapshot.write_bytes(data)
    return index_path, locked, data


def _verify_native_index_lock(path: Path, locked: bool, data: bytes | None) -> bool:
    from henke.spec_drift import read_staged_index

    try:
        if locked and read_staged_index(path) != data:
            raise ValueError("índice mudou durante os portões")
    except (OSError, ValueError) as exc:
        print(f"STAGED-INDEX-UNSUPPORTED: índice temporário do Git indisponível: {exc}", file=sys.stderr)
        return False
    return True


def _normalize_gate_id(token: str) -> str:
    if "/" in token or "\\" in token or token.lower().endswith(".py"):
        return Path(token).stem
    return token


def _load_record_run_meta(run_path: Path, anchor: dict) -> tuple[set[str], str, str | None, str | None]:
    run_data = json.loads(run_path.read_text(encoding="utf-8"))
    if not isinstance(run_data, dict):
        raise ValueError("arquivo da run inválido")
    raw_mandatory = run_data.get("mandatory_gates") or []
    mandatory = {_normalize_gate_id(g) for g in raw_mandatory if isinstance(g, str) and g.strip()}
    test_cmd = str(run_data.get("test_cmd") or "").strip()
    return mandatory, test_cmd, anchor.get("spec_sha256"), anchor.get("head_start")


def _init_record_run_ctx(
    repo_root: Path,
    record_run: str | None,
    spec_path: str | None,
    expected_hash: str | None,
) -> tuple[Path | None, tuple[str | None, str | None] | None, str | None, set[str], str, str | None]:
    """Valida e carrega contexto de `--record-run`; lança ValueError em erro de uso/custódia."""
    if record_run is None:
        return None, None, None, set(), "", spec_path
    from henke.rs_custody import load_anchor_sidecar
    from henke.rs_io import _safe_run_id
    from henke.state_paths import state_dir

    safe_run = _safe_run_id(record_run)
    if not safe_run or safe_run != record_run:
        raise ValueError("--record-run inválido (use apenas alfanumérico, '-' e '_').")
    sdir = state_dir(repo_root)
    record_run_path = sdir / "runs" / f"{safe_run}.json"
    _validate_check_run_path(repo_root, record_run_path)
    anchor = load_anchor_sidecar(safe_run, repo_root=repo_root, state_root=sdir)
    if not anchor:
        raise ValueError("run sem âncora de custódia")
    mandatory, test_cmd, bound_hash, anchor_head = _load_record_run_meta(record_run_path, anchor)
    bound_spec = anchor.get("spec_path")
    resolved_spec = spec_path
    if bound_spec:
        if spec_path and (repo_root / spec_path).resolve() != (repo_root / bound_spec).resolve():
            raise ValueError("--spec diverge da spec vinculada à run")
        if not bound_hash or (expected_hash is not None and expected_hash != bound_hash):
            raise ValueError("hash da spec diverge da âncora vinculada à run")
        resolved_spec = str((repo_root / bound_spec).resolve())
    return record_run_path, (bound_hash, anchor_head), safe_run, mandatory, test_cmd, resolved_spec


_MUTANT_HUNT_DEFAULT_TIMEOUT = 300.0
_MUTANT_HUNT_GATE_TIMEOUT = 3600.0


def _mutant_run_timeout_sec(gate_timeout: float) -> float:
    gt = float(gate_timeout)
    if gt < 120.0:
        return max(10.0, gt)
    if gt > _MUTANT_HUNT_GATE_TIMEOUT:
        return 600.0
    return _MUTANT_HUNT_DEFAULT_TIMEOUT


def _gate_spec_timeout_sec(name: str, gate_timeout: float) -> float:
    gt = float(gate_timeout)
    if name == "mutant_hunt" and gt >= 120.0:
        return max(gt, _MUTANT_HUNT_GATE_TIMEOUT)
    return gt


def _calibrate_mutant_test_cmd(cmd: str) -> str:
    """Adiciona `-f` (`--failfast`) em `unittest` para abate rápido sem alterar o escopo dos testes."""
    import shlex
    raw = (cmd or "").strip()
    if not raw:
        return ""
    try:
        tokens = shlex.split(raw, posix=(os.name != "nt"))
    except ValueError:
        return raw
    if "-f" in tokens or "--failfast" in tokens:
        return raw
    for idx in range(len(tokens) - 1):
        if tokens[idx] == "-m" and tokens[idx + 1] == "unittest":
            pos = idx + 3 if (idx + 2 < len(tokens) and tokens[idx + 2] == "discover") else idx + 2
            updated = [*tokens[:pos], "-f", *tokens[pos:]]
            return subprocess.list2cmdline(updated) if os.name == "nt" else shlex.join(updated)
    return raw


def _format_timeout_arg(seconds: float) -> str:
    return str(int(seconds)) if seconds.is_integer() else str(seconds)


def _append_extra_gates(
    checks_to_run: list[tuple[str, Path, list[str]]],
    repo_root: Path,
    *,
    staged: bool,
    spec_path: str | None,
    eff_hash: str | None,
    anchor_head: str | None,
    record_run_id: str | None,
    record_mandatory: set[str],
    record_test_cmd: str,
    gate_timeout: float = 120.0,
) -> str | None:
    """Inclui ratchet, fence_check, metaconfig_diff e mutant_hunt quando insumos existem ou a run exige."""
    if staged:
        if record_run_id is not None:
            return "--staged não pode ser combinado com --record-run (fail-closed)"
        return None
    if record_run_id is not None and spec_path is None:
        missing_spec = sorted(g for g in ("spec_drift", "contract_closure") if g in record_mandatory)
        if missing_spec:
            return f"insumo obrigatório ausente: spec_path exigido por {', '.join(missing_spec)}"

    pipeline_script = SCRIPTS_DIR / "gate_pipeline.py"
    has_git = (repo_root / ".git").exists()

    def _need(gate_name: str, has_input: bool) -> bool:
        return has_input or (record_run_id is not None and gate_name in record_mandatory)

    baseline = repo_root / ".henke" / "ratchet-baseline.tsv"
    if _need("ratchet", baseline.is_file()):
        checks_to_run.append(("ratchet", pipeline_script, ["ratchet", "--repo", str(repo_root), "--baseline", str(baseline)]))

    fence_cfg = repo_root / ".henke" / "fence.json"
    if _need("fence_check", fence_cfg.is_file()):
        checks_to_run.append(("fence_check", pipeline_script, ["fence", "--repo", str(repo_root), "--fence", str(fence_cfg)]))

    if _need("metaconfig_diff", bool(spec_path and has_git)):
        meta_args = ["--repo", str(repo_root), "--against", anchor_head or "HEAD"]
        if spec_path:
            meta_args += ["--spec", str(Path(spec_path))]
        if eff_hash:
            meta_args += ["--expected-hash", eff_hash]
        if record_run_id:
            meta_args += ["--run-id", record_run_id]
        checks_to_run.append(("metaconfig_diff", GATE_MAP["metaconfig"], meta_args))

    if record_run_id is not None and "mutant_hunt" in record_mandatory:
        mutant_timeout = _mutant_run_timeout_sec(gate_timeout)
        mutant_args = [
            "--auto-diff", "--repo", str(repo_root),
            "--diff-against", anchor_head or "HEAD",
            "--min-kill-rate", "100",
            "--timeout", _format_timeout_arg(mutant_timeout),
            "--test-cmd", _calibrate_mutant_test_cmd(record_test_cmd or ""),
        ]
        checks_to_run.append(("mutant_hunt", GATE_MAP["mutant"], mutant_args))

    return None


def _load_check_assert_helpers(repo_root: Path) -> tuple[str, ...]:
    from henke.metricas.assertless_scan import load_policy_assert_helpers
    return load_policy_assert_helpers(repo_root)


def _cmd_check(
    repo_root: Path,
    spec_path: str | None = None,
    as_json: bool = False,
    no_cache: bool = False,
    clear_cache_flag: bool = False,
    staged: bool = False,
    full: bool = False,
    jobs: int = 1,
    gate_timeout: float = 120.0,
    expected_hash: str | None = None,
    record_run: str | None = None,
    allow_proto: bool = False,
) -> int:
    repo_root = resolve_filesystem_path(repo_root)
    _drop_repo_syspath(repo_root)
    if staged and record_run:
        print(
            "ERRO: --staged não pode ser combinado com --record-run "
            "(evidência de run exige árvore completa, fail-closed).",
            file=sys.stderr,
        )
        return 2
    try:
        (
            record_run_path, record_anchor, record_run_id,
            record_mandatory, record_test_cmd, spec_path,
        ) = _init_record_run_ctx(repo_root, record_run, spec_path, expected_hash)
        pre_check_snap = _capture_record_snapshot_if_needed(repo_root, record_run_path)
    except (OSError, ValueError) as exc:
        print(f"ERRO: run inválida para --record-run: {exc}", file=sys.stderr)
        return 2
    if record_run_path is not None:
        # Evidência física não pode nascer de cache: cache hit não é execução
        # desta rodada e não teria stdout/stderr frescos para hashear.
        no_cache = True
    if clear_cache_flag:
        clear_cache(repo_root)
        print("[OK] Cache de portões limpo.")

    staged_temp_ctx = None
    target_root = repo_root
    scan_target_root = repo_root
    staged_statuses: dict[str, str] = {}
    has_head = False
    staged_index_env: dict[str, str] = {}
    staged_git_env: dict[str, str] = {}
    staged_env_hits: list[tuple[str, str, str, str]] = []

    if staged:
        # --staged implica --no-cache --full: manifestos, watch e cache desligados.
        no_cache = True
        full = True
        try:
            from henke.state_paths import sanitized_child_env
            _git_env = sanitized_child_env(repo_root)
            git_check = subprocess.run(
                ["git", "rev-parse", "--is-inside-work-tree"],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                env=_git_env,
            )
            if git_check.returncode == 0 and git_check.stdout.strip() == "true":
                from henke.spec_drift import is_proto_sandbox_path

                staged_temp_ctx = tempfile.TemporaryDirectory()
                index_snapshot = Path(staged_temp_ctx.name) / "index"
                try:
                    index_path, locked_index, index_data = _capture_staged_index(repo_root, index_snapshot)
                except (OSError, ValueError) as exc:
                    print(f"STAGED-INDEX-UNSUPPORTED: índice do worktree indisponível: {exc}", file=sys.stderr)
                    return 1
                index_env = dict(_git_env, GIT_INDEX_FILE=str(index_snapshot))

                staged_names = subprocess.run(
                    ["git", "-c", "core.fsmonitor=false", "diff", "--cached",
                     "--no-renames", "--diff-filter=ACMRTUXB", "--name-only", "-z"],
                    cwd=str(repo_root), capture_output=True, env=index_env,
                )
                if staged_names.returncode != 0:
                    print("ERRO: não foi possível listar caminhos staged (git diff).", file=sys.stderr)
                    return 2
                staged_list = staged_names.stdout.decode("utf-8").split("\0")
                proto_staged = [path for path in staged_list if is_proto_sandbox_path(path)]
                if proto_staged:
                    print(
                        "PROTO-SANDBOX-STAGED: arquivos sob __henke_proto__ não podem entrar no commit: "
                        + ", ".join(proto_staged[:10]),
                        file=sys.stderr,
                    )
                    return 1
                # Merge-Audit 3: checkout-index roda filter.*.smudge de .git/config
                # (RCE no pre-commit). write-tree + archive não passam pelo
                # machinery de filtros de conteúdo.
                # Banca-A 6: write-tree escreveria objetos novos em
                # .git/objects do repo auditado — redireciona para tempdir
                # com os objetos existentes como alternates.
                obj_dir = Path(staged_temp_ctx.name) / "objects"
                obj_dir.mkdir()
                _wt_env = dict(_git_env)
                _wt_env["GIT_OBJECT_DIRECTORY"] = str(obj_dir)
                # Delta-F16: `.git` pode ser arquivo (linked worktree/submodule)
                # — o dir real de objetos vem do git, não do path presumido.
                _gdir = subprocess.run(
                    ["git", "rev-parse", "--git-common-dir"],
                    cwd=str(repo_root), capture_output=True, text=True,
                    env=_git_env)
                if _gdir.returncode == 0 and _gdir.stdout.strip():
                    _gdir_p = Path(_gdir.stdout.strip())
                    if not _gdir_p.is_absolute():
                        _gdir_p = (repo_root / _gdir_p).resolve()
                    _objects = (_gdir_p / "objects").resolve()
                else:
                    _objects = (repo_root / ".git" / "objects").resolve()
                _wt_env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = str(_objects)
                wt_res = subprocess.run(
                    ["git", "-c", "core.fsmonitor=false",
                     "write-tree"],
                    cwd=str(repo_root),
                    capture_output=True,
                    text=True,
                    env=dict(_wt_env, GIT_INDEX_FILE=str(index_snapshot)),
                )
                co_res = wt_res
                if wt_res.returncode == 0:
                    tree = wt_res.stdout.strip()
                    archive_path = Path(staged_temp_ctx.name) / "index.zip"
                    ar_res = subprocess.run(
                        ["git", "archive", "--format=zip",
                         "-o", str(archive_path), tree],
                        cwd=str(repo_root),
                        capture_output=True,
                        text=True,
                        # Delta-F1: archive precisa enxergar os objetos
                        # escritos no tempdir pelo write-tree — mesmo env.
                        env=_wt_env,
                    )
                    if ar_res.returncode == 0:
                        import zipfile
                        extract_dir = Path(staged_temp_ctx.name) / "tree"
                        extract_dir.mkdir()
                        extracted: set[str] = set()
                        with zipfile.ZipFile(archive_path) as zf:
                            for info in zf.infolist():
                                rel = info.filename.lstrip("/")
                                if ".." in rel.split("/"):
                                    continue  # path traversal não extraído
                                zf.extract(info, extract_dir)
                                extracted.add(rel)
                        archive_path.unlink()
                        # Delta-F2: `export-ignore`/`export-subst` de
                        # .gitattributes omitiriam/reescreveriam arquivos
                        # staged — o conjunto extraído TEM que bater com o
                        # ls-tree do índice (fail-closed em divergência).
                        lt_res = subprocess.run(
                            ["git", "ls-tree", "-rz", "--name-only", tree],
                            cwd=str(repo_root), capture_output=True,
                            env=_wt_env)
                        if lt_res.returncode != 0:
                            print("ERRO: Falha ao extrair index Git para "
                                  f"--staged: {lt_res.stderr[:200]!r}",
                                  file=sys.stderr)
                            return 2
                        try:
                            # Paths do index são bytes UTF-8 por convenção;
                            # decode explícito — byte inválido = índice
                            # não-verificável (fail-closed, não mojibake).
                            lt_text = lt_res.stdout.decode("utf-8")
                        except UnicodeDecodeError as exc:
                            print("ERRO: index Git com path não-UTF-8 — "
                                  f"staged não verificável: {exc}",
                                  file=sys.stderr)
                            return 2
                        listed = set(p for p in lt_text.split("\0") if p)
                        # banca r5 — staged-sanitize: no NTFS, `:` em nome de
                        # arquivo vira ADS (`evil:pkg.py` escreve stream em
                        # `evil`, nunca um arquivo com esse nome) e nomes de
                        # dispositivo (NUL/AUX/COM1) não materializam — o blob
                        # staged nunca era escaneado (exit 0 falso-verde).
                        # Repo hostil forja o índice no Linux, onde `:` é legal.
                        if os.name == "nt":
                            # is_reserved_component replica a normalização
                            # Win32 (strip espaço/ponto, stem pré-1º ponto) —
                            # `nul `/`con `/`aux .txt` evadiriam split(".")[0].
                            from henke.winpath import (
                                is_reserved_component as _is_rsv)
                            _nt_bad = sorted(
                                p for p in listed
                                if re.search(r'[:*?"<>|\x00-\x1f]', p)
                                or any(_is_rsv(seg)
                                       for seg in p.split("/") if seg))
                            if _nt_bad:
                                print("ERRO: índice contém paths que não "
                                      "materializam no Windows (ADS/device): "
                                      f"{_nt_bad[:5]}", file=sys.stderr)
                                return 2
                        # Delta-F17: colisão de case no índice (`A.py`+`a.py`)
                        # materializa UM arquivo no FS case-insensitive — o
                        # blob do outro nunca é escaneado (falso-verde). Também
                        # cobre arquivo que vira prefixo-dir de outro por case
                        # (`A.py` vs `a.py/x`). fold_key dobra ainda as formas
                        # que o FS apaga: trailing dot/space (Windows) e
                        # NFD→NFC (APFS). Fail-closed: snapshot ambíguo não é
                        # verificável.
                        from henke.metricas.ratchet import fold_key as _fk
                        _by_fold: dict[str, list[str]] = {}
                        for _p in listed:
                            _by_fold.setdefault(_fk(_p), []).append(_p)
                        _collide = sorted(
                            _vs[0] for _vs in _by_fold.values() if len(_vs) > 1)
                        if not _collide:
                            for _p in listed:
                                _anc = ""
                                for _part in _fk(_p).split("/")[:-1]:
                                    _anc = (f"{_anc}/{_part}" if _anc
                                            else _part)
                                    if _anc in _by_fold:
                                        _collide.append(_p)
                                        break
                                if _collide:
                                    break
                        if _collide:
                            print("ERRO: índice contém paths que colidem por "
                                  "case (FS insensível não materializa os "
                                  f"dois blobs): {_collide[:5]}",
                                  file=sys.stderr)
                            return 2
                        missing = sorted(p for p in listed
                                         if p + "/" not in extracted
                                         and p not in extracted)
                        if lt_res.returncode != 0 or missing:
                            print("ERRO: snapshot do índice diverge de "
                                  "ls-tree (export-ignore/export-subst em "
                                  f".gitattributes? omitidos={missing[:5]})",
                                  file=sys.stderr)
                            return 2
                        target_root = extract_dir
                        scan_target_root, staged_statuses, has_head = _materialize_staged_delta(
                            repo_root, extract_dir, Path(staged_temp_ctx.name), index_env, _wt_env,
                        )
                        staged_index_env = index_env
                        staged_git_env = _wt_env
                        sym_paths = _staged_symlink_paths(repo_root, tree, _wt_env)
                        staged_env_hits = _check_staged_sensitive_paths(
                            listed, extract_dir, symlink_paths=sym_paths
                        )
                    else:
                        co_res = ar_res
                if co_res.returncode == 0 and target_root == repo_root:
                    print("ERRO: Falha ao extrair snapshot do index Git via git archive.", file=sys.stderr)
                    return 2
                if co_res.returncode != 0:
                    print(f"ERRO: Falha ao extrair snapshot do index Git (exit {co_res.returncode}): {co_res.stderr}", file=sys.stderr)
                    return 2
            else:
                print("ERRO: --staged exige repositório Git.", file=sys.stderr)
                return 2
        except Exception as exc:
            print(f"ERRO: Falha ao extrair index Git para --staged: {exc}", file=sys.stderr)
            return 2

    try:
        checks_to_run: list[tuple[str, Path, list[str]]] = []
        manifest_scanners: list[str] = []

        from henke.agent_bootstrap import ENTRYPOINTS, NORMATIVE_DOCUMENTS, POLICY_REL, enforce_bootstrap
        try:
            live_enforced = enforce_bootstrap(repo_root)
            if staged:
                _load_bootstrap_index_files(repo_root, target_root, tree, (POLICY_REL,), _wt_env)
            staged_enforced = staged and enforce_bootstrap(target_root)
        except (OSError, ValueError) as exc:
            print(f"BOOTSTRAP-POLICY: {exc}", file=sys.stderr)
            return 1
        except subprocess.SubprocessError as exc:
            print(f"BOOTSTRAP-SNAPSHOT: política do índice inacessível: {exc}", file=sys.stderr)
            return 2
        if live_enforced or staged_enforced:
            bootstrap_args = ["--repo", str(repo_root)]
            if staged:
                try:
                    _load_bootstrap_index_files(repo_root, target_root, tree,
                                                ENTRYPOINTS + NORMATIVE_DOCUMENTS, _wt_env)
                except ValueError as exc:
                    print(f"BOOTSTRAP-SNAPSHOT: {exc}", file=sys.stderr)
                    return 1
                except (OSError, subprocess.SubprocessError) as exc:
                    print(f"BOOTSTRAP-SNAPSHOT: arquivos do índice inacessíveis: {exc}", file=sys.stderr)
                    return 2
                bootstrap_args += ["--entrypoints-root", str(target_root), "--required-mode", "EXECUTAR"]
            if agent := os.environ.get("HENKE_AGENT"):
                bootstrap_args += ["--agent", agent]
            checks_to_run.append(("bootstrap", GATE_MAP["bootstrap"], bootstrap_args))

        # 1. Universal baseline gate: hazard_scan
        hazard_args = [str(scan_target_root)]
        if staged:
            hazard_args.append("--na-on-empty")
            # Trust only the exact regular manifest blob from this suite's
            # index. External staged repositories retain the scanner's
            # default behavior: their manifests are not auto-trusted.
            if (target_root / "evals" / "hazard_fixtures_manifest.json").is_file():
                (scan_target_root / "evals").mkdir(parents=True, exist_ok=True)
            staged_fixtures = _prepare_staged_hazard_manifest(
                repo_root, scan_target_root, tree, _wt_env,
            )
            if staged_fixtures is not None:
                hazard_args += ["--fixtures-manifest", str(staged_fixtures)]
        checks_to_run.append(("hazard_scan", GATE_MAP["hazard"], hazard_args))
        manifest_scanners.append("hazard")

        # 2. Universal assertless scan: PT-7 — rodava só se `tests/`
        # existia; test_*.py na raiz ou em spec/ passavam sem auditoria.
        # O scanner decide elegibilidade (TEST_FILE) e sai n/a quando vazio.
        try:
            assert_helpers = _load_check_assert_helpers(target_root)
        except ValueError as exc:
            print(f"ERRO: {exc}", file=sys.stderr)
            return 2
        assertless_args = [str(scan_target_root)] + [
            tok for name in assert_helpers for tok in ("--assert-helper", name)
        ]
        checks_to_run.append(("assertless_scan", GATE_MAP["assertless"], assertless_args))
        manifest_scanners.append("assertless")

        # 3. Universal a11y scan: executado incondicionalmente para evitar regressões
        checks_to_run.append(("a11y_scan", GATE_MAP["a11y"], [str(scan_target_root)]))
        manifest_scanners.append("a11y")

        # 4. Universal ui-craft scan: sem adapter incremental nesta Wave — roda
        # como processo supervisionado e declara exit 3 (n/a) quando não há UI.
        checks_to_run.append(("ui_craft_scan", GATE_MAP["ui-craft"], [str(scan_target_root)]))

        spec_eff_hash: str | None = expected_hash or (record_anchor[0] if record_anchor else None)
        spec_anchor_head: str | None = record_anchor[1] if record_anchor else None
        if spec_path:
            # PT-5: `--spec` sem spec_drift aprovava mutação fora do escopo —
            # o drift é o portão que compara spec contra o diff real.
            # O hash esperado vem de --expected-hash ou da âncora da run que
            # declarou esta spec; sem âncora o portão reprova (fail-closed).
            anchor_sha, anchor_head = record_anchor or _resolve_spec_anchor(repo_root, spec_path)
            eff_hash = expected_hash or anchor_sha
            spec_eff_hash = eff_hash
            spec_anchor_head = anchor_head
            # Em --staged, a spec validada também deve vir do snapshot do
            # índice, não do working tree com edições ainda não preparadas.
            staged_spec = (target_root / spec_path) if staged and not Path(spec_path).is_absolute() else Path(spec_path)
            if staged and Path(spec_path).is_absolute():
                try:
                    staged_spec = target_root / Path(spec_path).relative_to(repo_root)
                except ValueError:
                    print("ERRO: --spec absoluto fora do repositório em --staged.",
                          file=sys.stderr)
                    return 2
            checks_to_run.append((
                "contract_closure",
                GATE_MAP["contracts"],
                ["--repo", str(target_root), "--spec", str(staged_spec)],
            ))
            drift_args = ["--repo", str(repo_root), "--spec", str(staged_spec)]
            if staged:
                # O filho sanitiza GIT_*. Vincule o diff ao conteúdo já escaneado,
                # sem aceitar um caminho de índice vindo de argumentos.
                kind = "lock" if locked_index else "index"
                digest = hashlib.sha256(index_data or b"").hexdigest()
                drift_args += ["--staged-index", "--staged-index-binding", f"{kind}:{digest}"]
            if eff_hash:
                drift_args += ["--expected-hash", eff_hash]
            if anchor_head:
                drift_args += ["--against", anchor_head]
            if allow_proto and not staged:
                drift_args.append("--allow-proto")
            checks_to_run.append((
                "spec_drift",
                GATE_MAP["drift"],
                drift_args,
            ))

        _extra_err = _append_extra_gates(
            checks_to_run,
            repo_root,
            staged=staged,
            spec_path=spec_path,
            eff_hash=spec_eff_hash,
            anchor_head=spec_anchor_head,
            record_run_id=record_run_id,
            record_mandatory=record_mandatory,
            record_test_cmd=record_test_cmd,
            gate_timeout=gate_timeout,
        )
        if _extra_err:
            print(f"ERRO: {_extra_err}", file=sys.stderr)
            return 2

        use_manifests = not staged and record_run_path is None
        effective_no_cache = no_cache or staged
        results: list[dict] = []
        overall_ok = True

        if use_manifests:
            from henke.metricas.scan_manifest import (
                run_incremental_scan, scanner_specs,
            )
            # PT-6: um meta-path finder plantado (sitecustomize via
            # PYTHONPATH do repo) pode ter interceptado o import mesmo com
            # o sys.path podado — exige que o módulo venha da suíte.
            import henke.metricas.scan_manifest as _sm_mod
            try:
                _sm_file = Path(_sm_mod.__file__ or "").resolve()
                # Wheel/pipx: o módulo vive em <prefix>/site-packages/henke/...
                # enquanto SUITE_ROOT aponta p/ <prefix>/henke_data (só as
                # skills) — o container do pacote instalado também é raiz
                # confiável. Em checkout, ambos coincidem com a raiz do repo.
                _trusted = (Path(SUITE_ROOT).resolve(),
                            SCRIPTS_DIR.parent.resolve())
                if not any(_sm_file.is_relative_to(_t) for _t in _trusted):
                    print("ERRO: henke.metricas.scan_manifest resolveu "
                          "fora da suíte — possível sys.path poisoning.",
                          file=sys.stderr)
                    return 2
            except (OSError, TypeError):
                return 2
            from henke.import_graph import build_import_graph

            spec_by_id = {s.scanner_id: s for s in scanner_specs()}
            shared_graph = None
            try:
                shared_graph = build_import_graph(repo_root)
            except Exception:
                shared_graph = None
            manifest_results: dict[str, dict] = {}
            for name, _script, _args in checks_to_run:
                scanner_id = name.replace("_scan", "")
                if scanner_id not in manifest_scanners:
                    continue
                res = run_incremental_scan(
                    repo_root, spec_by_id[scanner_id],
                    full=full or effective_no_cache,
                    import_graph=shared_graph,
                )
                passed = res.exit_code in (0, 3)
                if not passed:
                    overall_ok = False
                _mirror_event(repo_root, "scan_result", {
                    "scanner": scanner_id,
                    "exit_code": res.exit_code,
                    "full_scan": res.full_scan,
                    "scanned": list(res.scanned_files)[:200],
                })
                fmt_out = _format_manifest_output(scanner_id, res, repo_root)
                manifest_results[name] = {
                    "gate": name,
                    "exit_code": res.exit_code,
                    "passed": passed,
                    "output": fmt_out,
                    "cached": False,
                    "command": f"scan-manifest:{scanner_id}",
                    "raw_stdout": fmt_out,
                    "raw_stderr": "",
                    "manifest": {
                        "full_scan": res.full_scan,
                        "scanned": list(res.scanned_files),
                        "reused": len(res.reused_files),
                        "invalidated": len(res.invalidated_files),
                        "reasons": list(res.reasons),
                    },
                }
            results.extend(manifest_results[n] for n, *_ in checks_to_run
                           if n in manifest_results)

        # Portões sem adapter (ou staged) executam como processos supervisionados.
        script_gates = [(n, p, a) for n, p, a in checks_to_run
                        if n.replace("_scan", "") not in manifest_scanners
                        or not use_manifests]
        if script_gates:
            from henke.gate_parallel import (
                GateSpec, run_gates_parallel,
            )
            uncached: list[tuple[int, str, Path, list[str]]] = []
            cached_results: dict[int, dict] = {}
            cache_keys: dict[int, str] = {}
            for idx, (name, script_path, gate_args) in enumerate(script_gates):
                if effective_no_cache or name == "bootstrap":
                    uncached.append((idx, name, script_path, gate_args))
                    continue
                key = compute_cache_key(name, script_path, gate_args, repo_root)
                cache_keys[idx] = key
                cached = get_cached_gate(key, repo_root=repo_root)
                if cached is not None and cached.get("exit_code", cached.get("returncode", 0)) in (0, 1):
                    exit_code = cached.get("exit_code", cached.get("returncode", 0))
                    passed = exit_code in (0, 3)
                    if not passed:
                        overall_ok = False
                    cached_results[idx] = {
                        "gate": name,
                        "exit_code": exit_code,
                        "passed": passed,
                        "output": cached.get("output", cached.get("stdout", "")).strip(),
                        "cached": True,
                    }
                else:
                    uncached.append((idx, name, script_path, gate_args))
            specs = [
                GateSpec(
                    name,
                    (sys.executable, "-Es", str(script_path), *gate_args),
                    scan_target_root if (staged and name in _STAGED_DEBT_SCANNERS) else target_root,
                    timeout_sec=_gate_spec_timeout_sec(name, gate_timeout),
                )
                for _idx, name, script_path, gate_args in uncached
            ]
            command_by_idx = {
                idx: shlex.join((sys.executable, "-Es", str(script_path), *gate_args))
                for idx, _name, script_path, gate_args in uncached
            }
            par_results = run_gates_parallel(
                specs, max_parallel=jobs, filter_root=repo_root)
            for (idx, name, script_path, gate_args), gres in zip(uncached, par_results):
                passed = gres.passed and not getattr(gres, "timed_out", False) and not getattr(gres, "output_error", False)
                if not passed:
                    overall_ok = False
                out_text = ((gres.stdout or "") + (gres.stderr or "")).strip()
                cache_key = cache_keys.get(idx)
                cacheable = (
                    cache_key is not None
                    and gres.exit_code in (0, 1)
                    and not getattr(gres, "timed_out", False)
                    and not getattr(gres, "output_error", False)
                )
                if cacheable:
                    store_cached_gate(
                        cache_key,
                        {
                            "gate": name,
                            "exit_code": gres.exit_code,
                            "returncode": gres.exit_code,
                            "stdout": gres.stdout or "",
                            "stderr": gres.stderr or "",
                            "passed": passed,
                            "output": out_text,
                        },
                        repo_root=repo_root,
                    )
                    enforce_ram_limit(500.0, repo_root=repo_root)
                    _mirror_event(repo_root, "gate_result", {
                        "key": cache_key,
                        "gate": name, "exit_code": gres.exit_code,
                        "passed": passed})
                cached_results[idx] = {
                    "gate": name,
                    "exit_code": gres.exit_code,
                    "passed": passed,
                    "output": out_text,
                    "cached": False,
                    "timed_out": bool(getattr(gres, "timed_out", False)),
                    "output_error": bool(getattr(gres, "output_error", False)),
                    "command": command_by_idx.get(idx, f"gate:{name}"),
                    "raw_stdout": gres.stdout or "",
                    "raw_stderr": gres.stderr or "",
                }
            for idx, (name, script_path, gate_args) in enumerate(script_gates):
                item = cached_results[idx]
                if staged and item["exit_code"] == 1 and name in _STAGED_DEBT_SCANNERS:
                    debt = _evaluate_historical_debt(
                        repo_root, name, script_path, scan_target_root, gate_args,
                        staged_statuses, has_head, Path(staged_temp_ctx.name),
                        staged_index_env, staged_git_env, float(gate_timeout),
                    )
                    if debt is not None:
                        from henke.rs_verify import _exit_ok
                        debt_note, debt_evidence = debt
                        item["exit_code"] = 3
                        item["waiver_evidence"] = debt_evidence
                        # §2.5: exit 3 só é verde por n/a-capable OU evidência
                        # de dispensa — a decisão é ÚNICA, em `_exit_ok`.
                        item["passed"] = _exit_ok(name, item, repo_root=repo_root)
                        item["historical_debt_waived"] = True
                        item["output"] = debt_note + ("\n" + item["output"] if item["output"] else "")
                results.append(item)

        if staged and not _verify_native_index_lock(index_path, locked_index, index_data):
            return 1

        if staged:
            _ext_prefix = str(target_root).replace("\\", "/")
            _norm_hits = [
                (r, loc.replace("\\", "/").replace(_ext_prefix + "/", ""), sc, msg)
                for r, loc, sc, msg in staged_env_hits
            ]
            results.append({
                "gate": "staged_integrity",
                "exit_code": 1 if _norm_hits else 0,
                "passed": not _norm_hits,
                "output": (
                    "\n".join(f"{r:<26} {loc}  [{sc}]  {msg}" for r, loc, sc, msg in _norm_hits)
                    if _norm_hits
                    else f"staged index OK ({len(staged_statuses)} arquivo(s) no commit; 0 arquivos secretos no índice)"
                ),
                "cached": False,
                "timed_out": False,
                "output_error": False,
                "command": "git-index:staged-integrity",
                "raw_stdout": "",
                "raw_stderr": "",
            })

        # Agregação integral sobre results = manifest_results + script_gates (VETO-02 / AGENTS.md §4):
        has_infra_err = any(
            r["exit_code"] in (2, 125) or r.get("output_error")
            for r in results
        )
        has_gate_fail = any(
            r["exit_code"] in (1, 124) or r.get("timed_out")
            for r in results
        )
        has_real_green = any(r["exit_code"] == 0 for r in results)
        all_na = (not has_infra_err) and (not has_gate_fail) and (not has_real_green)
        overall_ok = (not has_infra_err) and (not has_gate_fail) and has_real_green
        final_exit = (
            2 if has_infra_err
            else 1 if has_gate_fail
            else 2 if all_na
            else 0
        )

        if record_run_path is not None:
            try:
                _record_check_evidence(
                    repo_root, record_run_path, results, pre_check_snap=pre_check_snap,
                )
            except (OSError, ValueError) as exc:
                print(f"ERRO: falha ao gravar evidência confinada de --record-run: {exc}", file=sys.stderr)
                return 2

        if as_json:
            json_payload: dict[str, object] = {
                "repo": str(repo_root),
                "passed": overall_ok,
                "staged": staged,
                "gates": results,
                "test_execution": {"na": True,
                    "note": "fora do escopo deste comando; prove a suíte via `henke exec`"},
            }
            if all_na:
                json_payload["blocked_reason"] = "ALL-GATES-N/A"
            print(json.dumps(json_payload, ensure_ascii=False, indent=2))
        else:
            for item in results:
                if item["exit_code"] == 3:
                    badge = "N/A (CACHED)" if item.get("cached") else "N/A"
                elif item.get("cached"):
                    badge = "CACHE HIT" if item["passed"] else "FAIL (CACHED)"
                else:
                    badge = "PASS" if item["passed"] else "FAIL"
                print(f"[{badge}] {item['gate']} (exit {item['exit_code']})")
                if item["output"]:
                    for ln in item["output"].splitlines():
                        print(f"  {ln}")
            if all_na:
                print("[BLOCKED] ALL-GATES-N/A — nenhum portão retornou veredito verde real (exit 0).")
            print("[N/A] test_execution — fora do escopo deste comando; "
                  "prove a suíte via `henke exec`")

        if not staged:
            enforce_ram_limit(500.0, repo_root=repo_root)
        return final_exit
    finally:
        if staged_temp_ctx is not None:
            try:
                staged_temp_ctx.cleanup()
            except Exception:
                pass
