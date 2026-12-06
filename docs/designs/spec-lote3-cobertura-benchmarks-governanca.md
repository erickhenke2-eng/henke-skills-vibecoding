# Design Spec — Lote 3: Cobertura com Proveniência Criptográfica, Atestação de Mutação, Custódia de Benchmarks, Isolamento de Testes e Selagem de Governança

**Spec-hash binding:** este documento é a spec de referência do `spec_drift.py` e do `contract_closure.py`. Alterá-la após aprovação invalida a aprovação.

## 1. Contexto & Problema

Após a estabilização das fundações de custódia (Lote 1) e do kernel/CLI/portões (Lote 2), restam na camada de avaliação, cobertura, benchmarks, mutação e suíte de regressão os defeitos confirmados `RC-04` (parte `coverage_ci`/`mutant_hunt`), `RC-09` e `RC-10`:
1. **Atribuição e Finalização de Cobertura (`RC-04` / `QUAL-03`, `QUAL-06`, `collector-only.diff`):** `evals/coverage_ci.py:107` não resolve `canonical = canonical.resolve()` (falhando sob `%TEMP%` `8.3` no Windows); `_observe_execution` (`L58`) indexa apenas `path.resolve()` perdendo proveniência quando tempdirs/aliases são removidos antes do `atexit`; `_save_fragment` (`L70-77, 89-90`) chama `cov.stop()` após `cov._atexit`, conflitando com o guard de trace sob `CTracer`; `make_config` (`L122-128`) omite `include = */henke/*.py` para cópias temporárias.
2. **Atestação de Carga Real em `mutant_hunt.py` (`RC-04`):** `henke/metricas/mutant_hunt.py:385-398` não comprova se o arquivo mutado foi efetivamente carregado pelo subprocesso de teste (ex.: invocação com `-S`/`-Es` ou módulo homônimo), podendo classificar falha não relacionada como kill ou saída `0` sem carga como sobrevivente comum em vez de `load_unverified`.
3. **Falsos-Verdes em `bench_corpus.py` e `bench_wave7.py` (`RC-10`):** `evals/bench_corpus.py:182,188,237,248,301,323,537` devolve inteiro `2` para portões quebrados e aprova `--strict` (`exit 0`, Recall `100%`) mesmo com scanners mortos; `evals/bench_wave7.py:63,72,68-87` ignora `TIMEOUT_RETURNCODE = 124`, faz `os.environ.pop("HENKE_STATE_DIR")` e aprova `manifest_a11y` com `exit_codes = [3, 3]` e `reused = 0`.
4. **Isolamento de Canários/Testes pós-`RC-05`, Alinhamento 8.3 de `state_dir` e Governança (`RC-03` / `RC-05` / `RC-09` / `QUAL-07`, `QUAL-08`, `QUAL-11`):** `tests/test_state_paths.py:36` compara `state_dir(repo)` com `Path(ext)` lexical bruto e falha quando `%TEMP%` usa alias curto `8.3` (`RUNNER~1`) após `state_dir()` passar a retornar `resolve_filesystem_path(ext)` expandido (`spec-lote1-custodia-paths-io.md` §2.2); `evals/canaries_metricas.py` (`M80`), `evals/canaries_wave7.py` (`W7-9a`) e 12 arquivos de teste (`test_event_store.py`, `test_henke_clean.py`, `test_henke_session.py`, `test_isoboot_guard.py`, `test_wave7_integration.py` e os 7 testes legados `test_{agent_bootstrap,auto,cli_pack,deepseek_regressions,gates,residuais_v18,run_state_security}.py` cujas fixtures `TemporaryDirectory` asserem `<tmp_repo>/.henke/...` local pós-`RC-05`) auto-contaminam-se quando `HENKE_STATE_DIR` está definido no ambiente externo; `tests/test_wave7_integration.py:148-165` falha sem `CI=true` por não registrar `ack` isolado; inexiste `.henke/fence.json` para dogfooding de `fence_check.py`; e `docs/audit/coverage_ledger.json` encontra-se desatualizado (`5 STALE-HASH`, `4 UNMAPPED-FILE`, reprovando `verify --min-pct 90`).

### 1.1 Fora de Escopo (Proibido Tocar)

- Proibido editar qualquer módulo de `henke/` pertencente aos Lotes 1 e 2 (a única exceção em `henke/` neste lote é `henke/metricas/mutant_hunt.py`, intocado nos Lotes 1 e 2).
- Proibido absorver os 33 micro-wrappers artificiais de complexidade de `mutant_hunt.py` ou de `coverage_ci.py` da sprint, ou os 2 testes acoplados a helpers privados fatiados (`test_ratchet_metaconfig.py`, `test_ratchet_cli_pipeline.py`).
- Proibido rebaixar `--fail-under=60`, pisos de `85%`, `--min-pct 90` / `--max-out-of-scope-pct 20.0`, `--min-kill-rate 80`, contagem de canários (`>= 92` em `canaries_metricas`, `>= 15` em `canaries_wave7`, `5` em `canaries`), ou adicionar skips injustificados.
- Proibido editar `.github/workflows/ci.yml` ou implementar a proposta do Marco 5 (`perf_verify.py`).

