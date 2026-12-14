"""Run and attribute Henke line coverage from an isolated Python environment."""
from __future__ import annotations

import argparse
import atexit
from contextlib import contextmanager
import hashlib
import json
try:
    import _json as _native_json
    _NATIVE_ENCODE_ASCII = _native_json.encode_basestring_ascii
    _NATIVE_MAKE_ENCODER = _native_json.make_encoder
except ImportError:
    _NATIVE_ENCODE_ASCII = None
    _NATIVE_MAKE_ENCODER = None
import marshal
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import sysconfig
import tempfile
import types

GLOBAL_FLOOR = 85

FLOORS = {
    "henke/agent_bootstrap.py": 85,
    "henke/skills_manifest.py": 85,
    "henke/metricas/ui_craft_scan.py": 85,
}

CRITICAL_FLOORS = {
    "henke/cli_check.py": 92,
    "henke/cli_exec.py": 92,
    "henke/rs_custody.py": 92,
    "henke/audit_ledger.py": 92,
    "henke/metricas/coverage_ledger.py": 92,
    "henke/auto_audit.py": 92,
    "henke/auto_gates.py": 92,
    "henke/spec_drift.py": 92,
}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_collector(coverage_site: str | None):
    if coverage_site is None:
        from coverage import Coverage

        return Coverage
    sys.path.insert(0, coverage_site)
    try:
        from coverage import Coverage

        return Coverage
    finally:
        sys.path.pop(0)


_IGNORED_PATH_PARTS = frozenset({"site-packages", "dist-packages"})


def _source_path(filename: object) -> Path | None:
    if not isinstance(filename, str):
        return None
    path = Path(filename)
    if path.name.casefold() == "collector_bootstrap.py":
        return None
    if path.suffix.lower() in {".py", ".pyw"} and path.is_absolute():
        parts = {part.casefold() for part in path.parts[:-1]}
        if parts.intersection(_IGNORED_PATH_PARTS):
            return None
        if parts.intersection({"henke", "evals"}):
            return path
    return None


def _record_observed(observed: dict, path: Path, value: object) -> None:
    keys = {os.path.normcase(os.path.abspath(path))}
    try:
        keys.add(os.path.normcase(str(path.resolve())))
    except OSError:
        pass
    for key in keys:
        observed.setdefault(key, set()).add(value)


_TRACKED_AUDIT_EVENTS = frozenset({"exec", "function.__new__", "object.__setattr__"})
_COMPILED_CACHE: dict[tuple[str, str, int], tuple[types.CodeType | None, frozenset[types.CodeType]]] = {}
_STAT_CODES_CACHE: dict[tuple[str, int, int, int, int, int], tuple[types.CodeType | None, frozenset[types.CodeType]]] = {}


def _walk_codes(root: types.CodeType) -> set[types.CodeType]:
    found = {root}
    stack = [root]
    while stack:
        current = stack.pop()
        for child in current.co_consts:
            if isinstance(child, types.CodeType) and child not in found:
                found.add(child)
                stack.append(child)
    return found


def _compiled_for_bytes(
    path: Path, content: bytes, source_hash: str,
) -> tuple[types.CodeType | None, frozenset[types.CodeType]]:
    cache_key = (str(path), source_hash, sys.flags.optimize)
    cached = _COMPILED_CACHE.get(cache_key)
    if cached is not None:
        return cached
    try:
        compiled = compile(
            content, str(path), "exec",
            dont_inherit=True, optimize=sys.flags.optimize,
        )
    except SyntaxError:
        result = (None, frozenset())
    else:
        result = (compiled, frozenset(_walk_codes(compiled)))
    if len(_COMPILED_CACHE) < 512:
        _COMPILED_CACHE[cache_key] = result
    return result


def _mark_assigned_code(observed: dict, filename: object, code: types.CodeType) -> None:
    path = _source_path(filename)
    if path is None:
        return
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return
    _record_observed(
        observed,
        path,
        (hashlib.sha256(content).hexdigest(), hashlib.sha256(marshal.dumps(code)).hexdigest()),
    )


