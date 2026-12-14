#!/usr/bin/env python3
"""
gate_cache.py — Smart Gate Cache with Windows 500 MB RAM Ceiling (PROTOCOLO v5.0).

Features:
  - Deterministic Merkle cache key generation based on gate identity, script hash,
    canonicalized argument list, and repository target files content (including CI configurations).
  - Disk storage in `.henke/cache/gates/<key>.json` and consolidated `.henke/cache/gate_cache.json`
    with atomic writes (.tmp + os.replace).
  - Resilient recovery against corrupted cache files on disk (treated as cache miss).
  - Physical RAM and Private Commit measurement on Windows via ctypes Win32 psapi with zero external dependencies.
  - LRU memory and disk eviction, garbage collection, and Win32 `EmptyWorkingSet` memory release when consumption reaches 500 MB.
"""
from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timezone
import gc
import hashlib
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
import contextlib

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from henke.state_paths import cache_root, secret_dir, secret_key_name, state_dir  # noqa: E402
from henke.rs_io import _file_lock  # noqa: E402


def _henke_dir(repo_path: Path) -> Path:
    """Diretório de estado Henke — honra HENKE_STATE_DIR (Wave 7)."""
    return state_dir(Path(repo_path))

# ---------------------------------------------------------------------------
# Win32 Working Set & Private Memory Tracking (Zero External Dependencies)
# ---------------------------------------------------------------------------

_IS_WINDOWS = sys.platform.startswith("win")

if _IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    try:
        ctypes.windll.kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        ctypes.windll.psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        ctypes.windll.psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        ctypes.windll.psapi.EmptyWorkingSet.argtypes = [wintypes.HANDLE]
        ctypes.windll.psapi.EmptyWorkingSet.restype = wintypes.BOOL
    except Exception:
        pass


def get_current_ram_mb() -> float:
    """Returns the current process physical Working Set or Private Commit in megabytes (MB)."""
    if _IS_WINDOWS:
        try:
            pmc = PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                ws_mb = float(pmc.WorkingSetSize) / (1024.0 * 1024.0)
                pf_mb = float(pmc.PagefileUsage) / (1024.0 * 1024.0)
                return max(ws_mb, pf_mb)
        except Exception:
            pass
    else:
        try:
            import resource

            usage = resource.getrusage(resource.RUSAGE_SELF)
            rss = usage.ru_maxrss
            if sys.platform.startswith("darwin"):
                return float(rss) / (1024.0 * 1024.0)
            return float(rss) / 1024.0
        except Exception:
            pass

    return 0.0


def trim_working_set() -> bool:
    """Calls EmptyWorkingSet on Windows to release non-essential physical memory."""
    if _IS_WINDOWS:
        try:
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            return bool(ctypes.windll.psapi.EmptyWorkingSet(handle))
        except Exception:
            return False
    return False


# ---------------------------------------------------------------------------
# In-Memory Cache and Synchronization
# ---------------------------------------------------------------------------

_CACHE_LOCK = threading.RLock()
_IN_MEMORY_CACHE: OrderedDict[str, Dict[str, Any]] = OrderedDict()


def _reap_own_lock_orphan(path: Path) -> None:
    """Remove `<path>.lock` se for órfão com o NOSSO pid (seguro apenas sob
    `_CACHE_LOCK`): se o unlink do release do _file_lock falha transitorio
    (AV/indexer segurando handle no Windows), o .lock sobra com pid vivo —
    nunca "stale" — e todo esperante morre de TimeoutError (mesmo wedge
    que o event_store mitigou em `_reap_self_lock_orphan`)."""
    lock_path = Path(str(Path(path).resolve()) + ".lock")
    try:
        if lock_path.read_text(
                encoding="utf-8", errors="replace").strip() == (
                f"pid={os.getpid()}"):
            lock_path.unlink()
    except OSError:
        pass


@contextlib.contextmanager
def _consolidated_lock(target: Path):
    """`_CACHE_LOCK` (threads) + reap de órfão same-pid + `_file_lock`
    (processos) — a unidade de exclusão para o read-modify-write do
    consolidated."""
    with _CACHE_LOCK:
        _reap_own_lock_orphan(target)
        try:
            with _file_lock(target):
                yield
        finally:
            _reap_own_lock_orphan(target)
_LAST_REPO_ROOT: Optional[Path] = None

_IGNORED_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    "node_modules",
    ".venv",
    "venv",
    "dist",
    "out",
    "release",
    "build",
    "target",
    ".runtime",
    ".worktrees",
    ".blindfold-cache",
}

_HENKE_IGNORED_SUBDIRS = {
    "runs",
    "evidence",
    "sessions",
    "quarantine",
    "scan-manifests",
    "cache",
    "toolchains",
}

