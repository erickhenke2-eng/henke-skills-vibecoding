# Design Spec — Marco 5: Verificador Diferencial e Estatístico de Performance (`perf_verify.py`) e Separação `henke-audit-perf` / `henke-refactor-perf`

**Target Release:** `5.2.0` (`version = "5.2.0.dev1"` em `pyproject.toml` — pré-lançamento PEP 440 da série `5.2.0`).

**Spec-hash binding:** este documento é a spec executável de referência do `spec_drift.py`, `contract_closure.py` e `metaconfig_diff.py` sobre o commit base `origin/main` `8f8a35e48dc6bc8047e667aae9e75af8de369ef7` na branch isolada `fenix/marco5-perf-verify`. Alterá-la após aprovação invalida a aprovação.

## 1. Contexto & Problema

Após a integração da fundação certificada na `main` (`8f8a35e48dc6bc8047e667aae9e75af8de369ef7`, árvore idêntica a `433df7e48b2205a3a87748efed985ff9d0c9f4cd`, `7/7` no CI remoto), prepara-se o **Marco 5** (Cláusulas 5, 6 e 9 a 12, endereçado ao lançamento **`5.2.0`**) para prover à Suíte Henke verificação determinística nativa de refatorações de performance sem dependências externas nem riscos de FFI/vazamento de dados observados em ferramentas terceiras (`EL4CTEO/fast-anything` v1.6.0):
1. **Separação estrita de modos (`PROTOCOLO.md` §1/§2):** `henke-audit-perf` passa a atuar exclusivamente em modo `ANALISAR` (diagnóstico somente-leitura sem mutação no repositório auditado), enquanto a nova macro-skill `henke-refactor-perf` (`62ª` skill) cobre otimizações cirúrgicas reversíveis em modo `EXECUTAR` exigindo prova mecânica via `henke/metricas/perf_verify.py`.
2. **Ausência de oráculo diferencial e controle de ruído A/A:** refatorações geradas por IA frequentemente introduzem divergências silenciosas em fronteiras (`±2^63`, `-0.0` vs `+0.0`, `NaN`, Unicode, mutação in-place de argumentos), vazam tokens/PII em fixtures capturadas ou aprovam variações térmicas indistinguíveis de ruído (`Verdict::Noise`).

### 1.1 Fora de Escopo (Proibido Tocar)

- Proibido alterar `origin/main` (`8f8a35e48dc6bc8047e667aae9e75af8de369ef7`), executar `git push` diretamente pelo worker ou tocar `.github/workflows/ci.yml`.
- Proibido adicionar dependências externas ou toolchain Rust/C++ ao `pyproject.toml` (mantendo exclusivamente `PyYAML>=6.0.2,<7`).
- Proibido comprimir código artificialmente, omitir legibilidade ou fragmentar funções em micro-wrappers para burlar métricas de complexidade (Cláusula 10).
- Proibido injetar shims auto-mutantes em arquivos-fonte produtivos ou permitir gravação de segredos/tokens em fixtures.

### 1.2 Prioridades de Desempate

1. Segurança e bloqueio de segredos/PII sem ecoar valores (`exit 2`) > 2. Equivalência comportamental estrita fail-closed (`exit 1`) > 3. Rigor estatístico rotacionado A/A sob `ChildSupervisor` (`Verdict::Noise -> exit 1`) > 4. Clareza e coesão em Python stdlib pura (Cláusula 10) > 5. Ganho bruto de wall-time.

### 1.3 Alvo Objetivo & Critério de Parada

- `henke/metricas/perf_verify.py` implementado em Python stdlib pura com guarda canônica `_isoboot.CANONICAL_GUARD` e registrado em `henke/gate_registry.py` (`18` portões).
- Catálogo sincronizado em `62` Macro-Skills (`validate_skills.py` = `exit 0`, `tests.test_skill_catalog` = `exit 0`, `tests.test_router_corpus` = `exit 0` com `348/348` linhas).
- `evals/canaries_perf.py` (`8/8`), `tests.test_perf_verify`, `spec_drift.py`, `contract_closure.py --require-touched`, `metaconfig_diff.py --spec`, `fence_check.py`, `coverage_ledger.py verify --min-pct 90`, `hazard_scan.py .`, `assertless_scan.py tests` e `mutant_hunt.py --target henke/metricas/perf_verify.py --min-kill-rate 80` aprovados com `exit 0` em Python `3.10` e `3.12` com `0` arquivos `.pyc`.

## 2. Decisões Técnicas & Arquitetura

