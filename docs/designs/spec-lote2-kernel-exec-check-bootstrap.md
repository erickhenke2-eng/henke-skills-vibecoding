# Design Spec — Lote 2: Kernel Acíclico, Registro Único de Portões, Semântica Anti-Stale-Pass do Ledger, Supervisão `ChildSupervisor` e Seleção Proporcional de 61 Skills

**Spec-hash binding:** este documento é a spec de referência do `spec_drift.py` e do `contract_closure.py`. Alterá-la após aprovação invalida a aprovação.

## 1. Contexto & Problema

Sobre as fundações entregues pelo Lote 1 (`henke/__init__.py`, `winpath`, `state_paths`, `rs_io`, `rs_git` e `rs_custody`), permanecem na camada de Kernel, CLI, Portões e Roteador da baseline `b2f8f649` os defeitos confirmados `RC-01` (parte `cli_check`), `RC-02` (parte `metaconfig_diff`), `RC-03` (parte `cli_check`/`cli_exec`/`gate_pipeline`), `RC-04` (parte `cli_exec`), `RC-05` (parte `henke_cli`/`cli_exec`/`audit_ledger`/`agent_bootstrap`/`henke_router`), `RC-06` (parte `ChildSupervisor`), `RC-07` e `RC-08`, além do delta funcional limpo de seleção proporcional das 61 skills (`ui-routing-20261202`):
1. **Ciclo Estático (`SCC = 1`) e Registros Divergentes:** `agent_bootstrap.py <-> henke_gate.py <-> spec_drift.py` formam ciclo de importação; 5 listas distintas de portões divergem entre `cli_kernel`, `henke_gates`, `henke_router` e `cli_check` (deixando `tornado_scan.py` órfão).
2. **Deadlock em `ANALISAR` e Semântica de Histórico em `LEDGER.json` (`RC-05` + `VETO-01`):** `henke_cli.py:198` rejeita `--ledger`/`--exec-log` externos sem `HENKE_STATE_DIR`; `cli_exec.py:347,553` não grava âncora externa; `audit_ledger.py:643-650` recusa qualquer `exec_log` fora de `<repo>/.henke/`; `cli_exec.py:545` faz append infinito em `LEDGER.json` (mantendo falhas já corrigidas para sempre), mas simplesmente omitir `exit != 0` abriria brecha de *stale-pass* (`pass -> break -> fail` continuaria aprovando `exit 0`); `agent_bootstrap.py:363-402` grava `session_ack.json` e `.git/info/exclude` dentro do repo em `ANALISAR` e `ci_bypass_active()` aceita `CI=true` cru; `audit_ledger.py:442,477` rejeita `python.exe <test.py>` e duplica `cmd + args`.
3. **Caminhos `8.3`/Links, `gate_pipeline` e `metaconfig_diff` Py 3.10 (`RC-02`, `RC-03`, `RC-04`):** `cli_check.py:346-353,438-446` e `cli_exec.py:48-77` falham sob `%TEMP%` `8.3` ou aceitam hardlinks externos; `gate_pipeline.py:99,140` não repassa `--coverage` opcional e grava hardcoded em `repo / ".henke" / "evidence" / "pipeline"` violando `ANALISAR`; `cli_exec.py:196` precisa validar `HENKE_COVERAGE_CONFIG` de forma determinística sem reabrir `COVERAGE_*`/`PYTEST_*`; `metaconfig_diff.py:318-344,422-424` falha em junções NTFS no Py 3.10/3.11 e em comentários TOML no Py 3.10.
4. **Agregação `ALL-GATES-N/A`, Cache, Scan Incremental e Supervisão (`RC-06`, `RC-07`):** `cli_check.py:88-99,825,855-951,1013` reconstrói `ImportGraph` 3x, relê todos os arquivos 2x em `_format_manifest_output`, cacheia `exit >= 2`/`124`/`125` (`cli_check._cmd_gate` consome a fachada Wave 6 `process_runner.run_process` sem traduzir `res.timed_out` para `TIMEOUT_RETURNCODE = 124`), colapsa `exit 2` em `1` e carece da guarda `ALL-GATES-N/A` sobre a bateria completa; `scan_manifest.py:239,513,623` ignora `.henke/scan-excludes`, invalida o repo inteiro por qualquer `dynamic_import` e devolve `exit 2` para `ENV-COMMITTED` com `0` fontes; `repo_signals.py:316` omite `spec_from_file_location`; `gate_cache.py:403-428,697-721` ignora hooks/config/`.tip` e falha no LRU `"entries"`; 3 módulos legados ainda usam `taskkill` em vez de `ChildSupervisor`, e `process_supervisor.py:504` oculta `capture_incomplete` em timeout.
5. **Roteador, Auto, Empacotamento e 61 Skills (`RC-08` + `F-SHERLOCK-04`):** leet-folding global mata regexes `90%`/`2/3`/`n+1`/`p99`/`mp4` e inverte `"audita delete"` para `EXECUTAR`; `auto_audit.py:276` omite `manual=True` no rework; `henke_auto.py` e `cli_runs.py` usam `repo / ".henke"` hardcoded; `validate_skills.py` executa `sys.exit` no import e falha sob `--target`; `install_skills.py` omite novos módulos e UTF-8 pós-`-Es`; `cli_ops._cmd_audit_copy` sai `0` sem manifesto; `ui_craft_scan`/`coverage_ledger`/`cli_banca`/`henke_report` rodam `git` sem `sanitized_child_env`; `henke_router.load_catalog` sem cache leva `276s` em `test_router_corpus`.

