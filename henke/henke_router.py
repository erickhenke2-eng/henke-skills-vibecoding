#!/usr/bin/env python3
"""
henke_router.py — Roteador determinístico de catálogo da Suíte Henke (PROTOCOLO v5.0).

Inspirado na disciplina do `nvidia-skill-finder` (NVIDIA/skills):
- Lê os `SKILL.md` como fonte única da verdade (`description`, `## 2. Ponto de Partida`
  e `when_not` opcional no frontmatter).
- Opera como veto de Modo (`ANALISAR` default sob ambiguidade/pergunta; `requires_human_auth`
  quando detecta vocabulário destrutivo ou `PUBLISH`).
- Usa tabela declarativa de desambiguação negativa (`NEGATIVE_DISAMBIGUATION`).
- Permite `skills: []` (`confidence: "none"`, exit 0) quando o pedido não pertence ao
  catálogo Henke — nunca força pipeline fixo (§8).
- Matching de gatilhos com flexão morfológica PT simples (`_has_plain_flex_signal`):
  gênero (o/a), número (s/es), artigos (um/uma/o/a) e -ão/-m/-l/-r.
- Fallback de engenharia: prompt técnico sem match recebe a skill coringa do modo
  (`FALLBACK_SKILL_BY_MODE`) sem inflar `confidence` — fica none/low, honesto.

Códigos de saída:
  0  roteamento concluído (inclui 0 skills quando fora de escopo)
  2  uso incorreto, prompt vazio, diretório inexistente ou stdout fechado
"""
from __future__ import annotations

import argparse
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

try:
    from henke.skill_selection import eligible, selection_entries, SKILL_MANIFEST, UI_FEATURE_TERMS
except ImportError:
    from skill_selection import eligible, selection_entries, SKILL_MANIFEST, UI_FEATURE_TERMS  # type: ignore[no-redef]

try:
    from henke.gate_registry import MODE_GATES
except ImportError:
    from gate_registry import MODE_GATES  # type: ignore[no-redef]

try:
    from henke._paths import suite_root as _suite_root
except ImportError:  # execução standalone (python henke/henke_router.py)
    try:
        from _paths import suite_root as _suite_root  # type: ignore[no-redef]
    except ImportError:
        _suite_root = lambda: Path(__file__).resolve().parents[1]  # type: ignore[assignment]

for _s in (sys.stdout, sys.stderr, sys.stdin):
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(encoding="utf-8")
        except Exception:
            pass


# Vocabulário destrutivo/PUBLISH + normalização/matchers — FONTE ÚNICA em
# henke/security_signals.py (P1-04): união estritamente mais forte.
try:
    from henke.security_signals import (  # noqa: F401
        _HOMOGLYPHS, _HOMOGLYPHS_PLAIN, _PUNCT_FOLDS,
        _norm, _norm_plain, _has_signal, _has_plain_signal,
        _FLEX_ARTICLES, _FLEX_ARTICLE_RE, _FLEX_GENDER_SUF,
        _flex_word, _flex_pattern, _has_flex_signal, _has_plain_flex_signal,
        DESTRUCTIVE_SIGNALS, PUBLISH_ONLY_SIGNALS, PUBLISH_SIGNALS,
        SENSITIVE_PATH_HEADS,
    )
except ImportError:  # execução standalone (python henke/henke_router.py)
    from security_signals import (  # type: ignore[no-redef]  # noqa: F401
        _HOMOGLYPHS, _HOMOGLYPHS_PLAIN, _PUNCT_FOLDS,
        _norm, _norm_plain, _has_signal, _has_plain_signal,
        _FLEX_ARTICLES, _FLEX_ARTICLE_RE, _FLEX_GENDER_SUF,
        _flex_word, _flex_pattern, _has_flex_signal, _has_plain_flex_signal,
        DESTRUCTIVE_SIGNALS, PUBLISH_ONLY_SIGNALS, PUBLISH_SIGNALS,
        SENSITIVE_PATH_HEADS,
    )
_DESTRUCTIVE_SIGNALS = DESTRUCTIVE_SIGNALS
_PUBLISH_SIGNALS = PUBLISH_SIGNALS

# Sinais interrogativos / somente-inspeção -> travam teto em ANALISAR
INTERROGATIVE_PREFIXES = (
    "como ", "qual ", "quais ", "por que ", "porque ", "o que ", "o que e ", "o que faz ",
    "me explica", "explica ", "onde ", "onde fica", "existe ", "existe algum", "tem como ", "tem como saber",
    "posso ", "podemos ", "devo ", "devemos ", "e seguro ", "e possivel ", "sera que ",
    "how ", "what ", "why ", "where ", "which ", "who ", "explain ", "is there ", "are there ",
    "can i ", "can we ", "could i ", "could we ", "should i ", "should we ", "is it ", "are we ",
    "do we ", "does it ", "how to ", "how do ", "how can ",
)

AUDIT_SIGNALS = (
    "audita", "auditoria", "vibecode", "revisa", "inspeciona", "checa",
    "verifica se", "diagnostica", "investiga", "acha o bug", "onde ta o erro",
    "por que ta falhando", "olha o console", "pentest", "vulnerabilidade",
    "audit", "review", "inspect", "check", "verify", "diagnose", "investigate",
    "find bug", "where is the error", "why is it failing", "vulnerability",
    "audite", "auditar", "revise", "revisar", "inspecione", "inspecionar",
    "cheque", "checar", "diagnostique", "investigue", "ache o bug", "verifique",
)
_AUDIT_SIGNALS = AUDIT_SIGNALS

