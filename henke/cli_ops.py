"""cli_ops.py — ops de tooling: install-hook, report-html, test-impact, watch, clean."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
from henke.cli_exec import _cmd_exec
from henke.winpath import is_reparse_entry, resolve_filesystem_path


def _audit_tree_hash(out_dir: Path) -> tuple[int, str]:
    """Hash da árvore de ``out_dir``, sem atravessar reparse points.

    §2.11: ``rglob`` **atravessa** antes de filtrar — uma junction para fora
    fazia o hash cobrir o alvo externo, e mutar esse alvo mudava o
    ``tree_sha256`` de uma cópia que deveria ser isolada (F-04).

    ``os.walk`` respeita a poda in-place de ``dirnames`` **antes** de descer.
    Entradas reparse (symlink ou junction) são podadas; falha de leitura é
    presença presumida, então o diretório não é descido.
    """
    h = hashlib.sha256()
    count = 0
    for dirpath, dirnames, filenames in os.walk(out_dir):
        dirnames[:] = sorted(
            d for d in dirnames if not is_reparse_entry(Path(dirpath) / d)
        )
        for fn in sorted(filenames):
            p = Path(dirpath) / fn
            if is_reparse_entry(p) or not p.is_file():
                continue
            rel = p.relative_to(out_dir).as_posix()
            h.update(rel.encode("utf-8") + b"\0" + str(p.stat().st_size).encode() + b"\0")
            with open(p, "rb") as _f:  # chunks: .git pode carregar packfiles de GB
                for _chunk in iter(lambda: _f.read(1 << 20), b""):
                    h.update(_chunk)
            count += 1
    return count, h.hexdigest()


def _audit_copy_destination_allowed(repo_root: Path, out_dir: Path) -> bool:
    if out_dir.exists():
        print(f"ERRO: destino já existe: {out_dir} (cópia isolada exige diretório novo).",
              file=sys.stderr)
        return False
    try:
        out_dir.relative_to(repo_root)
        print("ERRO: a cópia isolada não pode ficar dentro do repo auditado.",
              file=sys.stderr)
        return False
    except ValueError:
        return True


def _write_audit_manifest(repo_root, out_dir, count, tree_sha) -> bool:
    manifest = {
        "source": str(repo_root),
        "copy": str(out_dir),
        "files": count,
        "tree_sha256": tree_sha,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "note": "cópia isolada congelada — compare tree_sha256 antes/depois da auditoria",
    }
    manifest_p = out_dir.parent / f"{out_dir.name}.manifest.json"
    try:
        manifest_p.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                              encoding="utf-8")
    except OSError as exc:
        print(f"ERRO: cópia criada mas manifesto falhou: {exc}", file=sys.stderr)
        return False
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return True


def _audit_copy_ignore(_dir: str, names: list[str]) -> set[str]:
    return {n for n in names if n in ("__pycache__", ".pytest_cache",
                                      ".workbuddy-ai", "node_modules")}


def _cmd_audit_copy(repo_root: Path, out_dir: Path) -> int:
    """Materializa a cópia isolada congelada de PROTOCOLO §2/§6: copia a
    árvore (incluindo .git — o root commit ancora a identidade F-06) e grava
    `<out>.manifest.json` com contagem de arquivos e `tree_sha256` — o hash
    registrado no ato da cópia que prova congelamento antes/depois."""
    repo_root = resolve_filesystem_path(repo_root)
    out_dir = resolve_filesystem_path(out_dir)
    if not _audit_copy_destination_allowed(repo_root, out_dir):
        return 2

    try:
        shutil.copytree(repo_root, out_dir, ignore=_audit_copy_ignore, symlinks=True)
    except (OSError, shutil.Error) as exc:
        print(f"ERRO: falha ao materializar cópia isolada: {exc}", file=sys.stderr)
        return 2

    count, tree_sha = _audit_tree_hash(out_dir)
    return 0 if _write_audit_manifest(repo_root, out_dir, count, tree_sha) else 2






def _cmd_install_hook(repo_root: Path, force: bool = False, refresh_baseline: bool = False) -> int:
    from henke.install_hook import install_hook

    ok, msg = install_hook(repo_root, force=force, refresh_baseline=refresh_baseline)
    if ok:
        print(f"[OK] {msg}")
        return 0
    else:
        print(f"ERRO: {msg}", file=sys.stderr)
        return 2 if "não é um repositório git" in msg.lower() else 1




def _cmd_report_html(repo_root: Path, out_path: Path | None = None) -> int:
    from henke.report_generator import generate_report

    try:
        res = generate_report(repo_root, output_file=out_path)
        print(f"[OK] Relatório gerado em: {res}")
        return 0
    except Exception as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 1


def _print_test_impact(sel, as_json: bool) -> None:
    if as_json:
        print(json.dumps({
            "mode": sel.mode,
            "changed_files": list(sel.changed_files),
            "test_files": list(sel.test_files),
            "reasons": list(sel.reasons),
            "unresolved_files": list(sel.unresolved_files),
        }, ensure_ascii=False, indent=2))
    else:
        print(f"mode={sel.mode} tests={len(sel.test_files)} "
              f"changed={len(sel.changed_files)} reasons={','.join(sel.reasons) or '-'}")
        for t in sel.test_files:
            print(f"  selected: {t}")



def _select_impact(repo_root, base, full, build_import_graph, ImpactSelection, select_tests):
    if full:
        from henke.test_impact import discover_changed_files
        changed = discover_changed_files(repo_root, base)
        return ImpactSelection("full", tuple(changed), (), ("forced_full",), ())
    else:
        graph = build_import_graph(repo_root)
        return select_tests(repo_root, base, graph.direct,
                           unresolved=graph.unresolved)


def _cmd_test_impact(repo_root: Path, base: str, *, full: bool = False,
                     run: bool = False, as_json: bool = False) -> int:
    from henke.import_graph import build_import_graph
    from henke.test_impact import (
        GitDiscoveryError, ImpactSelection, build_unittest_command, select_tests,
    )
    try:
        sel = _select_impact(repo_root, base, full, build_import_graph,
                             ImpactSelection, select_tests)
    except GitDiscoveryError as exc:
        print(f"ERRO: descoberta Git falhou: {exc}", file=sys.stderr)
        return 2

    _print_test_impact(sel, as_json)

    if not run:
        return 0
    if sel.mode == "selected" and not sel.test_files:
        print("no_changes: nenhum teste a executar.")
        return 0
    cmd = build_unittest_command(sel, repo_root)
    ledger = repo_root / ".henke" / "LEDGER.json"
    exec_log = repo_root / ".henke" / "exec_log.jsonl"
    return _cmd_exec(repo_root, ledger, exec_log, ["--"] + cmd)


def _cmd_watch(repo_root: Path, *, quiet: bool = False,
               poll: float = 0.75, debounce: float = 0.30) -> int:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("ERRO: 'henke watch' é exclusivamente foreground/interativo (TTY exigido).",
              file=sys.stderr)
        return 2
    from henke.henke_watch import WatchConfig, WatchController
    cfg = WatchConfig(repo_root=repo_root, poll_interval_sec=poll,
                      debounce_sec=debounce, quiet=quiet)
    return WatchController(cfg).run_foreground()


def _clean_restore(repo_root, restore, execute, restore_batch) -> int:
    if not execute:
        print("ERRO: --restore exige --execute.", file=sys.stderr)
        return 2
    n = restore_batch(repo_root, restore)
    if n == 0:
        # DS-2: "0 restaurados" não é sucesso — todos os itens foram
        # pulados (não-verificados, destino ocupado ou fora da raiz).
        print(f"[FALHA] 0 item(ns) restaurado(s) do batch {restore} "
              "(veja clean_log.jsonl).", file=sys.stderr)
        return 1
    print(f"[OK] {n} item(ns) restaurado(s) do batch {restore}.")
    return 0


def _clean_purge(repo_root, execute, confirm_batch, purge_expired_batch) -> int:
    if not execute or not confirm_batch:
        print("ERRO: --purge-expired exige --execute e --confirm-batch <id>.",
              file=sys.stderr)
        return 2
    try:
        n = purge_expired_batch(repo_root, confirm_batch,
                                now=datetime.now(timezone.utc))
    except ValueError as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2
    print(f"[OK] batch {confirm_batch} purgado ({n}).")
    return 0


def _clean_plan_payload(candidates, leftovers, execute) -> dict:
    return {
        "candidates": [
            {"source": str(c.source), "kind": c.kind, "size_bytes": c.size_bytes}
            for c in candidates
        ],
        "staging_leftovers": [str(p) for p in leftovers],
        "dry_run": not execute,
    }


def _print_clean_plan(candidates, leftovers, execute, as_json) -> None:
    if as_json:
        print(json.dumps(_clean_plan_payload(candidates, leftovers, execute),
                         ensure_ascii=False, indent=2))
    else:
        for c in candidates:
            print(f"  [{c.kind}] {c.source} ({c.size_bytes} bytes)")
        for p in leftovers:
            print(f"  [staging-leftover] {p}")
        print(f"{len(candidates)} candidato(s); "
              f"{'EXECUTANDO quarentena' if execute else 'dry-run (use --execute para mover)'}")


def _cmd_clean(repo_root: Path, *, execute: bool = False,
               restore: str | None = None, purge_expired: bool = False,
               confirm_batch: str | None = None, as_json: bool = False) -> int:
    from henke.henke_clean import (
        plan_clean, purge_expired_batch, quarantine, restore_batch,
        staging_leftovers,
    )
    if restore is not None:
        return _clean_restore(repo_root, restore, execute, restore_batch)
    if purge_expired:
        return _clean_purge(repo_root, execute, confirm_batch, purge_expired_batch)
    candidates = plan_clean(repo_root)
    leftovers = staging_leftovers(repo_root)
    _print_clean_plan(candidates, leftovers, execute, as_json)
    if not execute:
        return 0
    if not candidates:
        return 0
    batch = quarantine(repo_root, candidates)
    print(f"[OK] batch {batch.batch_id}: {len(batch.items)} item(ns) em quarentena "
          f"(expira {batch.expires_at}).")
    return 0