### 1.1 Fora de Escopo (Proibido Tocar)

- Proibido tocar em qualquer arquivo do Lote 1 (`henke/__init__.py`, `_isoboot.py`, `winpath.py`, `state_paths.py`, `run_state.py`, `rs_*`, `auto_custody.py`, `henke_session.py`, `event_store.py`), em `henke/skills_manifest.py` (já íntegro com 61 skills em `b2f8f649`), em `henke/gate_parallel.py` (preservado intacto conforme contrato de fronteira §2.3), ou em arquivos do Lote 3 (`evals/coverage_ci.py`, `evals/bench_*`, `evals/canaries*`, `henke/metricas/mutant_hunt.py`, `.henke/fence.json`, `docs/audit/coverage_ledger.json`).
- Proibido alterar a fórmula de complexidade ciclomática, CRAP ou churn em `henke/repo_signals.py`, ou fatiar scanners em micro-funções artificiais.
- Proibido editar `.github/workflows/ci.yml` (isolado em `M1_DOSSIE_METACONFIG_CI.md`).

### 1.2 Prioridades de Desempate

1. Confinamento de modos e anti-vitória-falsa (anti-stale-pass no Ledger + `ANALISAR` escrita zero + `ALL-GATES-N/A` fail-closed) > 2. Integridade criptográfica de ledger/cache/manifestos > 3. Grafo acíclico (`SCC = 0`) e contratos 1:1 > 4. Menor diff cirúrgico.

### 1.3 Alvo Objetivo & Critério de Parada

- Grafo estático de importações em `henke/` com **0 componentes fortemente conexos (`SCC = 0`)**.
- `python henke/validate_skills.py` retorna `exit 0` (61 skills) direto, via `import henke.validate_skills` e sob `pip install --target`.
- `henke ack --mode ANALISAR` + `henke exec --mode ANALISAR` em `HENKE_STATE_DIR` externo + `audit_ledger.py --require-exec-log` retornam `exit 0` com `0` bytes alterados no repo; `fail -> fix -> pass` retorna `exit 0`, enquanto `pass -> break -> fail` (e tentativa de restaurar `LEDGER.json` antigo) retorna `exit 1`.
- `python -m unittest tests.test_fenix_lote2_kernel tests.test_ratchet_cli_ops tests.test_skill_catalog tests.test_skill_selection tests.test_router_corpus tests.test_metric_gates -v` retorna `exit 0` em Python 3.10, 3.11 e 3.12 (com `test_router_corpus` concluindo em `< 60s`).
- `spec_drift.py`, `contract_closure.py --require-touched` (100% dos 63 arquivos de `## 4` efetivamente tocados e todas as 6 pontes de `## 5` fechadas) e `metaconfig_diff.py --spec` retornam `exit 0`.

## 2. Decisões Técnicas & Arquitetura

