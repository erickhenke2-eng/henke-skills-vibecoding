#!/usr/bin/env python3
"""event_store.py — event log v2 unificado (P1-03 / next-10-days item3).

API:
    append_event(repo, kind, payload) -> dict   # sequencia + hash-chain
    migrate(repo) -> dict                       # backfill idempotente
    rebuild_derived(repo) -> dict               # LEDGER + gate index
    verify(repo) -> list[str]                   # erros de cadeia
"""
from __future__ import annotations

import contextlib
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import threading
from typing import Any

_PKG_ROOT = Path(__file__).resolve().parent.parent
if str(_PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(_PKG_ROOT))

from henke.rs_custody import (  # noqa: E402
    _legacy_repo_key,
    _legacy_repo_key_variants,
    _repo_anchor_key,
    custody_divergence,
    custody_identity,
    custody_location,
    repo_identity,
    write_custody_marker,
)
from henke.rs_io import _config_dir, _file_lock  # noqa: E402
from henke.state_paths import cache_root, custody_dir, state_dir  # noqa: E402
from henke.winpath import (  # noqa: E402
    is_reparse_path,
    resolve_filesystem_path,
    safe_regular_file,
)

SCHEMA_VERSION = 2
_VALID_KINDS = frozenset({
    "exec", "gate_result", "scan_result", "migrate_marker",
    "ledger_v2_migrated", "ledger_v2_rollback", "ledger_reset",
})
_LEDGER_CTX_FIELDS = (
    "args",
    "cwd",
    "shell",
    "executavel_resolvido",
    "argv_resolvido",
    "snapshot",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def events_path(repo_root: Path | str) -> Path:
    return state_dir(Path(repo_root)) / "events.jsonl"


def _canonical_state_key(repo_root: Path | str) -> str:
    try:
        sd = state_dir(Path(repo_root))
        return os.path.normcase(str(resolve_filesystem_path(sd)))
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError(f"diretório de estado não pôde ser resolvido: {exc}") from exc


def _default_state_key(repo_root: Path | str) -> str:
    repo_r = resolve_filesystem_path(repo_root)
    return os.path.normcase(str(resolve_filesystem_path(repo_r / ".henke")))


def _uses_default_state(repo_root: Path | str) -> bool:
    return _canonical_state_key(repo_root) == _default_state_key(repo_root)


def _assert_safe_events_target(repo: Path, path: Path, *, write: bool) -> None:
    if write and os.environ.get("HENKE_MODE", "").strip().upper() == "ANALISAR":
        tgt_r = resolve_filesystem_path(path)
        if tgt_r == repo or repo in tgt_r.parents:
            raise ValueError(
                "modo ANALISAR não pode gravar events.jsonl dentro do repositório "
                "auditado; defina HENKE_STATE_DIR externo"
            )
    root_guard = repo if _uses_default_state(repo) else state_dir(repo)
    safe_regular_file(path, root_guard)


def _tip_path(repo_root: Path | str) -> Path:
    """Âncora local da ponta do events.jsonl chaveada simetricamente por
    `(repo_anchor_key, canonical_state_dir_hash)`.

    C-06/F-03: a custódia é resolvida contra o repo AUDITADO (`repo_root`),
    não contra o CWD — um CWD neutro não pode levar a âncora para o lugar
    errado.
    """
    repo_r = resolve_filesystem_path(repo_root)
    sd_norm = _canonical_state_key(repo_r)
    sd_hash = hashlib.sha256(sd_norm.encode("utf-8")).hexdigest()[:24]
    binding = json.dumps(
        [_repo_anchor_key(repo_r), sd_hash],
        separators=(",", ":"),
        ensure_ascii=False,
    )
    key = hashlib.sha256(binding.encode("utf-8")).hexdigest()[:32]
    return custody_dir(repo_r) / "events-tips" / f"{key}.json"


def _tip_path_legacy(repo_root: Path | str) -> Path:
    return _config_dir(repo_root) / "events-tips" / f"{_legacy_repo_key(repo_root)}.json"


def _same_repo(stored_repo: object, repo_r: Path) -> bool:
    if not isinstance(stored_repo, str) or not stored_repo.strip():
        return False
    try:
        return os.path.normcase(str(resolve_filesystem_path(stored_repo))) == os.path.normcase(str(repo_r))
    except (OSError, ValueError):
        return False


def _record_tip(repo_root: Path | str, tip: str) -> None:
    from henke.run_state import _atomic_write_json

    repo_r = resolve_filesystem_path(repo_root)
    payload = {
        "repo": str(repo_r),
        "repo_identity": repo_identity(repo_r),
        "state_dir": _canonical_state_key(repo_r),
        "tip": tip,
        "updated_at": _now_iso(),
    }
    # C-13: a âncora declara ONDE a custódia estava — e o ponteiro de
    # custódia é gravado nos DOIS eixos (state_dir e config_dir) para que
    # uma sessão com custódia diferente consiga DIZER onde ela está, em vez
    # de acusar adulteração. Nunca é lido como prova de verde.
    try:
        payload["custody_location"] = custody_location(repo_r)
        payload["custody_identity"] = custody_identity(repo_r, state_dir(repo_r))
    except (OSError, TypeError, ValueError):
        pass
    primary = _tip_path(repo_r)
    legacy = _tip_path_legacy(repo_r) if _uses_default_state(repo_r) else primary
    primary.parent.mkdir(parents=True, exist_ok=True)
    with _file_lock(primary):
        _atomic_write_json(primary, payload)
        if legacy != primary:
            try:
                _atomic_write_json(legacy, payload)
            except OSError as exc:
                with contextlib.suppress(OSError, ValueError):
                    print(f"AVISO: âncora legada de eventos não atualizada: {exc}", file=sys.stderr)
    with contextlib.suppress(OSError, TypeError, ValueError):
        write_custody_marker(repo_r, state_root=state_dir(repo_r))


def load_tip(repo_root: Path | str) -> str | None:
    repo_r = resolve_filesystem_path(repo_root)
    try:
        primary = _tip_path(repo_r)
    except (OSError, TypeError, ValueError):
        # Custódia local inacessível (F-03 fail-closed): sem âncora. Nunca
        # se procura em outro lugar nem se recria — fail-closed por ausência.
        return None
    with _file_lock(primary):
        if primary.is_file():
            try:
                data = json.loads(primary.read_text(encoding="utf-8"))
                tip = str(data.get("tip")) if isinstance(data, dict) and data.get("tip") else None
                if tip:
                    return tip
            except (OSError, json.JSONDecodeError, AttributeError):
                return None
        if _uses_default_state(repo_r):
            cur_ident = repo_identity(repo_r)
            cur_sd = _canonical_state_key(repo_r)
            legacy_candidates = [
                _config_dir(repo_r) / "events-tips" / f"{k}.json"
                for k in _legacy_repo_key_variants(repo_r)
            ] + [
                _config_dir(repo_r) / "events-tips" / f"{_repo_anchor_key(repo_r)}.json",
            ]
            for cand in legacy_candidates:
                if not cand.is_file():
                    continue
                try:
                    data = json.loads(cand.read_text(encoding="utf-8"))
                    if not isinstance(data, dict):
                        continue
                    if data.get("state_dir") and str(data.get("state_dir")) != cur_sd:
                        continue
                    sc_ident = data.get("repo_identity")
                    if sc_ident and cur_ident and sc_ident != cur_ident:
                        continue
                    if not _same_repo(data.get("repo"), repo_r):
                        continue
                    tip = str(data.get("tip")) if data.get("tip") else None
                    if tip:
                        return tip
                except (OSError, json.JSONDecodeError, AttributeError):
                    continue
    return None


def _iter_events(path: Path):
    if not path.is_file():
        return
    for ln in path.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if ln:
            try:
                obj = json.loads(ln)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                yield obj


_PROCESS_APPEND_LOCK = threading.Lock()


def _reap_self_lock_orphan(path: Path) -> None:
    lock_path = Path(str(resolve_filesystem_path(path)) + ".lock")
    try:
        if lock_path.read_text(
            encoding="utf-8", errors="replace"
        ).strip() == f"pid={os.getpid()}":
            lock_path.unlink()
    except OSError:
        pass


@contextlib.contextmanager
def _events_file_lock(path: Path, timeout: float, *, pinned_parent: bool = False):
    with _PROCESS_APPEND_LOCK:
        if not pinned_parent:
            _reap_self_lock_orphan(path)
        try:
            with _file_lock(path, timeout=timeout, pinned_parent=pinned_parent):
                yield
        finally:
            if not pinned_parent:
                _reap_self_lock_orphan(path)


@contextlib.contextmanager
def _open_pinned_journal(path: Path):
    try:
        before = path.lstat()
    except FileNotFoundError:
        before = None
    if before is not None and (
        not stat.S_ISREG(before.st_mode)
        or before.st_nlink != 1
        or getattr(before, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError(f"arquivo de eventos inválido: {path}")
    with open(
        path,
        "x+b" if before is None else "r+b",
        buffering=0,
        opener=lambda name, flags: os.open(name, flags | os.O_APPEND),
    ) as stream:
        info = os.fstat(stream.fileno())
        if (
            not info.st_ino
            or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or not os.path.samestat(info, path.lstat())
            or (before is not None and not os.path.samestat(info, before))
        ):
            raise ValueError(f"arquivo de eventos mudou ao abrir: {path}")
        yield stream


def _append_event_locked(
    repo: Path,
    path: Path,
    kind: str,
    payload: dict[str, Any],
    *,
    stream=None,
) -> dict:
    original = stream.read() if stream is not None else None
    lines = original.decode("utf-8").splitlines() if original is not None else None
    if lines is not None:
        prior, _pre_errors = _verify_lines(repo, lines)
    else:
        _has_tip = load_tip(repo) is not None
        _has_log = path.is_file() and path.stat().st_size > 0
        _pre_errors = verify(repo) if _has_tip or _has_log else []
        prior = None
    if _pre_errors:
        raise ValueError(
            "events.jsonl falhou a verificação de integridade — "
            f"append recusado: {_pre_errors[0]}"
        )
    prev_hash = "0" * 64
    seq = 0
    for ev in prior if prior is not None else _iter_events(path):
        prev_hash = str(ev.get("entry_hash", prev_hash))
        seq = max(seq, int(ev.get("seq", 0)))
    seq += 1
    body = {
        "schema": SCHEMA_VERSION,
        "seq": seq,
        "ts": _now_iso(),
        "kind": kind,
        "payload": payload,
        "prev_hash": prev_hash,
    }
    entry_hash = hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    body["entry_hash"] = entry_hash
    payload_bytes = (json.dumps(body, ensure_ascii=False) + os.linesep).encode("utf-8")
    opened = contextlib.nullcontext(stream) if stream is not None else path.open("ab", buffering=0)
    with opened as journal:
        before = len(original) if original is not None else os.fstat(journal.fileno()).st_size
        try:
            if journal.write(payload_bytes) != len(payload_bytes):
                raise OSError("gravação parcial de eventos")
            os.fsync(journal.fileno())
            _record_tip(repo, entry_hash)
        except (OSError, ValueError):
            journal.truncate(before)
            os.fsync(journal.fileno())
            raise
    return body


def append_event(
    repo_root: Path | str,
    kind: str,
    payload: dict[str, Any],
    *,
    pinned_parent: bool = False,
) -> dict:
    """Append canônico: sequência monotônica + cadeia de hashes sob lock e âncora."""
    if kind not in _VALID_KINDS:
        raise ValueError(f"kind inválido: {kind!r} (válidos: {sorted(_VALID_KINDS)})")
    repo = resolve_filesystem_path(repo_root)
    path = events_path(repo)
    _assert_safe_events_target(repo, path, write=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    if is_reparse_path(path.parent):
        raise ValueError(f"diretório de eventos é symlink/junction: {path.parent}")

    with _events_file_lock(path, timeout=10.0, pinned_parent=pinned_parent):
        _assert_safe_events_target(repo, path, write=True)
        if pinned_parent:
            with _open_pinned_journal(path) as stream:
                return _append_event_locked(repo, path, kind, payload, stream=stream)
        return _append_event_locked(repo, path, kind, payload)


def verify(repo_root: Path | str) -> list[str]:
    """Cadeia interna + âncora de ponta. Lista vazia = íntegro."""
    repo = resolve_filesystem_path(repo_root)
    try:
        path = events_path(repo)
        _assert_safe_events_target(repo, path, write=False)
    except ValueError as exc:
        return [str(exc)]
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    try:
        return _verify_lines(repo, lines)[1]
    except (OSError, TypeError, ValueError) as exc:
        return [
            "CUSTODY-UNAVAILABLE: não foi possível verificar a âncora de ponta "
            f"({type(exc).__name__}: {exc}) — fail-closed, âncora nunca "
            "recriada"
        ]


def _verify_lines(repo: Path, lines: list[str]) -> tuple[list[dict], list[str]]:
    errors: list[str] = []
    prev = "0" * 64
    last_hash: str | None = None
    last_seq = 0
    _events: list[dict] = []
    if lines:
        for _ln_no, _ln in enumerate(lines, 1):
            _ln = _ln.strip()
            if not _ln:
                errors.append(f"linha {_ln_no}: linha vazia fora da cadeia de eventos")
                break
            try:
                _obj = json.loads(_ln)
            except json.JSONDecodeError:
                errors.append(
                    f"linha {_ln_no}: JSON malformado — conteúdo injetado no stream de eventos"
                )
                break
            if not isinstance(_obj, dict):
                errors.append(f"linha {_ln_no}: evento não-objeto no stream")
                break
            _events.append(_obj)
    for i, ev in enumerate(_events, 1):
        if ev.get("schema") != SCHEMA_VERSION:
            errors.append(f"evento #{i}: schema {ev.get('schema')} != {SCHEMA_VERSION}")
        if ev.get("prev_hash") != prev:
            errors.append(f"evento #{i}: prev_hash divergente da cadeia")
            break
        seq = int(ev.get("seq", 0))
        if seq != last_seq + 1:
            errors.append(f"evento #{i}: seq {seq} não monotônica (esperado {last_seq + 1})")
            break
        last_seq = seq
        recomputed = hashlib.sha256(
            json.dumps(
                {k: v for k, v in ev.items() if k != "entry_hash"},
                sort_keys=True,
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()
        if recomputed != ev.get("entry_hash"):
            errors.append(f"evento #{i}: entry_hash incorreto (conteúdo adulterado)")
            break
        prev = str(ev["entry_hash"])
        last_hash = str(ev["entry_hash"])
    tip = load_tip(repo)
    if tip is not None and last_hash is None:
        errors.append("âncora existe mas log está vazio — log apagado")
    elif tip is not None and last_hash != tip:
        errors.append("âncora de ponta diverge do log — reescrita/truncamento de rabo")
    elif tip is None and last_hash is not None:
        # C-13: a âncora ausente PODE ser apenas custódia movida. Se o
        # ponteiro local diz que a custódia estava em outro lugar, isso é
        # DITO pelo nome — não é acusação de adulteração. A âncora NUNCA é
        # recriada e NUNCA se procura em outro lugar para obter verde.
        _mismatch = _custody_divergence_safe(repo)
        if _mismatch:
            errors.append(_mismatch)
        errors.append(
            "log existe mas âncora de ponta ausente — histórico pode ter "
            "sido reescrito"
        )
    elif tip is None and last_hash is None:
        # Log vazio: ainda assim, uma custódia divergente precisa ser dita.
        _mismatch = _custody_divergence_safe(repo)
        if _mismatch:
            errors.append(_mismatch)
    return _events, errors


def _custody_divergence_safe(repo: Path) -> str | None:
    """Divergência de custódia entre sessões (None se não há ou não se sabe)."""
    try:
        return custody_divergence(repo, state_root=state_dir(repo))
    except (OSError, TypeError, ValueError):
        return None


def migrate(repo_root: Path | str) -> dict:
    """Backfill idempotente: importa exec_log.jsonl, gate_cache.json e manifests
    pertencentes ao `state_dir` ativo (nunca contamina estado externo com `<repo>/.henke`)."""
    repo = resolve_filesystem_path(repo_root)
    sd = state_dir(repo)
    path = events_path(repo)
    _assert_safe_events_target(repo, path, write=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    uses_default = _uses_default_state(repo)
    legacy_sd = repo / ".henke"

    with _events_file_lock(path, timeout=60.0):
        already = any(
            ev.get("kind") == "migrate_marker"
            for ev in (_iter_events(path) or [])
        )
        stats = {"exec": 0, "gate_result": 0, "scan_result": 0, "skipped": already}
        if already:
            return stats

        exec_log = sd / "exec_log.jsonl"
        if not exec_log.is_file() and uses_default:
            exec_log = legacy_sd / "exec_log.jsonl"
        for obj in _iter_events(exec_log) or []:
            _append_event_locked(repo, path, "exec", {"origin": "exec_log", "entry": obj})
            stats["exec"] += 1

        gate_candidates = [sd / "cache" / "gate_cache.json"]
        if os.environ.get("HENKE_CACHE_DIR"):
            gate_candidates.insert(0, cache_root(repo) / "gate_cache.json")
        if uses_default:
            gate_candidates.append(legacy_sd / "cache" / "gate_cache.json")
        gate_index = next((c for c in gate_candidates if c.is_file()), None)
        if gate_index is not None:
            try:
                idx = json.loads(gate_index.read_text(encoding="utf-8"))
                entries = idx.get("entries", idx) if isinstance(idx, dict) else idx
                if isinstance(entries, dict):
                    iterable = entries.values()
                elif isinstance(entries, list):
                    iterable = entries
                else:
                    iterable = []
                for entry in iterable:
                    if isinstance(entry, dict):
                        _append_event_locked(
                            repo, path, "gate_result", {"origin": "gate_cache", "entry": entry}
                        )
                        stats["gate_result"] += 1
            except (OSError, json.JSONDecodeError):
                pass

        scans_dir = sd / "cache" / "scans"
        if not scans_dir.is_dir() and uses_default:
            scans_dir = legacy_sd / "cache" / "scans"
        if scans_dir.is_dir():
            for mf in sorted(scans_dir.glob("*.json")):
                try:
                    obj = json.loads(mf.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                _append_event_locked(
                    repo, path, "scan_result", {"origin": f"scan_manifest:{mf.name}", "entry": obj}
                )
                stats["scan_result"] += 1

        _append_event_locked(
            repo,
            path,
            "migrate_marker",
            {"counts": {k: v for k, v in stats.items() if k != "skipped"}},
        )
    return stats


def rebuild_derived(repo_root: Path | str) -> dict:
    """Regera `LEDGER.json` (preservando `_CTX_FIELDS` v3) e `gate_cache.json`
    (em `state_paths.cache_root(repo)`) após validar `verify(repo)`."""
    repo = resolve_filesystem_path(repo_root)
    sd = state_dir(repo)
    ev_file = events_path(repo)
    _assert_safe_events_target(repo, ev_file, write=True)
    if ev_file.is_file() or load_tip(repo) is not None:
        errs = verify(repo)
        if errs:
            raise ValueError(f"events.jsonl falhou a verificação antes de rebuild_derived: {errs[0]}")

    ledger: list[dict] = []
    gate_index: dict[str, dict] = {}
    _seen_exec: set[str] = set()

    def _fold_exec(entry: dict) -> None:
        if not isinstance(entry, dict):
            return
        key = str(
            entry.get("entry_hash")
            or hashlib.sha256(
                json.dumps(entry, sort_keys=True, default=str, ensure_ascii=False).encode("utf-8")
            ).hexdigest()
        )
        if key in _seen_exec:
            return
        _seen_exec.add(key)
        if isinstance(entry.get("testes_descobertos"), int) and entry["testes_descobertos"] > 0:
            item: dict[str, Any] = {
                "cmd": entry.get("cmd", ""),
                "exit": entry.get("exit", 0),
                "testes_descobertos": entry["testes_descobertos"],
                "testes_passados": entry.get("testes_passados", 0),
                "stdout_sha256": entry.get("stdout_sha256", ""),
                "entry_hash": entry.get("entry_hash", ""),
            }
            for ctx_k in _LEDGER_CTX_FIELDS:
                if ctx_k in entry:
                    item[ctx_k] = entry[ctx_k]
            ledger.append(item)

    exec_log = sd / "exec_log.jsonl"
    for obj in _iter_events(exec_log) or []:
        _fold_exec(obj)
    for ev in _iter_events(ev_file) or []:
        if ev.get("kind") == "exec":
            pl = ev.get("payload", {})
            _fold_exec(pl.get("entry", pl))
        elif ev.get("kind") == "gate_result":
            pl = ev.get("payload", {})
            entry = pl.get("entry", pl)
            if isinstance(entry, dict) and entry.get("key"):
                gate_index[str(entry["key"])] = entry

    from henke.run_state import _atomic_write_json

    if ledger:
        safe_regular_file(sd / "LEDGER.json", repo if _uses_default_state(repo) else sd)
        _atomic_write_json(sd / "LEDGER.json", ledger)
    if gate_index:
        croot = cache_root(repo)
        safe_regular_file(croot / "gate_cache.json", croot)
        _atomic_write_json(
            croot / "gate_cache.json",
            {"schema": SCHEMA_VERSION, "entries": gate_index},
        )
    return {"ledger_entries": len(ledger), "gate_entries": len(gate_index)}
