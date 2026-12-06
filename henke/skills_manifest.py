"""skills_manifest.py — fonte única do catálogo físico de macro-skills.

A lista é estática de propósito: validador, instalador, doctor e metadados do
pacote conferem o disco contra uma autoridade explícita, em vez de aceitar
silenciosamente qualquer diretório `henke-*` que apareça. Somente stdlib.
"""
from __future__ import annotations

from pathlib import Path

SKILL_MANIFEST: tuple[str, ...] = (
    "henke-app-hardening",
    "henke-arch-banco",
    "henke-arch-cloud",
    "henke-arch-desmembrar",
    "henke-arch-monorepo",
    "henke-arch-pastas",
    "henke-arch-seguranca",
    "henke-arch-stack",
    "henke-audit-banca",
    "henke-audit-cobertura",
    "henke-audit-pentest",
    "henke-audit-perf",
    "henke-audit-seguranca",
    "henke-audit-vibecode",
    "henke-blindagem",
    "henke-code-3d-scene",
    "henke-code-autentica",
    "henke-code-cirurgico",
    "henke-code-comentarios",
    "henke-code-contratos",
    "henke-code-formulario",
    "henke-code-integracao",
    "henke-code-llm",
    "henke-code-mock",
    "henke-code-ponte",
    "henke-debug-backend",
    "henke-debug-console",
    "henke-debug-frontend",
    "henke-debug-raiz",
    "henke-debug-rede",
    "henke-debug-reversao",
    "henke-debug-sanidade",
    "henke-mem-decisoes",
    "henke-mem-diario",
    "henke-mem-faxina",
    "henke-mem-mapa",
    "henke-mem-retomada",
    "henke-ops-deploy",
    "henke-ops-env",
    "henke-ops-observa",
    "henke-ops-preflight",
    "henke-plan-destrava",
    "henke-plan-fluxo",
    "henke-plan-historias",
    "henke-plan-ideias",
    "henke-plan-mvp",
    "henke-plan-radar",
    "henke-prepara",
    "henke-refactor-duplicado",
    "henke-refactor-nomes",
    "henke-refactor-perf",
    "henke-skills",
    "henke-test-mutantes",
    "henke-ui-antislop",
    "henke-ui-auditoria",
    "henke-ui-desktop",
    "henke-ui-estados",
    "henke-ui-estresse",
    "henke-ui-feedback",
    "henke-ui-paleta",
    "henke-ui-responsivo",
    "henke-ui-tipografia",
)


def expected_skill_count() -> int:
    """Número canônico derivado da fonte única — nunca um literal avulso."""
    return len(SKILL_MANIFEST)


def manifest_set() -> frozenset[str]:
    return frozenset(SKILL_MANIFEST)


def disk_skill_names(root: Path | str) -> set[str]:
    base = Path(root)
    try:
        return {p.parent.name for p in base.glob("henke-*/SKILL.md") if p.is_file()}
    except OSError:
        return set()


def inventory_diff(root: Path | str) -> tuple[list[str], list[str], int]:
    """Retorna (ausentes, excedentes, quantidade_no_disco) contra o manifesto."""
    disk = disk_skill_names(root)
    expected = manifest_set()
    return sorted(expected - disk), sorted(disk - expected), len(disk)
