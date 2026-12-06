# Design Spec — Fechamento Pós-CI Remoto do PR #14 (`RC-CI-01` & `RC-POSIX-01`)

**Spec-hash binding:** este documento é a spec de referência do `spec_drift.py` e do `contract_closure.py`. Alterá-la após aprovação invalida a aprovação.

## 1. Contexto & Problema

A execução física da matriz remota do Draft PR #14 no GitHub Actions (`run 47674842207` sobre `6b278236f2a090dbee3f4d160c596322cd274f29` e `run 47686035329` sobre `36f9d2c1c9839f6c5110fd4d8d623c08ce3ce1dc`, mantendo intocado o `.github/workflows/ci.yml` original do PR #13) comprovou `success` no job `packaging` e isolou os dois pontos exatos necessários para `1050/1050` testes verdes nas 6 células Linux e Windows preservando 100% das invariantes Wave 9:

1. **`RC-CI-01` (`henke/metricas/mutant_hunt.py:596-607`):** quando o processo pai opera sob `COVERAGE_PROCESS_START` / `COV_CORE_*` + hook `.pth` (`coverage.process_startup()` ou `pytest-cov` em `site-packages`), `_run_attested_test` propagava essas variáveis ao sandbox efêmero `bootstrap.py`, iniciando `coverage` dentro do filho e disparando `cov._atexit` -> `cov.stop()` -> `sys.settrace(None)` (`exit 89`, `baseline_unverified`). Já `_BOOTSTRAP_TEMPLATE` **deve permanecer idêntico ao certificado em `6b278236`** para manter o `guard` ativo inclusive em finalizadores `atexit` registrados pelo código de teste (`tests/test_coverage_finalization.py:163`).
2. **`RC-POSIX-01` (`tests/test_fenix_lote2_kernel.py:483-490`):** `test_inprocess_cli_runs_and_audit_ledger_contracts` fixou literais já convertidos por `ntpath.normcase` (`"c:\\py\\python.exe"`, `"c:\\repo"`), falhando em `ubuntu-latest` onde `audit_ledger._record_canon_key` (`henke/audit_ledger.py:497-503`) usa corretamente `os.path.normcase(...)` (identidade em POSIX case-sensitive).

### 1.1 Fora de Escopo (Proibido Tocar)

- Proibido editar `.github/workflows/ci.yml`, `_BOOTSTRAP_TEMPLATE` de `mutant_hunt.py`, ou qualquer arquivo fora dos 5 caminhos declarados em `## 4. Escopo Declarado`.
- Proibido enfraquecer o audit hook anti-introspecção/anti-substituição de `mutant_hunt.py` (inclusive durante `atexit` de programas de teste) ou reduzir qualquer threshold (`--min-kill-rate 80`, `--min-pct 90`, canários).

### 1.2 Prioridades de Desempate

1. Preservação integral de `_BOOTSTRAP_TEMPLATE` e da guarda ativa em `atexit` (`tests/test_coverage_finalization.py:163`) > 2. Isolamento determinístico de `COVERAGE_*` e `COV_CORE_*` no sandbox filho + paridade Windows/POSIX > 3. Diff mínimo restrito a 5 arquivos.

### 1.3 Alvo Objetivo & Critério de Parada

- `henke/metricas/mutant_hunt.py` mantém `_BOOTSTRAP_TEMPLATE` byte a byte idêntico a `6b278236` e filtra `COVERAGE_*` / `COV_CORE_*` via `_attested_child_env`, aprovando simultaneamente `tests.test_coverage_finalization` e `tests.test_mutant_hunt` sob `zz_henke_subprocess_cov.pth` + `COVERAGE_PROCESS_START`.
- `tests/test_fenix_lote2_kernel.py` passa integralmente sob semântica Windows (`ntpath.normcase`) e POSIX (`posixpath.normcase`).
- Portões `spec_drift.py`, `contract_closure.py --require-touched` e `coverage_ledger.py verify --min-pct 90` retornam `exit 0`.

## 2. Decisões Técnicas & Arquitetura

1. **Isolamento de Ambiente em `henke/metricas/mutant_hunt.py` (`PROTOCOLO.md` §1/§4/§10, `AGENTS.md` §1/§4):**
   - Implementar `_attested_child_env(cwd: Path) -> dict` filtrando chaves iniciadas por `COVERAGE_` ou `COV_CORE_` (case-insensitive) do dicionário retornado por `_git_env(cwd)` em `_run_attested_test`, mantendo `mutant_hunt.py` pai 100% instrumentado pela cobertura, evitando poluir `.coverage` com mutantes sintéticos e preservando `_BOOTSTRAP_TEMPLATE` 100% intocado (`guard` ativo em mid-test e em `atexit`).
