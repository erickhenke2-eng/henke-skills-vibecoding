# Design Spec — Ciclo M9B (Poda, Cobertura 85%/92%, Dívidas Stage `mutant_hunt` e Filtro `_msi`)

**Spec-hash binding:** este documento é a spec de referência do `spec_drift.py` e do `contract_closure.py`. Alterá-la após aprovação invalida a aprovação. Base M9A isolada: `0ba9dfa926ad5cfc232d314b4334ed89fd788981`.

## 1. Contexto & Problema

Após a aprovação cega da M9A (`0ba9dfa926ad5cfc232d314b4334ed89fd788981`) e o smoke probe verde do Vetor 2 (TOCTOU) na sandbox (`TOCTOU-REPO-DRIFT` bloqueando edições entre `exec` e `check` e pós-`check` no `verify`), restam para fechar a Wave 9 v5.0.0 antes da bateria Red Team final e cutover:
1. `evals/coverage_ci.py` ainda cobra piso global de `60%` e apenas os `3` pisos iniciais (`>= 85%`); na M9A `r21`, `henke/` fechou em `81,23%` (`18.679/22.995`), abaixo da meta de `>= 85%` global e `>= 92%` nos `8` módulos críticos (`cli_check.py`, `cli_exec.py`, `rs_custody.py`, `audit_ledger.py`, `coverage_ledger.py`, `auto_audit.py`, `auto_gates.py`, `spec_drift.py`).
2. `unittest discover -s tests` no stage isolado do `mutant_hunt` ainda possui `2` dívidas registradas na M9A:
   - `tests/test_gate_five_states.py:81` executa `git rev-parse HEAD` sem `.git` no stage isolado;
   - `tests/test_validator.py:82` invoca subprocesso herdando `-S` (de `_isoboot` `-EsS`) sem acesso a `site-packages`, derrubando `import yaml` (corrigir no teste sem enfraquecer `_isoboot`).
3. Nota não bloqueante `[P2-r21(a)]` da Argos: `henke/metricas/mutant_hunt.py` ainda não filtra `_msi` em `event == 'import'` no guarda in-process (Python 3.12 Windows).

### 1.1 Fora de Escopo (Proibido Tocar)

- Proibido alterar `E:/Repositorios/ACTIVE/henke-skills` (`@ad6180f`), `E:/Repositorios/ISOLATED/henke-m8-20261210` (`@60902e4`), `E:/Repositorios/ISOLATED/henke-m9-20261211` (`@0ba9dfa`) ou `pipx` global (`5.1.0rc1`).
- Proibido baixar `--min-kill-rate 100`, desabilitar `mutant_hunt`, alterar `henke/_isoboot.py`, usar `# pragma: no cover` genérico ou editar módulos de produção fora do §4.
- Proibido editar os `8` módulos críticos fora de: (a) poda verificada de código morto, (b) marcação estrita `# pragma: posix-only` em ramos exclusivamente POSIX, ou (c) bug real exposto pelos testes novos. Cada módulo editado entra no `--auto-diff` com `--min-kill-rate 100` e não pode regredir `ratchet.py`.
- Proibido habilitar `branch=True` no `FLOORS`/`ratchet` nesta rodada (mantém-se statement coverage comparável).

### 1.2 Prioridades de Desempate

Corretude/segurança fail-closed > corte de escopo §4 > menor mudança limpa (Ponytail) > cobertura bilateral dos desvios nos testes novos.

### 1.3 Alvo Objetivo & Critério de Parada