# Substantivos/termos técnicos ambíguos quando são objeto nominal de auditoria pura
# ("audita o endpoint de delete", "audita se segue clean code", "inspeciona reset de senha")
# sem verbo imperativo destrutivo nem comando shell/SQL explícito.
_AUDIT_NOMINAL_DESTRUCTIVE = frozenset({
    "delete", "deletes", "deleted", "deleting",
    "clean", "cleaned", "cleaning",
    "reset", "resetting",
    "drop", "drops", "dropped", "dropping",
    "remove", "removes", "removed", "removing",
    "flush", "trash", "prune", "pruned", "pruning",
    "unlink", "discard", "dispose",
})
# C-11 (spec §2.9): verbos e comandos git de operação também são substantivos
# nominais de auditoria ("audita o rebase", "inspeciona o stash drop"). Sem isto,
# `matched_destructive <= _AUDIT_NOMINAL_DESTRUCTIVE` falha e um pedido de
# AUDITORIA vira EXECUTAR + requires_human_auth (falso-vermelho: "audita o
# rebase" escalava para escrita). A distinção continua sendo feita por
# `_LEADING_NOMINAL_DESTRUCTIVE_RE` / `_COMPOUND_DESTRUCTIVE_RE`: comando
# shell explícito ("git rebase --abort", "faz rebase agora") NÃO é nominal.
_GIT_NOMINAL_DESTRUCTIVE = frozenset({
    "rebase", "rebased", "rebasing", "rebase --onto",
    "revert", "reverted", "reverting", "reverter", "revertido", "revertida",
    "reverta", "revertemos", "revert --no-commit",
    "undo", "undone", "desfaz", "desfazer",
    "stash drop", "stash pop", "stash clear",
    "git reset", "reset --hard", "hard reset",
    "git clean", "clean -fd", "clean -fdx", "clean -f",
    "git restore", "restore --", "restore .", "restore --staged", "restore --source",
    "checkout --", "checkout -f", "checkout .",
    "branch -d", "branch -df", "branch -D",
    "cherry-pick --no-commit", "merge --abort", "amend --no-edit",
    "reflog expire", "update-ref -d", "filter-branch", "filter-repo",
})
_AUDIT_NOMINAL_DESTRUCTIVE = _AUDIT_NOMINAL_DESTRUCTIVE | _GIT_NOMINAL_DESTRUCTIVE
_LEADING_NOMINAL_DESTRUCTIVE_RE = re.compile(
    r"^(?:delete|clean|reset|drop|remove|flush|trash|prune|unlink|discard|dispose"
    r"|git|rebase|revert|undo|desfaz|stash|checkout|restore|branch"
    r"|cherry-pick|merge|amend|reflog|filter-branch|filter-repo|update-ref)\b"
)
_COMPOUND_DESTRUCTIVE_RE = re.compile(
    r"(?:\b(?:e|and|depois|then)\s+|[,;]\s*)"
    r"(?:(?:faz\w*|executa\w*|roda\w*|make|run)\s+)?"
    r"(?:deleta\w*|delet[ae]\w*|apaga\w*|apagu\w*|exclu\w*|remov\w*|"
    r"limp[ae]\w*|reset\w*|drop\b|wipe\b|truncate\b|destroy\b|purge\b|"
    r"rm\b|del\b|format\b"
    r"|rebas\w*|revert\w*|undo\b|desfaz\w*|stash\b|checkout\b|restaur\w*|"
    r"cherry-pick\b|merge\b|amend\b|reflog\b|update-ref\b|"
    r"filter-(?:branch|repo)\b|branch\s+-d\b|"
    r"git\s+(?:reset|clean|restore|rebase|revert|stash)\b)"
)

# --- C-10: ambiguidade bloqueia (spec §2.9) --------------------------------
# Vocabulário CURTO, FECHADO e versionado de termos que, sozinhos, não declaram
# intenção executável. NÃO é classificador semântico de intenção (proibido
# pela spec): é uma lista auditável de termos vagos, comparada palavra a
# palavra sobre `_norm_plain` (minúsculo, sem acento).
#
# Regra (determinística, sem ML): o pedido é AMBÍGUO quando contém ao menos um
# destes termos E NÃO carrega nenhum sinal explícito de intenção — pergunta,
# auditoria, plano, execução, operação destrutiva ou publicação. Nesse caso o
# roteador trava em ANALISAR (sem escrita) e reporta `INTENT-AMBIGUOUS`.
# Termo fora desta lista NUNCA é ambíguo ("refatorar", "documentar", "explicar"
# seguem ANALISAR limpos).
AMBIGUOUS_INTENT_TERMS = (
    "lixeira",
    "lixo",
    "treta",
    "cacilda",
    "trambolhe",
    "negócio",
    "coisa",
)
_AMBIGUOUS_TERM_RES = tuple(
    (term, re.compile(r"(?<![a-z0-9])" + re.escape(_norm_plain(term)) + r"(?![a-z0-9])"))
    for term in AMBIGUOUS_INTENT_TERMS
)
INTENT_AMBIGUOUS_TEMPLATE = "INTENT-AMBIGUOUS: {terms} — esclareça ou aprove explicitamente"

PLAN_SIGNALS = (
    "planeja", "plano", "spec", "mvp", "historias", "cartoes de tarefa",
    "fluxo de telas", "jornada do usuario", "ideia de app", "referencias de mercado",
    "pre-mortem", "arquitetura de pastas", "qual stack", "modela o banco",
    "plan", "roadmap", "user stories", "task cards", "user journey", "screen flow",
    "app idea", "market references", "folder architecture", "database model",
    "planeje", "planejar", "modele o banco", "modele",
)
_PLAN_SIGNALS = PLAN_SIGNALS

EXEC_SIGNALS = (
    "implementa", "cria", "construa", "corrige", "conserta", "edita",
    "adiciona", "refatora", "desmembra", "renomeia", "integra", "protege",
    "configura", "configurar", "monta", "montar",
    "prepara o projeto", "inicia o henke", "mudanca", "muda", "alinha", "ajusta",
    "atualiza", "aplica", "faz", "faze", "fazer", "faz upload", "mete", "bota", "botar",
    "arruma", "arrumar",
    "deploy", "publica", "publicar", "sobe", "subir", "pro ar", "no ar",
    "em producao", "deleta", "deletar", "delete", "exclui", "excluir",
    "drop", "wipe", "truncate", "destroy", "purge",
    "publique", "suba",
    "implement", "create", "build", "fix", "patch", "edit", "add", "refactor",
    "split", "rename", "integrate", "protect", "update", "align", "adjust", "apply",
    "corrija", "conserte", "implemente", "crie", "edite", "refatore",
    "adicione", "integre", "proteja", "monte", "renomeie", "desmembre",
    "aplique",
    "prototipa", "prototipe", "prototipar",
)
_EXEC_SIGNALS = EXEC_SIGNALS

COMPOUND_FIX_VERBS = (
    "corrige", "corrigir", "conserta", "consertar", "implementa", "implementar",
    "fix", "patch", "refatora", "refatorar", "aplica", "aplicar",
    "corrija", "conserte", "implemente", "refatore", "aplique",
    "integra", "integre", "integrar", "cria", "crie", "criar",
    "adiciona", "adicione", "adicionar",
)

UI_SIGNALS = (
    "tela", "interface", "layout", "botao", "modal", "css", "tailwind",
    "cores", "paleta", "tipografia", "fonte", "responsivo", "mobile",
    "loading", "skeleton", "hover", "acessibilidade", "a11y", "contraste",
)
_UI_SIGNALS = UI_SIGNALS

GENERIC_SINGLE_TRIGGERS = {
    "audita", "auditar", "cria", "criar", "limpa", "limpar", "revisa", "revisar",
    "testa", "testar", "arruma", "arrumar", "corrige", "corrigir", "ajusta", "ajustar",
    "muda", "mudar", "adiciona", "adicionar", "verifica", "verificar", "checa", "checar",
    "melhora", "melhorar", "organiza", "organizar", "explica", "explicar",
    "faz", "faze", "fazer", "mete", "bota", "botar", "sobe", "subir",
    "deploy", "publica", "publicar",
}