### 2.1 Quebra do SCC (`SCC = 0`) e `henke/gate_registry.py`
- Mover referências cruzadas de `agent_bootstrap.py`, `henke_gate.py` e `spec_drift.py` para `winpath.safe_regular_file`, `rs_git` e `rs_io` (entregues no Lote 1); delegar `cli_kernel._atomic_write` a `rs_io` e `cli_kernel.GATE_MAP` a `henke/gate_registry.py`.
- Criar `henke/gate_registry.py` expondo simultaneamente `GATES: dict[str, GateDefinition]`, `GATE_MAP: dict[str, Path]` (os 17 portões canônicos, incluindo `"tornado": METRICAS_DIR / "tornado_scan.py"`) e `mode_gates(mode: str) -> tuple[str, ...]`, consumido por `cli_kernel.py`, `henke_gates.py`, `henke_router.py` e `cli_check.py`.

### 2.2 Semântica Anti-Stale-Pass do Ledger v3 e Modo `ANALISAR` (`VETO-01` + Recomendação `HENKE_COVERAGE_CONFIG`)
- **Substituição por Última Execução Canônica em `henke/cli_exec.py`:** cada execução de comando de teste (`is_test_cmd` verdadeiro ou `discovered > 0`) computa sua chave canônica `(tuple(exec_tokens), str(resolve_filesystem_path(repo_root)))` e **substitui** entradas anteriores da mesma chave em `LEDGER.json` **tanto quando `rc == 0` quanto quando `rc != 0`** (preservando 100% da sequência histórica imutável em `exec_log.jsonl` e `events.jsonl`). Consequência mecânica: `fail -> fix -> pass` substitui a falha superada e permite `audit_ledger.py` sair `0`; `pass -> break -> fail` sobrescreve o pass antigo com `exit: rc != 0` em `LEDGER.json`, fazendo `audit_ledger.py:843-844` reprovar com `exit 1`.
- **Defesa em Profundidade em `henke/audit_ledger.py::verify_exec_log`:** após parear cada item de `LEDGER.json` ao seu registro autenticado `idx_matched` em `exec_log.jsonl`, `verify_exec_log` inspeciona os registros posteriores (`idx > idx_matched`) de `exec_log.jsonl`: se existir qualquer execução de teste posterior para o mesmo comando canônico com `exit != 0` (ou execução mais recente não refletida em `LEDGER.json`), reprova imediatamente com `UNVERIFIED_EXECUTION_EVIDENCE` (`exit 1`), bloqueando replay/restauração manual de um `LEDGER.json` antigo verde.
- **Estado Externo em `ANALISAR`, `python.exe` e Reset Auditado:** `henke_cli.py` deriva diretório efêmero externo quando `--mode ANALISAR` recebe `--ledger` e `--exec-log` externos sem `HENKE_STATE_DIR`, propaga `-B` em `ANALISAR` e expõe `henke ledger reset --reason <motivo>`; `cli_exec.py` valida `resolve_filesystem_path` + `is_reparse_path` + `st_nlink == 1` em estado local e externo, grava `exec-tips` composto também em estado externo e não vaza `<repo>/.henke/events.jsonl` sob `--exec-log` externo; `audit_ledger.py` resolve `exec-tips` externo via `--repo`/`--state-dir` (ou `cwd` autenticado v3), aceita `python(?:\.exe)?` apenas diante de alvos de teste (`-m unittest|pytest` ou `test_*.py`/`*_test.py`), e elimina duplicação em `_full_command_str`.
- **Regra Determinística para `HENKE_COVERAGE_CONFIG` (`cli_exec.py:194-198`):** `COVERAGE_*` e `PYTEST_*` continuam incondicionalmente removidos; `HENKE_COVERAGE_CONFIG` só é preservado no ambiente filho quando `p = Path(cfg)` satisfizer simultaneamente: `p.is_absolute()`, `not is_reparse_path` em `p` e seus pais, `st = p.lstat()` com `stat.S_ISREG(st.st_mode)` e `st.st_nlink == 1`, e `not resolve_filesystem_path(p).is_relative_to(resolve_filesystem_path(repo_root))`.
- **`agent_bootstrap.py`:** `ack_session` e `validate_ack` usam `state_paths.state_dir(repo)` sem tocar `<repo>/.henke/` nem `<repo>/.git/info/exclude` em `ANALISAR` ou estado externo; `ci_bypass_active()` recusa bypass quando invocado em pre-commit (`--staged`) ou sem marcadores reais de runner CI (`GITHUB_ACTIONS=true` + `RUNNER_TEMP`/`GITHUB_WORKSPACE`, ou `HENKE_CI_BYPASS=1` explícito de harness).

