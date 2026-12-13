"""cli_exec.py — `henke exec`: runner com custódia (hash-chain exec_log.jsonl, LEDGER.json e âncora de ponta)."""
from __future__ import annotations

from contextlib import ExitStack, suppress
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import sys
import tempfile

from henke.cli_exec_proc import (  # noqa: F401
    _audit_ledger_mod,
    _kill_process_tree,
    _resolve_exec_timeout,
    _run_capture_tree,
    is_test_command,
    parse_test_runner_output,
)
from henke.cli_kernel import _now_iso
from henke.rs_io import _file_lock
from henke.state_paths import sanitized_child_env
from henke.winpath import canonical_path, is_reparse_path, resolve_filesystem_path


def _absolute_state_path(path: Path) -> Path:
    return canonical_path(Path(os.path.abspath(path)), extended=False)


def _lexical_under_root(path: Path, raw_root: Path, resolved_root: Path) -> Path:
    """Normaliza prefixos 8.3 de `repo_root` preservando symlinks/junctions léxicos internos."""
    abs_p = _absolute_state_path(path)
    abs_raw_root = _absolute_state_path(raw_root)
    try:
        rel = abs_p.relative_to(abs_raw_root)
        return canonical_path(resolved_root / rel, extended=False)
    except ValueError:
        return abs_p


def _validated_coverage_config(repo_root: Path) -> str | None:
    cfg = os.environ.get("HENKE_COVERAGE_CONFIG")
    if not cfg:
        return None
    p = Path(cfg)
    if not p.is_absolute():
        return None
    try:
        for cur in (p, *p.parents):
            if is_reparse_path(cur):
                return None
        st = p.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            return None
        resolved_cfg = resolve_filesystem_path(p)
        resolved_repo = resolve_filesystem_path(repo_root)
        if resolved_cfg.is_relative_to(resolved_repo):
            return None
        return str(resolved_cfg)
    except (OSError, ValueError):
        return None


def _inspect_external_targets(ledger_path: Path, exec_log_path: Path) -> None:
    checked_dirs: set[Path] = set()
    for target in (ledger_path, exec_log_path):
        abs_t = Path(os.path.abspath(target))
        for cur in (abs_t, Path(str(abs_t) + ".lock"), *abs_t.parents):
            if cur in checked_dirs:
                continue
            if is_reparse_path(cur):
                raise ValueError(f"symlink/reparse point não é seguido: {cur}")
            checked_dirs.add(cur)
        for cand in (abs_t, Path(str(abs_t) + ".lock")):
            try:
                st = cand.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(st.st_mode):
                raise ValueError(f"tipo de arquivo inválido: {cand}")
            if st.st_nlink != 1:
                raise ValueError(f"hardlink recusado: {cand}")


def _ledger_canon_key(item: object, default_cwd: str) -> tuple[str, tuple[str, ...], str] | None:
    if not isinstance(item, dict):
        return None
    cwd_raw = item.get("cwd") or default_cwd
    try:
        cwd_norm = os.path.normcase(str(resolve_filesystem_path(Path(str(cwd_raw)))))
    except (OSError, ValueError):
        cwd_norm = os.path.normcase(str(cwd_raw))
    argv_res = item.get("argv_resolvido")
    if isinstance(argv_res, list) and argv_res:
        tok0 = os.path.normcase(str(argv_res[0]))
        return ("argv", (tok0, *(str(x) for x in argv_res[1:])), cwd_norm)
    cmd_s = str(item.get("cmd", "")).strip()
    if cmd_s:
        return ("cmd", tuple(cmd_s.split()), cwd_norm)
    return None


def _normalize_local_target(path: Path, state: Path) -> Path:
    lexical = _absolute_state_path(path)
    if lexical.is_relative_to(state):
        return lexical
    # Preserve an explicit alias into local state without following the alias
    # again at append. Lexically local inputs must still pass reparse checks.
    resolved = _absolute_state_path(path.resolve())
    return resolved if resolved.is_relative_to(state) else path


def _inspect_implicit_state(repo_root: Path, ledger_path: Path, exec_log_path: Path):
    """Validate repo-local state without following links and return its identity."""
    from henke.agent_bootstrap import _safe_file
    from henke.state_paths import state_dir

    root = canonical_path(resolve_filesystem_path(repo_root), extended=False)
    state = root / ".henke"
    state_key = os.path.normcase(os.path.abspath(state))

    def local(path: Path) -> bool:
        candidate = os.path.normcase(os.path.abspath(path))
        try:
            return os.path.commonpath((state_key, candidate)) == state_key
        except ValueError:
            return False

    targets = [_lexical_under_root(p, repo_root, root) for p in (ledger_path, exec_log_path)]
    events_root = _lexical_under_root(state_dir(root), repo_root, root)
    use_local_state = local(events_root) or any(local(p) for p in targets)
    if not use_local_state:
        return None
    paths = []
    if local(events_root):
        paths.extend((events_root / "events.jsonl", events_root / "events.jsonl.lock"))
    for path in targets:
        if local(path):
            paths.extend((path, Path(str(path) + ".lock")))
    for path in paths:
        _safe_file(path, root)
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if info.st_nlink != 1:
            raise ValueError(f"hardlink recusado: {path}")
    try:
        info = state.lstat()
    except FileNotFoundError:
        return None
    if not info.st_ino:
        raise ValueError(f"identidade do diretório de estado indisponível: {state}")
    return info.st_dev, info.st_ino