1. `evals/coverage_ci.py`: piso global elevado para **`>= 85%`**, os `3` pisos legados mantidos em **`>= 85%`**, e os **`8` módulos críticos** cobrados em **`>= 92%`** (verificados quando presentes em `repo` ou no relatório, preservando compatibilidade com fixtures sintéticos mínimos); `# pragma: posix-only` reportado explicitamente e `0` novos `# pragma: no cover` genéricos.
2. `evals/coverage_ci.py --repo . --out <dir-externo>` fecha `rc=0` com `henke/` **`>= 85%`** global e todos os **`8` módulos críticos `>= 92%`**.
3. `tests/test_gate_five_states.py` e `tests/test_validator.py` passam tanto na suíte normal quanto sob stage isolado do `mutant_hunt` (sem `.git` e sob `-EsS`), sem enfraquecer `_isoboot`.
4. `henke/metricas/mutant_hunt.py` bloqueia importação de `_msi` em `event == 'import'` (fail-closed `exit 89`, `attestation_complete=False`), comprovado por teste bilateral em `tests/test_m9a_p0_toctou.py`.
5. Suíte completa (`henke exec -- python -m pytest tests -q`), `henke check --spec docs/designs/henke-ciclo-m9b-cobertura-poda.md --expected-hash <sha256> --record-run <run_id> --json` com **11/11 portões verdes/N/A** (incluindo `mutant_hunt` `100%` nos arquivos editados e `0` regressões no `ratchet`) e `henke run verify` em `verified=true` (`rc=0`).

## 2. Decisões Técnicas & Arquitetura

- **Statement coverage + testes bilaterais de desvio:** manter `branch=False` em `evals/coverage_ci.py` e `ratchet.py`, garantindo nos testes novos dos `8` módulos críticos cobertura dos dois lados dos desvios (caminho feliz + erro/recusa/fallback).
- **Prioridade em `tests/`:** elevar cobertura priorizando testes unitários rápidos em `tests/test_m9b_coverage_and_gates.py`; só editar os `8` módulos críticos em caso de código morto verificado, `# pragma: posix-only` ou bug real exposto pelos testes.
- **Compatibilidade de fixtures em `_evaluate_floors`:** `FLOORS` mantém os `3` pisos obrigatórios de `>= 85%` em qualquer projeto; `CRITICAL_FLOORS` cobra `>= 92%` para cada um dos `8` módulos críticos presente em `repo` (ou em `files` quando `repo is None`), garantindo falha `rc=1` se qualquer módulo crítico do `henke-skills` cair abaixo de `92%` sem quebrar fixtures sintéticos mínimos de testes preexistentes.
- **Dívidas stage `mutant_hunt`:** `test_gate_five_states.py:81` passa a inicializar repo Git temporário próprio (sem depender de `.git` no cwd); `test_validator.py` resolve `site-packages` do runtime para o subprocesso filho (ou executa em ambiente sem perder isolamento de `_isoboot`), preservando `henke/_isoboot.py` intacto.
- **Filtro `_msi` (`[P2-r21(a)]`):** interceptar `event == 'import'` no guarda de mutação (`_guard_dispatch` / helper dedicado mantendo McCabe <= teto do `ratchet`) bloqueando módulo `_msi` quando `_protected_files` está ativo.

## 3. Contratos de Tipos, Entrada & Saída

| Superfície | Contrato |
|---|---|
| `evals/coverage_ci.py` | `GLOBAL_FLOOR = 85`, `FLOORS` (`3` módulos `>= 85%`), `CRITICAL_FLOORS` (`8` módulos `>= 92%`), `_evaluate_floors(..., repo=...)` retorna `0` apenas se todos os pisos aplicáveis passarem e `percent >= 85` |
| `henke/metricas/mutant_hunt.py` | `event == 'import'` com `args[0] == '_msi'` aciona violação e `_exit_now(89)` sob guarda ativo |
| `tests/test_gate_five_states.py` | `test_waived_only_run_is_blocked_not_verified` não depende de `.git` no `cwd` |
| `tests/test_validator.py` | `TestValidator` passa sob `unittest discover` mesmo dentro de stage executado por `python -EsS` |

## 4. Escopo Declarado (Arquivos e Símbolos a Tocar)

- `docs/designs/henke-ciclo-m9b-cobertura-poda.md`
- `evals/coverage_ci.py`
- `henke/metricas/mutant_hunt.py`
- `henke/cli_check.py`
- `henke/cli_exec.py`
- `henke/rs_custody.py`
- `henke/audit_ledger.py`
- `henke/metricas/coverage_ledger.py`
- `henke/auto_audit.py`
- `henke/auto_gates.py`
- `henke/spec_drift.py`
- `tests/test_gate_five_states.py`
- `tests/test_validator.py`
- `tests/test_coverage_ci.py`
- `tests/test_m8_dogfooding.py`
- `tests/test_m9a_p0_toctou.py`
- `tests/test_m9b_coverage_and_gates.py`