### 2.3 Contrato de Fronteira `gate_parallel` vs `cli_check`, `gate_pipeline`, Cache e Manifesto (`VETO-02` & `VETO-04`)
- **Fronteira `gate_parallel.aggregate_exit_code` vs `cli_check._cmd_check`:** `henke/gate_parallel.py:137-145` permanece **inalterado** como agregador de processo de sub-lote (`script_gates` pode conter legitimamente apenas `[a11y_scan]` saindo `3` enquanto `hazard_scan` e `assertless_scan` saíram `0` via `scan_manifest`, contrato verificado por `tests/test_gate_parallel.py` e `evals/canaries_wave7.py:75`). A guarda de fechamento de run **`ALL-GATES-N/A`** (`AGENTS.md` §4) é aplicada no orquestrador completo `cli_check._cmd_check` sobre a união `results = manifest_results + script_gates`: (a) se qualquer portão saiu `2` ou `125` (`output_error`), `_cmd_check` retorna `2`; (b) senão, se qualquer portão saiu `1` ou `124` (`timed_out`), retorna `1`; (c) senão, se `not any(r["exit_code"] == 0 for r in results)` (todos `3` / vazio), imprime `[BLOCKED] ALL-GATES-N/A` e retorna **`2`**; (d) somente com `>= 1` `exit 0` real e zero falhas retorna `0`.
- **`henke/gate_pipeline.py` (`L80-100` e `L140`):** (1) adiciona opção `--coverage <path>` repassada a `repo_signals.py metrics --per-file` quando disponível (mantendo recusa fail-closed `exit 2` quando `--baseline` inexiste); (2) substitui `ev_dir = repo / ".henke" / "evidence" / "pipeline"` (`L140`) por `state_paths.state_dir(repo) / "evidence" / "pipeline"` (recusando escrita dentro de `repo` quando `HENKE_MODE == "ANALISAR"`).
- **Supervisão, Cache, Manifesto e Scanners:** `cli_exec_proc.py`, `henke_gates.py` e `auto_driver.py` delegam execução/abate de árvore a `ChildSupervisor` (`process_supervisor.py`, que preserva nota/flag `capture_incomplete` mesmo quando `timed_out=True`); `henke/process_runner.py` (`run_process`) preserva a fachada pública de compatibilidade da Wave 6 (`henke/process_runner.py:1,57-64` e `tests/test_process_runner.py:9`, mantendo `tests/e2e/` 100% intocados) via `if res.timed_out: res = dataclasses.replace(res, returncode=1)` — preservando `returncode == 1` junto com `timed_out=True`, `termination_reason="timeout"` e `capture_incomplete` —, enquanto `ChildSupervisor.wait` e `henke/cli_check.py::_cmd_gate` (`TIMEOUT_RETURNCODE if res.timed_out else res.returncode`, mantendo `and not res.timed_out` no filtro de cache) retornam `TIMEOUT_RETURNCODE = 124` (ambos os contratos verificados bilateralmente em `tests/test_fenix_lote2_kernel.py`); `cli_check.py` normaliza `8.3` via `resolve_filesystem_path`, constrói `ImportGraph` 1x por `check`, evita dupla releitura em `_format_manifest_output` via `suppressions` salvas no manifesto e nunca cacheia `exit >= 2`/`124`/`125`; `gate_cache.py` inclui hooks/config/`ls-files -v`/`.tip` em `compute_cache_key` e desembrulha `"entries"` em `enforce_ram_limit`; `scan_manifest.py` respeita `.henke/scan-excludes`, preserva `exit 1` de `_global_findings` (`ENV-COMMITTED`) com `total_scanned == 0` e invalida localmente `dynamic_import` (`repo_signals.py:316` adiciona `"spec_from_file_location"`, mantendo 100% intacta a fórmula de complexidade); `metaconfig_diff.py` usa `winpath.is_reparse_path` em `_unchanged_ignored` + normalizador de comentários TOML para Python 3.10; `ui_craft_scan.py`, `coverage_ledger.py`, `cli_banca.py` e `henke_report.py` passam a usar `sanitized_child_env(repo)`.