def _pin_windows_state_dirs(opened: ExitStack, repo_root: Path,
                            ledger_path: Path, exec_log_path: Path) -> None:
    """Keep the repository's state directories in place until persistence ends."""
    if os.name != "nt":
        return

    import ctypes
    from ctypes import wintypes
    from henke.state_paths import state_dir
    from henke.winpath import is_reparse_path

    root = repo_root.absolute()
    state = root / ".henke"
    dirs = {
        _absolute_state_path(path)
        for path in (state_dir(root), ledger_path.parent, exec_log_path.parent)
    }
    local_dirs = {path for path in dirs if path.is_relative_to(state)}
    if not local_dirs:
        return
    parents = {root}
    for directory in local_dirs:
        parents.add(directory)
        parents.update(p for p in directory.parents if p.is_relative_to(state))

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                       wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    file_share_read = 1
    open_existing = 3
    open_directory_no_follow = 0x02000000 | 0x00200000
    invalid_handle = wintypes.HANDLE(-1).value

    for directory in sorted(parents, key=lambda p: len(p.parts)):
        if directory != root:
            directory.mkdir(exist_ok=True)
        handle = create(str(canonical_path(directory)), 0, file_share_read, None,
                        open_existing, open_directory_no_follow, None)
        if handle == invalid_handle:
            raise ctypes.WinError(ctypes.get_last_error())
        opened.callback(close, handle)
        if is_reparse_path(directory) or not directory.is_dir():
            raise ValueError(f"diretório de estado inválido: {directory}")


