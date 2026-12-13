# Design Spec — Ciclo M9A (P0 `mutant_hunt`, `assert_helpers`, `--timeout`/`posix-only`, TOCTOU e `ls-files --stage`)

**Spec-hash binding:** este documento é a spec de referência do `spec_drift.py` e do `contract_closure.py`. Alterá-la após aprovação invalida a aprovação. Base M8 isolada: `60902e4b3f98b2c25920bfd17ade4c45ab99ffc5`.

## 1. Contexto & Problema

Após a aprovação pré-cutover da M8 (`60902e4`) e a bateria Red Team de 8 vetores na sandbox, restam bloqueantes obrigatórios de cutover e hardening antes da M9B (poda + cobertura 85%/92%):
1. `mutant_hunt.py` seleciona `tests/` no `--auto-diff`, não substitui o arquivo no disco durante subprocessos `-Es` (dando `0/6` em CLI invocada por caminho físico) e estoura o teto de 3.600s em `--record-run`.
2. `cli_check.py` e `scan_manifest.py` não repassam `--assert-helper` declarado explicitamente em `.henke/POLICY.json` (`assert_helpers`).
3. `evals/coverage_ci.py` mantém `--timeout 3300` fixo e não reporta separadamente ramos `# pragma: posix-only` (proibindo `# pragma: no cover` genérico).
4. Red Team Vetor 2 provou brecha TOCTOU real: editar código após `henke exec` + `check --record-run` verdes ainda permitia `henke run verify` retornar `verified=true`.
5. Nota não bloqueante da Argos: `hazard_scan.py` usa `git ls-files` sem `--stage`, divergindo de `--staged` em symlinks `120000` sob Windows `core.symlinks=false`.

### 1.1 Fora de Escopo (Proibido Tocar)

- Proibido alterar `E:/Repositorios/ACTIVE/henke-skills` (`@ad6180f`), `E:/Repositorios/ISOLATED/henke-m8-20261210` (`60902e4`) ou `pipx` global (`5.1.0rc1`).
- Proibido baixar `--min-kill-rate 100`, desabilitar `mutant_hunt`, ou usar `# pragma: no cover` genérico.
- Poda massiva de código morto e elevação global de cobertura para `>=85%`/`>=92%` pertencem ao Lote M9B (fora deste corte M9A).

### 1.2 Prioridades de Desempate

Corretude/segurança fail-closed > corte de escopo §4 > menor mudança limpa (Ponytail) > preservação de retrocompatibilidade de testes existentes.

### 1.3 Alvo Objetivo & Critério de Parada

1. `mutant_hunt --auto-diff`: exclui `tests/` do alvo mutado, executa mutantes em cópia/overlay temporário isolado para que subprocessos `-Es` executem o mutante real, mantém `attestation_complete` honesto, calibra `-f`/timeout em `cli_check.py` mantendo `--min-kill-rate 100`, e fecha `henke check --record-run m9a-20261211-r2` com **11/11 portões verdes/N/A** e `henke run verify` em **`verified=true` (`rc=0`)**.
2. `assertless_scan`: lê `assert_helpers` declarados em `.henke/POLICY.json` (validados como identificadores Python; vazio quando não declarado) e repassa em `cli_check.py` e `scan_manifest.py`.
3. `evals/coverage_ci.py`: expõe `--timeout` na CLI (default >= 3300) e reporta linhas `# pragma: posix-only` separadamente (reprovando `# pragma: no cover` genérico em código de produto se aplicável).
4. **TOCTOU (`Vetor 2`) fechado:** `henke exec` + `check --record-run` gravam snapshot canônico do repo (`verified_snapshot_sha256` em run JSON + `verdict_sidecar`), e `henke run verify` falha (`verified=false`, `TOCTOU-REPO-DRIFT`) se qualquer arquivo de código/teste mudar após a execução/checagem.
5. `hazard_scan.py`: `_check_env_committed` usa `git ls-files --stage` para bloquear `120000` (symlink rastreado) mesmo com `core.symlinks=false`.
6. Suíte completa (`henke exec -- python -m pytest tests -q`) e `evals/coverage_ci.py` verdes (`rc=0`).

## 2. Decisões Técnicas & Arquitetura

- Mutação `-Es`: criar cópia leve temporária do checkout (sem `.git`/`.henke`/caches) por rodada ou alvo, sobrescrever o arquivo mutado nessa cópia e rodar `test_cmd` com `cwd=copia_isolada` e `PYTHONPATH=copia_isolada`, preservando o checkout original intacto.
- TOCTOU: computar snapshot determinístico dos arquivos rastreados + não-rastreados relevantes (excluindo `.henke/`, `__pycache__/`, `.pytest_cache/`, `*.pyc`) e ancorar em `verified_snapshot_sha256` tanto no `<run>.json` quanto no `verdict_sidecar`, preservando compatibilidade com runs legadas/sintéticas que não declaram o campo.

## 3. Contratos de Tipos, Entrada & Saída