def _observe_code_assignment(observed: dict, args: tuple) -> None:
    if len(args) != 3 or args[1] != "__code__":
        return
    target_obj, _, code = args
    if not isinstance(code, types.CodeType):
        return
    if isinstance(target_obj, types.FunctionType):
        if target_obj.__code__ == code:
            return
        _mark_assigned_code(observed, target_obj.__code__.co_filename, code)
        return
    _mark_assigned_code(observed, code.co_filename, code)


def _codes_for_path_stat(path: Path) -> tuple[types.CodeType | None, frozenset[types.CodeType]] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    stat_key = (str(path), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, sys.flags.optimize)
    cached = _STAT_CODES_CACHE.get(stat_key)
    if cached is not None:
        return cached
    try:
        content = path.read_bytes()
    except OSError:
        return None
    source_hash = hashlib.sha256(content).hexdigest()
    result = _compiled_for_bytes(path, content, source_hash)
    if len(_STAT_CODES_CACHE) < 512:
        _STAT_CODES_CACHE[stat_key] = result
    return result


def _observe_function_new(observed: dict, args: tuple) -> None:
    if not args or not isinstance(args[0], types.CodeType):
        return
    code = args[0]
    path = _source_path(code.co_filename)
    if path is None:
        return
    loaded = _codes_for_path_stat(path)
    if loaded is None:
        return
    compiled, all_codes = loaded
    if compiled is None or code not in all_codes:
        _mark_assigned_code(observed, code.co_filename, code)


def _observe_execution(observed: dict, event: str, args: tuple) -> None:
    if event not in _TRACKED_AUDIT_EVENTS:
        return
    if event == "object.__setattr__":
        _observe_code_assignment(observed, args)
        return
    if event == "function.__new__":
        _observe_function_new(observed, args)
        return
    if not args or not isinstance(args[0], types.CodeType):
        return
    code = args[0]
    path = _source_path(code.co_filename)
    if path is None:
        return
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return
    source_hash = hashlib.sha256(content).hexdigest()
    expected, _ = _compiled_for_bytes(path, content, source_hash)
    entry: object = (
        source_hash
        if code == expected
        else (source_hash, hashlib.sha256(marshal.dumps(code)).hexdigest())
    )
    _record_observed(observed, path, entry)


def _fragment_hash(path: Path, observed: dict):
    hashes = None
    try:
        hashes = observed.get(os.path.normcase(str(path.resolve())))
    except OSError:
        hashes = None
    if hashes is None:
        hashes = observed.get(os.path.normcase(os.path.abspath(path)))
    if not hashes:
        return None
    mismatches = [
        {"source_sha256": source, "code_sha256": code}
        for source, code in sorted(val for val in hashes if isinstance(val, tuple))
    ]
    if mismatches:
        return {"runtime_code_mismatches": mismatches}
    return min(hashes) if len(hashes) == 1 else None


def _dump_sources_json(sources: dict) -> str:
    if _NATIVE_MAKE_ENCODER is not None and _NATIVE_ENCODE_ASCII is not None:
        enc = _NATIVE_MAKE_ENCODER(None, None, _NATIVE_ENCODE_ASCII, None, ": ", ", ", True, False, True)
        return "".join(enc(sources, 0))
    return json.dumps(sources, sort_keys=True)


def _export_fragment(cov, observed: dict) -> None:
    cov.save()
    data = cov.get_data()
    sources = {name: _fragment_hash(Path(name), observed) for name in data.measured_files()}
    Path(data.data_filename() + ".sources.json").write_text(
        _dump_sources_json(sources), encoding="utf-8",
    )


def _save_fragment(cov, observed: dict) -> None:
    cov.stop()
    _export_fragment(cov, observed)


def start_process(coverage_site: str | None = None) -> None:
    if getattr(sys, "_henke_coverage_started", False):
        return

    coverage = _load_collector(coverage_site)
    sys._henke_coverage_started = True
    cov = coverage(config_file=os.environ["HENKE_COVERAGE_CONFIG"])
    observed: dict = {}
    sys.addaudithook(lambda event, args: _observe_execution(observed, event, args))
    cov.start()
    # Shutdown export must not call cov.stop() or replace sys.settrace inside mutation guards.
    atexit.unregister(cov._atexit)
    atexit.register(_export_fragment, cov, observed)