_ENGINEERING_TERMS = re.compile(
    r"\b(?:bugs?|erros?|telas?|logins?|apis?|bancos?|testes?|builds?|sites?|frontend|backend|software|codebase|quebr\w*|falh\w*)\b"
)

FALLBACK_SKILL_BY_MODE = {
    "ANALISAR": "henke-debug-raiz",
    "EXECUTAR": "henke-code-cirurgico",
    "PLANEJAR": "henke-plan-destrava",
}

MINIMAL_GATES = (
    "henke/repo_signals.py",
    "henke/metricas/hazard_scan.py",
)
SPEC_DRIFT_GATE = "henke/spec_drift.py"

# Tabela declarativa de desambiguação negativa (padrão nvidia-skill-finder):
# avaliada sobre _norm_plain para que 90%, 2/3, n+1, p99, mp4, s3, r2 casem.
NEGATIVE_DISAMBIGUATION = (
    {
        "id": "physical_object_is_not_engineering",
        "when_matches": (r"\b(?:bancos? (?:de|em) (?:madeira|concreto|pedra|metal|plastico|bambu)|"
                         r"bancos? (?:de|para|pra|do) (?:o |um |meu )?(?:jardim|praca)|"
                         r"tela (?:a|de|para) (?:oleo|pintura)|paleta (?:mexicana )?de sorvete)\b"),
        "ignore_for_selection": True,
    },
    {
        "id": "http_or_react_route_is_not_skill_router",
        "when_matches": r"\b(rota http|express route|react router|next/router|endpoint get|endpoint post)\b",
        "exclude_skills": ("henke-skills", "henke-plan-radar"),
    },
    {
        "id": "question_about_deploy_is_not_exec_deploy",
        "when_matches": r"^(como|quando|por que|qual)\b.*\b(deploy|publicar|subir pro ar)\b",
        "exclude_skills": ("henke-ops-deploy",),
        "force_mode": "ANALISAR",
    },
    {
        "id": "generic_video_playback_is_not_3d_scene",
        "when_matches": r"\b(video mp4|ffmpeg|legenda srt|cortar video)\b",
        "exclude_skills": ("henke-code-3d-scene",),
    },
    {
        "id": "git_revert_question_is_not_auto_reversao",
        "when_matches": r"^(como|o que faz)\b.*\b(revert|reset|reversao)\b",
        "exclude_skills": ("henke-debug-reversao",),
        "force_mode": "ANALISAR",
    },
    {
        "id": "pentest_is_not_generic_sec_audit",
        "when_matches": r"\b(pentest|red team|teste de invasao|idor|bola|toctou|race condition|prototype pollution|bypass de auth|poc reproduzivel)\b",
        "exclude_skills": ("henke-audit-seguranca", "henke-audit-vibecode"),
    },
    {
        "id": "coverage_audit_is_not_quality_or_sec",
        "when_matches": r"\b(ledger de cobertura|coverage_ledger|auditoria completa com ledger|90% de cobertura(?: na auditoria)?|o que nao foi verificado)\b",
        "exclude_skills": ("henke-audit-seguranca", "henke-audit-vibecode", "henke-debug-sanidade"),
    },
    {
        "id": "test_coverage_is_not_coverage_audit",
        "when_matches": r"\b(cobertura de testes?|test coverage|coverage do (jest|vitest|pytest)|codecov|lcov)\b",
        "exclude_skills": ("henke-audit-cobertura",),
    },
    {
        "id": "formal_schema_is_not_bridge_fix",
        "when_matches": r"\b(zod|typebox|pydantic|openapi|trpc|json ?schema|avro|protobuf|contrato formal|schemas? compartilhados?)\b",
        "exclude_skills": ("henke-code-ponte",),
    },
    {
        "id": "bridge_fix_is_not_formal_schema",
        "when_matches": r"\b(dados sumiram|campos vieram errados|front e back nao se entend|alinha os tipos)\b",
        "exclude_skills": ("henke-code-contratos",),
    },
    {
        "id": "cloud_design_is_not_deploy_action",
        "when_matches": r"\b(arquitetura|desenha|blinda|hardening|menor privilegio|least privilege|iam|oidc|bucket)\b.*\b(aws|gcp|google cloud|cloudflare|nuvem|infra|s3|gcs|r2)\b",
        "exclude_skills": ("henke-ops-deploy",),
    },
    {
        "id": "env_file_is_not_cloud_arch",
        "when_matches": r"\b(\.env\b|variaveis de ambiente locais|dotenv|env\.example)\b",
        "exclude_skills": ("henke-arch-cloud",),
    },
    {
        "id": "mutation_testing_is_not_coverage_ledger",
        "when_matches": r"\b(teste de mutacao|testes de mutacao|mutant_hunt|mutantes? sobreviventes?|kill rate|mata mutantes)\b",
        "exclude_skills": ("henke-audit-cobertura", "henke-debug-sanidade"),
    },
    {
        "id": "banca_multi_model_is_not_single_vibecode",
        "when_matches": r"\b(banca adversarial|multi-modelo|consenso da banca|todos contra todos|quorum 2/3|juri de modelos)\b",
        "exclude_skills": ("henke-audit-vibecode",),
    },
    {
        "id": "perf_audit_is_not_sec_audit",
        "when_matches": r"\b(queries n\+1|n\+1 query|io sincrono em async|bloqueio de event loop|latencia p99|audit[ae] a performance|gargalo de cpu)\b",
        "exclude_skills": ("henke-audit-seguranca", "henke-ui-auditoria"),
    },
)