### 1.2 Prioridades de Desempate

1. Veracidade de vereditos dos portões/benchmarks (eliminar falsos-verdes antes de qualquer otimização) > 2. Isolamento hermético de estado em testes e canários > 3. Preservação integral de thresholds e asserções > 4. Menor diff coeso sem fatiamento artificial.

### 1.3 Alvo Objetivo & Critério de Parada

- Fatias internas 100% disjuntas e exaustivas entre autores (`qualidade` com 37 arquivos incluindo esta spec + `perf` com 5 arquivos = 42 arquivos de `## 4`, interseção vazia).
- Suíte completa `python -m unittest discover -s tests -p "test_*.py"` retorna `exit 0` em Windows Python `3.10`, `3.11` e `3.12` tanto em `%TEMP%` longo quanto sob alias curto `8.3` e sob `HENKE_STATE_DIR` externo **sem** `CI=true` (e com `0` arquivos vazados em `%APPDATA%\henke` quando `HENKE_SECRET_DIR`/`APPDATA` estão isolados).
- `python evals/coverage_ci.py --repo . --out <ext_cov>` retorna `exit 0` com cobertura global de `henke/` `>= 60%` e pisos `>= 85%` verificados por SHA-256.
- `python evals/canaries.py`, `python evals/canaries_metricas.py`, `python evals/canaries_wave7.py`, `python evals/bench_corpus.py --suite-dir . --strict` e `python evals/bench_wave7.py --strict` retornam todos `exit 0`.
- `python henke/metricas/fence_check.py .henke/fence.json <edges.json>` e `python henke/metricas/coverage_ledger.py verify docs/audit/coverage_ledger.json --min-pct 90` retornam `exit 0`.

## 2. Decisões Técnicas & Arquitetura

1. **Fatia A (`qualidade` — 37 arquivos, incluindo `docs/designs/spec-lote3-cobertura-benchmarks-governanca.md`):**
   - Em `tests/test_state_paths.py:32-36` (**vínculo normativo explícito: `RC-03` / `spec-lote1-custodia-paths-io.md` §2.2, `AGENTS.md` §2 e `PROTOCOLO.md` §5**): alinhar `TestStateDir.test_absolute_override_redirects` (`L36`) para comparar `state_dir(repo)` com `resolve_filesystem_path(ext)` (em vez de `Path(ext)` lexical bruto que diverge sob `%TEMP%` curto `8.3` `RUNNER~1`) e adicionar teste explícito de alias curto `8.3` em `HENKE_STATE_DIR` (par bilateral: override absoluto sob alias `8.3` expande canonicamente => `exit 0`; override relativo/`.henke` => `ValueError`), preservando integralmente todos os 4 métodos existentes de `TestStateDir` sem remover nem enfraquecer nenhuma asserção.
   - Em `evals/coverage_ci.py`: resolver `canonical = canonical.resolve()`, registrar chaves duplas em `observed` (`normcase(abspath)` + `normcase(resolve)`), substituir `_save_fragment` por `_export_fragment` no `atexit` sem `cov.stop()` (após `atexit.unregister(cov._atexit)`), adicionar `include = */henke/*.py` em `make_config`, suportar quarentena determinística de `CodeType` divergente / fragmento SQLite órfão vazio e `henke exec` aninhado via `--henke-cli`.
   - Em `henke/metricas/mutant_hunt.py`: adicionar recibo de carga real por mutante (`execution_evidence` com `loads` verificados por path resolvido e SHA-256) classificando ausência de carga como `load_unverified` (inconclusivo, nunca kill nem sobrevivente silencioso) e guard contra desarme de trace, mantendo o coletor AST coeso de `b2f8f649` sem fatiamento artificial.
   - Em `tests/test_wave7_integration.py`, nos helpers de `test_event_store.py`, `test_henke_clean.py`, `test_henke_session.py` e `test_isoboot_guard.py`, e no `setUp`/`TempRepo` dos 7 testes legados `tests/test_agent_bootstrap.py`, `tests/test_auto.py`, `tests/test_cli_pack.py`, `tests/test_deepseek_regressions.py`, `tests/test_gates.py`, `tests/test_residuais_v18.py` e `tests/test_run_state_security.py` (**vínculo normativo explícito: `RC-05` / `RC-09` [`QUAL-07`], `PROTOCOLO.md` §1/§2/§5 e `AGENTS.md` §2/§3**): isolar `HENKE_STATE_DIR`, `HENKE_SECRET_DIR` e `HENKE_CONFIG_DIR` exclusivamente no escopo do `TemporaryDirectory`/`setUp` de cada teste para que fixtures locais `<tmp_repo>/.henke/...` não herdem o `HENKE_STATE_DIR` externo do processo pai pós-`RC-05` (par bilateral: testes de estado local em repo temporário passam `exit 0` mesmo quando o pai define `HENKE_STATE_DIR` externo; testes explícitos de redirecionamento via `HENKE_STATE_DIR` continuam validando o estado externo) e executar `henke ack --mode ANALISAR` legítimo apontando para `state_dir` temporário nos 2 testes de integração de `check`, preservando 100% das funções de teste e sem remover nem enfraquecer nenhuma asserção existente. Absorver `test_coverage_finalization.py`, `test_global_coverage_custody.py`, `test_mutant_hunt.py`, as regressões de `test_wave9_core.py` (`test_coverage_ci.py` atualizado para alias `8.3` e proveniência pós-remoção) e as 15 suítes comportamentais limpas validadas em `b2f8f649`.
   - Atualizar `docs/audit/coverage_ledger.json` com indexação SHA-256 fresca das unidades elegíveis pós-Lotes 1–3, auditoria real `>= 90%`, `critic_passes` independentes e `assumptions[]` documentadas.