def _copy_target(path: Path, canonical: Path, canonical_root: Path, source_hash: str | None) -> Path:
    package = "evals" if canonical_root.name.casefold() == "evals" else "henke"
    indexes = [i for i, part in enumerate(path.parts[:-1]) if part.casefold() == package]
    if not indexes:
        raise ValueError(f"fonte sem raiz atribuível: {path}")
    copy_root = Path(*path.parts[:indexes[-1] + 1])
    # An enclosing directory shared with canonical is not a copied package root.
    if canonical_root.is_relative_to(copy_root):
        raise ValueError(f"fonte sem raiz atribuível: {path}")
    if source_hash is None:
        raise ValueError(f"fonte elegível sem proveniência: {path}")
    return canonical.joinpath(*path.parts[indexes[-1] + 1:])


def attributable_source(path: Path, canonical: Path, source_hash: str | None) -> tuple[Path | None, str]:
    """Match a source via the last henke/evals directory and its captured SHA-256."""
    resolved = path.resolve()
    canonical_root = canonical.resolve()
    if resolved.is_relative_to(canonical_root):
        if not resolved.is_file() or source_hash != digest(resolved):
            raise ValueError(f"fonte canônica ausente ou alterada: {resolved}")
        return canonical / resolved.relative_to(canonical_root), "canonical"
    target = _copy_target(resolved, canonical, canonical_root, source_hash)
    resolved_target = target.resolve()
    if resolved_target.is_file() and source_hash == digest(resolved_target):
        return target, "matching_copy"
    return None, "fixture_with_different_content"


def make_config(canonical: Path, data: Path) -> str:
    return (
        "[run]\n"
        "include =\n"
        "    */henke/*.py\n"
        "    */henke/**/*.py\n"
        "    */evals/*.py\n"
        "    */evals/**/*.py\n"
        "omit =\n"
        f"    {data.parent / 'collector_bootstrap.py'}\n"
        "    */site-packages/*\n"
        "    *\\site-packages\\*\n"
        "    */dist-packages/*\n"
        "    *\\dist-packages\\*\n"
        "parallel = true\n"
        "disable_warnings = module-not-imported, no-data-collected\n"
        f"data_file = {data}\n\n"
        f"[paths]\nsource =\n    {canonical}\n    */henke\n    *\\henke\n"
        f"evals =\n    {canonical.parent / 'evals'}\n    */evals\n    *\\evals\n\n"
        "[report]\n"
        "exclude_lines =\n"
        "    (?i:[#]\\s*pragma:\\s*posix-only\\b)\n"
    )


def _fragment_snapshot(fragment: Path) -> tuple[tuple[int, int, int, int], bytes]:
    before = fragment.lstat()
    if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & 0x400:
        raise ValueError(f"fragmento não é arquivo regular: {fragment}")
    with fragment.open("rb") as stream:
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            raise ValueError(f"fragmento alterado durante a inspeção: {fragment}")
        content = stream.read()
    return (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns), content


@contextmanager
def _read_fragment(fragment: Path):
    from coverage import CoverageData

    before, content = _fragment_snapshot(fragment)
    if not content.startswith(b"SQLite format 3\x00"):
        raise ValueError(f"fragmento ilegível: {fragment}")
    # CoverageData can initialize its input; inspect only a private copy.
    with tempfile.TemporaryDirectory() as directory:
        copy = Path(directory) / "coverage"
        copy.write_bytes(content)
        data = CoverageData(basename=str(copy))
        data.read()
        yield data
        if copy.read_bytes() != content:
            raise ValueError(f"fragmento ilegível: {fragment}")
    if _fragment_snapshot(fragment) != (before, content):
        raise ValueError(f"fragmento alterado durante a inspeção: {fragment}")