### 2.4 Roteador, Auto, Empacotamento e Especificação Individual do Delta 61 Skills (`VETO-02`)
- **Roteador e `henke/skill_selection.py`:** `security_signals.py` separa normalização textual sem leet-fold numérico (usada por `NEGATIVE_DISAMBIGUATION` e seleção de skills) da normalização com leet-fold anti-evasão; `henke_router.py` prioriza `AUDIT_SIGNALS` puros sobre substantivos `delete`/`clean`/`reset` sem verbo imperativo, usa `--no-optional-locks` em `_touched_files`, decora/cacheia `load_catalog` com `functools.lru_cache` indexado por `(resolved_suite_root, catalog_mtime_digest)` (`F-SHERLOCK-04`), e consome `henke/skill_selection.py` (`selection_entries`, `resolve_selection`, `requested_skills`, `skill_chunks`, `eligible`, orçamento `98.304` / `262.144` bytes).
- **Especificação explícita dos demais módulos e documentos tocados em `## 4`:**
  - `henke/cli_base.py`: `_cmd_route` captura `(ValueError, OSError)` retornando `exit 2` (`SKILL-SELECTION: ...`) e inclui `"skill_selection": res["skills"]` no payload compacto JSON.
  - `henke/auto_policy.py`: `_normalize_route` valida paridade 1:1 entre `"skills"` e `"skill_selection"` (`SKILL-SELECTION: metadados divergentes`).
  - `henke/auto_driver.py`: impõe limites `MAX_SKILL_BYTES` / `MAX_ENVELOPE_BYTES` via `skill_chunks` sem truncar corpos e delega subprocessos ao `ChildSupervisor`.
  - `henke/auto_audit.py`: adiciona `manual=True` nas 3 chamadas `record_gate(..., "files_changed_audit", ...)` do rework (`L276,281,285`).
  - `henke/henke_auto.py` e `henke/cli_runs.py`: resolvem `runs/` e locks via `state_paths.state_dir(repo)`, bloqueiam escrita interna em `ANALISAR` e não bloqueiam preflight de `PLANEJAR` antes da criação da spec.
  - `henke/validate_skills.py`, `henke/install_skills.py` e `henke/cli_ops.py`: encapsula `validate_skills.main()` sem `sys.exit` no import + `parents[1]` em `sys.path` p/ `--target` (`QUAL-09`); `install_skills` reconfigura UTF-8 pós-`-Es` (`QUAL-10`) e inclui `cli_banca.py`, `gate_registry.py`, `skill_selection.py` e `metricas/*.py` em `_required`; `cli_ops._cmd_audit_copy` retorna `exit 2` se `<out>.manifest.json` falhar.
  - `AGENTS.md`: explicita `--min-kill-rate 80` no comando `mutant_hunt.py` (`L117`).
  - `PROTOCOLO.md`, `README.md`, `HUB_DE_PROMPTS_HENKE.md`, `.henke/DECISOES.md`, `.henke/DIARIO.md`, `.henke/MAPA.md`, `prompts/01-mega-sprint-360-universal.md`, `prompts/02-mega-sprint-360-autopilot.md`, `docs/designs/skills-visuais-selecao-61.md`, `docs/research/demolab-frontend-comparacao.md`: sincronização textual `53/58 -> 61` skills, documentação do contrato de seleção visual proporcional e registro da comparação `demolab` (`ui-routing-20261202`).
  - `henke-skills/SKILL.md`, `henke-ui-antislop/SKILL.md`, `henke-ui-antislop/LICENSE.demolab`, `henke-ui-antislop/NOTICE.demolab`, `henke-ui-desktop/SKILL.md`, `henke-ui-estados/SKILL.md`, `henke-ui-estresse/SKILL.md`, `henke-ui-responsivo/SKILL.md`, `henke-audit-banca/SKILL.md`, `evals/router_corpus.jsonl`, `pyproject.toml`: diretrizes de seleção visual/desktop + atribuição Apache-2.0 empacotada em `pyproject.toml:83`, remoção do falso gatilho genérico `"audita"` em `henke-ui-antislop/SKILL.md`, correção de extensão TSV / `henke banca` em `henke-audit-banca/SKILL.md` e expansão do corpus determinístico para 345 casos (`evals/router_corpus.jsonl`).