DOMAIN_BOOSTS: dict[str, tuple[str, ...]] = {
    "henke-audit-vibecode": ("audita o codigo", "revisa a qualidade", "vibecode", "gambiarra", "sr-only", "migue", "auditoria forense"),
    "henke-audit-seguranca": ("audita a seguranca", "vulnerabilidade", "vetor de ataque", "cve", "seguranca audit", "postura de seguranca"),
    "henke-audit-pentest": ("pentest", "red team", "teste de invasao", "idor", "bola", "race condition", "toctou", "mass assignment", "prototype pollution", "jwt none", "bypass de auth", "poc reproduzivel"),
    "henke-audit-cobertura": ("ledger de cobertura", "coverage_ledger", "auditoria completa com ledger", "90% de cobertura", "dossie de cobertura", "o que nao foi verificado"),
    "henke-audit-banca": ("banca adversarial", "multi-modelo", "consenso da banca", "todos contra todos", "quorum 2/3", "goldfish multi-modelo", "auditoria em banca", "juri de modelos"),
    "henke-test-mutantes": ("teste de mutacao", "testes de mutacao", "mutant_hunt", "mutantes sobreviventes", "kill rate", "mata mutantes", "mutacao de ast", "testes fracos"),
    "henke-audit-perf": ("audita a performance", "audite a performance", "diagnostico de performance", "queries n+1", "n+1 query", "hotspot crap", "gargalo de cpu", "bloqueio de event loop", "io sincrono em async", "latencia p99", "benchmark antes e depois"),
    "henke-plan-fluxo": ("jornada do usuario",),
    "henke-mem-decisoes": ("anota essa decisao",),
    "henke-code-autentica": ("logout", "autenticacao"),
    "henke-code-llm": ("integracao llm", "integra llm", "prompt injection", "structured output", "rag seguro", "agente de ia", "chamada de llm", "fallback de modelo", "orcamento de tokens", "tool calling"),
    "henke-code-integracao": ("integracao com", "api externa", "servico externo", "stripe", "webhook", "email", "emails", "envio de email"),
    "henke-ops-observa": ("observabilidade", "logs estruturados", "correlacao de trace_id", "run_id nos logs", "telemetria", "metricas de producao", "catch cego", "rastreamento de erros", "opentelemetry"),
    "henke-arch-seguranca": ("deixa isso seguro", "chave exposta", "segredo vazado", "proteger antes de subir"),
    "henke-arch-cloud": ("arquitetura cloud", "multi-cloud", "google cloud", "na aws", "da aws", "no gcp", "cloudflare", "bucket s3", "iam policy", "least privilege", "menor privilegio", "oidc", "secrets manager", "terraform", "imdsv2", "anti-custo", "blinda a infra"),
    "henke-blindagem": ("3 gavetas", "idempotencia", "escrita atomica", "semaforo de gpu", "processo zumbi", "blindagem"),
    "henke-code-cirurgico": ("mudanca cirurgico", "mudanca cirurgica", "bisturi", "alteracao pontual", "muda so essa linha", "sem quebrar nada"),
    "henke-code-ponte": ("contrato front e back", "tipos compartilhados", "ipc", "dados sumiram na tela", "campos vieram errados"),
    "henke-code-contratos": ("zod", "typebox", "pydantic", "openapi", "trpc", "json schema", "contrato formal", "schema compartilhado", "contrato de api", "fechamento de contrato", "contract_closure"),
    "henke-arch-banco": ("banco de dados", "modela o banco", "tabela", "database", "table", "schema", "migration", "migracao", "sqlite", "postgres", "sql"),
    "henke-debug-raiz": ("nao sei onde ta o erro", "causa raiz", "bissecta", "ta falhando mas nao sei", "investiga o bug"),
    "henke-plan-mvp": ("define o mvp", "primeira versao", "corta o escopo", "guilhotina"),
    "henke-plan-historias": ("quebra em tarefas", "escreve as historias", "cartoes de tarefa", "spec egm"),
    "henke-arch-pastas": ("organiza as pastas", "estrutura de pastas", "arquivos jogados na raiz"),
    "henke-arch-desmembrar": ("arquivo gigante", "arquivo de 2000 linhas", "desmembra"),
    "henke-ops-preflight": ("preflight", "pronto pra producao", "checklist antes de subir"),
    "henke-prepara": ("prepara o projeto", "inicia o henke", "henke-prepara", "organiza a memoria"),
    "henke-app-hardening": (
        "hardening defensivo para app desktop",
        "anti-tampering", "licenciamento defensivo", "instalador portable seguro",
        "cerebro no servidor", "musculo no pc", "threat model de app desktop",
        "electron endurecido", "corrige bind local", "trust de licenca no renderer",
    ),
}

STOPWORDS = {
    "para", "como", "quando", "onde", "qual", "quais", "isso", "esse", "essa",
    "este", "esta", "pelo", "pela", "com", "sem", "mais", "menos", "muito",
    "tudo", "nada", "fazer", "feito", "usuario", "pedir", "use", "usar",
    "projeto", "codigo", "arquivo", "arquivos", "antes", "depois", "uma", "uns",
}


def _parse_skill_file(skill_md: Path) -> dict:
    # Só frontmatter e ponto de partida alimentam a descoberta.
    header = []
    triggers_section = []
    with skill_md.open(encoding="utf-8", errors="replace") as source:
        if source.readline().strip() == "---":
            for line in source:
                if line.strip() == "---":
                    break
                header.append(line)
        for line in source:
            if line.startswith("## 2."):
                triggers_section.append(line)
                for line in source:
                    if line.startswith("## "):
                        break
                    triggers_section.append(line)
                break
    fm_text = "".join(header)
    body = "".join(triggers_section)
    slug = skill_md.parent.name
    desc = ""
    when_not: list[str] = []
    if fm_text:
        m_desc = re.search(r"(?m)^description:\s*>?-?\s*\n((?:[ \t]+.+\n?)+)", fm_text)
        if m_desc:
            desc = " ".join(l.strip() for l in m_desc.group(1).splitlines())
        else:
            m_single = re.search(r"(?m)^description:\s*(.+)$", fm_text)
            if m_single:
                desc = m_single.group(1).strip().strip("\"'")
        m_wn_list = re.search(r"(?m)^when_not:\s*\n((?:[ \t]*-\s*.+\n?)+)", fm_text)
        if m_wn_list:
            for item_ln in m_wn_list.group(1).splitlines():
                val = re.sub(r"^[ \t]*-\s*", "", item_ln).strip().strip("\"'")
                if val:
                    when_not.append(val)
        else:
            m_wn = re.search(r"(?m)^when_not:\s*(.+)$", fm_text)
            if m_wn:
                when_not.extend(x.strip().strip("\"'") for x in m_wn.group(1).split(",") if x.strip())

    triggers: list[str] = []
    sec2 = re.search(r"(?m)^## 2\..*?\n(.*?)(?=\n## |\Z)", body, flags=re.S)
    if sec2:
        for line in sec2.group(1).splitlines():
            for q in re.findall(r'"([^"]{4,})"', line):
                triggers.append(_norm_plain(q))
            for c in re.findall(r"`/([a-z0-9-]+)`", line):
                triggers.append(_norm_plain(c))

    norm_desc = _norm_plain(desc)
    for m_use in re.findall(r'"([^"]{4,})"', norm_desc):
        triggers.append(m_use)

    domain_boosts = [_norm_plain(b) for b in DOMAIN_BOOSTS.get(slug, ())]
    triggers.extend(domain_boosts)

    slug_parts = [p for p in slug.split("-")[1:] if len(p) >= 3 and p not in ("skills", "code", "plan", "arch", "mem", "ops", "test", "app")]

    return {
        "name": slug,
        "path": str(skill_md.resolve()).replace("\\", "/"),
        "description": desc,
        "desc_words": frozenset(set(re.findall(r"[a-z0-9_]{4,}", norm_desc)) - STOPWORDS),
        "triggers": sorted(set(t for t in triggers if t)),
        "domain_boosts": frozenset(domain_boosts),
        "slug_tokens": tuple(slug_parts),
        "when_not": tuple(_norm_plain(w) for w in when_not),
    }