1. **Portão `henke/metricas/perf_verify.py` (Python stdlib pura + primitivas `henke.*`):**
   - **Bloqueio Anti-Segredo (`find_secret_violations` -> `exit 2`):** varre recursivamente fixtures e holdouts contra padrões de credenciais/tokens (API keys, GitHub PAT, AWS, Google, Slack, JWT, Bearer, chaves PEM e chaves sensíveis de dicionário), recusando com `exit 2` sem imprimir o valor sensível.
   - **Fronteiras Algébricas e Imutabilidade (`synthesize_boundary_cases` + `evaluate_equivalence`):** injeta automaticamente `0, 1, -1, 2**63 - 1, 2**63, -(2**63) - 1`, `-0.0, +0.0, float('nan'), float('inf'), float('-inf')`, strings `""`, CJK, emoji ZWJ, NFD/NFC, coleções vazias/fronteira e sondas fora-da-amostra seeded; verifica `deepcopy` pré/pós para barrar mutação in-place não autorizada de argumentos.
   - **Comparador Estrito (`strict_equal`):** exige `type(a) is type(b)` (`int` ≠ `bool` ≠ `float`, `list` ≠ `tuple`), distingue `-0.0` de `+0.0` via `math.copysign(1.0, x)`, trata `NaN == NaN`, exige a mesma classe exata de `Exception` e rejeita `BaseException` não-`Exception`.
   - **Holdout Determinístico de 20% (`partition_and_persist_holdout`):** separa deterministicamente 20% dos casos (`i % 5 == 4`), deduplica canonicamente `holdout + extra_holdout` (preservando idempotência em re-execuções sobre o mesmo `--holdout`), persiste em `HENKE_STATE_DIR` / `--holdout` via `rs_io._atomic_write_json` e redige valores (`<holdout-redacted>`) nas mensagens de falha.
   - **Benchmark Pareado Rotacionado sob `ChildSupervisor` (`run_paired_benchmark`):** executa warm-up descartado + $R \ge 5$ rodadas triplas `[Orig, Control_AA, Cand]` rotacionadas (`r % 3`) em workers isolados `-EsB` supervisionados por `ChildSupervisor`, calculando mediana, quartis IQR e `band_aa = max(|aa_q1|, |aa_q3|, 1.0)`. Só aprova `exit 0` quando `change_q3 < -band_aa`, `change_med < -band_aa` e sem regressão de CPU (`cand_cpu_med > max(orig_cpu_med * 1.35, orig_cpu_med + 35ms)` sobre piso `orig_cpu_med >= 35ms`, imune à quantização de tick de `15.625ms` de `GetProcessTimes` no Windows); `Verdict::Noise`, `slower` ou `cpu_regression` retornam `exit 1`. Escopo sem alvos elegíveis retorna `exit 3`.
2. **Catálogo `61 -> 62` Skills, `17 -> 18` Portões e Pré-Lançamento `5.2.0.dev1`:**
   - Criação de `henke-refactor-perf/SKILL.md` (`EXECUTAR`) e refinamento de fronteira somente-leitura em `henke-audit-perf/SKILL.md` (`ANALISAR`).
   - Registro em `henke/skills_manifest.py`, `henke/gate_registry.py`, `henke/henke_router.py` (regras de desambiguação entre auditoria pura `ANALISAR` e refatoração verificada `EXECUTAR` + 3 novos casos em `evals/router_corpus.jsonl`), `pyproject.toml` (metaconfiguração autorizada de `version = "5.2.0.dev1"`, `description` e `data-files` para `henke-refactor-perf/SKILL.md`), documentação canônica (`README.md`, `PROTOCOLO.md`, `AGENTS.md`, `HUB_DE_PROMPTS_HENKE.md`, `.henke/MAPA.md`, `henke-skills/SKILL.md`, `prompts/01-*`, `prompts/02-*`), `docs/audit/coverage_ledger.json` e asserts de contagem em `tests/test_skill_catalog.py`, `tests/test_wave9_core.py` e `tests/test_fenix_lote2_kernel.py`.

## 3. Contratos de Tipos, Entrada & Saída

- `henke.metricas.perf_verify.verify_performance(baseline, candidate, cases=None, *, holdout_path=None, rounds=5, float_rel_tol=0.0, timeout_sec=60.0, repo_root=None) -> dict[str, Any]`
- `henke.metricas.perf_verify.main(argv: list[str] | None = None) -> int`
- CLI: `python henke/metricas/perf_verify.py --baseline <mod.py::fn> --candidate <mod.py::fn> --cases <cases.json> [--holdout <ext.json>] [--rounds 5] [--no-targets] [--json]` -> `exit 0 | 1 | 2 | 3`.

## 4. Escopo Declarado (Arquivos e Símbolos a Tocar)

