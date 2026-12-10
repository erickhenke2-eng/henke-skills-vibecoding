"""rs_io.py — Persistência atômica, lock interprocessos e higiene de paths de run_state."""
from __future__ import annotations

import contextlib
from datetime import datetime, timezone
import json
import os
os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")  # CWD-poisoning (banca v10 A2)
from pathlib import Path
import stat
import sys
import tempfile
import threading
import time
from typing import Any

for _s in (sys.stdout, sys.stderr, sys.stdin):
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(encoding="utf-8")
        except Exception:
            pass

_PKG_ROOT = Path(__file__).resolve().parent.parent
if str(_PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(_PKG_ROOT))

from henke.winpath import (  # noqa: E402
    is_reparse_path,
    resolve_filesystem_path,
)

_LOCK_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, threading.Lock] = {}
_UNLINK_FAILED: set[str] = set()
_BOOT_SECRET_DIR = os.environ.get("HENKE_SECRET_DIR")
_BOOT_PROFILE_HOME = os.environ.get("APPDATA" if os.name == "nt" else "XDG_CONFIG_HOME")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_thread_lock(lock_key: str) -> threading.Lock:
    with _LOCK_GUARD:
        tlock = _THREAD_LOCKS.get(lock_key)
        if tlock is None:
            tlock = threading.Lock()
            _THREAD_LOCKS[lock_key] = tlock
        return tlock


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Grava ``data`` atomicamente com `.tmp` exclusivo por `(pid, thread, ns)`,
    loop `memoryview`, `os.fsync`, limpeza garantida e backoff curto no Windows."""
    raw_p = Path(path)
    if is_reparse_path(raw_p):
        raise ValueError(f"escrita atômica recusada em symlink/junction: {raw_p}")
    target = resolve_filesystem_path(raw_p)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_name = (
        f".{target.name}.{os.getpid()}.{threading.get_ident()}."
        f"{time.monotonic_ns()}.tmp"
    )
    tmp_path = target.with_name(tmp_name)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0)
    fd = os.open(str(tmp_path), flags)
    replace_key = f"replace:{os.path.normcase(str(target))}"
    try:
        try:
            view = memoryview(data)
            offset = 0
            while offset < view.nbytes:
                written = os.write(fd, view[offset:])
                if written <= 0:
                    raise OSError("gravação parcial de estado atômico")
                offset += written
            os.fsync(fd)
        finally:
            os.close(fd)
        # Serializa os.replace por arquivo-alvo entre threads do mesmo processo e
        # aplica backoff limitado (5+10+20+40+80 = 155ms <= 160ms, 6 tentativas)
        # contra leitores externos/AV no Windows (WinError 5 ou 32).
        with _get_thread_lock(replace_key):
            for attempt in range(6):
                try:
                    os.replace(str(tmp_path), str(target))
                    break
                except PermissionError as exc:
                    if (
                        os.name != "nt"
                        or getattr(exc, "winerror", None) not in (5, 32)
                        or attempt == 5
                    ):
                        raise
                    time.sleep(0.005 * (2 ** attempt))
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink()
        raise
    try:
        dfd = os.open(str(target.parent), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def _atomic_write_json(path: Path, data: Any) -> None:
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    atomic_write_bytes(path, payload)


def _pid_alive(pid: int) -> bool:
    """Dono do lock ainda existe? A1 (banca v14): `os.kill(pid,0)` no Windows
    mapeia sig 0 → GenerateConsoleCtrlEvent — injetava Ctrl+C num processo
    inocente com PID reciclado e sempre retornava vivo."""
    if os.name == "nt":
        try:
            _pid_i = int(pid)
            if not 0 < _pid_i < 2**32:
                return False
            import ctypes
            _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            h = _k32.OpenProcess(0x1000, False, _pid_i)
            if h:
                _k32.CloseHandle(h)
                return True
            return ctypes.get_last_error() == 5
        except (AttributeError, OSError, TypeError, ValueError, OverflowError):
            return True
    try:
        _pid_i = int(pid)
        if not 0 < _pid_i < 2**32:
            return False
        os.kill(_pid_i, 0)
        return True
    except PermissionError:
        return True
    except (OSError, OverflowError, TypeError, ValueError):
        return False


def _reap_same_pid_orphan_unlocked(lock_path: Path, lock_key: str, *, pinned_parent: bool) -> None:
    """Remove `<target>.lock` com `pid=<nosso>` apenas quando `tlock` já está
    preso pela thread atual (nenhuma outra thread deste processo detém o lock)."""
    if pinned_parent and lock_key not in _UNLINK_FAILED:
        return
    try:
        raw = lock_path.read_text(encoding="utf-8", errors="replace").strip()
        if raw == f"pid={os.getpid()}":
            lock_path.unlink()
            with _LOCK_GUARD:
                _UNLINK_FAILED.discard(lock_key)
    except OSError:
        pass


@contextlib.contextmanager
def _file_lock(target: Path, timeout: float = 10.0, poll: float = 0.05,
               *, pinned_parent: bool = False):
    """Lock interprocessos e intra-processo por arquivo-alvo (`<target>.lock`)."""
    target_p = Path(target)
    if pinned_parent:
        # Preserva contrato de pinned_parent=True sem invocar Path.resolve().
        norm_target = target_p.absolute()
        lock_key = os.path.normcase(os.path.abspath(os.fspath(norm_target)))
    else:
        norm_target = resolve_filesystem_path(target_p)
        lock_key = os.path.normcase(str(norm_target))
    lock_path = Path(str(norm_target) + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    deadline = time.monotonic() + timeout
    tlock = _get_thread_lock(lock_key)
    wait_s = max(0.0, deadline - time.monotonic())
    if not tlock.acquire(timeout=wait_s):
        raise TimeoutError(f"timeout aguardando lock de escrita: {lock_path}")

    try:
        _reap_same_pid_orphan_unlocked(lock_path, lock_key, pinned_parent=pinned_parent)
        fd: int | None = None
        while fd is None:
            try:
                fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                _stale = False
                _stat = None
                _raw = ""
                try:
                    if pinned_parent:
                        _stat = lock_path.lstat()
                        attributes = getattr(_stat, "st_file_attributes", 0)
                        if (not stat.S_ISREG(_stat.st_mode) or _stat.st_nlink != 1
                                or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                            raise ValueError(f"lock de estado inválido: {lock_path}")
                        with lock_path.open(encoding="utf-8", errors="replace") as stream:
                            opened = os.fstat(stream.fileno())
                            if not os.path.samestat(_stat, opened) or opened.st_nlink != 1:
                                raise ValueError(f"lock de estado mudou ao abrir: {lock_path}")
                            _raw = stream.read()
                    else:
                        _stat = lock_path.stat()
                        _raw = lock_path.read_text(encoding="utf-8", errors="replace")
                    _pid = None
                    if "=" in _raw:
                        try:
                            _pid = int(_raw.strip().split("=", 1)[-1])
                        except ValueError:
                            _pid = None
                    elif _raw.strip().isdigit():
                        _pid = int(_raw.strip())
                    if _pid is not None:
                        if _pid == os.getpid():
                            with _LOCK_GUARD:
                                _is_failed_unlink = lock_key in _UNLINK_FAILED
                            _stale = (not pinned_parent) or _is_failed_unlink
                        else:
                            _stale = not _pid_alive(_pid)
                    else:
                        _stale = (time.time() - _stat.st_mtime) > 30
                except OSError as exc:
                    if pinned_parent and not isinstance(exc, FileNotFoundError):
                        raise
                    _stale = True
                if _stale:
                    try:
                        _st2 = lock_path.lstat() if pinned_parent else lock_path.stat()
                        _same = (_stat is not None and (
                            (_st2.st_ino, _st2.st_ctime_ns, _st2.st_size)
                            == (_stat.st_ino, _stat.st_ctime_ns, _stat.st_size)))
                        if _same and _stat is not None and _stat.st_ino == 0 and not pinned_parent:
                            _same = _same and (
                                lock_path.read_text(
                                    encoding="utf-8", errors="replace") == _raw)
                        if _same:
                            lock_path.unlink()
                            with _LOCK_GUARD:
                                _UNLINK_FAILED.discard(lock_key)
                    except OSError:
                        pass
                    if time.monotonic() >= deadline:
                        raise TimeoutError(
                            f"timeout aguardando lock de escrita "
                            f"(stale irremovível): {lock_path}")
                    time.sleep(poll)
                    continue
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"timeout aguardando lock de escrita: {lock_path}")
                time.sleep(poll)
        _our_ino = None
        try:
            opened = os.fstat(fd)
            _our_ino = opened.st_ino
            if pinned_parent and (not _our_ino or opened.st_nlink != 1
                                  or not os.path.samestat(opened, lock_path.lstat())):
                raise ValueError(f"lock de estado mudou ao criar: {lock_path}")
            os.write(fd, f"pid={os.getpid()}\n".encode("utf-8"))
            yield
        finally:
            os.close(fd)
            try:
                _cur = (lock_path.lstat() if pinned_parent else lock_path.stat()).st_ino
                if pinned_parent:
                    _mine = bool(_our_ino) and _cur == _our_ino
                elif _our_ino == 0:
                    _mine = (lock_path.read_text(
                        encoding="utf-8", errors="replace").strip()
                        == f"pid={os.getpid()}")
                else:
                    _mine = _cur == _our_ino
                if _mine:
                    lock_path.unlink()
                    with _LOCK_GUARD:
                        _UNLINK_FAILED.discard(lock_key)
            except OSError:
                with _LOCK_GUARD:
                    _UNLINK_FAILED.add(lock_key)
    finally:
        tlock.release()


def _detect_cwd_repo() -> Path | None:
    try:
        cwd_r = resolve_filesystem_path(Path.cwd())
        for _up in (cwd_r, *cwd_r.parents):
            if (_up / ".git").exists() or (_up / ".henke").is_dir():
                return _up
    except OSError:
        return None
    return None


def _repo_root_for_run(run_path: Path) -> Path | None:
    """Deriva a raiz do repo de `<state_dir>/runs/<id>.json` (None fora desse layout).

    - Layout padrão `<repo>/.henke/runs/<id>.json`: retorna `<repo>` (exceto se
      existir sidecar local autêntico vinculando `state_dir` externo homônimo a
      outro `repo`).
    - Layout externo `<HENKE_STATE_DIR>/runs/<id>.json`: resolve `repo` apenas a
      partir do sidecar local confiável em `_config_dir()/anchors/`, nunca do
      JSON mutável da run sozinho.
    """
    try:
        p = resolve_filesystem_path(run_path)
    except (OSError, ValueError):
        return None
    if p.parent.name != "runs" or len(p.parents) < 2:
        return None
    state_r = p.parent.parent
    safe_id = _safe_run_id(p.stem)
    if safe_id:
        try:
            anchors_d = _config_dir() / "anchors"
            if anchors_d.is_dir():
                want_sd = os.path.normcase(str(state_r))
                for cand in sorted(anchors_d.glob(f"*-{safe_id}.json")):
                    try:
                        sc = json.loads(cand.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        continue
                    if (
                        isinstance(sc, dict)
                        and sc.get("run_id") == safe_id
                        and sc.get("state_dir") == want_sd
                        and isinstance(sc.get("repo"), str)
                        and sc["repo"].strip()
                    ):
                        return resolve_filesystem_path(sc["repo"])
        except (OSError, ValueError):
            pass
    if state_r.name == ".henke" and len(p.parents) >= 3:
        return state_r.parent
    return None


def _audit_repo_root(repo_root: Path | str | None) -> Path | None:
    """Raiz do repositório AUDITADO (a referência de confinamento da custódia).

    `repo_root` explícito vence; na ausência dele, cai no repositório do CWD
    (comportamento histórico). Nunca levanta: um `repo_root` ilegível é
    tratado como "repo desconhecido" — o confinamento mínimo (CWD) continua
    valendo.
    """
    if repo_root is None:
        return _detect_cwd_repo()
    try:
        return resolve_filesystem_path(Path(repo_root))
    except (OSError, TypeError, ValueError):
        return None


def _inside_repo(candidate: Path, repo: Path | None) -> bool:
    """True quando `candidate` é o próprio repo ou está dentro dele."""
    if repo is None:
        return False
    try:
        cand_r = resolve_filesystem_path(candidate)
        repo_r = resolve_filesystem_path(repo)
    except (OSError, TypeError, ValueError):
        return False
    return cand_r == repo_r or repo_r in cand_r.parents


def _config_dir(repo_root: Path | str | None = None) -> Path:
    """Diretório de config LOCAL do usuário — fora do repo auditado.

    Precedência:
      1. `HENKE_CONFIG_DIR` explícito (deve ser absoluto, sem reparse e fora do repo).
      2. `HENKE_SECRET_DIR` explícito: deriva `resolve_filesystem_path(HENKE_SECRET_DIR).parent`
         (simétrico a `state_paths.cache_root`), impedindo vazamento em `%APPDATA%\\henke`
         durante testes e auditorias isoladas.
      3. Perfil do SO (`%APPDATA%\\henke` ou `~/.config/henke`) com trava anti-envenenamento.

    `repo_root` (C-06/F-03): raiz do repositório AUDITADO. A validação de
    confinamento é feita contra ELE — e não contra o CWD, que pode ser neutro.
    Sem `repo_root` explícito, mantém-se a detecção pelo CWD (compatibilidade
    com chamadores que não conhecem o repo, ex. `cli_check.py`).
    """
    _repo = _audit_repo_root(repo_root)
    cfg_override = os.environ.get("HENKE_CONFIG_DIR")
    if cfg_override:
        raw_cfg = Path(cfg_override)
        if not raw_cfg.is_absolute() and not str(cfg_override).startswith("\\\\?\\"):
            raise ValueError("HENKE_CONFIG_DIR deve ser absoluto")
        if is_reparse_path(raw_cfg):
            raise ValueError(f"HENKE_CONFIG_DIR não pode ser symlink/junction: {cfg_override}")
        cfg_r = resolve_filesystem_path(raw_cfg)
        if _inside_repo(cfg_r, _repo):
            raise ValueError("HENKE_CONFIG_DIR deve ficar fora do repositório auditado")
        return cfg_r

    cur_profile = os.environ.get("APPDATA" if os.name == "nt" else "XDG_CONFIG_HOME")
    sec_override = os.environ.get("HENKE_SECRET_DIR")
    profile_repointed_in_proc = (
        bool(sec_override)
        and sec_override == _BOOT_SECRET_DIR
        and bool(cur_profile)
        and cur_profile != _BOOT_PROFILE_HOME
    )
    if sec_override and not profile_repointed_in_proc:
        raw_sec = Path(sec_override)
        if not raw_sec.is_absolute() and not str(sec_override).startswith("\\\\?\\"):
            raise ValueError("HENKE_SECRET_DIR deve ser absoluto")
        if is_reparse_path(raw_sec):
            raise ValueError(f"HENKE_SECRET_DIR não pode ser symlink/junction: {sec_override}")
        sec_r = resolve_filesystem_path(raw_sec)
        cfg_from_sec = sec_r.parent
        if not _inside_repo(cfg_from_sec, _repo):
            return cfg_from_sec
        raise ValueError("HENKE_SECRET_DIR não pode apontar para dentro do repositório auditado")

    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    cfg = resolve_filesystem_path(Path(base) / "henke")
    try:
        cwd_r = resolve_filesystem_path(Path.cwd())
        _poisoned = (
            cfg == cwd_r or cwd_r in cfg.parents
            or _inside_repo(cfg, _repo)
        )
        if _poisoned:
            fallback = (
                (Path.home() / "AppData" / "Roaming" / "henke")
                if os.name == "nt"
                else (Path.home() / ".config" / "henke")
            )
            cfg = resolve_filesystem_path(fallback)
            if _inside_repo(cfg, _repo):
                try:
                    _who = os.getlogin()
                except OSError:
                    _who = (os.environ.get("USER") or os.environ.get("USERNAME")
                            or (str(os.getuid()) if hasattr(os, "getuid")
                                else str(os.getpid())))
                cfg = resolve_filesystem_path(Path(tempfile.gettempdir()) / f"henke-{_who}")
    except OSError:
        pass
    # Fail-closed: a custódia NUNCA pode residir dentro do repo auditado.
    if _inside_repo(cfg, _repo):
        raise ValueError("HENKE_CONFIG_DIR deve ficar fora do repositório auditado")
    return cfg


def _safe_run_id(run_id: str) -> str:
    """ASCII alfanumérico + `-_` — mesma forma que `init_run` grava."""
    return "".join(c for c in str(run_id)
                   if c in "0123456789"
                   or "a" <= c <= "z" or "A" <= c <= "Z"
                   or c in ("-", "_")).strip()