def _catalog_mtime_digest(suite_root: Path) -> tuple[tuple[str, int, int], ...]:
    items: list[tuple[str, int, int]] = []
    root_str = str(suite_root)
    for name in SKILL_MANIFEST:
        dir_str = os.path.join(root_str, name)
        md_str = os.path.join(dir_str, "SKILL.md")
        try:
            st_dir = os.lstat(dir_str)
            if stat.S_ISLNK(st_dir.st_mode) or (getattr(st_dir, "st_file_attributes", 0) & 0x400):
                continue
            st = os.lstat(md_str)
            if (
                not stat.S_ISREG(st.st_mode)
                or stat.S_ISLNK(st.st_mode)
                or (getattr(st, "st_file_attributes", 0) & 0x400)
            ):
                continue
            items.append((name, st.st_mtime_ns, st.st_size))
        except OSError:
            continue
    return tuple(items)


@lru_cache(maxsize=16)
def _load_catalog_cached(
    resolved_suite_root: str,
    digest: tuple[tuple[str, int, int], ...],
) -> tuple[tuple[dict, ...], tuple[str, ...]]:
    root = Path(resolved_suite_root)
    skills: list[dict] = []
    unrouted: list[str] = []
    for name, _mtime_ns, _size in digest:
        p = root / name / "SKILL.md"
        if not p.is_file():
            continue
        info = _parse_skill_file(p)
        if not info["triggers"] and not info["slug_tokens"]:
            unrouted.append(info["name"])
        skills.append(info)
    return tuple(skills), tuple(unrouted)


def load_catalog(suite_root: Path) -> tuple[list[dict], list[str]]:
    resolved = suite_root.resolve()
    digest = _catalog_mtime_digest(resolved)
    skills, unrouted = _load_catalog_cached(str(resolved), digest)
    return list(skills), list(unrouted)


def _touched_files(repo_root: Path | None) -> list[str]:
    if not repo_root or not (repo_root / ".git").exists():
        return []
    try:
        try:
            from henke.state_paths import sanitized_child_env
        except ImportError:
            from state_paths import sanitized_child_env  # type: ignore[no-redef]
        res = subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.quotePath=false",
             "-c", "core.fsmonitor=false", "-c", "diff.external=",
             "status", "--porcelain", "-z"],
            cwd=str(repo_root), capture_output=True, timeout=5,
            env=sanitized_child_env(repo_root),
        )
        if res.returncode != 0:
            return []
        files = []
        recs = res.stdout.split(b"\0")
        i = 0
        while i < len(recs):
            rec = recs[i]
            i += 1
            if len(rec) > 3 and rec[2:3] == b" ":
                files.append(
                    rec[3:].decode("utf-8", errors="replace").strip('"').replace("\\", "/")
                )
                if b"R" in rec[:2] or b"C" in rec[:2]:
                    if i < len(recs) and recs[i]:
                        files.append(
                            recs[i].decode("utf-8", errors="replace").strip('"').replace("\\", "/")
                        )
                        i += 1
        return files
    except Exception:
        return []


# --- §2.6: risk_level — eixo INDEPENDENTE de requires_human_auth -----------
# `requires_human_auth` é veto de publicação/destruição (PUBLISH_ONLY_SIGNALS +
# DESTRUCTIVE_SIGNALS) e NÃO muda. `risk_level` classifica o RISCO da operação.
# `mission_classifier` não serve como fonte (classifica stack do repositório,
# não tem campo de risco). Política determinística, sem classificador novo:
#
#   | fator                  | fonte                                          |
#   |------------------------|------------------------------------------------|
#   | has_publish_only       | PUBLISH_ONLY_SIGNALS                           |
#   | is_destructive_cmd     | DESTRUCTIVE_SIGNALS (mesmo veto já existente)  |
#   | touches_sensitive_path | scope_paths: auth / secrets / migrations       |
#
#   risk_level = "high"   se qualquer fator acima for verdadeiro
#              = "medium" se o modo é EXECUTAR (escrita) sem os fatores acima
#              = "low"    caso contrário (ANALISAR/PLANEJAR = leitura)
#
# Rótulos: "low" | "medium" | "high" — mesmos três níveis da spec §3.9,
# que os escreve em português ("baixo" | "medio" | "alto").
#
# `touches_sensitive_path`: o PRIMEIRO componente de cada segmento do caminho
# (separado por `/`, `\`, `_`, `-`, `.`) está em `SENSITIVE_PATH_HEADS` —
# `src/auth/login.py`, `config/secrets.yaml`, `db/migrations/001.sql`.
# Arquivos `.env*` também contam. Nomes compostos cujo primeiro componente é
# outro ("human_auth.py", "author.py", "tokenizer.ts") NÃO disparam: o
# objetivo é marcar o DOMÍNIO tocado, não adivinhar intenção.
# O vocabulário mora na fonte única (security_signals), não aqui.


def _touches_sensitive_path(scope_paths: list[str]) -> bool:
    """True se algum `scope_path` toca auth, secrets ou migrations (spec §2.6)."""
    for raw in scope_paths or ():
        norm = str(raw).replace("\\", "/").lower()
        for seg in norm.split("/"):
            if not seg:
                continue
            if seg.startswith(".env"):
                return True
            parts = [p for p in re.split(r"[^a-z0-9]+", seg) if p]
            if parts and parts[0] in SENSITIVE_PATH_HEADS:
                return True
    return False


def _ambiguous_intent_terms(norm_plain: str) -> list[str]:
    """Termos vagos presentes no pedido (ordem determinística da constante)."""
    return [term for term, rx in _AMBIGUOUS_TERM_RES if rx.search(norm_plain)]


_TASK_VERBS = {signal.split()[0] for signal in
               (*EXEC_SIGNALS, *AUDIT_SIGNALS, *PLAN_SIGNALS, *COMPOUND_FIX_VERBS)}
_TASK_VERBS.update(("configure", "configurar", "construir", "montar", "adicionar",
                    "envia", "envie", "enviar"))


def _nominal_catalog_terms():
    """Termos nominais não-UI de alto sinal que podem continuar uma composição."""
    terms = set(DOMAIN_BOOSTS["henke-ops-observa"])
    verbs = _TASK_VERBS | GENERIC_SINGLE_TRIGGERS
    for name, boosts in DOMAIN_BOOSTS.items():
        if name.startswith("henke-ui-"):
            continue
        for term in boosts:
            words = term.split()
            if (len(words) < 2 or words[0] in verbs
                    or words[-1] in {"com", "de", "para", "pra", "em", "no", "na"}):
                continue
            terms.add(term)
    return sorted(terms, key=lambda term: (-len(term), term))