- `.henke/MAPA.md`
- `AGENTS.md`
- `HUB_DE_PROMPTS_HENKE.md`
- `PROTOCOLO.md`
- `README.md`
- `docs/audit/coverage_ledger.json`
- `docs/designs/spec-marco5-perf-verify.md`
- `evals/canaries_perf.py`
- `evals/router_corpus.jsonl`
- `henke-audit-perf/SKILL.md`
- `henke-refactor-perf/SKILL.md`
- `henke-skills/SKILL.md`
- `henke/gate_registry.py`
- `henke/henke_router.py`
- `henke/metricas/perf_verify.py`
- `henke/skills_manifest.py`
- `prompts/01-mega-sprint-360-universal.md`
- `prompts/02-mega-sprint-360-autopilot.md`
- `pyproject.toml`
- `tests/test_fenix_lote2_kernel.py`
- `tests/test_perf_verify.py`
- `tests/test_skill_catalog.py`
- `tests/test_wave9_core.py`

## 5. Pontes de Contrato

- ponte: `henke/metricas/perf_verify.py::verify_performance -> tests/test_perf_verify.py`
- ponte: `henke/metricas/perf_verify.py::main -> evals/canaries_perf.py`
- ponte: `henke/skills_manifest.py::SKILL_MANIFEST -> tests/test_skill_catalog.py`
- ponte: `henke/gate_registry.py::GATE_MAP -> tests/test_fenix_lote2_kernel.py`
- ponte: `henke/henke_router.py::route_request -> tests/test_perf_verify.py`

## 6. Casos de Borda & Matriz Pre-Mortem de 40 Anos (Estadista)

1. **Queda de Energia / Crash Parcial** (`[MECÂNICO]`): arquivos de holdout e casos temporários de worker são persistidos exclusivamente via `rs_io._atomic_write_json` em `HENKE_STATE_DIR` / `$TEMP`, sem tocar arquivos rastreados do projeto nem deixar `.tmp` órfãos.
2. **Escala 100x / Efeito Tornado** (`[MECÂNICO]`): cada fatia de benchmark em modo arquivo/módulo executa em subprocesso `-EsB` sob `ChildSupervisor` com timeout explícito (`TIMEOUT_RETURNCODE = 124`), encerrando toda a árvore de processos em caso de travamento.
3. **Direção de Dependência (3 Gavetas)** (`[MECÂNICO: fence_check.py]`): `henke/metricas/perf_verify.py` importa apenas a stdlib Python e módulos internos de `henke/` (`process_supervisor`, `rs_io`, `state_paths`, `winpath`), respeitando `tests -> evals -> henke`.
4. **Evolução & Migração de Estado** (`[MECÂNICO]`): sincronia simultânea e verificada entre `SKILL_MANIFEST`, `pyproject.toml`, `README.md`, `henke-skills/SKILL.md`, `gate_registry.py` e `coverage_ledger.json`.
5. **Fronteira de Falsificabilidade** (`[MECÂNICO: canários bilaterais]`): `evals/canaries_perf.py` e `tests/test_perf_verify.py` validam aprovação de otimização real $O(N^2) \to O(N)$ (`exit 0`) e rejeição determinística de segredo em fixture (`exit 2`), overflow `±2^63`, troca `-0.0 -> +0.0`, mutação in-place, falha no holdout 20% e `Verdict::Noise` (`exit 1`).

## 7. Ledger Esperado de Comandos

- `python henke/spec_drift.py --repo . --spec docs/designs/spec-marco5-perf-verify.md --expected-hash <sha256> --against 8f8a35e48dc6bc8047e667aae9e75af8de369ef7`
- `python henke/metricas/contract_closure.py --repo . --spec docs/designs/spec-marco5-perf-verify.md --against 8f8a35e48dc6bc8047e667aae9e75af8de369ef7 --require-touched`
- `python henke/metricas/metaconfig_diff.py --repo . --against 8f8a35e48dc6bc8047e667aae9e75af8de369ef7 --spec docs/designs/spec-marco5-perf-verify.md`
- `python henke/repo_signals.py edges --root . > $TEMP/marco5-edges.json`
- `python henke/metricas/fence_check.py .henke/fence.json $TEMP/marco5-edges.json`
- `python henke/metricas/coverage_ledger.py verify docs/audit/coverage_ledger.json --min-pct 90`
- `python henke/validate_skills.py`
- `python henke/metricas/hazard_scan.py .`
- `python henke/metricas/assertless_scan.py tests`
- `python evals/canaries_perf.py`
- `python -m unittest tests.test_perf_verify tests.test_skill_catalog tests.test_router_corpus tests.test_fenix_lote2_kernel`
- `python henke/metricas/mutant_hunt.py --target henke/metricas/perf_verify.py --test-cmd "python -m unittest tests.test_perf_verify" --min-kill-rate 80`

## 8. O que NÃO será verificado

- Equivalência semântica universal por provadores formais SMT/Coq (a verificação diferencial cobre casos fornecidos, fronteiras algébricas obrigatórias, sondas fora-da-amostra e holdout de 20%, não constituindo prova matemática sobre domínios infinitos).
- Execução em kernel Linux nativo no host Windows local e CI remoto desta branch (`git push` vedado na Fase B local).