def _validate_runtime_mismatches(value: dict) -> None:
    if set(value) != {"runtime_code_mismatches"}:
        raise ValueError("recibo de código divergente malformado")
    entries = value["runtime_code_mismatches"]
    if not isinstance(entries, list) or not entries:
        raise ValueError("recibo de código divergente vazio")
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"source_sha256", "code_sha256"}:
            raise ValueError("entrada de código divergente malformada")
        for digest_hex in entry.values():
            if not isinstance(digest_hex, str) or not re.fullmatch(r"[0-9a-f]{64}", digest_hex):
                raise ValueError("hash de proveniência inválido")


def _measurement_target(key: Path, canonical: Path, source_hash: object, lines: list[int]):
    packages = [part.casefold() for part in key.parts[:-1] if part.casefold() in {"henke", "evals"}]
    pkg_canonical = (canonical.parent / "evals") if (packages and packages[-1] == "evals") else canonical
    if isinstance(source_hash, dict):
        _validate_runtime_mismatches(source_hash)
        targets = set()
        for entry in source_hash["runtime_code_mismatches"]:
            target, _ = attributable_source(key, pkg_canonical, entry["source_sha256"])
            if target is not None:
                targets.add(str(target))
        return sorted(targets), "runtime_code_mismatch"
    if source_hash is None and not lines:
        resolved = key.resolve()
        pkg_root = pkg_canonical.resolve()
        if resolved.is_relative_to(pkg_root) and resolved.is_file():
            return pkg_canonical / resolved.relative_to(pkg_root), "canonical_unexecuted"
        return None, "unexecuted_without_canonical"
    return attributable_source(key, pkg_canonical, source_hash)