_NOMINAL_TASK_TERMS = "|".join(map(re.escape, _nominal_catalog_terms()))
_COMPLEMENT_TERMS = _NOMINAL_TASK_TERMS + "|" + UI_FEATURE_TERMS
_TASK_VERB_PATTERN = "|".join(sorted(_TASK_VERBS))
_NEGATED_VERB = r"(?:nao|sem|without|do not|don't)\s+"
_NEGATED_COMMAND = re.compile(r"^" + _NEGATED_VERB + r"(?:" + _TASK_VERB_PATTERN + r")\b")
_NEGATED_TASK = re.compile(
    r"^(?:" + _NEGATED_VERB + r"(?:" + _TASK_VERB_PATTERN + r")\b|"
    r"(?:sem|without)\s+(?:(?:a|o|as|os|the|um|uma)\s+)?(?:" + _COMPLEMENT_TERMS + r")\b)"
)
_CLAUSE_START = re.compile(
    r"(?:\s+(?:e|and)\s+|[,;]\s*)(?=(?:" + _NEGATED_VERB + r")?(?:" + _TASK_VERB_PATTERN +
    r")\s+(?!(?:e|and|ele|ela|isso|isto)\b)\w)"
    r"|(?:\s+(?:e|and)\s+|[,;]\s*)"
    r"(?=(?:(?:sem|without)\s+)?(?:(?:a|o|as|os|the|um|uma)\s+)?(?P<nominal>" + _NOMINAL_TASK_TERMS +
    r")(?=$|[\s.,;?!]))"
    r"|(?:(?P<with>\s+com\s+)|\s+(?=(?:sem|without)\s+))"
    r"(?=(?:(?:sem|without)\s+)?(?:(?:a|o|as|os|the|um|uma)\s+)?(?P<complement>" + _COMPLEMENT_TERMS +
    r")(?=$|[\s.,;?!]))"
)


def _task_clauses(prompt: str) -> list[str]:
    clauses = []
    start = 0
    for boundary in _CLAUSE_START.finditer(prompt):
        prefix = prompt[start:boundary.start()].strip()
        nominal = boundary.group("nominal") or boundary.group("complement")
        if (boundary.group("with") and not _NEGATED_TASK.match(prefix)
                and re.fullmatch(UI_FEATURE_TERMS, boundary.group("complement"))):
            continue
        if nominal and (_NEGATED_COMMAND.match(prefix) or
                        (_NEGATED_TASK.match(prefix) and not boundary.group("with"))):
            continue
        if len(prefix.split()) > 1 or re.fullmatch(_COMPLEMENT_TERMS, prefix):
            clauses.append(prefix)
            start = boundary.end()
    return [clause for clause in [*clauses, prompt[start:].strip()]
            if clause and not _NEGATED_TASK.match(clause)]


def _rank_skills(norm_p, mode, allowed, has_ui_touched, has_mode_signal,
                 requires_human_auth, norm_sec=None):
    words = set(re.findall(r"[a-z0-9_]{3,}", norm_p)) - STOPWORDS
    sec_text = norm_sec if norm_sec is not None else _norm(norm_p)

    scored = []
    for name, sk in allowed.items():
        score = 0.0
        reasons = []
        if name in norm_p:
            score += 8.0
            reasons.append(f"menção explícita a '{name}'")

        desc_words = sk.get("desc_words")
        if desc_words is None:
            desc_words = set(re.findall(r"[a-z0-9_]{4,}", _norm_plain(sk["description"]))) - STOPWORDS
        context_tokens = set(sk["slug_tokens"]) | set(desc_words)
        domain_boosts = sk.get("domain_boosts", frozenset())

        sorted_trigs = sorted(sk["triggers"], key=lambda t: (0 if (" " in t.strip() or t in domain_boosts) else 1, -len(t)))
        for trig in sorted_trigs:
            if len(trig) >= 4 and _has_plain_flex_signal(norm_p, trig):
                is_single_generic = (
                    trig in GENERIC_SINGLE_TRIGGERS
                    or (" " not in trig.strip() and trig not in domain_boosts and not trig.startswith("henke-"))
                )
                if is_single_generic:
                    has_ctx = any(
                        tok in words or (len(tok) >= 5 and any(w.startswith(tok[:6]) for w in words))
                        for tok in context_tokens if tok != trig
                    )
                    if has_ctx:
                        score += 4.5
                        reasons.append(f"gatilho '{trig}'")
                        break
                    else:
                        score += 0.5
                else:
                    score += 4.5
                    reasons.append(f"gatilho '{trig}'")
                    break

        for tok in sk["slug_tokens"]:
            pref = tok[:6] if len(tok) >= 6 else tok
            if tok in words or (len(tok) >= 5 and any(w.startswith(pref) for w in words)):
                score += 2.0
                reasons.append(f"domínio '{tok}'")

        overlap = words & set(desc_words)
        if len(overlap) >= 2:
            score += min(2.5, 0.7 * len(overlap))
            reasons.append(f"termos ({', '.join(sorted(overlap)[:3])})")

        if has_ui_touched and name.startswith("henke-ui-") and score > 0:
            score += 1.0
            reasons.append("afinidade git UI")

        if mode == "ANALISAR" and name.startswith(("henke-audit-", "henke-debug-", "henke-test-")):
            score *= 1.15
        elif mode == "PLANEJAR" and name.startswith(("henke-plan-", "henke-arch-")):
            score *= 1.15
        elif mode == "EXECUTAR" and name.startswith(("henke-code-", "henke-ui-", "henke-refactor-", "henke-ops-", "henke-test-")):
            score *= 1.15

        if score >= 1.8:
            scored.append((round(score, 2), name, sk["path"], "; ".join(reasons[:2])))

    scored.sort(key=lambda x: (-x[0], x[1]))
    top = scored

    if not top:
        confidence = "none"
    elif top[0][0] >= 4.0:
        confidence = "high"
    elif top[0][0] >= 2.5:
        confidence = "medium"
    else:
        confidence = "low"

    if confidence == "low" and not has_mode_signal:
        top = []
        confidence = "none"

    if not top and _ENGINEERING_TERMS.search(norm_p):
        fb_name = FALLBACK_SKILL_BY_MODE[mode]
        if fb_name in allowed:
            top = [(1.9, fb_name, allowed[fb_name]["path"], f"fallback de engenharia ({mode})")]

    if not top and mode == "ANALISAR" and requires_human_auth and any(
        _has_signal(sec_text, s) for s in PUBLISH_SIGNALS
    ) and "henke-ops-preflight" in allowed:
        top = [(1.9, "henke-ops-preflight", allowed["henke-ops-preflight"]["path"],
                "consulta sobre publicação")]

    return top, confidence