_HENKE_IGNORED_FILES = {
    "events.jsonl",
    "exec_log.jsonl",
    "LEDGER.json",
    "clean_log.jsonl",
    "report.html",
}

_IGNORED_EXTS = {
    ".tmp",
    ".pyc",
    ".pyo",
    ".swp",
}


def _discover_repo_root(repo_root: Optional[Path | str] = None) -> Path:
    """Resolves target repository root from argument, cached state, or cwd."""
    global _LAST_REPO_ROOT
    if repo_root is not None:
        p = Path(repo_root).resolve()
        _LAST_REPO_ROOT = p
        return p

    if _LAST_REPO_ROOT is not None and _LAST_REPO_ROOT.is_dir():
        return _LAST_REPO_ROOT

    cwd = Path.cwd().resolve()
    return cwd


def _safe_key_filename(key: str) -> str:
    """Produces a filesystem-safe filename for a cache key."""
    if not key:
        return "_empty_key_.json"
    safe = "".join(c if (c.isalnum() or c in ("-", "_")) else "_" for c in key)
    if len(safe) > 120:
        safe = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return f"{safe}.json"


def _atomic_write_file(path: Path, content: str) -> None:
    """Writes content to target path atomically via rs_io.atomic_write_bytes."""
    from henke.rs_io import atomic_write_bytes

    atomic_write_bytes(Path(path).resolve(), content.encode("utf-8"))


def _read_json_safe(path: Path) -> Optional[Dict[str, Any]]:
    """Reads JSON dictionary from path, safely recovering if file is corrupt."""
    if not path.is_file():
        return None
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
        return None
    except Exception:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        return None


# ---------------------------------------------------------------------------
# Merkle Cache Key Generation
# ---------------------------------------------------------------------------

_CompiledExcludes = Tuple[
    frozenset[str],
    frozenset[str],
    Tuple[Tuple[str, bool], ...],
    Tuple[Tuple[str, bool, bool], ...],
]


def _is_entry_reparse(entry: os.DirEntry[str]) -> bool:
    """Detecta symlinks e NTFS junctions sem syscall extra via DirEntry."""
    try:
        if entry.is_symlink():
            return True
        st = entry.stat(follow_symlinks=False)
        return bool(getattr(st, "st_file_attributes", 0) & 0x400)
    except OSError:
        return True


