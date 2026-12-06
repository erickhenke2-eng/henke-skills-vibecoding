"""cli_check.py — `henke check`/`gate`: bateria de portões com cache, manifesto e agregação."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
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

    if not args and gate_name in ("hazard", "a11y", "assertless", "ui-craft", "tornado", "bootstrap"):
        if gate_name == "assertless" and (repo_root / "tests").is_dir():
            args = [str(repo_root / "tests")]
        elif gate_name == "bootstrap":
            args = ["--repo", str(repo_root)]
        else:
            args = [str(repo_root)]

    cache_key = compute_cache_key(gate_name, script_path, args, repo_root)
    if not no_cache:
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
        gate_name != "bootstrap"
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
            sc = load_anchor_sidecar(rp.stem, repo_root=repo_root)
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
        import hashlib
        from henke.rs_io import _config_dir
        from henke.run_state import load_anchor_sidecar
        tag = hashlib.sha256(str(repo_root.resolve()).encode("utf-8")).hexdigest()[:12]
        anchors_d = _config_dir() / "anchors"
        if anchors_d.is_dir():
            sidecars = sorted(
                anchors_d.glob(f"{tag}-*.json"),
                key=lambda p: p.stat().st_mtime if p.exists() else 0.0,
                reverse=True,
            )
            for ap in sidecars:
                run_id = ap.stem[len(tag) + 1:]
                sc = load_anchor_sidecar(run_id, repo_root=repo_root)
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


def _record_check_evidence(repo_root: Path, run_path: Path, results: list[dict]) -> None:
    """Grava stdout/stderr/exit de cada portão executado e registra a tríade."""
    from henke.rs_mutations import record_gate as internal_record_gate
    from henke.winpath import is_reparse_path

    _validate_check_run_path(repo_root, run_path)
    repo_res = resolve_filesystem_path(repo_root)
    run_res = resolve_filesystem_path(run_path)
    run_id = run_res.stem
    state_root = repo_res / ".henke"
    ev_root = state_root / "evidence" / run_id
    for directory in (ev_root.parent, ev_root):
        directory.mkdir(exist_ok=True)
        if is_reparse_path(directory) or resolve_filesystem_path(directory) != directory:
            raise ValueError(f"diretório de evidência fora do confinamento: {directory}")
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
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=ev_root,
            prefix=f"{gate}.", suffix=".check.out", delete=False,
        ) as stream:
            stream.write(payload)
            evidence = Path(stream.name)
        internal_record_gate(
            run_res,
            gate,
            int(item.get("exit_code", 2)),
            f"henke check --record-run;cached={bool(item.get('cached'))}",
            command=command,
            evidence_file=evidence,
            manual=False,
        )


def _validate_check_run_path(repo_root: Path, run_path: Path) -> None:
    from henke.winpath import is_reparse_path

    raw_repo = Path(repo_root)
    raw_state = raw_repo / ".henke"
    if any(is_reparse_path(path) for path in (raw_repo, raw_state, run_path.parent, run_path)):
        raise ValueError("run inexistente ou fora do layout seguro .henke/runs")
    repo_res = resolve_filesystem_path(raw_repo)
    state_root = repo_res / ".henke"
    run_abs = resolve_filesystem_path(Path(os.path.abspath(run_path)))
    if (run_abs.parent != state_root / "runs" or not run_abs.is_file()
            or resolve_filesystem_path(run_path.resolve()) != run_abs):
        raise ValueError("run inexistente ou fora do layout seguro .henke/runs")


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
    record_run_path: Path | None = None
    record_anchor: tuple[str | None, str | None] | None = None
    if record_run is not None:
        from henke.rs_custody import load_anchor_sidecar
        from henke.rs_io import _safe_run_id

        safe_run = _safe_run_id(record_run)
        if not safe_run or safe_run != record_run:
            print("ERRO: --record-run inválido (use apenas alfanumérico, '-' e '_').", file=sys.stderr)
            return 2
        record_run_path = repo_root / ".henke" / "runs" / f"{safe_run}.json"
        try:
            _validate_check_run_path(repo_root, record_run_path)
            anchor = load_anchor_sidecar(safe_run, repo_root=repo_root)
            if not anchor:
                raise ValueError("run sem âncora de custódia")
            bound_spec = anchor.get("spec_path")
            bound_hash = anchor.get("spec_sha256")
            if bound_spec:
                if spec_path and (repo_root / spec_path).resolve() != (repo_root / bound_spec).resolve():
                    raise ValueError("--spec diverge da spec vinculada à run")
                if not bound_hash or (expected_hash is not None and expected_hash != bound_hash):
                    raise ValueError("hash da spec diverge da âncora vinculada à run")
                spec_path = str((repo_root / bound_spec).resolve())
                record_anchor = (bound_hash, anchor.get("head_start"))
        except (OSError, ValueError) as exc:
            print(f"ERRO: run inválida para --record-run: {exc}", file=sys.stderr)
            return 2
        # Evidência física não pode nascer de cache: cache hit não é execução
        # desta rodada e não teria stdout/stderr frescos para hashear.
        no_cache = True
    if clear_cache_flag:
        clear_cache(repo_root)
        print("[OK] Cache de portões limpo.")

    staged_temp_ctx = None
    target_root = repo_root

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
        hazard_args = [str(target_root)]
        if staged:
            # Trust only the exact regular manifest blob from this suite's
            # index. External staged repositories retain the scanner's
            # default behavior: their manifests are not auto-trusted.
            staged_fixtures = _prepare_staged_hazard_manifest(
                repo_root, target_root, tree, _wt_env,
            )
            if staged_fixtures is not None:
                hazard_args += ["--fixtures-manifest", str(staged_fixtures)]
        checks_to_run.append(("hazard_scan", GATE_MAP["hazard"], hazard_args))
        manifest_scanners.append("hazard")

        # 2. Universal assertless scan: PT-7 — rodava só se `tests/`
        # existia; test_*.py na raiz ou em spec/ passavam sem auditoria.
        # O scanner decide elegibilidade (TEST_FILE) e sai n/a quando vazio.
        checks_to_run.append(("assertless_scan", GATE_MAP["assertless"], [str(target_root)]))
        manifest_scanners.append("assertless")

        # 3. Universal a11y scan: executado incondicionalmente para evitar regressões
        checks_to_run.append(("a11y_scan", GATE_MAP["a11y"], [str(target_root)]))
        manifest_scanners.append("a11y")

        # 4. Universal ui-craft scan: sem adapter incremental nesta Wave — roda
        # como processo supervisionado e declara exit 3 (n/a) quando não há UI.
        checks_to_run.append(("ui_craft_scan", GATE_MAP["ui-craft"], [str(target_root)]))

        if spec_path:
            # PT-5: `--spec` sem spec_drift aprovava mutação fora do escopo —
            # o drift é o portão que compara spec contra o diff real.
            # O hash esperado vem de --expected-hash ou da âncora da run que
            # declarou esta spec; sem âncora o portão reprova (fail-closed).
            anchor_sha, anchor_head = record_anchor or _resolve_spec_anchor(repo_root, spec_path)
            eff_hash = expected_hash or anchor_sha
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
            for idx, (name, script_path, gate_args) in enumerate(script_gates):
                if effective_no_cache or name == "bootstrap":
                    uncached.append((idx, name, script_path, gate_args))
                    continue
                key = compute_cache_key(name, script_path, gate_args, repo_root)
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
                GateSpec(name, (sys.executable, "-Es", str(script_path), *gate_args),
                         target_root, timeout_sec=float(gate_timeout))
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
                cacheable = (
                    not staged
                    and name != "bootstrap"
                    and gres.exit_code in (0, 1)
                    and not getattr(gres, "timed_out", False)
                    and not getattr(gres, "output_error", False)
                )
                if cacheable:
                    store_cached_gate(
                        compute_cache_key(name, script_path, gate_args, repo_root),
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
                        "key": compute_cache_key(
                            name, script_path, gate_args, repo_root),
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
            for idx, (name, _p, _a) in enumerate(script_gates):
                results.append(cached_results[idx])

        if staged and not _verify_native_index_lock(index_path, locked_index, index_data):
            return 1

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
                _record_check_evidence(repo_root, record_run_path, results)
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