## 3. Contratos de Tipos, Entrada & Saída

- `henke.gate_registry`: `GATES: dict[str, GateDefinition]`, `GATE_MAP: dict[str, Path]` (17 portões) e `mode_gates(mode: str) -> tuple[str, ...]`.
- `henke.skill_selection`: `selection_entries(root: Path, tasks: list, mode: str, catalog: Mapping) -> list[dict]`, `resolve_selection(roots: Iterable[str], edges: Mapping[str, list[str]], allowed: Collection[str]) -> list[str]`, `requested_skills(prompt: str, mode: str) -> tuple[list[str], dict[str, list[str]]]`, `skill_chunks(root: Path, name: str, path: str, remaining: int) -> Iterator[bytes]` e `eligible(name: str, prompt: str) -> bool`.
- `henke.henke_router`: `load_catalog(suite_root: Path)` (com cache invalidado por mtime) e `route_request(prompt: str, repo_root: Path | None = None, suite_root: Path | None = None) -> dict`.
- `henke.validate_skills`: `main(argv: list[str] | None = None) -> int`.
- Vínculo normativo e bilateralidade (`M1-04`, `M1-05`, `M1-06`, `M1-09`): `PROTOCOLO.md` §2, §3.2, §6, §8, §10 e `AGENTS.md` §1, §2, §4, §5; zero redução de thresholds; pares bilaterais obrigatórios incluindo `fail -> pass => exit 0` vs `pass -> fail => exit 1` (e replay de `LEDGER.json` antigo `=> exit 1`) em `tests/test_fenix_lote2_kernel.py`.

## 4. Escopo Declarado (Arquivos e Símbolos a Tocar)

- `.henke/DECISOES.md`
- `.henke/DIARIO.md`
- `.henke/MAPA.md`
- `AGENTS.md`
- `HUB_DE_PROMPTS_HENKE.md`
- `PROTOCOLO.md`
- `README.md`
- `docs/designs/skills-visuais-selecao-61.md`
- `docs/designs/spec-lote2-kernel-exec-check-bootstrap.md`
- `docs/research/demolab-frontend-comparacao.md`
- `evals/router_corpus.jsonl`
- `henke-audit-banca/SKILL.md`
- `henke-skills/SKILL.md`
- `henke-ui-antislop/LICENSE.demolab`
- `henke-ui-antislop/NOTICE.demolab`
- `henke-ui-antislop/SKILL.md`
- `henke-ui-desktop/SKILL.md`
- `henke-ui-estados/SKILL.md`
- `henke-ui-estresse/SKILL.md`
- `henke-ui-responsivo/SKILL.md`
- `henke/agent_bootstrap.py`
- `henke/audit_ledger.py`
- `henke/auto_audit.py`
- `henke/auto_driver.py`
- `henke/auto_policy.py`
- `henke/cli_banca.py`
- `henke/cli_base.py`
- `henke/cli_check.py`
- `henke/cli_exec.py`
- `henke/cli_exec_proc.py`
- `henke/cli_kernel.py`
- `henke/cli_ops.py`
- `henke/cli_runs.py`
- `henke/gate_cache.py`
- `henke/gate_pipeline.py`
- `henke/gate_registry.py`
- `henke/henke_auto.py`
- `henke/henke_cli.py`
- `henke/henke_gate.py`
- `henke/henke_gates.py`
- `henke/henke_report.py`
- `henke/henke_router.py`
- `henke/install_skills.py`
- `henke/metricas/coverage_ledger.py`
- `henke/metricas/metaconfig_diff.py`
- `henke/metricas/scan_manifest.py`
- `henke/metricas/ui_craft_scan.py`
- `henke/process_runner.py`
- `henke/process_supervisor.py`
- `henke/repo_signals.py`
- `henke/security_signals.py`
- `henke/skill_selection.py`
- `henke/spec_drift.py`
- `henke/validate_skills.py`
- `prompts/01-mega-sprint-360-universal.md`
- `prompts/02-mega-sprint-360-autopilot.md`
- `pyproject.toml`
- `tests/test_fenix_lote2_kernel.py`
- `tests/test_metric_gates.py`
- `tests/test_ratchet_cli_ops.py`
- `tests/test_router_corpus.py`
- `tests/test_skill_catalog.py`
- `tests/test_skill_selection.py`