def _load_repo_scan_excludes(repo_root: Path) -> Tuple[Tuple[str, ...], bytes]:
    """Carrega padrões de `<repo>/.henke/scan-excludes` recusando symlink/reparse."""
    from henke.winpath import is_reparse_entry

    excludes_file = repo_root / ".henke" / "scan-excludes"
    if not excludes_file.is_file() or excludes_file.is_symlink() or is_reparse_entry(excludes_file):
        return (), b""
    try:
        raw = excludes_file.read_bytes()
        lines = raw.decode("utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return (), b"UNREADABLE"
    pats = tuple(ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#"))
    return pats, raw


def _compile_scan_excludes(patterns: Tuple[str, ...]) -> _CompiledExcludes:
    """Pré-compila `.henke/scan-excludes` em estruturas O(1)/prefixo/glob."""
    any_segs: set[str] = set()
    dir_segs: set[str] = set()
    prefixes: list[Tuple[str, bool]] = []
    globs: list[Tuple[str, bool, bool]] = []
    for raw in patterns:
        norm = raw.strip().replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        dir_only = norm.endswith("/")
        clean = norm.strip("/")
        if not clean:
            continue
        has_wild = any(ch in clean for ch in ("*", "?", "["))
        has_slash = "/" in clean
        if has_wild:
            globs.append((clean, has_slash, dir_only))
        elif has_slash:
            prefixes.append((clean, dir_only))
        elif dir_only:
            dir_segs.add(clean)
        else:
            any_segs.add(clean)
    return frozenset(any_segs), frozenset(dir_segs), tuple(prefixes), tuple(globs)


def _is_builtin_ignored(parts: List[str], is_dir: bool) -> bool:
    """Verifica exclusões canônicas fixas fora de escopo."""
    if any(seg in _IGNORED_DIRS for seg in parts):
        return True
    if len(parts) >= 2 and parts[0] == ".henke" and parts[1] in _HENKE_IGNORED_SUBDIRS:
        return True
    if not is_dir and len(parts) == 2 and parts[0] == ".henke":
        fname = parts[1]
        if fname in _HENKE_IGNORED_FILES or fname.endswith(".lock"):
            return True
    return False


def _matches_glob_excludes(
    rel_clean: str,
    parts: List[str],
    is_dir: bool,
    globs: Tuple[Tuple[str, bool, bool], ...],
) -> bool:
    import fnmatch

    for pat, has_slash, dir_only in globs:
        if fnmatch.fnmatchcase(rel_clean, pat) and (is_dir or not dir_only):
            return True
        seg_targets = parts if (is_dir or not dir_only) else parts[:-1]
        if not has_slash and any(fnmatch.fnmatchcase(seg, pat) for seg in seg_targets):
            return True
        if has_slash and any(fnmatch.fnmatchcase("/".join(parts[:idx]), pat) for idx in range(1, len(parts))):
            return True
    return False


def _is_rel_excluded(rel_posix: str, is_dir: bool, compiled: _CompiledExcludes) -> bool:
    """Retorna True se `rel_posix` deve ser podado/ignorado pela chave de cache."""
    rel_clean = rel_posix.replace("\\", "/").strip("/")
    if not rel_clean or rel_clean == ".henke/scan-excludes":
        return False
    parts = rel_clean.split("/")
    if _is_builtin_ignored(parts, is_dir):
        return True
    any_segs, dir_segs, prefixes, globs = compiled
    if any(seg in any_segs for seg in parts):
        return True
    dir_parts = parts if is_dir else parts[:-1]
    if any(seg in dir_segs for seg in dir_parts):
        return True
    for pref, dir_only in prefixes:
        if rel_clean.startswith(pref + "/") or (rel_clean == pref and (is_dir or not dir_only)):
            return True
    return bool(globs) and _matches_glob_excludes(rel_clean, parts, is_dir, globs)


def _extract_explicit_targets(args: List[str], repo_root: Path) -> List[Path]:
    targets: List[Path] = []
    for a in args:
        if not a or a.startswith("-"):
            continue
        p = Path(a) if Path(a).is_absolute() else (repo_root / a)
        p_res = p.resolve()
        if p_res.exists():
            targets.append(p_res)
            continue
        if " " not in a:
            continue
        for token in a.split():
            if token.endswith(".py") or "/" in token or "\\" in token:
                tp = Path(token) if Path(token).is_absolute() else (repo_root / token)
                tp_res = tp.resolve()
                if tp_res.exists():
                    targets.append(tp_res)
    return targets


def _hash_single_file(
    target: Path,
    repo_root: Path,
    compiled: _CompiledExcludes,
    clean_blobs: Dict[str, str],
    entries: Dict[str, str],
) -> None:
    try:
        rel = target.relative_to(repo_root).as_posix()
        if _is_rel_excluded(rel, False, compiled):
            return
    except ValueError:
        rel = target.name
    cb = clean_blobs.get(rel)
    if cb is not None:
        entries[rel] = cb
        return
    try:
        entries[rel] = hashlib.sha256(target.read_bytes()).hexdigest()
    except OSError:
        entries[rel] = "UNREADABLE"


def _collect_files_to_hash(
    args: List[str],
    repo_root: Path,
    compiled: Optional[_CompiledExcludes] = None,
    clean_blobs: Optional[Dict[str, str]] = None,
) -> List[Tuple[str, str]]:
    """
    Identifies target files or directories referenced in command arguments.
    Computes sorted list of (canonical_relative_path, content_digest).
    """
    repo_root = Path(repo_root).resolve()
    if compiled is None:
        pats, _ = _load_repo_scan_excludes(repo_root)
        compiled = _compile_scan_excludes(pats)
    blobs = clean_blobs or {}
    explicit_targets = _extract_explicit_targets(args, repo_root)
    entries: Dict[str, str] = {}

    if not explicit_targets:
        _scan_dir_files(repo_root, repo_root, entries, compiled, blobs)
        return sorted(entries.items(), key=lambda x: x[0])

    for target in explicit_targets:
        if target.is_file():
            _hash_single_file(target, repo_root, compiled, blobs, entries)
        elif target.is_dir():
            _scan_dir_files(target, repo_root, entries, compiled, blobs)

    return sorted(entries.items(), key=lambda x: x[0])


def _should_skip_filename(fname: str) -> bool:
    if fname.endswith("~") or fname.startswith(".#"):
        return True
    dot = fname.rfind(".")
    return dot != -1 and fname[dot:].lower() in _IGNORED_EXTS


def _scan_one_dir_entry(
    entry: os.DirEntry[str],
    rel_cur: str,
    inside_repo: bool,
    compiled: _CompiledExcludes,
    clean_blobs: Dict[str, str],
    out_entries: Dict[str, str],
    stack: List[Path],
) -> None:
    if _is_entry_reparse(entry):
        return
    name = entry.name
    rel = f"{rel_cur}/{name}" if rel_cur else name
    if entry.is_dir(follow_symlinks=False):
        if name in _IGNORED_DIRS:
            return
        if inside_repo and _is_rel_excluded(rel, True, compiled):
            return
        stack.append(Path(entry.path))
        return
    if not entry.is_file(follow_symlinks=False) or _should_skip_filename(name):
        return
    if inside_repo and _is_rel_excluded(rel, False, compiled):
        return
    cb = clean_blobs.get(rel) if inside_repo else None
    if cb is not None:
        out_entries[rel] = cb
        return
    try:
        out_entries[rel] = hashlib.sha256(Path(entry.path).read_bytes()).hexdigest()
    except OSError:
        out_entries[rel] = "UNREADABLE"


def _scan_dir_files(
    dir_path: Path,
    repo_root: Path,
    out_entries: Dict[str, str],
    compiled: Optional[_CompiledExcludes] = None,
    clean_blobs: Optional[Dict[str, str]] = None,
) -> None:
    """Recursively scans directory for source files, pruning excluded trees before descent."""
    from henke.winpath import is_reparse_entry

    dir_res = Path(dir_path).resolve()
    repo_res = Path(repo_root).resolve()
    if is_reparse_entry(dir_res):
        return
    if compiled is None:
        pats, _ = _load_repo_scan_excludes(repo_res)
        compiled = _compile_scan_excludes(pats)
    blobs = clean_blobs or {}
    try:
        start_rel = dir_res.relative_to(repo_res).as_posix()
        inside_repo = True
    except ValueError:
        start_rel = ""
        inside_repo = False
    if inside_repo and start_rel and start_rel != "." and _is_rel_excluded(start_rel, True, compiled):
        return

    stack: List[Path] = [dir_res]
    while stack:
        cur = stack.pop()
        rel_cur = (
            ("" if cur == repo_res else cur.relative_to(repo_res).as_posix())
            if inside_repo
            else ("" if cur == dir_res else cur.relative_to(dir_res).as_posix())
        )
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    _scan_one_dir_entry(entry, rel_cur, inside_repo, compiled, blobs, out_entries, stack)
        except OSError:
            continue


_SUITE_DIGEST_CACHE: Dict[str, str] = {}


def _suite_scripts_digest(suite_root: Path) -> str:
    """SHA-256 do fechamento de scripts da suíte (DS-19): cacheado por processo."""
    key = str(suite_root.resolve())
    cached = _SUITE_DIGEST_CACHE.get(key)
    if cached:
        return cached
    h = hashlib.sha256(b"suite-v1\x00")
    scripts_dir = Path(suite_root) / "henke"
    try:
        files = sorted(
            p for p in scripts_dir.rglob("*.py")
            if p.is_file() and "__pycache__" not in p.parts)
    except OSError:
        files = []
    for p in files:
        try:
            h.update(p.relative_to(suite_root).as_posix().encode("utf-8"))
            h.update(b"\x00")
            h.update(hashlib.sha256(p.read_bytes()).digest())
            h.update(b"\x00")
        except OSError:
            h.update(b"UNREADABLE\x00")
    digest = h.hexdigest()
    _SUITE_DIGEST_CACHE[key] = digest
    return digest


def _parse_porcelain_z(raw_z: str, compiled: _CompiledExcludes) -> Tuple[set[str], str]:
    """Extrai conjunto de paths sujos/untracked e status filtrado por exclusões."""
    dirty: set[str] = set()
    kept: list[str] = []
    tokens = raw_z.split("\x00")
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        idx += 1
        if len(tok) < 4:
            continue
        xy, path = tok[:2], tok[3:]
        dirty.add(path)
        orig = ""
        if ("R" in xy or "C" in xy) and idx < len(tokens):
            orig = tokens[idx]
            idx += 1
            if orig:
                dirty.add(orig)
        is_dir_tok = path.endswith("/")
        if not _is_rel_excluded(path.rstrip("/"), is_dir_tok, compiled):
            kept.append(f"{xy} {path}" + (f" <- {orig}" if orig else ""))
    return dirty, "\n".join(kept)


def _extract_clean_blobs(ls_s_out: str, dirty: set[str], blind: set[str]) -> Dict[str, str]:
    """Mapeia arquivos rastreados limpos para seus blobs do índice Git."""
    clean: Dict[str, str] = {}
    for entry in ls_s_out.split("\x00"):
        if "\t" not in entry:
            continue
        meta, path = entry.split("\t", 1)
        parts = meta.split()
        if len(parts) == 3 and parts[2] == "0" and parts[0] != "160000":
            if path not in dirty and path not in blind:
                clean[path] = f"git:{parts[0]}:{parts[1]}"
    return clean


def _hash_git_hooks(repo: Path, hk_out: str) -> str:
    hk_raw = hk_out.strip()
    if not hk_raw:
        return ""
    hk_dir = Path(hk_raw) if Path(hk_raw).is_absolute() else (repo / hk_raw)
    if not hk_dir.is_dir():
        return ""
    parts: list[str] = []
    for hp in sorted(hk_dir.iterdir()):
        if hp.is_file() and not hp.name.endswith(".sample"):
            try:
                parts.append(f"{hp.name}:{hashlib.sha256(hp.read_bytes()).hexdigest()}")
            except OSError:
                parts.append(f"{hp.name}:UNREADABLE")
    return "|".join(parts)


def _read_repo_baseline_tip(repo: Path) -> str:
    try:
        tip_file = secret_dir(repo).resolve() / "baselines" / (secret_key_name(repo) + ".tip")
        if tip_file.is_file():
            return tip_file.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return "UNREADABLE_TIP"
    return ""


def _compute_git_context(repo: Path, compiled: _CompiledExcludes) -> Tuple[str, Dict[str, str]]:
    """Coleta estado Git em paralelo e blobs limpos do índice."""
    if not (repo / ".git").exists():
        return "NOGIT", {}
    try:
        import concurrent.futures
        import subprocess
        from henke.state_paths import sanitized_child_env

        ge = sanitized_child_env(repo)
        gc_cmd = ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "diff.external="]
        queries = {
            "head": ([*gc_cmd, "rev-parse", "HEAD"], 30),
            "st": ([*gc_cmd, "status", "--porcelain", "-z"], 30),
            "diff": ([*gc_cmd, "diff", "--no-ext-diff", "--no-textconv", "HEAD"], 60),
            "cfg": ([*gc_cmd, "config", "--local", "--list"], 30),
            "hk": ([*gc_cmd, "rev-parse", "--git-path", "hooks"], 15),
            "ls_v": ([*gc_cmd, "ls-files", "-v", "-z"], 30),
            "ls_s": ([*gc_cmd, "ls-files", "-s", "-z"], 30),
        }
        with concurrent.futures.ThreadPoolExecutor(max_workers=7) as pool:
            futs = {
                k: pool.submit(
                    subprocess.run, cmd, cwd=str(repo), capture_output=True,
                    encoding="utf-8", errors="replace", env=ge, timeout=t_out,
                )
                for k, (cmd, t_out) in queries.items()
            }
            out = {k: (f.result().stdout if f.result().returncode == 0 else "") for k, f in futs.items()}

        dirty, st_str = _parse_porcelain_z(out["st"], compiled)
        blind_entries = [
            e for e in out["ls_v"].split("\x00")
            if e[:1] and (e[:1].islower() or e[:1] == "S")
        ]
        blind_paths = {e[2:] for e in blind_entries if len(e) > 2}
        clean_blobs = _extract_clean_blobs(out["ls_s"], dirty, blind_paths)
        cfg_lines = "\n".join(sorted(ln for ln in out["cfg"].splitlines() if ln.strip()))
        extra_git = "\n".join([
            cfg_lines,
            _hash_git_hooks(repo, out["hk"]),
            "\n".join(sorted(blind_entries)),
            _read_repo_baseline_tip(repo),
        ])
        payload = f"{st_str}\n{out['diff']}\n{extra_git}".encode("utf-8")
        return f"{out['head'].strip()}:{hashlib.sha256(payload).hexdigest()}", clean_blobs
    except Exception:
        return "NOGIT", {}


def compute_cache_key(
    gate_name: str,
    script_path: Path | str,
    args: List[str],
    repo_root: Path | str,
) -> str:
    """
    Computes a deterministic 64-character SHA-256 Merkle cache key representing:
      1. gate_name + gate script SHA-256 + suite closure digest
      2. Canonicalized argument vector + `.henke/scan-excludes` digest
      3. Merkle tree hash of non-excluded target/repository files + Git state
    """
    repo = Path(repo_root).resolve()
    script_p = Path(script_path) if Path(script_path).is_absolute() else (repo / script_path).resolve()

    script_hash = "NOSCRIPT"
    if script_p.is_file():
        try:
            script_hash = hashlib.sha256(script_p.read_bytes()).hexdigest()
        except OSError:
            script_hash = "UNREADABLE_SCRIPT"

    canon_args = [str(a) for a in args]
    raw_pats, raw_excludes = _load_repo_scan_excludes(repo)
    compiled = _compile_scan_excludes(raw_pats)
    git_state, clean_blobs = _compute_git_context(repo, compiled)

    file_hashes = _collect_files_to_hash(args, repo, compiled=compiled, clean_blobs=clean_blobs)
    files_merkle = hashlib.sha256()
    for rel_path, f_hash in file_hashes:
        files_merkle.update(rel_path.encode("utf-8", errors="replace"))
        files_merkle.update(b":")
        files_merkle.update(f_hash.encode("utf-8", errors="replace"))
        files_merkle.update(b"\n")
    merkle_digest = files_merkle.hexdigest()

    composite = hashlib.sha256()
    composite.update(b"key-v3\x00")
    composite.update(gate_name.encode("utf-8"))
    composite.update(b"|")
    composite.update(script_hash.encode("utf-8"))
    composite.update(b"|")
    suite_root = Path(__file__).resolve().parent.parent
    composite.update(_suite_scripts_digest(suite_root).encode("utf-8"))
    composite.update(b"|")
    composite.update(hashlib.sha256(raw_excludes).hexdigest().encode("utf-8"))
    composite.update(b"|")
    composite.update(json.dumps(canon_args, sort_keys=True).encode("utf-8"))
    composite.update(b"|")
    composite.update(merkle_digest.encode("utf-8"))
    composite.update(b"|")
    composite.update(git_state.encode("utf-8"))

    return composite.hexdigest()


# ---------------------------------------------------------------------------
# Cryptographic Cache Entry Authentication (HMAC-SHA256 Anti-Forgery)
# ---------------------------------------------------------------------------

import hmac
import secrets

def _get_cache_secret(repo_path: Path) -> bytes:
    """Recupera ou gera a chave secreta HMAC das entradas de cache.

    DS-5: a chave vive FORA da árvore auditada (perfil do usuário, chaveada
    pelo repo). Um `.cache_secret` dentro do repo — plantado por zip/tarball
    ou commit — nunca é consultado: quem controla o repo não controla a chave.
    """
    secret_file = secret_dir(Path(repo_path)) / secret_key_name(Path(repo_path))
    try:
        # Delta-F15: HENKE_SECRET_DIR dentro do repo auditado = chave
        # legível por quem controla o repo → entradas de cache forjáveis.
        # Fail-closed: sem chave, nenhuma entrada verifica (cache miss).
        secret_file.resolve().relative_to(Path(repo_path).resolve())
        return None
    except ValueError:
        pass
    if secret_file.is_file():
        try:
            raw = secret_file.read_bytes()
            if len(raw) == 32:
                return raw
            txt = raw.decode("utf-8", errors="ignore").strip()
            if len(txt) >= 64:
                return txt.encode("utf-8")
        except Exception:
            pass
    new_hex = secrets.token_hex(32)
    try:
        secret_file.parent.mkdir(parents=True, exist_ok=True)
        secret_file.write_text(new_hex, encoding="utf-8")
        if os.name != "nt":
            os.chmod(secret_file, 0o600)
    except Exception:
        pass
    return new_hex.encode("utf-8")


def _compute_entry_hmac(secret: bytes | None, key: str, entry: Dict[str, Any]) -> str:
    """Calcula a assinatura HMAC-SHA256 para impedir forja de vereditos no cache."""
    if secret is None:
        return ""  # Delta-F15: sem chave confiável, nada assina/verifica
    clean = {k: v for k, v in entry.items() if k not in ("hmac", "last_accessed", "access_count")}
    canonical = json.dumps(clean, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hmac.new(secret, f"{key}:".encode("utf-8") + canonical, hashlib.sha256).hexdigest()


def _verify_entry_hmac(secret: bytes | None, key: str, entry: Dict[str, Any]) -> bool:
    """Verifica a integridade criptográfica da entrada do cache."""
    if secret is None:
        return False
    stored_hmac = entry.get("hmac")
    if (not stored_hmac or not isinstance(stored_hmac, str)
            or not stored_hmac.isascii()):
        return False
    expected = _compute_entry_hmac(secret, key, entry)
    return bool(expected) and hmac.compare_digest(stored_hmac, expected)


# ---------------------------------------------------------------------------
# Cache Query and Storage Operations
# ---------------------------------------------------------------------------

def get_cached_gate(
    key: str,
    repo_root: Optional[Path | str] = None,
) -> Optional[Dict[str, Any]]:
    """Retrieves a cached gate execution verdict if available and verified."""
    repo_path = _discover_repo_root(Path(repo_root) if repo_root else None)
    secret = _get_cache_secret(repo_path)

    # Check in-memory LRU cache
    with _CACHE_LOCK:
        if key in _IN_MEMORY_CACHE:
            entry = _IN_MEMORY_CACHE[key]
            if _verify_entry_hmac(secret, key, entry):
                entry["last_accessed"] = datetime.now(timezone.utc).isoformat()
                entry["access_count"] = entry.get("access_count", 0) + 1
                _IN_MEMORY_CACHE.move_to_end(key)
                return dict(entry)
            else:
                del _IN_MEMORY_CACHE[key]

    # Check disk cache
    cache_dir = cache_root(repo_path)

    # banca-v19 (rev FV-2): precedência invertida — o gate_file
    # INDIVIDUAL é a autoridade atômica por chave (1 arquivo, 1 chave,
    # 1 write atômico, sempre escrito ANTES do consolidated no store).
    # Consolidated-first servia veredito STALE na janela crash-entre-
    # writes (gate_file novo + consolidated velho). Consolidated fica
    # como fallback para entradas legadas sem gate_file.
    gate_file = cache_dir / "gates" / _safe_key_filename(key)
    gate_entry = _read_json_safe(gate_file)
    if gate_entry is not None and isinstance(gate_entry, dict) and _verify_entry_hmac(secret, key, gate_entry):
        gate_entry["last_accessed"] = datetime.now(timezone.utc).isoformat()
        gate_entry["access_count"] = gate_entry.get("access_count", 0) + 1
        with _CACHE_LOCK:
            _IN_MEMORY_CACHE[key] = gate_entry
            _IN_MEMORY_CACHE.move_to_end(key)
        return dict(gate_entry)

    # 2. Fallback: consolidated gate_cache.json (schema flat ou wrapped)
    consolidated_file = cache_dir / "gate_cache.json"
    consolidated = _read_json_safe(consolidated_file)
    # banca-v18 (rev D-F4): event_store.rebuild_derived escreve o MESMO
    # arquivo em schema wrapped {"schema":N,"entries":{…}} — flat lookup
    # sempre errava após rebuild (cache morto) e o store produzia híbrido.
    # Aceita os dois schemas na leitura.
    if (isinstance(consolidated, dict)
            and isinstance(consolidated.get("entries"), dict)):
        consolidated = consolidated["entries"]
    if consolidated and key in consolidated:
        item = consolidated[key]
        if isinstance(item, dict) and _verify_entry_hmac(secret, key, item):
            with _CACHE_LOCK:
                _IN_MEMORY_CACHE[key] = item
                _IN_MEMORY_CACHE.move_to_end(key)
            return dict(item)

    return None


def store_cached_gate(
    key: str,
    result: Dict[str, Any],
    repo_root: Optional[Path | str] = None,
) -> None:
    """Stores a gate verdict in in-memory LRU cache and atomically persists to disk with HMAC signature."""
    now_iso = datetime.now(timezone.utc).isoformat()
    repo_path = _discover_repo_root(Path(repo_root) if repo_root else None)
    secret = _get_cache_secret(repo_path)

    entry: Dict[str, Any] = {
        "key": key,
        "gate_name": result.get("gate", result.get("gate_name", "")),
        "exit_code": result.get("exit_code", result.get("returncode", 0)),
        "stdout": result.get("stdout", ""),
        "stderr": result.get("stderr", ""),
        "created_at": result.get("created_at", now_iso),
        "last_accessed": now_iso,
        "access_count": result.get("access_count", 1),
    }
    entry.update(result)
    entry["hmac"] = _compute_entry_hmac(secret, key, entry)

    with _CACHE_LOCK:
        _IN_MEMORY_CACHE[key] = entry
        _IN_MEMORY_CACHE.move_to_end(key)

    try:
        repo_path = _discover_repo_root(Path(repo_root) if repo_root else None)
        cache_dir = cache_root(repo_path)

        # 1. Write individual gate entry atomically
        gate_file = cache_dir / "gates" / _safe_key_filename(key)
        _atomic_write_file(gate_file, json.dumps(entry, ensure_ascii=False, indent=2))

        # 2. Update consolidated gate_cache.json atomically.
        # banca-v19 (rev A-4): o ciclo leitura-modificação-escrita rodava
        # SEM lock interprocessos — gates paralelos (run_gates_parallel
        # jobs=4) sobrescreviam via os.replace e PERDIAM vereditos de
        # processos irmãos. Lock por arquivo cobre a transação inteira.
        # _CACHE_LOCK primeiro: serializa threads DESTE processo fora do
        # FS — sem ele, threads competindo no .lock criavam um zumbi
        # pending-delete no Windows (stat/read_text das esperas mantém
        # handle aberto, o unlink nunca se materializa) e TODAS estouravam
        # o timeout de 10s.
        consolidated_file = cache_dir / "gate_cache.json"
        with _consolidated_lock(consolidated_file):
            consolidated = _read_json_safe(consolidated_file) or {}
            # banca-v18 (rev D-F4): se o arquivo está no schema wrapped do
            # event_store, mescla dentro de "entries" preservando o wrapper —
            # um escritor flat produzia híbrido {"schema":2,"entries":{…},"<key>":{…}}.
            if (isinstance(consolidated, dict)
                    and isinstance(consolidated.get("entries"), dict)):
                consolidated["entries"][key] = entry
            else:
                consolidated[key] = entry
            _atomic_write_file(consolidated_file, json.dumps(consolidated, ensure_ascii=False, indent=2))
    except Exception:
        # banca-v18 (rev B-F11): falha de persistência deixava o veredito
        # NOVO só em memória enquanto o STALE assinado ficava em disco —
        # o próximo processo confiava no antigo. Melhor servir nada do que
        # divergir: descarta o in-memory e tenta remover o arquivo velho.
        with _CACHE_LOCK:
            _IN_MEMORY_CACHE.pop(key, None)
        try:
            gate_file.unlink(missing_ok=True)
        except OSError:
            pass
        # banca-v19 (rev FV-2): o stale sobrevivia no CONSOLIDATED — lido
        # PRIMEIRO com HMAC válido, o veredito velho era servido sem re-rodar
        # o portão. Remove a chave lá também, sob o mesmo par de locks
        # (_CACHE_LOCK p/ threads, _file_lock p/ processos).
        try:
            consolidated_file = cache_dir / "gate_cache.json"
            with _consolidated_lock(consolidated_file):
                cons = _read_json_safe(consolidated_file)
                if isinstance(cons, dict):
                    tgt = cons.get("entries") if isinstance(
                        cons.get("entries"), dict) else cons
                    if key in tgt:
                        del tgt[key]
                        _atomic_write_file(
                            consolidated_file,
                            json.dumps(cons, ensure_ascii=False, indent=2))
        except OSError:
            pass


# ---------------------------------------------------------------------------
# RAM Ceiling Enforcement & LRU Eviction
# ---------------------------------------------------------------------------

def enforce_ram_limit(
    limit_mb: float = 500.0,
    force_flush: bool = False,
    repo_root: Optional[Path | str] = None,
) -> int:
    """
    Enforces maximum RAM ceiling (default 500 MB).
    When process Working Set exceeds limit_mb or force_flush is True:
      - Evicts least-recently-used (LRU) entries from in-memory cache and removes them from disk.
      - Calls garbage collection and Win32 EmptyWorkingSet to release memory.
    Returns the total count of evicted entries.
    """
    current_mb = get_current_ram_mb()
    evicted_count = 0

    if current_mb >= limit_mb or force_flush or limit_mb <= 0.0:
        repo_path = _discover_repo_root(Path(repo_root) if repo_root else None)
        cache_dir = cache_root(repo_path)
        consolidated_file = cache_dir / "gate_cache.json"

        # banca-v19 (rev A-4): mesmo race do store — leitura do
        # consolidated fora de lock + regrava perdendo updates de
        # processos irmãos. Transação inteira sob os dois locks.
        with _consolidated_lock(consolidated_file):
            consolidated = _read_json_safe(consolidated_file) or {}
            if limit_mb <= 0.0:
                evicted_keys = list(_IN_MEMORY_CACHE.keys())
                evicted_count = len(evicted_keys)
                _IN_MEMORY_CACHE.clear()
            else:
                evicted_keys = []
                while _IN_MEMORY_CACHE:
                    lru_key, _ = _IN_MEMORY_CACHE.popitem(last=False)
                    evicted_keys.append(lru_key)
                    evicted_count += 1
                    gc.collect()
                    trim_working_set()
                    if get_current_ram_mb() < limit_mb:
                        break

            # Evict corresponding entries from disk to keep storage and memory synchronized
            cons_target = (
                consolidated["entries"]
                if isinstance(consolidated, dict) and isinstance(consolidated.get("entries"), dict)
                else consolidated
            )
            for k in evicted_keys:
                gate_file = cache_dir / "gates" / _safe_key_filename(k)
                try:
                    gate_file.unlink(missing_ok=True)
                except OSError:
                    pass
                if isinstance(cons_target, dict) and k in cons_target:
                    del cons_target[k]

            if evicted_keys and consolidated_file.is_file():
                try:
                    _atomic_write_file(consolidated_file, json.dumps(consolidated, ensure_ascii=False, indent=2))
                except Exception:
                    pass

        gc.collect()
        trim_working_set()

    return evicted_count


def clear_cache(repo_root: Optional[Path | str] = None) -> int:
    """Clears both in-memory and disk cache entries. Returns number of cleared entries."""
    global _IN_MEMORY_CACHE
    with _CACHE_LOCK:
        count = len(_IN_MEMORY_CACHE)
        _IN_MEMORY_CACHE.clear()

    try:
        repo_path = _discover_repo_root(Path(repo_root) if repo_root else None)
        # DS-14: cache vive fora do repo; limpa ambos (externo novo + legado
        # .henke/cache de runs antigas) — o legado pode conter entradas
        # pré-migração que seriam resgatadas depois.
        for cache_dir in (cache_root(repo_path),
                          repo_path / ".henke" / "cache"):
            gates_dir = cache_dir / "gates"
            if gates_dir.is_dir():
                for f in gates_dir.glob("*.json"):
                    try:
                        f.unlink()
                        count += 1
                    except OSError:
                        pass

            consolidated_file = cache_dir / "gate_cache.json"
            if consolidated_file.is_file():
                try:
                    consolidated_file.unlink()
                except OSError:
                    pass
    except Exception:
        pass

    gc.collect()
    trim_working_set()
    return count
