# Design Spec — Fechamento Pós-CI Remoto do PR #14 (`RC-CI-01` & `RC-POSIX-01`)

**Spec-hash binding:** este documento é a spec de referência do `spec_drift.py` e do `contract_closure.py`. Alterá-la após aprovação invalida a aprovação.

## 1. Contexto & Problema

A execução física da matriz remota do Draft PR #14 no GitHub Actions (`run 47674842207` sobre `6b278236f2a090dbee3f4d160c596322cd274f29`, mantendo intocado o `.github/workflows/ci.yml` original do PR #13) comprovou `success` integral no job `packaging` (`ubuntu-latest`, Python `3.11`) e aprovação de `100%` do código de produção nos testes POSIX/Linux e Windows, isolando exatamente dois pontos residuais no passo 8 (`unittest discover` sob `COVERAGE_PROCESS_START`):

1. **`RC-CI-01` (`henke/metricas/mutant_hunt.py:316-399, 596-607`):** quando o processo pai opera sob `COVERAGE_PROCESS_START` + hook `.pth` (`coverage.process_startup()`, `pytest-cov` ou equivalente em `site-packages`), `_run_attested_test` propaga `COVERAGE_*` ao sandbox efêmero `bootstrap.py` e, no encerramento normal do interpretador filho após a emissão do recibo `complete` e zeramento da chave `key`, callbacks `atexit` de terceiros (`cov._atexit` -> `cov.stop()` -> `sys.settrace(None)`) acionam o audit hook `guard` com `os._exit(89)` (`baseline_unverified`).
2. **`RC-POSIX-01` (`tests/test_fenix_lote2_kernel.py:483-490`):** `test_inprocess_cli_runs_and_audit_ledger_contracts` fixou literais já convertidos por `ntpath.normcase` (`"c:\\py\\python.exe"`, `"c:\\repo"`), falhando em `ubuntu-latest` onde `audit_ledger._record_canon_key` (`henke/audit_ledger.py:497-503`) usa corretamente `os.path.normcase(...)` (identidade em sistemas de arquivos POSIX case-sensitive).

### 1.1 Fora de Escopo (Proibido Tocar)

- Proibido editar `.github/workflows/ci.yml` ou qualquer arquivo fora dos 5 caminhos declarados em `## 4. Escopo Declarado`.
- Proibido enfraquecer o audit hook anti-introspecção/anti-substituição de `mutant_hunt.py` durante a execução do código de teste (enquanto `key` estiver viva) ou reduzir qualquer threshold (`--min-kill-rate 80`, `--min-pct 90`, canários).

### 1.2 Prioridades de Desempate

1. Preservação absoluta da integridade do recibo atestado (`exit 89` durante toda a vida útil de `key`) > 2. Portabilidade determinística Windows + Linux/POSIX sob `COVERAGE_PROCESS_START` e `.pth` > 3. Diff mínimo coeso restrito a 5 arquivos.

### 1.3 Alvo Objetivo & Critério de Parada

- `henke/metricas/mutant_hunt.py` opera com `baseline_exit == 0` e mata mutantes reais mesmo quando o processo pai possui `COVERAGE_PROCESS_START` e `.pth` com `coverage.process_startup()` / `atexit` `sys.settrace(None)` ativos, mantendo `exit 89` (`baseline_unverified` / `load_unverified`) para qualquer tentativa de `sys.settrace(None)` ou introspecção durante o código de teste.
- `tests/test_fenix_lote2_kernel.py` passa integralmente sob semântica Windows (`ntpath.normcase`) e POSIX (`posixpath.normcase`).
- Portões `spec_drift.py`, `contract_closure.py --require-touched`, `metaconfig_diff.py`, `coverage_ledger.py verify --min-pct 90` e `mutant_hunt.py --diff` (`>= 80%`) aprovados em Python `3.10`, `3.11` e `3.12`.

## 2. Decisões Técnicas & Arquitetura

1. **Defesa em Duas Camadas em `henke/metricas/mutant_hunt.py` (`PROTOCOLO.md` §1/§4/§10, `AGENTS.md` §1/§4):**
   - **Camada 1 (`_attested_child_env` em `_run_attested_test`):** filtrar variáveis com prefixo `COVERAGE_` do dicionário retornado por `_git_env(cwd)` antes de invocar o sandbox efêmero de mutantes, mantendo o processo pai `mutant_hunt.py` 100% instrumentado pela cobertura e evitando poluir `.coverage` com mutantes sintéticos.
   - **Camada 2 (`sealed` lock em `_BOOTSTRAP_TEMPLATE`):** alocar `sealed = _thread.allocate_lock(); sealed.acquire()` dentro de `_start_attestor` (passado unicamente a `_install_guard` e `_worker`, fora de `f_locals` de `_run` e inacessível ao frame do código de teste). Em `_worker`, somente após gravar o recibo final `complete`, zerar `key = b''` e fechar `os.close(fd)` (`item_id == complete_id`), liberar `sealed.release()` antes de `put(item_id)`. Em `guard`, avaliar `is_sealed()` antes de disparar `exit_now(89)` ou enfileirar frames, preservando `100%` do bloqueio `exit 89` durante toda a vida útil de `key` (inclusive em `violation`, que jamais libera `sealed`) e impedindo falso `exit 89` por `atexit` de terceiros no encerramento do interpretador.