## 5. Pontes de Contrato

- ponte: `henke/gate_registry.py::GATE_MAP -> henke/cli_kernel.py`
- ponte: `henke/skill_selection.py::selection_entries -> henke/henke_router.py`
- ponte: `henke/henke_router.py::route_request -> tests/test_router_corpus.py`
- ponte: `henke/skills_manifest.py::SKILL_MANIFEST -> tests/test_skill_catalog.py`
- ponte: `henke/cli_ops.py::_cmd_audit_copy -> tests/test_ratchet_cli_ops.py`
- ponte: `henke/audit_ledger.py::verify_exec_log -> tests/test_fenix_lote2_kernel.py`

## 6. Casos de Borda & Matriz Pre-Mortem de 40 Anos (Estadista)

1. **Queda de Energia / Crash Parcial** (`[MECÂNICO]`): manifestos incrementais, caches HMAC, `LEDGER.json`, artefatos de `gate_pipeline` e `session_ack.json` delegam escrita atômica com `fsync` a `rs_io`; falha ao persistir `<out>.manifest.json` em `audit-copy` retorna `exit 2`.
2. **Escala 100x / Efeito Tornado** (`[MECÂNICO]`): `ChildSupervisor` impõe limites de tempo e abate de árvore via Job Object / PGID; `skill_selection.py` limita contexto a `98.304` / `262.144` bytes; `ImportGraph` único e `lru_cache` em `load_catalog` cortam releituras $O(N)$ redundantes.
3. **Direção de Dependência (3 Gavetas)** (`[MECÂNICO: fence_check.py]`): eliminação integral do ciclo `agent_bootstrap <-> henke_gate <-> spec_drift` (`SCC = 0`); módulos de seleção e roteamento não importam executores de mutação.
4. **Evolução & Migração de Estado** (`[MECÂNICO]`): `verify_exec_log` impede replay de `LEDGER.json` superado por falha posterior e `henke ledger reset --reason` permite reinicialização explícita auditada da âncora para migração v2 -> v3.
5. **Fronteira de Falsificabilidade** (`[MECÂNICO: canários bilaterais]`): `tests/test_fenix_lote2_kernel.py`, `tests/test_ratchet_cli_ops.py`, `tests/test_skill_selection.py`, `tests/test_skill_catalog.py` e `tests/test_router_corpus.py` exercitam os pares permitido vs hostil de cada invariante.

## 7. Ledger Esperado de Comandos

- `python henke/spec_drift.py --spec docs/designs/spec-lote2-kernel-exec-check-bootstrap.md --expected-hash <sha256> --against <LOTE1_HEAD>`
- `python henke/metricas/contract_closure.py --spec docs/designs/spec-lote2-kernel-exec-check-bootstrap.md --repo . --require-touched`
- `python henke/metricas/metaconfig_diff.py --repo . --against <LOTE1_HEAD> --spec docs/designs/spec-lote2-kernel-exec-check-bootstrap.md`
- `python henke/validate_skills.py`
- `python -m unittest tests.test_fenix_lote2_kernel tests.test_ratchet_cli_ops tests.test_skill_catalog tests.test_skill_selection tests.test_router_corpus tests.test_metric_gates -v`
- `python henke/metricas/hazard_scan.py .`
- `python henke/metricas/assertless_scan.py tests`

## 8. O que NÃO será verificado

- Despacho multi-modelo remoto em `henke banca` (permanece limitado à apuração determinística local documentada como `[A CONSTRUIR]` para APIs externas).
- Execução nativa em kernel Linux local (WSL2 sem distribuição instalada no host Windows atual).