2. **Fatia B (`perf` — 5 arquivos: `.henke/fence.json`, `evals/bench_corpus.py`, `evals/bench_wave7.py`, `evals/canaries_metricas.py`, `evals/canaries_wave7.py`):**
   - Criar `.henke/fence.json` declarando `{"layers": ["tests", "evals", "henke"], "modules": {"tests": "tests", "evals": "evals", "henke": "henke"}}` (`PROTOCOLO.md` §10).
   - Em `evals/bench_corpus.py`: converter uniformemente qualquer `code not in (0, 1)` para `f"ERROR:{code}"` nos 23 defeitos e nos 4 controles, contabilizar erros de controles em `bad` sob `--strict`, sanitizar `env` e impor `timeout` em `sh()`.
   - Em `evals/bench_wave7.py`: incluir `TIMEOUT_RETURNCODE = 124` e qualquer `exit_code not in (0, 3)` em `gate_errors`, remover `os.environ.pop("HENKE_STATE_DIR")`, exercitar `bench_manifest` sobre fixture temporária com arquivo UI real exigindo `exit_codes == [0, 0]` e `reused > 0` em `--strict`, passar `-Es` em `GateSpec` e adicionar warm-up descartado + rotação de ordem.
   - Em `evals/canaries_metricas.py` (`M80`) e `evals/canaries_wave7.py` (`W7-9a`): isolar `HENKE_STATE_DIR`/`HENKE_SECRET_DIR` nos diretórios temporários de cada canário (`PROTOCOLO.md` §5/§10) e adicionar canários bilaterais provando que `bench_corpus --strict` reprova `exit 2` e `bench_wave7 --strict` reprova timeout `124` / `reused == 0`.

## 3. Contratos de Tipos, Entrada & Saída

- `evals.coverage_ci._export_fragment(cov, observed) -> None`, `evals.coverage_ci.attributable_source(path: Path, canonical: Path, source_hash: str | None) -> tuple[Path | None, str]` e `evals.coverage_ci.combine(repo: Path, out: Path) -> dict`.
- `henke.metricas.mutant_hunt.run_mutant_hunt(...) -> dict` incluindo `original_sha256`, `execution_evidence` e `status == "load_unverified"` quando `loads` estiver vazio.
- Vínculo normativo e bilateralidade (`M1-04`, `M1-05`, `M1-06`, `M1-09`): `PROTOCOLO.md` §1, §2, §4, §6, §10 e `AGENTS.md` §1, §2, §4; `.henke/fence.json` aumenta estritamente o rigor; zero remoção de asserção; pares bilaterais completos em todos os portões e benchmarks tocados.

## 4. Escopo Declarado (Arquivos e Símbolos a Tocar)