## 5. Pontes de Contrato

- ponte: `evals/coverage_ci.py::_evaluate_floors -> tests/test_coverage_ci.py`
- ponte: `henke/metricas/mutant_hunt.py::run_mutant_hunt -> tests/test_m9a_p0_toctou.py`
- ponte: `henke/cli_check.py::_cmd_check -> tests/test_m9b_coverage_and_gates.py`
- ponte: `henke/cli_exec.py::append_exec_log_entry -> tests/test_m9b_coverage_and_gates.py`
- ponte: `henke/rs_custody.py::confine_repo_path -> tests/test_m9b_coverage_and_gates.py`
- ponte: `henke/audit_ledger.py::audit_ledger_content -> tests/test_m9b_coverage_and_gates.py`
- ponte: `henke/metricas/coverage_ledger.py::verify_ledger -> tests/test_m9b_coverage_and_gates.py`
- ponte: `henke/auto_audit.py::_audit_driver_changes -> tests/test_m9b_coverage_and_gates.py`
- ponte: `henke/auto_gates.py::_execute_gates_with_rework -> tests/test_m9b_coverage_and_gates.py`
- ponte: `henke/spec_drift.py::parse_declared_scope -> tests/test_m9b_coverage_and_gates.py`

## 6. Casos de Borda & Matriz Pre-Mortem de 40 Anos (Estadista)

1. **Piso de cobertura e fixtures mínimos** (`[MECÂNICO]`): `CRITICAL_FLOORS` exige `>= 92%` para todos os `8` módulos existentes em `repo` sem falsos vermelhos em fixtures sintéticos mínimos de `test_coverage_ci.py`/`test_global_coverage_custody.py`/`test_m8_dogfooding.py`.
2. **Stage sem `.git` e com `-EsS`** (`[MECÂNICO]`): `test_gate_five_states.py` e `test_validator.py` passam em stage isolado sem enfraquecer `henke/_isoboot.py`.
3. **Dependência, McCabe e mutação** (`[MECÂNICO: fence_check.py / ratchet.py / mutant_hunt.py]`): zero regressão de McCabe/CRAP, camadas preservadas e `--min-kill-rate 100` em todo arquivo de produto editado.

## 7. Ledger Esperado de Comandos

- `python -m pytest tests/test_m9b_coverage_and_gates.py tests/test_coverage_ci.py tests/test_gate_five_states.py tests/test_validator.py tests/test_m9a_p0_toctou.py -q`
- `python henke/spec_drift.py --spec docs/designs/henke-ciclo-m9b-cobertura-poda.md --expected-hash <spec_sha256> --against 0ba9dfa926ad5cfc232d314b4334ed89fd788981`
- `python henke/metricas/contract_closure.py --spec docs/designs/henke-ciclo-m9b-cobertura-poda.md --repo .`
- `henke exec -- python -m pytest tests -q`
- `python evals/coverage_ci.py --repo . --out <dir-externo>`
- `henke check --repo . --spec docs/designs/henke-ciclo-m9b-cobertura-poda.md --expected-hash <spec_sha256> --record-run m9b-20261213-r1 --json`
- `henke run verify .henke/runs/m9b-20261213-r1.json --json`

## 8. O que NÃO será verificado

- Bateria Red Team completa dos `8` vetores na sandbox (executada após aprovação cega da Argos sobre a M9B e antes do cutover em `ACTIVE`/`pipx`).
- Cobertura em runtime POSIX real (ramos exclusivamente POSIX marcados estritamente com `# pragma: posix-only` permanecem reportados explicitamente no `coverage.json`).
- Cutover em `ACTIVE`, reinstalação `pipx` e empacotamento `.zip` final (etapa pós-M9B + Red Team).

## 9. Aprovação

- Spec aprovada pelo Planejador (Gemini Neon Alto via Mark em 13/12/2026) antes da inicialização e aprovação da run `m9b-20261213-r1` sobre a base M9A `0ba9dfa926ad5cfc232d314b4334ed89fd788981`.