def _write_exec_ledger(path: Path, entries: list[dict] | bytes) -> None:
    payload = entries if isinstance(entries, bytes) else (
        json.dumps(entries, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent,
                                         prefix=".ledger-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _compute_exec_code_snapshot(repo_root: Path) -> str:
    from henke.rs_git import compute_repo_code_snapshot

    snap = compute_repo_code_snapshot(repo_root)
    if snap is None:
        raise ExecLogError(
            f"TOCTOU-REPO-DRIFT: falha ao calcular snapshot do repositório '{repo_root}'"
        )
    return snap


def _verify_exec_snapshot(repo_root: Path, pre_snap: str) -> str:
    post_snap = _compute_exec_code_snapshot(repo_root)
    if post_snap != pre_snap:
        raise ExecLogError(
            f"TOCTOU-REPO-DRIFT: código/testes alterados durante henke exec "
            f"(antes={pre_snap[:12]}, depois={post_snap[:12]})"
        )
    return post_snap


class ExecLogError(RuntimeError):
    """Falha de custódia na escrita canônica do ``exec_log.jsonl``."""


def append_exec_log_entry(
    repo_root: Path,
    *,
    cmd: str,
    cmd_tokens: list[str],
    argv_resolvido: list[str],
    exit_code: int,
    stdout_sha256: str,
    timed_out: bool = False,
    testes_descobertos: int = 0,
    testes_passados: int = 0,
    evidence_reason: str = "",
    run_id: str | None = None,
    gate: str | None = None,
    exec_log_path: Path | None = None,
    ledger_path: Path | None = None,
    is_test_invocation: bool = False,
    mirror_event: bool = True,
    current_identity: object | None = None,
    code_snapshot_sha256: str | None = None,
) -> tuple[int, str, dict]:
    """Escreve UMA entrada canônica em ``exec_log.jsonl`` — fonte única de escrita.

    Preserva o histórico: mesma cadeia ``prev_hash`` → ``entry_hash``, mesma
    âncora de ponta (``exec-tips``), mesma recusa de log corrompido/truncado e
    de gênese plantada. Leitura da ponta/âncora e append acontecem sob o MESMO
    lock (concorrência não vê estado intermediário).

    Devolve ``(seq, entry_hash, entry)``: ``seq`` é o índice 0-based da linha
    gravada — é o ``exec_log_seq`` que ``record_gate`` confere (§2.14.2).
    Falha de custódia levanta :class:`ExecLogError` — o chamador decide o
    veredito (fail-closed: portão sem vínculo NÃO vira verde).
    """
    from henke import run_state as _rs

    repo_root = Path(repo_root)
    if exec_log_path is None:
        exec_log_path = repo_root / ".henke" / "exec_log.jsonl"
    if ledger_path is None:
        ledger_path = repo_root / ".henke" / "LEDGER.json"
    ledger_written = False
    ledger_before: bytes | None = None
    with ExitStack() as opened:
        try:
            _pin_windows_state_dirs(opened, repo_root, ledger_path, exec_log_path)
            pinned_identity = _inspect_implicit_state(repo_root, ledger_path, exec_log_path)
            if current_identity is not None and pinned_identity != current_identity:
                raise ValueError("diretório de estado mudou antes do lock")
            local_log = Path(os.path.abspath(exec_log_path)).is_relative_to(
                repo_root.absolute() / ".henke")
            opened.enter_context(_file_lock(
                exec_log_path, pinned_parent=os.name == "nt" and local_log))
            locked_identity = _inspect_implicit_state(repo_root, ledger_path, exec_log_path)
            if pinned_identity is not None and locked_identity != pinned_identity:
                raise ValueError("diretório de estado mudou ao obter o lock")
            canonical_log = repo_root / ".henke" / "exec_log.jsonl"
            _is_canonical = os.path.normcase(os.path.abspath(exec_log_path)) == (
                os.path.normcase(os.path.abspath(canonical_log)))
        except (OSError, ValueError) as exc:
            raise ExecLogError(f"STATE-PATH-UNSAFE: {exc}") from exc
        prev_hash = "0" * 64
        _last = None
        try:
            log_before = exec_log_path.stat()
        except FileNotFoundError:
            log_before = None
        # A3 (banca v16): log DELETADO regenerava gênese e re-ancorava a ponta —
        # história inteira apagada sem vestígio. Se a âncora diz que já existiu
        # execução, gênese nova é forja.
        _ext_state_root = _absolute_state_path(exec_log_path.parent)
        _origin_unanchored = False
        if log_before is None or not log_before.st_size:
            if _is_canonical:
                _tip = _rs.load_exec_tip(repo_root)
            else:
                from henke.rs_custody import load_exec_tip as _load_ext_tip
                _tip = _load_ext_tip(repo_root, state_root=_ext_state_root)
            if _tip is not None:
                raise ExecLogError(
                    "exec_log ausente/vazio mas âncora de ponta existe — log foi "
                    "apagado/truncado. Recusado; restaure o log ou reset explícito.")
        if log_before is not None and log_before.st_size and stat.S_ISREG(log_before.st_mode):
            try:
                import importlib.util as _ilu
                _al_p = Path(__file__).resolve().with_name("audit_ledger.py")
                _spec = _ilu.spec_from_file_location("henke_audit_ledger", str(_al_p))
                _al_mod = _ilu.module_from_spec(_spec) if _spec else None
                if _al_mod is not None:
                    _spec.loader.exec_module(_al_mod)  # type: ignore[union-attr]
                _vlc = getattr(_al_mod, "verify_log_chain", None)
            except Exception:
                _vlc = None  # type: ignore[assignment]
            if _vlc is None:
                raise ExecLogError(
                    "verify_log_chain indisponível — append no log recusado.")
            _eff_st = repo_root / ".henke" if _is_canonical else _ext_state_root
            _chain_errors, _last = _vlc(
                exec_log_path,
                repo_root=repo_root,
                state_root=_eff_st,
                allow_unanchored_append=True,
            )
            try:
                from henke.rs_custody import (
                    is_exec_tip_unanchored as _is_tip_unanchored,
                    load_v2_seal as _load_v2_seal,
                )
                _seal = _load_v2_seal(repo_root, state_root=_eff_st)
                _tip_was_unanchored = _is_tip_unanchored(repo_root, state_root=_eff_st)
            except (ImportError, OSError, ValueError):
                _seal = None
                _tip_was_unanchored = False
            if isinstance(_seal, dict) and _seal.get("certified") is False:
                print(
                    "AVISO: [UNVERIFIED] UNANCHORED-HISTORY-EXCEPTION ativo neste estado — "
                    "o histórico v2 anterior permanece não certificado (audit_ledger reprovará).",
                    file=sys.stderr,
                )
            if _chain_errors:
                for _e in _chain_errors[:5]:
                    print(f"ERRO: {_e}", file=sys.stderr)
                raise ExecLogError(
                    "exec_log existente falhou a verificação de integridade — append "
                    "recusado (remova o log corrompido explicitamente se for recomeçar).")
            try:
                lines = [
                    ln.strip()
                    for ln in exec_log_path.read_text(encoding="utf-8").splitlines()
                    if ln.strip()
                ]
                if lines:
                    last_obj = json.loads(lines[-1])
                    prev_hash = str(last_obj.get("entry_hash", prev_hash))
                _origin_unanchored = bool(lines) and (
                    (isinstance(_seal, dict) and _seal.get("certified") is False)
                    or _tip_was_unanchored
                )
                if _last is not None and prev_hash != _last:
                    raise ExecLogError(
                        "exec_log mudou entre a verificação da cadeia e o append "
                        "(ponta divergente) — append recusado.")
            except ExecLogError:
                raise
            except Exception as exc:
                raise ExecLogError(
                    f"Log de execução corrompido em '{exec_log_path}': {exc}") from exc

        # seq = índice 0-based da linha que será gravada (o lock garante estabilidade).
        try:
            _seq = len(exec_log_path.read_text(encoding="utf-8").splitlines())
        except FileNotFoundError:
            _seq = 0

        # F-05: schema verbatim de PROTOCOLO §6 — o comando digitado
        # (`args`), o argv efetivamente executado e o executável resolvido são
        # gravados; " ".join() era só display e perdia aspas/escapes.
        resolved_exe = argv_resolvido[0] if argv_resolvido else None
        # snapshot = identidade de replay do que executou (argv resolvido
        # + cwd + binário) — PROTOCOLO §6 exige o campo.
        ctx_snapshot = hashlib.sha256(json.dumps({
            "argv_resolvido": list(argv_resolvido),
            "cwd": str(repo_root),
            "executavel_resolvido": resolved_exe,
        }, sort_keys=True).encode("utf-8")).hexdigest()
        log_entry = {
            "timestamp": _now_iso(),
            "cmd": cmd,
            "args": list(cmd_tokens),
            "cwd": str(repo_root),
            "shell": False,
            "executavel_resolvido": resolved_exe,
            "argv_resolvido": list(argv_resolvido),
            "snapshot": ctx_snapshot,
            "exit": int(exit_code),
            "timed_out": bool(timed_out),
            "testes_descobertos": int(testes_descobertos),
            "testes_passados": int(testes_passados),
            # P0-02: por que a evidência vale/não vale — auditável.
            "evidence_reason": evidence_reason,
            "stdout_sha256": stdout_sha256,
            "prev_hash": prev_hash,
        }
        # E2 (§2.14.2): vínculo de execução produzido AQUI, no momento da
        # execução efetiva, pelo escritor canônico. `record_gate` confere
        # depois; se ele escrevesse o próprio vínculo, a prova seria
        # circular. Campos ausentes = execução que não é de portão —
        # registro histórico segue válido, mas `record_gate` recusa
        # (`GATE-EXEC-UNLINKED`). `cmd`/`exit` NÃO são renomeados:
        # audit_ledger.py lê a cadeia prev_hash/entry_hash.
        if run_id:
            log_entry["run_id"] = str(run_id)
        if gate:
            log_entry["gate"] = str(gate)
        if code_snapshot_sha256:
            log_entry["code_snapshot_sha256"] = str(code_snapshot_sha256)
        # r4-A: o pipe (prev|cmd|exit|…|reason) deixava args/cwd/snapshot
        # FORA do hash — forjá-los mantinha entry_hash e âncora. Hash do
        # registro inteiro (fórmula JSON que o verificador já aceita).
        entry_hash = hashlib.sha256(json.dumps(
            log_entry, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        log_entry["entry_hash"] = entry_hash
        # A1 (banca v11): valida/carrega o ledger ANTES do append —
        # a falha aqui não precisa de rollback porque a linha nova ainda
        # não existe. Antes, ledger corrompido wedgia o exec_log para
        # sempre (linha extra sem tip-update).
        _ledger_pre: list[dict] | None = None
        if is_test_invocation:
            _ledger_pre = []
            try:
                ledger_before = ledger_path.read_bytes()
                loaded = json.loads(ledger_before.decode("utf-8"))
                if not isinstance(loaded, list):
                    raise ExecLogError(
                        f"Formato inválido em '{ledger_path}' (esperava lista JSON).")
                _ledger_pre = loaded
            except FileNotFoundError:
                pass
            except ExecLogError:
                raise
            except (OSError, ValueError) as exc:
                raise ExecLogError(f"Ledger corrompido em '{ledger_path}': {exc}") from exc

        try:
            exec_log_path.parent.mkdir(parents=True, exist_ok=True)
            mode = "x+b" if log_before is None else "r+b"
            f = opened.enter_context(open(
                exec_log_path, mode, buffering=0,
                opener=lambda path, flags: os.open(path, flags | os.O_APPEND),
            ))
            if _inspect_implicit_state(repo_root, ledger_path, exec_log_path) != locked_identity:
                raise ValueError("diretório de estado mudou ao abrir o log")
            info = os.fstat(f.fileno())
            if log_before is not None and (
                    not os.path.samestat(info, log_before)
                    or (info.st_size, info.st_mtime_ns) != (log_before.st_size, log_before.st_mtime_ns)):
                raise ValueError("arquivo do log mudou após a leitura")
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or is_reparse_path(exec_log_path)
                    or not os.path.samestat(info, exec_log_path.lstat())):
                raise ValueError("arquivo do log mudou durante a abertura")
            _pre_size = info.st_size
        except (OSError, ValueError) as exc:
            raise ExecLogError(f"falha ao abrir exec_log: {exc}") from exc
        try:
            line = (json.dumps(log_entry, ensure_ascii=False) + os.linesep).encode("utf-8")
            if f.write(line) != len(line):
                raise OSError("gravação parcial do exec_log")
            os.fsync(f.fileno())
            if _ledger_pre is not None:
                ledger_item = {
                    "cmd": cmd,
                    "args": list(cmd_tokens),
                    "cwd": str(repo_root),
                    "shell": False,
                    "executavel_resolvido": resolved_exe,
                    "argv_resolvido": list(argv_resolvido),
                    "snapshot": ctx_snapshot,
                    "exit": int(exit_code),
                    "testes_descobertos": int(testes_descobertos),
                    "testes_passados": int(testes_passados),
                    "stdout_sha256": stdout_sha256,
                    "entry_hash": entry_hash,
                }
                if code_snapshot_sha256:
                    ledger_item["code_snapshot_sha256"] = str(code_snapshot_sha256)
                new_key = _ledger_canon_key(ledger_item, str(repo_root))
                cmd_fallback_key = ("cmd", tuple(cmd.split()), os.path.normcase(str(repo_root)))
                had_prior_match = any(
                    _ledger_canon_key(existing, str(repo_root)) in (new_key, cmd_fallback_key)
                    for existing in _ledger_pre
                )
                if _should_update_ledger(ledger_item, testes_descobertos, exit_code, had_prior_match):
                    filtered = [
                        existing for existing in _ledger_pre
                        if _ledger_canon_key(existing, str(repo_root)) not in (new_key, cmd_fallback_key)
                    ]
                    _write_exec_ledger(ledger_path, filtered + [ledger_item])
                    ledger_written = True

            _tip_kwargs = {"unanchored_origin": True} if _origin_unanchored else {}
            if _is_canonical:
                _rs.record_exec_tip(repo_root, entry_hash, **_tip_kwargs)
            else:
                from henke.rs_custody import record_exec_tip as _record_ext_tip
                _record_ext_tip(
                    repo_root, entry_hash, state_root=_ext_state_root, **_tip_kwargs
                )
        except (OSError, ValueError) as exc:
            try:
                f.truncate(_pre_size)
                os.fsync(f.fileno())
            except OSError as rollback_exc:
                print(f"ERRO: falha ao restaurar exec_log: {rollback_exc}", file=sys.stderr)
            if ledger_written:
                try:
                    if ledger_before is None:
                        ledger_path.unlink(missing_ok=True)
                    else:
                        _write_exec_ledger(ledger_path, ledger_before)
                except OSError as rollback_exc:
                    print(f"ERRO: falha ao restaurar ledger: {rollback_exc}", file=sys.stderr)
            raise ExecLogError(f"falha de custódia do exec_log: {exc}") from exc
        # O log já foi confirmado. Espelha o evento sob o mesmo lock,
        # sem reverter a evidência principal se o espelho falhar.
        if mirror_event:
            try:
                from henke.event_store import append_event
                from henke.state_paths import state_dir
                sdir_now = _absolute_state_path(state_dir(repo_root))
                if not _is_canonical and sdir_now.is_relative_to(repo_root.absolute() / ".henke"):
                    prev_sdir_env = os.environ.get("HENKE_STATE_DIR")
                    os.environ["HENKE_STATE_DIR"] = str(_ext_state_root)
                    try:
                        append_event(repo_root, "exec", {"origin": "exec_log", "entry": log_entry},
                                     pinned_parent=False)
                    finally:
                        if prev_sdir_env is None:
                            os.environ.pop("HENKE_STATE_DIR", None)
                        else:
                            os.environ["HENKE_STATE_DIR"] = prev_sdir_env
                else:
                    pinned_events = os.name == "nt" and sdir_now.is_relative_to(
                        repo_root.absolute() / ".henke")
                    append_event(repo_root, "exec", {"origin": "exec_log", "entry": log_entry},
                                 pinned_parent=pinned_events)
            except Exception as exc:
                with suppress(OSError, ValueError):
                    print(f"AVISO: event_store mirror falhou: {exc}", file=sys.stderr)
    return int(_seq), entry_hash, log_entry


def record_gate_with_exec_link(
    run_path: Path,
    gate_name: str,
    exit_code: int,
    summary: str = "",
    *,
    command: str,
    evidence_file: str | Path,
    external: bool = False,
    manual: bool = False,
    is_test_invocation: bool = False,
    testes_descobertos: int = 0,
    testes_passados: int = 0,
    evidence_reason: str = "",
) -> dict:
    """Produtor de portão: grava a LINHA CANÔNICA e depois registra o veredito.

    E2 §2.14.2 — o vínculo de execução é escrito pelo escritor canônico
    (:func:`append_exec_log_entry`) no momento da execução efetiva;
    ``record_gate`` apenas CONFERE os cinco campos (``run_id``, ``gate``,
    ``command``, ``exit_code``, ``stdout_sha256``). Sem a linha, o portão não
    vira verde (``GATE-EXEC-UNLINKED``).

    É o atalho de quem **produz** a evidência: o produtor grava o artefato,
    chama esta função e o vínculo nasce da execução que ele acabou de fazer —
    nunca do próprio ``record_gate`` (prova circular).
    """
    from henke.rs_io import _repo_root_for_run
    from henke.rs_mutations import record_gate

    if manual:
        raise ValueError(
            "GATE-MANUAL-NOT-EXECUTABLE: atestado manual não tem execução "
            "efetiva — use `record_gate(..., manual=True)` sem comando."
        )
    raw_run_p = Path(run_path)
    state_root = raw_run_p.parent.parent
    ev_path = Path(str(evidence_file))
    evidence_sha = hashlib.sha256(ev_path.read_bytes()).hexdigest()
    repo_r = _repo_root_for_run(raw_run_p)
    if repo_r is None:
        repo_r = state_root.parent
    try:
        tokens = shlex.split(str(command))
    except ValueError:
        tokens = []
    tokens = tokens or [str(command)]
    seq, _entry_hash, _entry = append_exec_log_entry(
        repo_r,
        cmd=str(command),
        cmd_tokens=tokens,
        argv_resolvido=list(tokens),
        exit_code=int(exit_code),
        stdout_sha256=evidence_sha,
        testes_descobertos=int(testes_descobertos),
        testes_passados=int(testes_passados),
        evidence_reason=evidence_reason,
        run_id=raw_run_p.stem,
        gate=gate_name,
        exec_log_path=state_root / "exec_log.jsonl",
        ledger_path=state_root / "LEDGER.json",
        is_test_invocation=is_test_invocation,
    )
    return record_gate(
        raw_run_p,
        gate_name,
        int(exit_code),
        summary,
        command=str(command),
        evidence_file=ev_path,
        external=external,
        manual=False,
        exec_log_seq=seq,
    )


def find_exec_log_entry(
    exec_log_path: Path,
    *,
    run_id: str,
    gate: str,
    min_seq: int = 0,
) -> tuple[int, dict] | None:
    """Localiza a ÚLTIMA entrada do ``exec_log.jsonl`` com ``(run_id, gate)``.

    É só uma *dica* de índice: a conferência dos cinco campos é de
    ``record_gate`` (``rs_mutations._verify_exec_log_link``) — quem decide é
    o verificador, não esta busca.
    """
    try:
        raw = Path(exec_log_path).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None
    found: tuple[int, dict] | None = None
    for idx, line in enumerate(raw.splitlines()):
        if idx < min_seq or not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        if str(rec.get("run_id", "")) == str(run_id) and str(rec.get("gate", "")) == str(gate):
            found = (idx, rec)
    return found


def _should_update_ledger(
    ledger_item: dict, testes_descobertos: int, exit_code: int, had_prior_match: bool
) -> bool:
    """LEDGER.json só recebe entradas canonicamente auditáveis por audit_ledger.py."""
    from henke import audit_ledger

    if not audit_ledger.is_test_cmd(audit_ledger._full_command_str(ledger_item)):
        return False
    return testes_descobertos > 0 or int(exit_code) != 0 or had_prior_match


def _child_pythonutf8() -> str:
    return "0" if os.name == "nt" and os.environ.get("PYTHONUTF8") != "1" else "1"


def _cmd_exec(
    repo_root: Path,
    ledger_path: Path,
    exec_log_path: Path,
    cmd_tokens: list[str],
    cli_timeout: float | None = None,
) -> int:
    if cmd_tokens and cmd_tokens[0] == "--":
        cmd_tokens = cmd_tokens[1:]
    if not cmd_tokens:
        print("ERRO: informe o comando a executar após 'henke exec -- <comando>'.", file=sys.stderr)
        return 2
    if cli_timeout is not None and cli_timeout <= 0:
        print("ERRO: --timeout deve ser um número positivo de segundos.", file=sys.stderr)
        return 2

    try:
        repo_root = _absolute_state_path(repo_root.resolve())
        state = repo_root / ".henke"
        ledger_path = _normalize_local_target(ledger_path, state)
        exec_log_path = _normalize_local_target(exec_log_path, state)
        state_identity = _inspect_implicit_state(repo_root, ledger_path, exec_log_path)
        if state_identity is None:
            _inspect_external_targets(ledger_path, exec_log_path)
    except (OSError, ValueError) as exc:
        print(f"STATE-PATH-UNSAFE: {exc}", file=sys.stderr)
        return 2

    cmd_str = " ".join(cmd_tokens).strip()
    exec_tokens = list(cmd_tokens)
    valid_cov_cfg = _validated_coverage_config(repo_root)
    # M5/H3 (banca v13) + Delta-F5: fonte única — sanitized_child_env cobre
    # GIT_*/loader-hooks de todos os toolchains (PYTHON*/NODE_*/JAVA_*/
    # DOTNET_*/GOFLAGS/RUST*/CARGO_/GEM_HOME/PERL5/PHP/BUNDLE_/PSModulePath/
    # ComSpec/PATHEXT/CDPATH...) e o PATH sem entradas do repo. A lista local
    # divergia do helper canônico (AUD-02: PSModulePath/ComSpec/CARGO_ etc.
    # escapavam por aqui).
    child_env = sanitized_child_env(repo_root)
    # Extras do exec — o que o helper genérico ainda mantém: PYTEST_*/
    # COVERAGE_* mintam evidência de runner; PWD/OLDPWD enganam tools que
    # leem cwd por env; RUBYLIB/CLASSPATH são loader-hooks de runtime.
    child_env = {
        k: v for k, v in child_env.items()
        if not (k.upper().startswith(("PYTEST_", "COVERAGE_"))
                or k.upper() in ("PWD", "OLDPWD", "RUBYLIB", "CLASSPATH", "HENKE_COVERAGE_CONFIG"))
    }
    if valid_cov_cfg is not None:
        child_env["HENKE_COVERAGE_CONFIG"] = valid_cov_cfg
    _rr: Path | None = None
    try:
        _rr = repo_root.resolve()
    except (OSError, ValueError):
        _rr = None
    if exec_tokens:
        # A2 (banca v14): recusa repo-resident era Windows-only — execvp no
        # POSIX resolvia o plantado por PATH. `which` roda em toda plataforma.
        resolved = shutil.which(exec_tokens[0], path=child_env.get("PATH"))
        if resolved:
            # H3 (banca v13): o resolvido dentro do repo é o impostor
            # plantado — recusar, nunca executar.
            try:
                _res = Path(resolved).resolve()
                if _rr is not None and (_res == _rr or _rr in _res.parents):
                    print(
                        f"ERRO: '{exec_tokens[0]}' resolve para binário dentro "
                        f"do repo ({_res}) — recusado (path poisoning).",
                        file=sys.stderr)
                    return 2
            except OSError:
                pass
            exec_tokens[0] = resolved
        elif (os.name == "nt" and not resolved
              and exec_tokens[0].lower() in ("echo", "dir", "type", "cls")):
            # A6 (banca v14): `cmd /c` re-parseia o rabo — `echo ok & calc`
            # executava o segundo comando mesmo com builtin "inocente".
            if any(re.search(r"[&|<>^%\"]", str(t)) for t in exec_tokens):
                print("ERRO: metacaractere de shell (&|<>) em comando builtin "
                      "— recusado (cmd /c re-parseia o rabo).", file=sys.stderr)
                return 2
            exec_tokens = ["cmd.exe", "/c"] + exec_tokens
        elif os.name == "nt" and not resolved:
            # A6 (banca v15): CreateProcess busca pelo PATH do PAI, não pelo
            # env sanitizado — which-miss executava o plantado via PATH pai.
            print(f"ERRO: '{exec_tokens[0]}' não resolve no PATH sanitizado "
                  "— recusado (binário poderia ser plantado no repo).",
                  file=sys.stderr)
            return 2
        elif not resolved:
            # BANCA-C1: which-miss no POSIX caía direto no execvpe — `./x.sh`
            # resolvia contra cwd=repo_root e executava o binário plantado,
            # ainda logado como comando auditado. Caminho explícito (ou
            # absoluto) para dentro do repo é recusado em toda plataforma.
            # +revisão cega: bare-name (`pytest` ausente) não é caminho —
            # só checa tokens com separador/ponto (fail-open do diagnóstico).
            # banca-v18 (rev B-F1): bare-name com PATH sanitizado VAZIO —
            # execvpe trata entrada vazia como CWD → busca `repo_root/pytest`
            # e executa o plantado. which-miss de nome puro vira recusa igual
            # ao Windows (comando ausente = diagnóstico, nunca execução).
            _tok_s = exec_tokens[0]
            if not (os.sep in _tok_s or "/" in _tok_s
                    or _tok_s.startswith(".") or Path(_tok_s).is_absolute()):
                print(f"ERRO: '{_tok_s}' não resolve no PATH sanitizado "
                      "— recusado (PATH vazio faria execvpe buscar no "
                      "repo).", file=sys.stderr)
                return 2
            _tok = Path(_tok_s)
            _cand = _tok if _tok.is_absolute() else (
                (_rr / _tok) if _rr is not None else _tok)
            try:
                _cr = _cand.resolve()
                if (_cr.exists() and _rr is not None
                        and (_cr == _rr or _rr in _cr.parents)):
                    print(
                        f"ERRO: '{exec_tokens[0]}' resolve para caminho "
                        f"dentro do repo ({_cr}) — recusado "
                        "(repo-resident exec).",
                        file=sys.stderr)
                    return 2
            except OSError:
                pass
    child_env["PYTHONUTF8"] = _child_pythonutf8()
    child_env["PYTHONIOENCODING"] = "utf-8"
    # F-07 (banca v8): CWD poisoning — binário plantado no worktree não pode
    # ser resolvido como o comando pedido (`henke exec -- npm` num repo com
    # npm.cmd forjado executaria o plantado).
    child_env["NoDefaultCurrentDirectoryInExePath"] = "1"
    timeout_sec = _resolve_exec_timeout(repo_root, cli_timeout)
    try:
        _pre_exec_snap = _compute_exec_code_snapshot(repo_root)
    except (ExecLogError, OSError, ValueError) as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2

    try:
        # DS-12: subprocess.run(timeout) abandona netos — Popen + nova sessão
        # + kill de árvore; o timeout é registrado no ledger abaixo (exit 124),
        # não some num early-return sem rastro.
        rc, raw_out, raw_err, timed_out = _run_capture_tree(
            exec_tokens, cwd=repo_root, env=child_env, timeout_sec=timeout_sec)
    except OSError as exc:
        print(f"ERRO ao executar '{cmd_str}': {exc}", file=sys.stderr)
        return 2

    try:
        current_identity = _inspect_implicit_state(repo_root, ledger_path, exec_log_path)
        if state_identity is not None and current_identity != state_identity:
            raise ValueError("diretório de estado mudou durante a execução")
        if current_identity is None:
            _inspect_external_targets(ledger_path, exec_log_path)
    except (OSError, ValueError) as exc:
        print(f"STATE-PATH-UNSAFE: {exc}", file=sys.stderr)
        return 2

    # B9 (banca v13): sha cobria texto com errors="replace" — byte-streams
    # distintos colidiam em U+FFFD. Hash sobre os BYTES capturados.
    out_text = raw_out.decode("utf-8", errors="replace")
    err_text = raw_err.decode("utf-8", errors="replace")
    if out_text:
        sys.stdout.write(out_text)
    if err_text:
        sys.stderr.write(err_text)

    stdout_sha256 = hashlib.sha256(raw_out + raw_err).hexdigest()
    # DS-1 + P0-02: contrato TIPADO de evidência (henke/exec_contract.py) —
    # `henke exec -- echo "10 passed"` nunca minta (is_test=False → zeros);
    # rc≠0 com placar perfeito zera (w7); contagens só existem p/ runner
    # reconhecido. `reason` fica no ledger p/ auditoria do PORQUÊ.
    try:
        from henke.exec_contract import evaluate_execution as _eval_exec
    except ImportError:
        try:
            from exec_contract import evaluate_execution as _eval_exec  # type: ignore[no-redef]
        except ImportError:
            _eval_exec = None  # type: ignore[assignment]
    if _eval_exec is None:
        # Contrato indisponível = nenhuma evidência mintada (fail-closed).
        print("ERRO: exec_contract indisponível — execução não registrada.",
              file=sys.stderr)
        return 2
    _verdict = _eval_exec(cmd_str, rc, out_text, err_text)
    discovered, passed = _verdict.discovered, _verdict.passed

    # Lê prev_hash + append da entrada + LEDGER.json sob o MESMO lock
    # (read-modify-write atômico — concorrência não pode ver estado intermediário).
    # Escrita canônica ÚNICA: `append_exec_log_entry` — o mesmo caminho usado
    # pelos portões que gravam vínculo de execução (§2.14.2).
    try:
        _persisted_exit = rc if not timed_out else 124
        _code_snap = _verify_exec_snapshot(repo_root, _pre_exec_snap)
        _seq, _entry_hash, _log_entry = append_exec_log_entry(
            repo_root,
            cmd=cmd_str,
            cmd_tokens=list(cmd_tokens),
            argv_resolvido=list(exec_tokens),
            exit_code=_persisted_exit,
            stdout_sha256=stdout_sha256,
            timed_out=timed_out,
            testes_descobertos=discovered,
            testes_passados=passed,
            evidence_reason=_verdict.reason,
            run_id=os.environ.get("HENKE_RUN_ID", "").strip() or None,
            gate=os.environ.get("HENKE_GATE", "").strip() or None,
            exec_log_path=exec_log_path,
            ledger_path=ledger_path,
            is_test_invocation=bool(
                _verdict.is_test or is_test_command(cmd_tokens, cmd_str) or discovered > 0
            ),
            mirror_event=True,
            current_identity=current_identity,
            code_snapshot_sha256=_code_snap,
        )
    except (ExecLogError, TimeoutError, OSError) as exc:
        # banca-v18 (rev B-F12): OSError de _file_lock (mkdir EACCES/ELOOP
        # no .henke) escapava como traceback exit 1 — falha de infra é
        # diagnóstico padronizado, não crash.
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2

    # Zero testes descobertos NUNCA pode ser tratado como verde — "Ran 0 tests" é
    # tão perigoso quanto suíte ausente (falso-verde do audit do Kimi).
    if is_test_command(cmd_tokens, cmd_str) and discovered <= 0:
        print(
            "ERRO: comando de teste executado mas 0 testes descobertos — "
            "a run não pode fechar sem teste real.",
            file=sys.stderr,
        )
        return 2

    if timed_out:
        # timeout registrado no exec_log (exit 124 + timed_out) acima —
        # infra: sai 2, não o rc do filho (que pode nem ter terminado).
        print(f"ERRO: Comando expirou após {timeout_sec}s: '{cmd_str}'",
              file=sys.stderr)
        return 2
    return rc
