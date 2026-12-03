"""Run and attribute Henke line coverage from an isolated Python environment."""
from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import sysconfig

FLOORS = {
    "henke/agent_bootstrap.py": 85,
    "henke/skills_manifest.py": 85,
    "henke/metricas/ui_craft_scan.py": 85,
}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_collector(coverage_site):
    if coverage_site is None:
        from coverage import Coverage

        return Coverage
    sys.path.insert(0, coverage_site)
    try:
        from coverage import Coverage

        return Coverage
    finally:
        sys.path.pop(0)


def _source_path(filename):
    path = Path(filename)
    if path.suffix.lower() in {".py", ".pyw"} and path.is_absolute():
        parts = {part.casefold() for part in path.parts[:-1]}
        if "henke" in parts:
            return path
    return None


def _observe_execution(observed, event, args):
    if event != "exec":
        return
    path = _source_path(args[0].co_filename)
    if path is None:
        return
    try:
        current = digest(path)
    except FileNotFoundError:
        return
    key = os.path.normcase(str(path.resolve()))
    observed.setdefault(key, set()).add(current)


def _fragment_hash(path, observed):
    key = os.path.normcase(str(path.resolve()))
    if key in observed:
        hashes = observed[key]
        return min(hashes) if len(hashes) == 1 else None
    return None


def _save_fragment(cov, observed):
    cov.stop()
    cov.save()
    data = cov.get_data()
    sources = {name: _fragment_hash(Path(name), observed) for name in data.measured_files()}
    Path(data.data_filename() + ".sources.json").write_text(
        json.dumps(sources, sort_keys=True), encoding="utf-8",
    )


def start_process(coverage_site: str | None = None) -> None:
    if getattr(sys, "_henke_coverage_started", False):
        return

    coverage = _load_collector(coverage_site)
    sys._henke_coverage_started = True
    cov = coverage(config_file=os.environ["HENKE_COVERAGE_CONFIG"])
    observed = {}
    sys.addaudithook(lambda event, args: _observe_execution(observed, event, args))
    cov.start()
    atexit.register(_save_fragment, cov, observed)


def _copy_target(path, canonical, source_hash):
    indexes = [i for i, part in enumerate(path.parts[:-1]) if part.casefold() == "henke"]
    # An enclosing directory shared with canonical is not a copied package root.
    if not indexes or canonical.is_relative_to(
        Path(*path.parts[:indexes[-1] + 1])
    ):
        raise ValueError(f"fonte sem raiz atribuível: {path}")
    if source_hash is None:
        raise ValueError(f"fonte elegível sem proveniência: {path}")
    return canonical.joinpath(*path.parts[indexes[-1] + 1:])


def attributable_source(path: Path, canonical: Path, source_hash: str | None) -> tuple[Path | None, str]:
    """Match a source via the last henke directory and its captured bytes."""
    path = path.resolve()
    if path.is_relative_to(canonical):
        if not path.is_file() or source_hash != digest(path):
            raise ValueError(f"fonte canônica ausente ou alterada: {path}")
        return path, "canonical"
    target = _copy_target(path, canonical, source_hash)
    return _matching_source(target, source_hash)


def _matching_source(target, source_hash):
    if target.is_file() and source_hash == digest(target):
        return target, "matching_copy"
    return None, "fixture_with_different_content"


def make_config(canonical: Path, data: Path) -> str:
    return (
        "[run]\nsource = henke\nparallel = true\n"
        "disable_warnings = module-not-imported, no-data-collected\n"
        f"data_file = {data}\n\n"
        f"[paths]\nsource =\n    {canonical}\n    */henke\n    *\\henke\n"
    )


def _fragments(out):
    fragments = sorted(path for path in out.glob("fragment.*") if path.suffix != ".json")
    if not fragments:
        raise ValueError("nenhum fragmento de cobertura recebido")
    return fragments


def _merge_fragment(fragment, canonical, combined):
    from coverage import CoverageData

    sources = json.loads(Path(str(fragment) + ".sources.json").read_text(encoding="utf-8"))
    data = CoverageData(basename=str(fragment))
    data.read()
    for name in sorted(data.measured_files()):
        key = Path(name)
        if not key.is_absolute():
            raise ValueError(f"fragmento usa caminho relativo: {name}")
        yield _merge_source(data, key, name, canonical, sources[name], combined, fragment)


