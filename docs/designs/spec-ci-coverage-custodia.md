# Design Spec — Endurecimento de Cobertura com Proveniência SHA-256 e Pisos 85% no CI (`ci.yml`)

**Spec-hash binding:** este documento é a spec de referência do `spec_drift.py`, do `contract_closure.py` e do `metaconfig_diff.py`. Alterá-la após aprovação invalida a aprovação.

## 1. Contexto & Problema

No baseline `8f8a35e48dc6bc8047e667aae9e75af8de369ef7` (mantido deliberadamente intocado nos Lotes 1–3 para provar a recuperação do workflow existente do PR #13 sem alterar o termômetro), o passo `Executar Bateria Completa de Testes Unitários (sob coverage)` em `.github/workflows/ci.yml:52-81` ainda utilizava o bloco manual legado `zz_henke_subprocess_cov.pth` + `[paths]` (`source = %s */henke *\henke`). Conforme documentado em `M1_DOSSIE_METACONFIG_CI.md` §3.1 (`QUAL-06`) e autorizado na Cláusula 4 (2ª parte) da Ordem de Encerramento:
1. O mapeamento `[paths]` cego atribuía qualquer diretório `*/henke` temporário ao módulo canônico sem verificar identidade criptográfica SHA-256 nem `marshal` do bytecode executado;
2. O passo legado cobrava apenas `--fail-under=60` global, sem impor no GitHub Actions os pisos por arquivo de `85%` (`henke/agent_bootstrap.py`, `henke/skills_manifest.py` e `henke/metricas/ui_craft_scan.py`) nem a custódia física via `henke exec` + `audit_ledger.py --require-exec-log` já implementados em `evals/coverage_ci.py`.

### 1.1 Fora de Escopo (Proibido Tocar)

- Qualquer arquivo de código-fonte em `henke/`, `evals/` ou `tests/` (todos permanecem idênticos a `8f8a35e48dc6bc8047e667aae9e75af8de369ef7`).
- Qualquer outro passo, matriz de SO/Python (`ubuntu-latest`, `windows-latest` × `3.10`, `3.11`, `3.12`) ou job (`packaging`) de `.github/workflows/ci.yml` além do ajuste de `timeout-minutes` do job `validate` e da substituição do passo de cobertura.
- Qualquer operação remota (`git push`, abertura/atualização de PR ou disparo de workflow remoto).

### 1.2 Prioridades de Desempate

1. **Corretude e aumento estrito de rigor** (`--fail-under=60` preservado + proveniência SHA-256 + pisos `85%` + auditoria de `exec_log.jsonl`) >
2. **Portabilidade real `ubuntu-latest` + `windows-latest` sob `shell: bash`** (`venv` isolado exigido por `evals/coverage_ci.py:516` + conversão `cygpath -u` para evitar quebra de `PATH` por `:` de drive no Git Bash Windows) >
3. **Menor diff contido exclusivamente nos 2 arquivos declarados**.

### 1.3 Alvo Objetivo & Critério de Parada

- `python henke/spec_drift.py --repo . --spec docs/designs/spec-ci-coverage-custodia.md --expected-hash <sha256> --against 8f8a35e48dc6bc8047e667aae9e75af8de369ef7` -> `exit 0`.
- `python henke/metricas/contract_closure.py --repo . --spec docs/designs/spec-ci-coverage-custodia.md --against 8f8a35e48dc6bc8047e667aae9e75af8de369ef7 --require-touched` -> `exit 0`.
- `python henke/metricas/metaconfig_diff.py --repo . --against 8f8a35e48dc6bc8047e667aae9e75af8de369ef7 --spec docs/designs/spec-ci-coverage-custodia.md` -> `exit 0` (`outcome == "verified"`).
- `python henke/metricas/hazard_scan.py .` -> `exit 0` (`0` achados no workflow atualizado).
- Parse sintático e estrutural de `.github/workflows/ci.yml` via `PyYAML` (`yaml.safe_load`) comprovando matriz `2 × 3`, `permissions: contents: read`, invocação literal de `python evals/coverage_ci.py --repo . --out "$RUNNER_TEMP/henke-cov"` e auditoria `audit_ledger.py --require-exec-log`.

## 2. Decisões Técnicas & Arquitetura

1. **Ativação de `evals/coverage_ci.py` em Ambiente Exclusivo (`sys.prefix != sys.base_prefix`):**
   - `evals/coverage_ci.py:516` recusa execução no interpretador base (`if out.is_relative_to(repo) or sys.prefix == sys.base_prefix: parser.error(...)`) porque instala temporariamente `zz_henke_coverage_<sha256>.pth` em `sysconfig.get_path("purelib")`.
   - Em `actions/setup-python@v5`, o interpretador padrão roda com `sys.prefix == sys.base_prefix`. Portanto, o passo cria um `venv` leve sem rede (`python -m venv --system-site-packages --without-pip "$RUNNER_TEMP/henke-cov-venv"`), herdando instantaneamente `coverage` e `PyYAML` já instalados pelo cache pip e expondo `purelib` isolado dentro de `$RUNNER_TEMP`.
2. **Normalização de `PATH` no Git Bash do Windows (`cygpath -u`):**
   - Em `windows-latest` com `shell: bash` (MSYS2 / Git for Windows), `$RUNNER_TEMP` contém letra de drive com dois-pontos (`D:\a\_temp`). Concatenar `$COV_VENV/Scripts` cru em `PATH` quebraria no separador `:` do Bash. O passo converte `$COV_VENV/Scripts` via `cygpath -u` quando presente, garantindo que `python` resolva para o interpretador do `venv` tanto no Ubuntu quanto no Windows.
3. **Custódia Externa (`HENKE_STATE_DIR`) e Auditoria Pós-Execução (`audit_ledger.py`):**
   - `evals/coverage_ci.py` executa a suíte sob `henke exec --repo .`. Definir `HENKE_STATE_DIR="$RUNNER_TEMP/henke-cov-state"` e `PYTHONDONTWRITEBYTECODE=1` mantém o checkout do repositório 100% limpo para os passos seguintes (`canaries`, `bench_corpus --strict`, `bench_wave7`, `hazard_scan`) e permite verificar imediatamente `LEDGER.json` + `exec_log.jsonl` com `henke/audit_ledger.py "--require-exec-log"`.
4. **Orçamento de Tempo Realista (`timeout-minutes: 45`):**
   - A instrumentação de auditoria AST/`marshal` + consolidação SQLite de ~915 fragmentos de subprocesso em `evals/coverage_ci.py` leva ~25 minutos em Windows (`1518s` medidos fisicamente no Lote 3), tornando o teto anterior de `25` minutos insuficiente para o job completo (`setup` + `coverage_ci` + `canaries` + `benchmarks`). O teto do job `validate` sobe de `25` para `45` minutos (permanecendo finito e estrito frente ao default de `360` min do GitHub Actions).

## 3. Contratos de Tipos, Entrada & Saída

- **Comando principal do passo de cobertura em `.github/workflows/ci.yml`:**
  - `python evals/coverage_ci.py --repo . --out "$RUNNER_TEMP/henke-cov"`
  - Exit `0`: `1049` testes unitários aprovados sob `henke exec`, fragmentos verificados por SHA-256 + `marshal` (`proveniencia.json` e `coverage.json` gerados em `$RUNNER_TEMP/henke-cov`), cobertura global `henke/ >= 60%` e pisos individuais `>= 85%` (`agent_bootstrap.py`, `skills_manifest.py`, `ui_craft_scan.py`).
  - Exit `!= 0`: falha de teste, cobertura global `< 60%` ou qualquer piso `< 85%` reprova o job imediatamente (`set -e` padrão de `shell: bash` no GitHub Actions).
- **Comando de auditoria de custódia subsequente:**
  - `python henke/audit_ledger.py --ledger "$COV_STATE/LEDGER.json" "--require-exec-log" --repo . --state-dir "$COV_STATE"` -> `exit 0` somente se a cadeia `exec_log.jsonl` e a âncora `exec-tips` estiverem íntegras.

## 4. Escopo Declarado (Arquivos e Símbolos a Tocar)

- `.github/workflows/ci.yml`
- `docs/designs/spec-ci-coverage-custodia.md`

## 5. Pontes de Contrato

- ponte: `henke/audit_ledger.py::"--require-exec-log" -> .github/workflows/ci.yml`

## 6. Casos de Borda & Matriz Pre-Mortem de 40 Anos (Estadista)

1. **Queda de Energia / Crash Parcial** (`[MECÂNICO]`): `evals/coverage_ci.py` remove o hook `.pth` em bloco `finally` (`L449-450`), ignora fragmentos SQLite órfãos vazios de subprocessos interrompidos e grava artefatos exclusivamente em `$RUNNER_TEMP` efêmero do runner.
2. **Escala 100x / Efeito Tornado** (`[MECÂNICO]`): `evals/coverage_ci.py` mantém cache em memória limitado (`<= 512` entradas em `_COMPILED_CACHE`) para `compile`/`marshal`, e o job `validate` mantém `timeout-minutes: 45` explícito contra loops infinitos em runners remotos.
3. **Direção de Dependência (3 Gavetas)** (`[MECÂNICO: fence_check.py]`): `.github/workflows/ci.yml` orquestra `evals/coverage_ci.py` e `henke/audit_ledger.py` na borda externa de CI sem alterar nenhuma aresta de importação entre `tests -> evals -> henke`.
4. **Evolução & Migração de Estado** (`[MECÂNICO]`): `HENKE_STATE_DIR` efêmero fora do repositório evita poluir `.henke/` antes dos benchmarks estritos e valida o contrato v3 de `LEDGER.json` + `exec_log.jsonl`.
5. **Fronteira de Falsificabilidade** (`[MECÂNICO: canários bilaterais]`): `tests/test_coverage_ci.py` e `tests/test_global_coverage_custody.py` provam bilateralmente a quarentena de fragmentos adulterados (`runtime_code_mismatches`) e a reprovação quando a cobertura global `< 60%` ou qualquer piso `< 85%`.

## 7. Ledger Esperado de Comandos

- `python henke/spec_drift.py --repo . --spec docs/designs/spec-ci-coverage-custodia.md --expected-hash <sha256> --against 8f8a35e48dc6bc8047e667aae9e75af8de369ef7`
- `python henke/metricas/contract_closure.py --repo . --spec docs/designs/spec-ci-coverage-custodia.md --against 8f8a35e48dc6bc8047e667aae9e75af8de369ef7 --require-touched`
- `python henke/metricas/metaconfig_diff.py --repo . --against 8f8a35e48dc6bc8047e667aae9e75af8de369ef7 --spec docs/designs/spec-ci-coverage-custodia.md`
- `python henke/metricas/hazard_scan.py .`

## 8. O que NÃO será verificado

- **Execução remota deste workflow atualizado no GitHub Actions neste lote:** conforme a Cláusula 4 da Ordem de Encerramento, este lote permanece estritamente local no worktree `henke-skills-fenix-ci-lote` (`branch: fenix/ci-hardening-coverage`, sem `git push`), para não interferir na execução remota em andamento do PR #14 (`run 47674842207`) sobre o `ci.yml` original.