- `.henke/fence.json`
- `docs/audit/coverage_ledger.json`
- `docs/designs/spec-lote3-cobertura-benchmarks-governanca.md`
- `evals/bench_corpus.py`
- `evals/bench_wave7.py`
- `evals/canaries_metricas.py`
- `evals/canaries_wave7.py`
- `evals/coverage_ci.py`
- `henke/metricas/mutant_hunt.py`
- `tests/test_agent_bootstrap.py`
- `tests/test_auto.py`
- `tests/test_cli_pack.py`
- `tests/test_coverage_ci.py`
- `tests/test_coverage_finalization.py`
- `tests/test_deepseek_regressions.py`
- `tests/test_event_store.py`
- `tests/test_gates.py`
- `tests/test_global_coverage_custody.py`
- `tests/test_henke_clean.py`
- `tests/test_henke_session.py`
- `tests/test_isoboot_guard.py`
- `tests/test_mutant_hunt.py`
- `tests/test_ratchet_auto_driver.py`
- `tests/test_ratchet_auto_kernel.py`
- `tests/test_ratchet_auto_policy.py`
- `tests/test_ratchet_bench_corpus.py`
- `tests/test_ratchet_cache_refactors.py`
- `tests/test_ratchet_cli_base.py`
- `tests/test_ratchet_cli_exec_proc.py`
- `tests/test_ratchet_cli_runs.py`
- `tests/test_ratchet_detect.py`
- `tests/test_ratchet_henke_report.py`
- `tests/test_ratchet_install_hook.py`
- `tests/test_ratchet_process_refactors.py`
- `tests/test_ratchet_refactors.py`
- `tests/test_ratchet_report_generator.py`
- `tests/test_ratchet_watch.py`
- `tests/test_residuais_v18.py`
- `tests/test_run_state_security.py`
- `tests/test_state_paths.py`
- `tests/test_wave7_integration.py`
- `tests/test_wave9_core.py`

## 5. Pontes de Contrato

- ponte: `evals/coverage_ci.py::_export_fragment -> tests/test_coverage_finalization.py`
- ponte: `evals/coverage_ci.py::attributable_source -> tests/test_coverage_ci.py`
- ponte: `henke/metricas/mutant_hunt.py::run_mutant_hunt -> tests/test_mutant_hunt.py`
- ponte: `evals/bench_corpus.py::main -> tests/test_ratchet_bench_corpus.py`

## 6. Casos de Borda & Matriz Pre-Mortem de 40 Anos (Estadista)

1. **Queda de Energia / Crash Parcial** (`[MECÂNICO]`): `_export_fragment` persiste `.sources.json` de forma determinística no shutdown sem chamar `cov.stop()`, e `combine()` recusa fragmentos truncados ou sem `.sources.json` correspondente.
2. **Escala 100x / Efeito Tornado** (`[MECÂNICO]`): `coverage_ci.py`, `bench_corpus.py` e `mutant_hunt.py` operam com timeouts explícitos por subprocesso sob `ChildSupervisor` e limpeza determinística de hooks `.pth` em `finally`.
3. **Direção de Dependência (3 Gavetas)** (`[MECÂNICO: fence_check.py]`): `.henke/fence.json` impõe mecanicamente `tests -> evals -> henke` (`rank`: `tests=0`, `evals=1`, `henke=2`), bloqueando qualquer importação reversa de `henke/` para `evals/` ou `tests/`.
4. **Evolução & Migração de Estado** (`[MECÂNICO]`): `docs/audit/coverage_ledger.json` é regerado e verificado via `coverage_ledger.py verify --min-pct 90` sobre os hashes finais dos arquivos elegíveis.
5. **Fronteira de Falsificabilidade** (`[MECÂNICO: canários bilaterais]`): `test_coverage_finalization.py`, `test_global_coverage_custody.py`, `test_mutant_hunt.py`, `canaries_metricas.py` e `canaries_wave7.py` validam tanto a aprovação dos fluxos íntegros quanto a reprovação de fragmentos forjados, mutantes não carregados, scanners com `exit 2` e benchmarks sem reuso.

## 7. Ledger Esperado de Comandos

- `python henke/spec_drift.py --spec docs/designs/spec-lote3-cobertura-benchmarks-governanca.md --expected-hash <sha256> --against <LOTE2_HEAD>`
- `python henke/metricas/contract_closure.py --spec docs/designs/spec-lote3-cobertura-benchmarks-governanca.md --repo . --require-touched`
- `python henke/metricas/metaconfig_diff.py --repo . --against <LOTE2_HEAD> --spec docs/designs/spec-lote3-cobertura-benchmarks-governanca.md`
- `python henke/repo_signals.py edges --root . > $TEMP/fenix-edges.json`
- `python henke/metricas/fence_check.py .henke/fence.json $TEMP/fenix-edges.json`
- `python henke/metricas/coverage_ledger.py verify docs/audit/coverage_ledger.json --min-pct 90`
- `python evals/canaries.py`
- `python evals/canaries_metricas.py`
- `python evals/canaries_wave7.py`
- `python evals/bench_corpus.py --suite-dir . --strict`
- `python evals/bench_wave7.py --strict`
- `python evals/coverage_ci.py --repo . --out $TEMP/fenix-cov`

## 8. O que NÃO será verificado

- Execução física da matriz completa `evals/coverage_ci.py` em kernel Linux nativo no host local (ausência de distribuição WSL2/Docker instalada localmente).
- Mutação exaustiva sobre 100% das linhas históricas não tocadas pelo diff dos Lotes 1–3 (`mutant_hunt --diff` foca cirurgicamente nas linhas alteradas da recuperação).