def _merge_source(data, key, name, canonical, source_hash, combined, fragment):
    lines = data.lines(name) or []
    if source_hash is None and not lines:
        resolved = key.resolve()
        if resolved.is_relative_to(canonical) and resolved.is_file():
            target, status = resolved, "canonical_unexecuted"
        else:
            target, status = None, "unexecuted_without_canonical"
    else:
        target, status = attributable_source(key, canonical, source_hash)
    if target is not None:
        combined.add_lines({str(target): lines})
    return {"fragment": fragment.name, "path": name, "sha256": source_hash,
           "target": str(target) if target else None, "status": status}


def combine(repo: Path, out: Path) -> None:
    from coverage import CoverageData

    combined = CoverageData(basename=str(out / "combined"))
    decisions = []
    for fragment in _fragments(out):
        decisions.extend(_merge_fragment(fragment, repo / "henke", combined))
    combined.write()
    (out / "proveniencia.json").write_text(json.dumps(decisions, indent=2), encoding="utf-8")


def _run_suite(repo, out, config):
    import coverage

    hook_key = hashlib.sha256(os.fsencode(config)).hexdigest()
    hook = Path(sysconfig.get_path("purelib")) / f"zz_henke_coverage_{hook_key}.pth"
    coverage_site = Path(coverage.__file__).resolve().parent.parent
    launcher = (
        f"import os, runpy; os.environ.get('HENKE_COVERAGE_CONFIG') == {str(config)!a} "
        f"and runpy.run_path({str(Path(__file__).resolve())!a})['start_process']({str(coverage_site)!a})\n"
    )
    environment = dict(os.environ, HENKE_COVERAGE_CONFIG=str(config), PYTHONIOENCODING="utf-8")
    # Coverage can ship its own startup .pth. Use just one collector per process.
    environment.pop("COVERAGE_PROCESS_START", None)
    environment.pop("COVERAGE_PROCESS_CONFIG", None)
    with hook.open("x", encoding="ascii") as stream:
        stream.write(launcher)
    try:
        with (out / "unittest-stdout.log").open("xb") as stdout, (out / "unittest-stderr.log").open("xb") as stderr:
            return subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-v"],
                cwd=repo, env=environment, stdout=stdout, stderr=stderr,
            ).returncode
    finally:
        hook.unlink()


def _report_coverage(out, config):
    from coverage import Coverage

    report = Coverage(config_file=str(config), data_file=str(out / "combined"))
    report.load()
    percent = report.report(skip_empty=True)
    report.json_report(outfile=str(out / "coverage.json"))
    content = json.loads((out / "coverage.json").read_text(encoding="utf-8"))
    return _evaluate_floors(percent, content["files"])


def _evaluate_floors(percent, files):
    modules = {name.replace("\\", "/"): data["summary"]["percent_covered"]
               for name, data in files.items()}
    for name, minimum in FLOORS.items():
        print(f"{name}: {modules.get(name, 0):.2f}% (mínimo {minimum}%)")
    floors_passed = all(modules.get(name, 0) >= minimum for name, minimum in FLOORS.items())
    return int(percent < 60 or not floors_passed)


def _collect_and_report(repo, out, config):
    status = _run_suite(repo, out, config)
    summary = (out / "unittest-stderr.log").read_text(encoding="utf-8", errors="replace")
    print("\n".join(summary.splitlines()[-6:]), flush=True)
    if status:
        return status
    combine(repo, out)
    return _report_coverage(out, config)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    repo, out = args.repo.resolve(), args.out.resolve()
    if not (repo / "henke").is_dir() or Path.cwd().resolve() != repo:
        parser.error("execute a partir da raiz indicada em --repo")
    if out.is_relative_to(repo) or sys.prefix == sys.base_prefix:
        parser.error("use ambiente Python exclusivo e diretório de saída fora do repo")
    out.mkdir()
    config = out / "henke.coveragerc"
    config.write_text(make_config(repo / "henke", out / "fragment"), encoding="utf-8")
    return _collect_and_report(repo, out, config)


if __name__ == "__main__":
    raise SystemExit(main())