def _merge_fragment(fragment: Path, canonical: Path, combined, decisions: list | None = None):
    try:
        sources = json.loads(Path(str(fragment) + ".sources.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        with _read_fragment(fragment) as data:
            if data.measured_files():
                raise
        if decisions is not None:
            decisions.append({
                "fragment": fragment.name,
                "status": "empty_without_provenance",
                "path": None,
                "sha256": None,
                "target": None,
            })
        return
    with _read_fragment(fragment) as data:
        for name in sorted(data.measured_files()):
            key = Path(name)
            if not key.is_absolute():
                raise ValueError(f"fragmento usa caminho relativo: {name}")
            lines = data.lines(name) or []
            source_hash = sources[name]
            target, status = _measurement_target(key, canonical, source_hash, lines)
            if status == "runtime_code_mismatch":
                yield {
                    "fragment": fragment.name,
                    "path": name,
                    "sha256": None,
                    "target": None,
                    "quarantined_targets": target,
                    "status": status,
                    **source_hash,
                }
            else:
                if target is not None:
                    combined.add_lines({str(target): lines})
                yield {
                    "fragment": fragment.name,
                    "path": name,
                    "sha256": source_hash,
                    "target": str(target) if target else None,
                    "status": status,
                }


def combine(repo: Path, out: Path) -> dict:
    from coverage import CoverageData

    fragments = sorted(path for path in out.glob("fragment.*") if path.suffix != ".json")
    if not fragments:
        raise ValueError("nenhum fragmento de cobertura recebido")
    combined = CoverageData(basename=str(out / "combined"))
    decisions: list[dict] = []
    canonical_henke = (repo / "henke").resolve() if (repo / "henke").exists() else (repo / "henke")
    for fragment in fragments:
        decisions.extend(_merge_fragment(fragment, canonical_henke, combined, decisions))
    quarantined = {
        target
        for decision in decisions
        for target in decision.get("quarantined_targets", [])
    }
    present = sorted(quarantined.intersection(combined.measured_files()))
    if present:
        combined.purge_files(present)
    combined.write()
    (out / "proveniencia.json").write_text(json.dumps(decisions, indent=2), encoding="utf-8")
    return {
        "combined": str(out / "combined"),
        "decisions": decisions,
        "quarantined": present,
    }


def _suite_cli(henke_cli: Path | None = None) -> Path:
    path = (
        Path(henke_cli)
        if henke_cli is not None
        else Path(__file__).resolve().parents[1] / "henke" / "henke_cli.py"
    )
    if not path.is_absolute() or not path.is_file():
        raise ValueError("--henke-cli exige caminho absoluto para um arquivo existente")
    return path.resolve()


_DEFAULT_TIMEOUT_SEC = 3300
_POSIX_ONLY_RE = re.compile(r"#\s*pragma:\s*posix-only\b", re.IGNORECASE)
_NO_COVER_RE = re.compile(r"#\s*pragma:\s*no\s*cover\b", re.IGNORECASE)


def _scan_file_pragmas(path: Path) -> tuple[list[int], list[int]]:
    import io
    import tokenize

    posix_lines: list[int] = []
    no_cover_lines: list[int] = []
    try:
        src = path.read_text(encoding="utf-8", errors="replace")
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type != tokenize.COMMENT:
                continue
            if _POSIX_ONLY_RE.search(tok.string):
                posix_lines.append(tok.start[0])
            elif _NO_COVER_RE.search(tok.string):
                no_cover_lines.append(tok.start[0])
    except (OSError, tokenize.TokenError, IndentationError):
        return [], []
    return posix_lines, no_cover_lines


def _collect_pragma_report(repo: Path, files: dict) -> dict:
    henke_dir = (repo / "henke").resolve()
    posix_files: dict[str, list[int]] = {}
    no_cover_files: dict[str, list[int]] = {}
    if henke_dir.is_dir():
        for pyf in sorted(henke_dir.rglob("*.py")):
            rel = pyf.relative_to(repo.resolve()).as_posix()
            p_lines, nc_lines = _scan_file_pragmas(pyf)
            if p_lines:
                posix_files[rel] = p_lines
            if nc_lines:
                no_cover_files[rel] = nc_lines
    excluded_total = sum(
        int((data.get("summary") or {}).get("excluded_lines", 0))
        for data in files.values()
        if isinstance(data, dict)
    )
    return {
        "posix_only_excluded_lines": excluded_total,
        "posix_only_comment_lines": sum(len(v) for v in posix_files.values()),
        "posix_only_files": posix_files,
        "no_cover_ignored_policy": True,
        "no_cover_comment_lines": sum(len(v) for v in no_cover_files.values()),
        "no_cover_files": no_cover_files,
    }


def _run_suite(
    repo: Path,
    out: Path,
    config: Path,
    henke_cli: Path | None = None,
    timeout_sec: int = _DEFAULT_TIMEOUT_SEC,
) -> int:
    import coverage

    suite_cli = _suite_cli(henke_cli)
    repo = Path(repo).resolve()
    out = Path(out).resolve()
    config = Path(config).resolve()
    hook_key = hashlib.sha256(os.fsencode(config)).hexdigest()
    hook = Path(sysconfig.get_path("purelib")) / f"zz_henke_coverage_{hook_key}.pth"
    coverage_site = Path(coverage.__file__).resolve().parent.parent
    bootstrap = out / "collector_bootstrap.py"
    bootstrap.write_bytes(Path(__file__).read_bytes())
    launcher = (
        f"import os, runpy; os.environ.get('HENKE_COVERAGE_CONFIG') == {str(config)!a} "
        f"and runpy.run_path({str(bootstrap)!a})['start_process']({str(coverage_site)!a})\n"
    )
    environment = dict(os.environ, HENKE_COVERAGE_CONFIG=str(config), PYTHONIOENCODING="utf-8")
    if os.name == "nt":
        environment["PYTHONUTF8"] = "0"
    # Coverage can ship its own startup .pth. Use just one collector per process.
    environment.pop("COVERAGE_PROCESS_START", None)
    environment.pop("COVERAGE_PROCESS_CONFIG", None)
    with hook.open("x", encoding="ascii") as stream:
        stream.write(launcher)
    try:
        with (out / "unittest-stdout.log").open("xb") as stdout, (out / "unittest-stderr.log").open("xb") as stderr:
            return subprocess.run(
                [
                    sys.executable, "-Es", str(suite_cli), "exec", "--repo", str(repo),
                    "--timeout", str(int(timeout_sec)), "--", sys.executable, "-m", "unittest", "discover",
                    "-s", "tests", "-p", "test_*.py", "-v",
                ],
                cwd=repo, env=environment, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
            ).returncode
    finally:
        hook.unlink(missing_ok=True)


def _evaluate_floors(percent: float, files: dict, repo: Path | None = None) -> int:
    modules: dict[str, float] = {}
    root = repo.resolve() if repo is not None else None
    for name, data in files.items():
        pct = data["summary"]["percent_covered"]
        modules[name.replace("\\", "/")] = pct
        if root is not None:
            try:
                rel = Path(name).resolve().relative_to(root).as_posix()
                modules[rel] = pct
            except (OSError, ValueError):
                pass
    active_floors = dict(FLOORS)
    for name, minimum in CRITICAL_FLOORS.items():
        if (root is not None and (root / name).is_file()) or (root is None and name in modules):
            active_floors[name] = minimum
    for name, minimum in active_floors.items():
        print(f"{name}: {modules.get(name, 0):.2f}% (mínimo {minimum}%)")
    floors_passed = all(modules.get(name, 0) >= minimum for name, minimum in active_floors.items())
    return int(percent < GLOBAL_FLOOR or not floors_passed)


def _report_coverage(repo: Path, out: Path, config: Path) -> int:
    from coverage import Coverage, CoverageData

    combined_path = out / "combined"
    henke_dir = (repo / "henke").resolve()
    if henke_dir.is_dir():
        seeded = CoverageData(basename=str(combined_path))
        seeded.read()
        existing = {os.path.normcase(str(Path(f).resolve())) for f in seeded.measured_files()}
        missing = {
            str(pyf.resolve()): []
            for pyf in sorted(henke_dir.rglob("*.py"))
            if os.path.normcase(str(pyf.resolve())) not in existing
        }
        if missing:
            seeded.add_lines(missing)
            seeded.write()
    report = Coverage(config_file=str(config), data_file=str(combined_path))
    report.load()
    # Preserve the canonical henke/ denominator; evals is measured for provenance/ratchet.
    percent = report.report(include=["*/henke/*"], skip_empty=True)
    json_path = out / "coverage.json"
    report.json_report(outfile=str(json_path))
    content = json.loads(json_path.read_text(encoding="utf-8"))
    pragmas = _collect_pragma_report(repo, content.get("files") or {})
    content["henke_pragmas"] = pragmas
    json_path.write_text(json.dumps(content, indent=2), encoding="utf-8")
    print(
        f"pragma: posix-only excluídas: {pragmas['posix_only_excluded_lines']} linha(s) "
        f"(no-cover não excluído: {pragmas['no_cover_comment_lines']} ocorrência(s))",
    )
    return _evaluate_floors(percent, content["files"], repo)


def _collect_and_report(
    repo: Path,
    out: Path,
    config: Path,
    henke_cli: Path | None = None,
    timeout_sec: int = _DEFAULT_TIMEOUT_SEC,
) -> int:
    status = _run_suite(repo, out, config, henke_cli, timeout_sec=timeout_sec)
    summary = (out / "unittest-stderr.log").read_text(encoding="utf-8", errors="replace")
    print("\n".join(summary.splitlines()[-6:]), flush=True)
    if status:
        return status
    combine(repo, out)
    return _report_coverage(repo, out, config)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--henke-cli", type=Path, help="entrypoint Henke absoluto e confiável para custodiar a suíte")
    parser.add_argument(
        "--timeout", type=int, default=_DEFAULT_TIMEOUT_SEC,
        help="timeout em segundos da suíte sob henke exec (default: 3300)",
    )
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error("--timeout deve ser inteiro positivo")
    repo, out = args.repo.resolve(), args.out.resolve()
    if not (repo / "henke").is_dir() or Path.cwd().resolve() != repo:
        parser.error("execute a partir da raiz indicada em --repo")
    if out.is_relative_to(repo) or sys.prefix == sys.base_prefix:
        parser.error("use ambiente Python exclusivo e diretório de saída fora do repo")
    try:
        henke_cli = _suite_cli(args.henke_cli)
    except ValueError as exc:
        parser.error(str(exc))
    out.mkdir()
    config = out / "henke.coveragerc"
    config.write_text(make_config((repo / "henke").resolve(), out / "fragment"), encoding="utf-8")
    return _collect_and_report(repo, out, config, henke_cli, timeout_sec=args.timeout)


if __name__ == "__main__":
    raise SystemExit(main())
