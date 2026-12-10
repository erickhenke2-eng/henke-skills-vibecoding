"""gate_registry.py — fonte única canônica de portões e matrizes de modo (PROTOCOLO v5.0)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
METRICAS_DIR = SCRIPTS_DIR / "metricas"


@dataclass(frozen=True)
class GateDefinition:
    gate_id: str
    rel_path: str
    script_path: Path
    takes_repo_positional: bool = False
    pipeline_gate: bool = False
    manifest_scanner: bool = False


GATES: dict[str, GateDefinition] = {
    "hazard": GateDefinition(
        "hazard", "henke/metricas/hazard_scan.py", METRICAS_DIR / "hazard_scan.py",
        takes_repo_positional=True, manifest_scanner=True,
    ),
    "assertless": GateDefinition(
        "assertless", "henke/metricas/assertless_scan.py", METRICAS_DIR / "assertless_scan.py",
        manifest_scanner=True,
    ),
    "contracts": GateDefinition(
        "contracts", "henke/metricas/contract_closure.py", METRICAS_DIR / "contract_closure.py",
    ),
    "drift": GateDefinition(
        "drift", "henke/spec_drift.py", SCRIPTS_DIR / "spec_drift.py",
    ),
    "a11y": GateDefinition(
        "a11y", "henke/metricas/a11y_scan.py", METRICAS_DIR / "a11y_scan.py",
        takes_repo_positional=True, manifest_scanner=True,
    ),
    "ui-craft": GateDefinition(
        "ui-craft", "henke/metricas/ui_craft_scan.py", METRICAS_DIR / "ui_craft_scan.py",
        takes_repo_positional=True,
    ),
    "bootstrap": GateDefinition(
        "bootstrap", "henke/agent_bootstrap.py", SCRIPTS_DIR / "agent_bootstrap.py",
    ),
    "metaconfig": GateDefinition(
        "metaconfig", "henke/metricas/metaconfig_diff.py", METRICAS_DIR / "metaconfig_diff.py",
    ),
    "coverage": GateDefinition(
        "coverage", "henke/metricas/coverage_ledger.py", METRICAS_DIR / "coverage_ledger.py",
    ),
    "ledger": GateDefinition(
        "ledger", "henke/audit_ledger.py", SCRIPTS_DIR / "audit_ledger.py",
    ),
    "mutant": GateDefinition(
        "mutant", "henke/metricas/mutant_hunt.py", METRICAS_DIR / "mutant_hunt.py",
    ),
    "custody": GateDefinition(
        "custody", "henke/henke_gate.py", SCRIPTS_DIR / "henke_gate.py",
    ),
    "fence": GateDefinition(
        "fence", "henke/metricas/fence_check.py", METRICAS_DIR / "fence_check.py",
        pipeline_gate=True,
    ),
    "ratchet": GateDefinition(
        "ratchet", "henke/metricas/ratchet.py", METRICAS_DIR / "ratchet.py",
        pipeline_gate=True,
    ),
    "crap": GateDefinition(
        "crap", "henke/metricas/crap_score.py", METRICAS_DIR / "crap_score.py",
    ),
    "signals": GateDefinition(
        "signals", "henke/repo_signals.py", SCRIPTS_DIR / "repo_signals.py",
    ),
    "tornado": GateDefinition(
        "tornado", "henke/metricas/tornado_scan.py", METRICAS_DIR / "tornado_scan.py",
        takes_repo_positional=False,
    ),
}

GATE_MAP: dict[str, Path] = {name: defn.script_path for name, defn in GATES.items()}

# Nome do portão no vocabulário de run/verificação: stem do caminho canônico
# ("hazard" -> "hazard_scan"). Consumidores (ex.: rs_verify) casam gates de run
# com a matriz de modos por este mapa, sem re-derivar de `rel_path`.
GATE_STEMS: dict[str, str] = {k: Path(d.rel_path).stem for k, d in GATES.items()}

MODE_GATE_KEYS: dict[str, tuple[str, ...]] = {
    "ANALISAR": ("signals", "hazard", "assertless", "coverage", "a11y", "ui-craft"),
    "PLANEJAR": ("drift", "contracts", "fence"),
    "EXECUTAR": (
        "drift", "ratchet", "hazard", "assertless", "fence",
        "contracts", "metaconfig", "a11y", "ui-craft", "mutant",
    ),
    "EXECUTAR_COMPOUND": (
        "signals", "drift", "ratchet", "hazard", "assertless", "fence",
        "contracts", "metaconfig", "a11y", "ui-craft", "mutant",
    ),
}

AUXILIARY_GATE_KEYS: tuple[str, ...] = (
    "bootstrap", "custody", "ledger", "crap", "tornado",
)

MODE_GATES: dict[str, tuple[str, ...]] = {
    mode: tuple(GATES[k].rel_path for k in keys)
    for mode, keys in MODE_GATE_KEYS.items()
}


def mode_gates(mode: str) -> tuple[str, ...]:
    """Retorna os portões obrigatórios (caminhos canônicos relativos) para `mode`."""
    key = str(mode or "").strip().upper()
    if key not in MODE_GATES:
        raise ValueError(f"modo desconhecido '{mode}'; válidos: {sorted(MODE_GATES)}")
    return MODE_GATES[key]
