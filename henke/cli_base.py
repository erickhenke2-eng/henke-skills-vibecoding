"""cli_base.py — comandos básicos: doctor, init, route."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
from henke.cli_kernel import (
    GATE_MAP,
    SCRIPTS_DIR,
    SUITE_ROOT,
    _scrub_env,
)



def _cmd_doctor(repo_root: Path, as_json: bool = False) -> int:
    py_ok = sys.version_info >= (3, 10)
    git_res = subprocess.run(
        ["git", "--version"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    env=_scrub_env(repo_root))
    git_ok = git_res.returncode == 0
    missing_scripts = [name for name, p in sorted(GATE_MAP.items()) if not p.is_file()]
    try:
        from henke.skills_manifest import inventory_diff, expected_skill_count
        missing_skills, extra_skills, skills_count = inventory_diff(SUITE_ROOT)
        expected_skills = expected_skill_count()
    except Exception:
        # Falha na própria fonte de verdade degrada honestamente, sem inventar
        # uma contagem operacional nem fingir catálogo íntegro.
        missing_skills, extra_skills = ["<skills_manifest indisponível>"], []
        skills_count = len(list(SUITE_ROOT.glob("henke-*/SKILL.md")))
        expected_skills = -1
    henke_dir = (repo_root / ".henke").is_dir()

    from henke.mission_classifier import classify_repository
    classification = classify_repository(repo_root)
    stacks_detected = [s.name for s in classification.detected_stacks]
    stacks_configured = classification.configured_stacks
    stacks_unconfigured = [s.name for s in classification.unconfigured_stacks]
    active_gates = classification.active_gates

    report = {
        "status": "ok" if (py_ok and git_ok and not missing_scripts
                         and expected_skills > 0 and skills_count == expected_skills
                         and not missing_skills and not extra_skills) else "degraded",
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "python_ok": py_ok,
        "git_available": git_ok,
        "suite_root": str(SUITE_ROOT),
        "repo_root": str(repo_root),
        "skills_count": skills_count,
        "skills_expected": expected_skills,
        "skills_missing": missing_skills,
        "skills_extra": extra_skills,
        "gates_available": len(GATE_MAP) - len(missing_scripts),
        "missing_gates": missing_scripts,
        "henke_initialized": henke_dir,
        "stacks_detected": stacks_detected,
        "stacks_configured": stacks_configured,
        "stacks_unconfigured": stacks_unconfigured,
        "active_gates": active_gates,
    }
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "ok" else 1

def _cmd_init(repo_root: Path) -> int:
    from henke.agent_bootstrap import ensure_local_git_excludes, sync_agent_entrypoints
    from henke.henke_gate import git

    try:
        has_git = ensure_local_git_excludes(repo_root)
        head = git(repo_root, "rev-parse", "--verify", "--quiet", "HEAD", check=False) if has_git else None
        if head is not None and head.returncode not in (0, 1):
            raise ValueError(f"HEAD do Git não pôde ser verificado: {head.stderr.strip()}")
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"ERRO ao preparar o estado local: {exc}", file=sys.stderr)
        return 1

    henke_dir = repo_root / ".henke"
    (henke_dir / "runs").mkdir(parents=True, exist_ok=True)

    policy_path = henke_dir / "POLICY.json"
    if not policy_path.exists():
        policy_path.write_text(
            json.dumps({
                "policy": "balanced",
                "always_ask": ["publish", "destructive", "metaconfig"],
                "auto_approve": ["non-publish"],
                "allowed_cmds": [],
                "enforce_bootstrap": True,
            }, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    tpl_src = SUITE_ROOT / "docs" / "designs" / "TEMPLATE.md"
    tpl_dst = repo_root / "docs" / "designs" / "TEMPLATE.md"
    if tpl_src.is_file() and not tpl_dst.exists():
        tpl_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(tpl_src, tpl_dst)

    sync = sync_agent_entrypoints(repo_root)
    if not sync["ok"]:
        print("ERRO: falha ao sincronizar entrypoints de agentes: " + "; ".join(sync["errors"]), file=sys.stderr)
        return 1

    if head is not None and head.returncode == 0:
        baseline = subprocess.run(
            # -Es: filho já nasce isolado (ver henke/_isoboot.py BOOT_FLAG)
            [sys.executable, "-Es", str(SCRIPTS_DIR / "henke_gate.py"), "baseline", "--force"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_scrub_env(repo_root),
        )
        if baseline.returncode != 0:
            print(f"ERRO ao gravar baseline: {(baseline.stderr or baseline.stdout).strip()}", file=sys.stderr)
            return baseline.returncode

    print(f"OK: Suíte Henke inicializada em {repo_root} (.henke/, docs/designs/ e entrypoints de agentes prontos).")
    return 0


def _cmd_sync_agents(repo_root: Path, check: bool = False, dry_run: bool = False) -> int:
    from henke.agent_bootstrap import sync_agent_entrypoints
    result = sync_agent_entrypoints(repo_root, check=check, dry_run=dry_run)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


def _cmd_route(prompt: str, repo_root: Path, compact: bool = True) -> int:
    from henke.henke_router import route_request

    if not prompt or not prompt.strip():
        print("ERRO: prompt vazio.", file=sys.stderr)
        return 2
    try:
        res = route_request(prompt, repo_root=repo_root, suite_root=SUITE_ROOT)
    except (ValueError, OSError) as exc:
        print(f"SKILL-SELECTION: {exc}", file=sys.stderr)
        return 2
    if compact:
        compact_payload = {
            "mode": res["mode"],
            "archetype": res["archetype"],
            "confidence": res["confidence"],
            "requires_human_auth": res["requires_human_auth"],
            "skills": [s["name"] for s in res["skills"]],
            "skill_selection": res["skills"],
            "negative_rules_triggered": res["negative_rules_triggered"],
            "unrouted_catalog_skills": res["unrouted_catalog_skills"],
            "gates_required": res.get("gates_required", []),
            "scope_paths": res.get("scope_paths", []),
        }
        print(json.dumps(compact_payload, ensure_ascii=False))
    else:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0