| Superfície | Contrato |
|---|---|
| `mutant_hunt.py` / `cli_check.py` | `--auto-diff` ignora `tests/`; `-Es` executa cópia mutada isolada; `mutant_hunt` fecha `rc=0` ou `rc=3` com `--min-kill-rate 100` |
| `cli_check.py` / `scan_manifest.py` | repassa `--assert-helper` apenas quando declarado em `.henke/POLICY.json` (`assert_helpers`) |
| `evals/coverage_ci.py` | aceita `--timeout N`; reporta `# pragma: posix-only` separado |
| `rs_verify.py` / `rs_custody.py` | detecta drift pós-exec/pós-check (`TOCTOU-REPO-DRIFT`, `rc=1`, `verified=false`) |
| `hazard_scan.py` | `git ls-files --stage` detecta `120000` como link não confiável |

## 4. Escopo Declarado (Arquivos e Símbolos a Tocar)

- `henke/metricas/mutant_hunt.py`
- `henke/cli_check.py`
- `henke/metricas/scan_manifest.py`
- `henke/metricas/assertless_scan.py`
- `henke/metricas/hazard_scan.py`
- `henke/cli_exec.py`
- `henke/audit_ledger.py`
- `henke/metricas/metaconfig_diff.py`
- `henke/rs_custody.py`
- `henke/rs_verify.py`
- `henke/rs_git.py`
- `henke/run_state.py`
- `evals/coverage_ci.py`
- `tests/test_mutant_hunt.py`
- `tests/test_check_aggregation.py`
- `tests/test_scan_manifest.py`
- `tests/test_metric_gates.py`
- `tests/test_coverage_ci.py`
- `tests/test_run_state_security.py`
- `tests/test_m8_dogfooding.py`
- `tests/test_m9a_p0_toctou.py`
- `tests/test_coverage_finalization.py`
- `docs/designs/henke-ciclo-m9a-p0-e-toctou.md`

## 5. Pontes de Contrato

- ponte: `henke/metricas/mutant_hunt.py::run_mutant_hunt -> tests/test_m9a_p0_toctou.py`
- ponte: `henke/cli_check.py::_cmd_check -> tests/test_m9a_p0_toctou.py`
- ponte: `henke/metricas/scan_manifest.py::run_incremental_scan -> tests/test_m9a_p0_toctou.py`
- ponte: `henke/rs_verify.py::derive_run_outcome -> tests/test_m9a_p0_toctou.py`
- ponte: `evals/coverage_ci.py::main -> tests/test_m9a_p0_toctou.py`

## 6. Casos de Borda & Matriz Pre-Mortem de 40 Anos (Estadista)

1. **Isolamento de mutação** (`[MECÂNICO]`): erro ou SIGKILL durante mutação nunca altera bytes do checkout real.
2. **TOCTOU sem falsos positivos** (`[MECÂNICO]`): escrita de estado runtime em `.henke/` ou `__pycache__/` não dispara falso `TOCTOU-REPO-DRIFT`; edição em código/teste dispara sempre.
3. **Dependência e McCabe** (`[MECÂNICO: fence_check.py / ratchet.py]`): zero regressão de McCabe/CRAP; camadas `tests->evals->henke` preservadas.

## 7. Ledger Esperado de Comandos

- `python -m pytest tests/test_m9a_p0_toctou.py -q`
- `python henke/spec_drift.py --spec docs/designs/henke-ciclo-m9a-p0-e-toctou.md --against 60902e4b3f98b2c25920bfd17ade4c45ab99ffc5`
- `python henke/metricas/contract_closure.py --spec docs/designs/henke-ciclo-m9a-p0-e-toctou.md --repo .`
- `henke exec -- python -m pytest tests -q`
- `python evals/coverage_ci.py --repo . --out <dir-externo>`
- `henke check --repo . --spec docs/designs/henke-ciclo-m9a-p0-e-toctou.md --expected-hash <spec_sha256> --record-run m9a-20261211-r2 --json`
- `henke run verify .henke/runs/m9a-20261211-r2.json --json`

## 8. O que NÃO será verificado

- Poda de código morto e elevação para 85%/92% (Lote M9B).
- Cutover em `ACTIVE`/`pipx` (somente após M9B + Argos + sandbox).
- Modelo de ameaça da atestação in-process do `mutant_hunt`: garante proteção contra desvios de CLI, ambiente (`PYTHONPATH`/`PYTHON*`), flags (`-Es`/`-I`/`-S`/`-P`), subprocessos, TOCTOU de disco e vetores Python catalogados (`V1`–`V9`, `A1`–`A5`, `W1`–`W3`, `S1`–`S7`, `G2`), mas **não** constitui sandbox de sistema operacional contra um adversário com execução arbitrária C/CPython nativa no mesmo espaço de endereço do processo sob teste (decisão Planejador `OPÇÃO A`, 12/12/2026).

## 9. Aprovação

- Run `m9a-20261211-r2` aberta sobre esta spec com binding aprovado antes de editar código (base `60902e4b3f98b2c25920bfd17ade4c45ab99ffc5`).
- Emenda §4 (`r3`/`r4`) preservada; emenda §8 autorizada pelo Planejador (`OPÇÃO A`, 12/12/2026) com abertura da run `m9a-20261211-r5` sobre o novo hash desta spec antes das correções de código da `r11`.