2. **Paridade Windows + POSIX em `tests/test_fenix_lote2_kernel.py:483-490` (`PROTOCOLO.md` §6):**
   - Substituir os literais Windows hardcoded por `os.path.normcase("C:\\Py\\python.exe")` e `os.path.normcase("C:\\Repo")` e adicionar sub-asserção explícita sob `mock.patch("henke.audit_ledger.os.path.normcase", posixpath.normcase)`.
3. **Testes Bilaterais em `tests/test_mutant_hunt.py` e Re-selagem de `docs/audit/coverage_ledger.json`:**
   - Provar bilateralmente que sob `venv` com `zz_henke_subprocess_cov.pth` + `COVERAGE_PROCESS_START` + `COV_CORE_SOURCE` ativos, `run_mutant_hunt` retorna `baseline_exit == 0, status == "ok", killed == 1`, enquanto tanto `atexit.register(sys.settrace, None)` quanto `sys.settrace(None)` mid-test continuam bloqueados com `89` (`baseline_unverified` / `load_unverified`).
   - Atualizar o hash SHA-256 e contagem de linhas de `henke/metricas/mutant_hunt.py` em `docs/audit/coverage_ledger.json`.

## 3. Contratos de Tipos, Entrada & Saída

- `henke.metricas.mutant_hunt._attested_child_env(cwd: Path) -> dict`: retorna cópia higienizada de `_git_env(cwd)` sem chaves `COVERAGE_*` nem `COV_CORE_*`.
- `henke.metricas.mutant_hunt.run_mutant_hunt(...) -> dict`: contrato externo e `_BOOTSTRAP_TEMPLATE` inalterados face a `6b278236`.

## 4. Escopo Declarado

- `docs/audit/coverage_ledger.json`
- `docs/designs/spec-pos-ci-remoto-pr14.md`
- `henke/metricas/mutant_hunt.py`
- `tests/test_fenix_lote2_kernel.py`
- `tests/test_mutant_hunt.py`

## 5. Pontes de Contrato

- ponte: `henke/metricas/mutant_hunt.py::_attested_child_env -> tests/test_mutant_hunt.py`
- ponte: `henke/metricas/mutant_hunt.py::run_mutant_hunt -> tests/test_mutant_hunt.py`
- ponte: `henke/audit_ledger.py::_record_canon_key -> tests/test_fenix_lote2_kernel.py`

## 6. Casos de Borda & Matriz Pre-Mortem de 40 Anos (Estadista)

1. **Encerramento Abrupto & Finalizadores `atexit`** (`[MECÂNICO]`): `_BOOTSTRAP_TEMPLATE` intocado mantém `guard` ativo até o fim do processo (`atexit.register(sys.settrace, None)` -> `89` / `baseline_unverified`).
2. **Escala / Poluição de Cobertura** (`[MECÂNICO]`): `_attested_child_env` impede criação de fragmentos `.coverage.*` espúrios nos subprocessos de mutantes.
3. **Direção de Dependência (3 Gavetas)** (`[MECÂNICO: fence_check.py]`): `SCC = 0` preservado.
4. **Portabilidade de Sistema de Arquivos** (`[MECÂNICO]`): `test_fenix_lote2_kernel.py` valida `os.path.normcase` nativo e `posixpath.normcase`.
5. **Fronteira de Falsificabilidade** (`[MECÂNICO: testes bilaterais]`): `test_coverage_finalization.py` e `test_mutant_hunt.py` validam conjuntamente os casos positivo e negativo sob `COVERAGE_PROCESS_START` + `.pth`.

## 7. Ledger Esperado de Comandos

- `python henke/spec_drift.py --spec docs/designs/spec-pos-ci-remoto-pr14.md --expected-hash <sha256> --against 6b278236f2a090dbee3f4d160c596322cd274f29`
- `python henke/metricas/contract_closure.py --spec docs/designs/spec-pos-ci-remoto-pr14.md --repo . --against 6b278236f2a090dbee3f4d160c596322cd274f29 --require-touched`
- `python henke/metricas/coverage_ledger.py verify docs/audit/coverage_ledger.json --min-pct 90`
- `python -m coverage run -m unittest tests.test_coverage_finalization tests.test_mutant_hunt`

## 8. O que NÃO será verificado

- Re-execução remota no GitHub Actions antes do push fast-forward pelo coordenador após revisão enxuta `@goldfish`.