def _route_core(prompt: str, repo_root: Path | None = None, suite_root: Path | None = None,
                *, scope_paths: list[str] | None = None) -> tuple[dict, dict]:
    """Núcleo do roteamento: devolve (dicionário de rota, eixos extras §3.9)."""
    if suite_root is None:
        suite_root = _suite_root()
    catalog, unrouted = load_catalog(suite_root)
    raw_stripped = prompt.strip()
    norm_sec = _norm(raw_stripped)
    norm_plain = _norm_plain(raw_stripped)
    domain_prompt = norm_plain

    excluded: set[str] = set()
    forced_mode: str | None = None
    matched_negatives: list[str] = []
    for rule in NEGATIVE_DISAMBIGUATION:
        if re.search(rule["when_matches"], norm_plain):
            excluded.update(rule.get("exclude_skills", ()))
            matched_negatives.append(rule["id"])
            if rule.get("ignore_for_selection"):
                domain_prompt = re.sub(rule["when_matches"], " ", domain_prompt)
            if rule.get("force_mode"):
                forced_mode = rule["force_mode"]

    is_question = norm_plain.startswith(INTERROGATIVE_PREFIXES) or norm_plain.endswith("?")
    has_publish_only = any(_has_signal(norm_sec, sig) for sig in PUBLISH_ONLY_SIGNALS)
    matched_destructive = {sig for sig in DESTRUCTIVE_SIGNALS if _has_signal(norm_sec, sig)}

    has_audit = any(_has_plain_signal(norm_plain, s) for s in AUDIT_SIGNALS)
    has_plan = any(_has_plain_signal(norm_plain, s) for s in PLAN_SIGNALS)
    has_exec_raw = any(_has_plain_signal(norm_plain, s) for s in EXEC_SIGNALS)
    has_compound_fix = any(_has_plain_signal(norm_plain, v) for v in COMPOUND_FIX_VERBS)

    # Prioriza AUDIT_SIGNALS puros sobre substantivos técnicos ambíguos (delete/clean/reset/drop/remove)
    # quando não há verbo imperativo inicial nem cláusula destrutiva/fix composta.
    is_pure_audit_nominal = bool(
        has_audit
        and not is_question
        and not has_compound_fix
        and matched_destructive
        and matched_destructive <= _AUDIT_NOMINAL_DESTRUCTIVE
        and not _LEADING_NOMINAL_DESTRUCTIVE_RE.match(norm_plain)
        and not _COMPOUND_DESTRUCTIVE_RE.search(norm_plain)
    )
    if is_pure_audit_nominal:
        is_destructive_cmd = False
        requires_human_auth = has_publish_only
        has_exec = any(
            _has_plain_signal(norm_plain, s)
            for s in EXEC_SIGNALS
            if s not in _AUDIT_NOMINAL_DESTRUCTIVE
        )
    else:
        is_destructive_cmd = bool(matched_destructive)
        requires_human_auth = has_publish_only or is_destructive_cmd
        has_exec = has_exec_raw

    is_compound_exec = (not is_question) and has_audit and has_compound_fix
    implicit_build_request = bool(
        not is_question
        and not (has_audit or has_plan or has_exec or is_destructive_cmd)
        and re.match(r"^(app|aplicativo|sistema|site|landing page)\b", norm_plain)
    )

    # C-10 (spec §2.9): ambiguidade BLOQUEIA — modo ANALISAR (sem escrita) e
    # sinal `INTENT-AMBIGUOUS` na saída. Só é ambíguo o pedido que carrega um
    # termo vago da constante E nenhum sinal explícito de intenção (pergunta,
    # auditoria, plano, execução, operação destrutiva ou publicação).
    ambiguous_terms = _ambiguous_intent_terms(norm_plain)
    has_explicit_intent = bool(
        is_question or has_audit or has_plan or has_exec_raw
        or matched_destructive or has_publish_only
    )
    intent_ambiguous = bool(ambiguous_terms) and not has_explicit_intent
    intent_ambiguous_terms = list(ambiguous_terms) if intent_ambiguous else []
    intent_ambiguous_message = (
        INTENT_AMBIGUOUS_TEMPLATE.format(terms=", ".join(intent_ambiguous_terms))
        if intent_ambiguous else ""
    )

    if forced_mode:
        mode = forced_mode
    elif intent_ambiguous:
        # Ambiguidade BLOQUEIA: nunca concede escrita (spec §2.9).
        mode = "ANALISAR"
    elif is_question:
        mode = "ANALISAR"
    elif is_destructive_cmd or is_compound_exec or implicit_build_request:
        mode = "EXECUTAR"
    elif has_audit:
        mode = "ANALISAR"
    elif has_plan and not has_exec:
        mode = "PLANEJAR"
    elif has_exec:
        mode = "EXECUTAR"
    else:
        mode = "ANALISAR"

    if scope_paths is None:
        scope_paths = _touched_files(repo_root)
    has_ui_touched = any(p.lower().endswith((".tsx", ".jsx", ".css", ".vue", ".svelte")) for p in scope_paths)

    # §2.6: risk_level — eixo independente de requires_human_auth (que NÃO muda).
    touches_sensitive_path = _touches_sensitive_path(scope_paths)
    risk_factors = {
        "has_publish_only": has_publish_only,
        "is_destructive_cmd": is_destructive_cmd,
        "touches_sensitive_path": touches_sensitive_path,
    }
    if any(risk_factors.values()):
        risk_level = "high"
    elif mode == "EXECUTAR":
        risk_level = "medium"
    else:
        risk_level = "low"

    allowed = {}
    for sk in catalog:
        name = sk["name"]
        if name == "henke-skills" or name in excluded:
            continue
        if any(wn and _has_plain_signal(domain_prompt, wn) for wn in sk["when_not"]):
            continue
        allowed[name] = sk

    clauses = _task_clauses(domain_prompt)
    tasks = []
    confidence = "none"
    confidence_levels = ("none", "low", "medium", "high")
    for clause in clauses:
        candidates = {name: sk for name, sk in allowed.items() if eligible(name, clause)}
        top, level = _rank_skills(clause, mode, candidates, has_ui_touched,
                                  has_audit or has_plan or has_exec, requires_human_auth,
                                  norm_sec=_norm(clause))
        tasks.append((clause, top))
        if confidence_levels.index(level) > confidence_levels.index(confidence):
            confidence = level
    selected = selection_entries(suite_root, tasks, mode, allowed)
    if selected and not any(ranked for _, ranked in tasks):
        confidence = "high"

    lead_skill = selected[0]["name"] if selected else ""
    if is_compound_exec:
        archetype = "CARPINTEIRO"
        gates_required = list(MODE_GATES["EXECUTAR_COMPOUND"])
    elif mode == "PLANEJAR":
        archetype = "ESTADISTA"
        gates_required = list(MODE_GATES["PLANEJAR"])
    elif mode == "ANALISAR" or (mode != "EXECUTAR" and lead_skill.startswith(("henke-audit-", "henke-debug-"))):
        archetype = "SHERLOCK"
        gates_required = list(MODE_GATES["ANALISAR"])
    else:
        archetype = "CARPINTEIRO"
        gates_required = list(MODE_GATES["EXECUTAR"])

    route = {
        "mode": mode,
        "archetype": archetype,
        "confidence": confidence,
        "requires_human_auth": requires_human_auth,
        "skills": selected,
        "gates_required": gates_required,
        "scope_paths": scope_paths,
        "negative_rules_triggered": matched_negatives,
        "unrouted_catalog_skills": unrouted,
    }
    diagnostics = {
        "intent_ambiguous": intent_ambiguous,
        "intent_ambiguous_terms": intent_ambiguous_terms,
        "intent_ambiguous_message": intent_ambiguous_message,
        "risk_level": risk_level,
        "risk_factors": risk_factors,
    }
    return route, diagnostics