2. **Paridade Windows + POSIX em `tests/test_fenix_lote2_kernel.py:483-490` (`PROTOCOLO.md` §6):**
   - Substituir os literais Windows hardcoded por `os.path.normcase("C:\\Py\\python.exe")` e `os.path.normcase("C:\\Repo")` e adicionar sub-asserção explícita sob `mock.patch("henke.audit_ledger.os.path.normcase", posixpath.normcase)` provando a preservação de caixa em POSIX localmente.
3. **Testes Bilaterais em `tests/test_mutant_hunt.py` e Re-selagem de `docs/audit/coverage_ledger.json`:**
   - Adicionar testes bilaterais exercitando `_attested_child_env` e `run_mutant_hunt` em `venv` isolado com `zz_henke_subprocess_cov.pth` + `COVERAGE_PROCESS_START` + `atexit` `sys.settrace(None)` (caso positivo `status == "ok"`, `killed == 1`; caso negativo `sys.settrace(None)` durante o teste -> `89` / `baseline_unverified` / `load_unverified`).
   - Atualizar o hash SHA-256 e contagem de linhas de `henke/metricas/mutant_hunt.py` em `docs/audit/coverage_ledger.json`.

## 3. Contratos de Tipos, Entrada & Saída

- `henke.metricas.mutant_hunt._attested_child_env(cwd: Path) -> dict`: retorna cópia higienizada de `_git_env(cwd)` sem chaves `COVERAGE_*`.
- `henke.metricas.mutant_hunt.run_mutant_hunt(...) -> dict`: contrato externo inalterado; `baseline_exit == 0` sob `COVERAGE_PROCESS_START`/`.pth` `atexit`, `89` quando código de teste viola `forbidden` enquanto `sealed.locked()` é verdadeiro.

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

1. **Queda de Energia / Encerramento Abrupto** (`[MECÂNICO]`): `os._exit(1)` antes de `complete` nunca grava `{"kind":"complete"}` e mantém o mutante `load_unverified`; `violation` fecha `fd` sem liberar `sealed` e encerra imediatamente com `os._exit(89)`.
2. **Escala / Poluição de Cobertura** (`[MECÂNICO]`): `_attested_child_env` impede que dezenas de subprocessos de mutantes criem fragmentos SQLite espúrios em `.coverage.*`.
3. **Direção de Dependência (3 Gavetas)** (`[MECÂNICO: fence_check.py]`): `henke/metricas/mutant_hunt.py` usa apenas stdlib e `henke.state_paths`/`henke.process_runner`, mantendo `SCC = 0`.
4. **Portabilidade de Sistema de Arquivos** (`[MECÂNICO]`): `test_fenix_lote2_kernel.py` valida explicitamente tanto `os.path.normcase` nativo quanto `posixpath.normcase`.
5. **Fronteira de Falsificabilidade** (`[MECÂNICO: testes bilaterais]`): `test_mutant_hunt.py` prova simultaneamente que `atexit` pós-`complete` não causa falso `89` e que `sys.settrace(None)` durante o teste continua bloqueado com `89`.

## 7. Ledger Esperado de Comandos

- `python henke/spec_drift.py --spec docs/designs/spec-pos-ci-remoto-pr14.md --expected-hash <sha256> --against 6b278236f2a090dbee3f4d160c596322cd274f29`
- `python henke/metricas/contract_closure.py --spec docs/designs/spec-pos-ci-remoto-pr14.md --repo . --against 6b278236f2a090dbee3f4d160c596322cd274f29 --require-touched`
- `python henke/metricas/metaconfig_diff.py --repo . --against 6b278236f2a090dbee3f4d160c596322cd274f29 --spec docs/designs/spec-pos-ci-remoto-pr14.md`
- `python henke/metricas/coverage_ledger.py verify docs/audit/coverage_ledger.json --min-pct 90`
- `python henke/metricas/mutant_hunt.py --target henke/metricas/mutant_hunt.py --diff --min-kill-rate 80 --test-cmd "<python> -m unittest tests.test_mutant_hunt"`

## 8. O que NÃO será verificado

- Re-execução remota no GitHub Actions antes do push fast-forward pelo coordenador após revisão independente `@goldfish`.