def route_request(prompt: str, repo_root: Path | None = None, suite_root: Path | None = None,
                  *, scope_paths: list[str] | None = None) -> dict:
    """Roteia o pedido e devolve o dicionário de rota.

    O dicionário de rota tem CHAVE FIXA: `henke.auto_policy._normalize_route`
    (contrato do envelope/auto_driver) produz exatamente estas chaves e
    `tests/test_skill_selection.py::test_compact_cli_round_trip` exige
    igualdade exata entre os dois. Por isso os eixos extras (risco e
    ambiguidade — spec §3.9) NÃO entram neste dicionário: ficam em
    `route_diagnostics()` e na SAÍDA do CLI (`python -m henke.henke_router`).
    """
    route, _diagnostics = _route_core(prompt, repo_root, suite_root,
                                      scope_paths=scope_paths)
    return route


def route_diagnostics(prompt: str, repo_root: Path | None = None,
                      suite_root: Path | None = None,
                      *, scope_paths: list[str] | None = None) -> dict:
    """Eixos extras do roteador (spec §3.9) — risco da operação + ambiguidade.

    - `risk_level`: "low" | "medium" | "high" (a spec §3.9 escreve os mesmos
      três níveis em português: "baixo" | "medio" | "alto").
    - `risk_factors`: os três fatores determinísticos do §2.6.
    - `intent_ambiguous` / `intent_ambiguous_terms` / `intent_ambiguous_message`:
      a ambiguidade BLOQUEIA (§2.9) e a mensagem é
      `INTENT-AMBIGUOUS: <termo> — esclareça ou aprove explicitamente`.
    """
    _route, diagnostics = _route_core(prompt, repo_root, suite_root,
                                      scope_paths=scope_paths)
    return diagnostics


def main() -> None:
    ap = argparse.ArgumentParser(description="Roteador determinístico de skills da Suíte Henke.")
    ap.add_argument("--prompt", required=True, help="Pedido do usuário em linguagem natural")
    ap.add_argument("--repo", default=None, help="Diretório do repositório alvo (opcional)")
    ap.add_argument("--suite-root", default=None, help="Raiz da Suíte Henke (opcional)")
    ap.add_argument("--compact", action="store_true", help="Emite saída JSON enxuta para economia de tokens")
    args = ap.parse_args()

    if not args.prompt or not args.prompt.strip():
        print("ERRO: --prompt não pode ser vazio.", file=sys.stderr)
        sys.exit(2)

    repo_root = Path(args.repo).resolve() if args.repo else None
    if repo_root is not None and not repo_root.exists():
        print(f"ERRO: diretório --repo inexistente: {repo_root}", file=sys.stderr)
        sys.exit(2)

    suite_root = Path(args.suite_root).resolve() if args.suite_root else _suite_root()
    if not suite_root.is_dir():
        print(f"ERRO: diretório --suite-root inválido: {suite_root}", file=sys.stderr)
        sys.exit(2)

    try:
        route, diagnostics = _route_core(args.prompt, repo_root=repo_root,
                                         suite_root=suite_root)
    except (ValueError, OSError) as exc:
        print(f"SKILL-SELECTION: {exc}", file=sys.stderr)
        sys.exit(2)
    # A SAÍDA do CLI carrega a rota + os eixos extras da spec §3.9
    # (risco da operação e ambiguidade). O dicionário de rota puro (chave
    # fixa, contrato do auto_driver) segue inalterado.
    result = {**route, **diagnostics}
    try:
        if args.compact:
            compact_out = {
                "mode": result["mode"],
                "archetype": result["archetype"],
                "confidence": result["confidence"],
                "requires_human_auth": result["requires_human_auth"],
                "risk_level": result["risk_level"],
                "risk_factors": result["risk_factors"],
                "intent_ambiguous": result["intent_ambiguous"],
                "intent_ambiguous_terms": result["intent_ambiguous_terms"],
                "intent_ambiguous_message": result["intent_ambiguous_message"],
                "gates_required": result["gates_required"],
                "skills": result["skills"],
                "scope_paths": result["scope_paths"],
                "negative_rules_triggered": result["negative_rules_triggered"],
                "unrouted_catalog_skills": result["unrouted_catalog_skills"],
            }
            print(json.dumps(compact_out, ensure_ascii=False))
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        sys.stdout.flush()
    except BrokenPipeError:
        sys.exit(2)


if __name__ == "__main__":
    # ISO-BOOT canônico (henke/_isoboot.py) — sitecustomize/usercustomize/
    # .pth hostis executam no startup e patcham verificadores no pai; o
    # respawn -Es nasce sem esses canais (prova ESTRUTURAL: sys.flags
    # autenticado + os.sys — nunca variável de ambiente). Texto sincronizado
    # por tests/test_isoboot_guard.py — editar só alterando o canônico.
    import importlib.util as _ilu
    import os.path as _osp
    _ib_p = _osp.join(_osp.dirname(_osp.abspath(__file__)), "_isoboot.py")
    if not _osp.isfile(_ib_p):
        _ib_p = _osp.join(_osp.dirname(_osp.dirname(_osp.abspath(__file__))),
                          "_isoboot.py")
    _ib_spec = _ilu.spec_from_file_location("henke_isoboot", _ib_p)
    _ib_mod = _ilu.module_from_spec(_ib_spec)
    _ib_spec.loader.exec_module(_ib_mod)
    _ib_mod.ensure_isolated(__file__, sys.argv[1:])
    main()
