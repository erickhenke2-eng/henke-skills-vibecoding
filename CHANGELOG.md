# Changelog (`CHANGELOG.md`)

Todas as mudanças relevantes da **Suíte Henke** são documentadas neste arquivo (`CHANGELOG.md`).

O formato baseia-se em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e este projeto adere estritamente ao [Semantic Versioning 2.0.0](https://semver.org/lang/pt-BR/) conforme detalhado em `VERSIONING.md` (com correspondência PEP 440 `5.1.0rc2` em `pyproject.toml`).

---

## [Unreleased] — Wave 9 + Licença Proprietária + Hotfixes de Estabilidade e Performance (`main`)

Evolução consolidada na branch `main` sobre a série `5.1.0-rc.2` (mantendo `version = "5.1.0rc2"` em `pyproject.toml` e a tag histórica `v5.1.0-rc2` imutável em `80dc5ea` conforme `RELEASE_POLICY.md`). Validação oficial **Windows-first** (Windows 11 + Python 3.12); matriz CI multi-SO Linux/GitHub Actions e endurecimento adicional do fluxo manual permanecem mapeados para o próximo ciclo.

### Added
- **Wave 9 (M8 + M9A + M9B — `80dc5ea`):** cobertura real elevada para **`85,13%` global** (`21.014/24.685` statements) com pisos `>= 85%` nos 3 legados e **`>= 92%` nos 8 módulos críticos** (`cli_check`, `cli_exec`, `rs_custody`, `audit_ledger`, `coverage_ledger`, `auto_audit`, `auto_gates`, `spec_drift`), estágio hermético e confinamento reforçado em `henke/metricas/mutant_hunt.py` (`_trusted_ext_roots`, bloqueio de `os.add_dll_directory` e módulos C de escape), `93/93` canários bilaterais e bateria Red Team Windows `8/8 PASS`.
- **Licença Proprietária de Uso Gratuito (`cbb9d7f`):** substituição de `LICENSE` por licença proprietária gratuita com atribuição obrigatória e vedação de venda/embutimento (PT-BR + EN), trava do campo `license:` no frontmatter de todas as `61` `henke-*/SKILL.md` e atualização de `pyproject.toml` (`LicenseRef-Henke-Proprietary-FreeUse`).
- **Flags `--version` / `-V` e `__version__` embutida (`7ec3471`, `125325c`):** `henke --version` / `-V` na CLI raiz com fallback `henke/__init__.py::__version__ = "5.1.0rc2"` para espelhos sincronizados executados sob `-I -S` fora do checkout.
- **Flag `--refresh-baseline` em `henke install-hook` (`125325c`):** atualiza `hooks` e `git_config_sha256` apenas sobre `.henke/gate-baseline.json` já autenticada pelo `.tip` externo (fail-closed contra baseline adulterada).
- **Suporte nativo a `node --test` no ledger (`81a79e1`):** `henke exec` e `henke/audit_ledger.py` classificam e contabilizam execuções de `node --test` (blocos spec `ℹ` e TAP `#`, somando encadeamentos `&&` e excluindo `skipped`/`todo` sem enfraquecer o bloqueio a `-e`/`--eval`/stdin `-`).

### Changed
- **Performance linear O(N) em `hazard_scan` e `polyglot` (`0ad81b6`):** substituição do regex com backtracking quadrático `_SQL_INTERP_PY_RE` por varredura linear de literais Python com pré-filtro SQL (`anime-build/backend` `25,09s -> 3,87s`, `6,5x`), fatoração de `_SQL_CONCAT_RE`, reuso do buffer mascarado em `find_functions`, salto em C (`re`) em `mask_c_like`/`mask_comments_only` e busca binária `bisect_right` O(log N) para números de linha em `find_functions`/`find_test_blocks` (saída bit-a-bit idêntica).
- **Poda unificada por `.henke/scan-excludes` e diretórios pesados (`7ec3471`, `125325c`):** aplicada de forma consistente em `gate_cache.compute_cache_key` (`key-v3`, `< 300ms` com `.runtime/` de `24,3 GB`), `run init` / `rs_git._git_ignored` (`~12 min` -> `1,39s` preservando `.env*` e metaconfigs), `polyglot.iter_source_files` (`repo_signals`) e `hazard_scan` (inclusive quando invocado sobre subpastas).

### Fixed
- **`--no-cache` realmente sem cache (`7ec3471`):** `_cmd_gate` e `_cmd_check` deixam de chamar `compute_cache_key`, `get_cached_gate` e `store_cached_gate` quando `--no-cache` está ativo.
- **`henke ledger reset` completo (`81a79e1`):** remove todas as variantes legadas de `exec-tips` (`_legacy_repo_key_variants` e `<repo_anchor_key>.json`) pertencentes ao repositório/state_dir alvo, preservando âncoras de outros repositórios.
- **Falsos positivos cross-quote em `hazard_scan` Python (`0ad81b6`):** corrigido casamento indevido entre literais de aspas simples separados em arquivos `.py`.

---

## [5.1.0-rc.2-fenix-rc3] — Operação Fênix RC3 (operação G: governança — incorporado na Wave 9)

Base da governança RC3 (`docs/designs/henke-rc3-governanca.md`), integrada sobre `144af5e4` (`ad6180f`) antes do fechamento da Wave 9 (`80dc5ea`).

### Added
- **Vínculo de execução de portão (§2.14.2):** `exec_log.jsonl` passa a ter **um único escritor** (`henke/cli_exec.py::append_exec_log_entry`), que grava a linha **no momento da execução efetiva** e carrega `run_id` + `gate` quando a execução é de portão. `record_gate` confere os cinco campos (`run_id`, `gate`, `command`, `exit_code`, `stdout_sha256` == hash do artefato de evidência) contra a linha apontada por `exec_log_seq` e recusa com `GATE-EXEC-UNLINKED` na ausência ou divergência de qualquer um deles. `record_gate` **não** cria a linha (seria prova circular).
- **Recusa de atestado manual em portão obrigatório (§2.14.1):** `record_gate(..., manual=True)` com o portão em `mandatory_gates` passa a recusar com `GATE-MANUAL-NOT-EXECUTABLE`.
- **Contrato de saída dos scanners (§2.10):** `coverage_complete` + `files_scanned` distintos; cobertura incompleta (reparse, oversize, erro de leitura) sai **exit 2** — nunca 0, nunca 1.
- **Sidecar de veredito e identidade de aprovação (§3.3/§3.4):** campos de veredito (`outcome`, `human_approval`, `gates`, `run_id`) ancorados em sidecar evolutivo; `approval_binding` passa a exigir `approved_by` + `purpose`.
- **Waiver com evidência (§2.8/§3.5):** `_exit_ok(gate, info)` + `_waiver_evidence_valid(gate, info)` centralizam a decisão; `exit 2` (cobertura incompleta) **nunca** vira dispensa; `hazard_scan` não é `n/a`-capable.
- **Custódia declarada (§2.4):** `custody_location` + `custody_identity` na run; divergência entre sessões é reportada como `CUSTODY-LOCATION-MISMATCH` (informação, não veredito de adulteração) e âncora ausente **nunca** é recriada.

### Changed
- **Roteamento (§2.9):** intenção ambígua bloqueia em `ANALISAR` com `INTENT-AMBIGUOUS`; verbos git de operação (`rebase`, `revert`, `undo`, `stash drop`) deixam de ser classificados como destrutivos quando não são comando explícito nem verbo imperativo inicial; novo eixo `risk_level` (`low`/`medium`/`high`) **independente** de `requires_human_auth`.
- **Goldfish (§2.7):** seis eixos explícitos (`review_status` + `review_level`, independência declarada vs. evidenciada, quórum M/N, aprovação da revisão, resultado mecânico); `goldfish_certified` continua válido na leitura e é tratado como `review_recorded`.
- **Poda antes da descida (§2.11):** scanners percorrem a árvore sem atravessar reparse points; `assertless_scan` declara explicitamente a sua política diferente (segue links de propósito, com `require_inside` falha fechada).
- **Confinamento durante a escrita de evidência (§2.12):** diretório de evidência validado antes do `mkdir`; destino escrito via handle, sem seguir reparse point.

### Fixed
- **C-03 (reparse fail-closed):** `is_reparse_entry` (Windows + POSIX) e a substituição de `is_symlink()` nos módulos de limpeza, detecção, instalação e auditoria — falha de leitura **nunca** é interpretada como ausência segura de reparse.
- **`tree_sha256` (F-04):** o hash da árvore auditada não atravessa reparse points — mutar o alvo externo de uma junction não altera o hash da cópia.

---

## [5.1.0-rc.2] - 2026-12-07 (PEP 440: `5.1.0rc2`)

Release Candidate de hotfix e retrocompatibilidade sobre `main` (`7590b632`), restaurando contratos legítimos da Wave 10 e Wave 11 R2 validados contra evidências históricas reais mantendo intactas todas as guardas de segurança e custódia da Operação Fênix (`SCC=0`, `ChildSupervisor`, isolamento externo `ANALISAR`, catálogo 61 skills, `winpath`, `coverage_ci`, `mutant_hunt`).

### Added
- **Migração Selada v2 -> v3 (`henke ledger migrate-v2` / `rollback-v2`):** selagem criptográfica HMAC-SHA256 independente em `_config_dir()/ledger-v2-seals/` + chave secreta dedicada em `secret_dir(repo)`, preservando `exec_log.jsonl` `pipe_v2` byte-a-byte, registrando evento `ledger_v2_migrated`/`ledger_v2_rollback` em `events.jsonl` e permitindo rollbacks reversíveis.
- **Trava Estrita para `--allow-unanchored`:** exige `--human-approved`, `--approver` não-vazio, `--reason` (`>= 10` chars) e confirmação `--yes`/TTY, gravando `provenance="unanchored_exception_unverified"` e `certified=false`; `audit_ledger` e `verify_exec_log` falham permanentemente com `UNANCHORED-HISTORY-EXCEPTION [UNVERIFIED]` mesmo após appends subsequentes.
- **Flag `--na-on-empty` em `henke/metricas/hazard_scan.py`:** retorna `exit 3` (`N/A`) quando utilizado em deltas staged sem arquivos suportados (mantendo `exit 2` por padrão fora desse uso).
- **Aviso Preventivo em `install_hook`:** alerta explicitamente quando `.henke/gate-baseline.json` pré-existe no repositório alvo.

### Changed
- **Pré-Commit `--staged` Escopado com Comparação Contra `HEAD`:** `cli_check --staged` escaneia arquivos modificados/adicionados em `staged_only` (mantendo `_check_staged_sensitive_paths` em 100% do índice contra `.env`/`*.pem`/`*.key` e `bootstrap`/`spec_drift`/`contract_closure` integrais), bloqueando novos achados, duplicações idênticas, inserções no hunk (`diff -U0`) e agravamentos enquanto isenta apenas dívida pré-existente inalterada de `HEAD` (`[HISTORICAL-DEBT]`); `henke check` não-staged segue integral no repositório.
- **Paridade Wave 11 em `approve` / `run_state` / `auto_custody`:** suporte completo a `--scope`, `--prompt`, `--driver`, `--test-cmd`, `manual_scope_sha256`, `confine_repo_path`, `_validate_approval_spec_and_binding`, `--expected-head` / `--expected-spec-sha256`, `flow`, `_sync_unstale_anchor`, `--state-dir` em `henke_gates` e `cli_check --record-run` + `auto_gates`.
- **Sincronização `gate_registry.py` e `AGENTS.md`:** inclusão de `ui-craft` nas matrizes `ANALISAR`, `EXECUTAR` e `EXECUTAR_COMPOUND`, `tornado.takes_repo_positional = False` e partição explícita `AUXILIARY_GATE_KEYS` (17 portões).

### Fixed
- **P0 `cli_exec_proc.py` e `a11y_scan.py`:** restaurado parser multi-stream tolerante a ANSI/CRLF para Vitest 5 (`_parse_jv_stream`) sem perder `ChildSupervisor`, e restaurado scanner estrutural HTML/Vue/JSX da Wave 11 R2 preservando `SCANNER_VERSION = "wave7.1"`, `_isoboot` e `exit 3`.
- **Compatibilidade Legada de Sidecars Sem Vazamento Cruzado:** suporte a variantes de caixa de drive Windows (`E:\...` vs `e:\...`) em `_legacy_repo_key_variants`, exigindo simultaneamente `_uses_default_state_dir`, `_same_repo_path`, `repo_identity` e remoção do fallback nu `{safe}.json` quando `repo_root` está presente; alinhamento correspondente de `load_anchor_sidecar`, `load_exec_tip`, `event_store.load_tip` e `_resolve_spec_anchor`.
- **Execução Isolada `-Es` de `metaconfig_diff.py`:** inserção prioritária do `_PKG_ROOT` local no `sys.path` prevenindo interceptação por instalação paralela.

---

## [5.1.0-rc.1] - 2026-12-06 (PEP 440: `5.1.0rc1`)

Release Candidate ancorada sobre `main` (`8f8a35e48dc6bc8047e667aae9e75af8de369ef7`, após integração integral do PR #14 sobre a base `5.0.0` `b54bb6d9`), certificada fisicamente na matriz remota do GitHub Actions (`run 47688726289`, `7/7` jobs verdes em `ubuntu-latest` e `windows-latest` × Python `3.10`, `3.11` e `3.12` + `packaging`, `1050/1050` testes aprovados na união Linux ∪ Windows), auditoria independente Goldfish (`GOLDFISH_CERTIFIED`) e Dogfooding E2E em `venv` limpa fora do CWD fonte (`57/57 PASS`).

### Added
- **Expansão do Catálogo para 61 Macro-Skills:** seleção proporcional determinística (`henke/skill_selection.py`), corpus auditável (`evals/router_corpus.jsonl`, `345/345`) e sincronização integral de `PROTOCOLO.md`, `AGENTS.md`, `README.md` e `HUB_DE_PROMPTS_HENKE.md`.
- **Comandos e Flags Aditivas na CLI `henke`:** `henke sync-agents`, `henke ack`, `henke ledger reset --reason`, `henke check --record-run`, `--allow-proto` e `--state-dir` / isolamento externo via `HENKE_STATE_DIR`, `HENKE_SECRET_DIR`, `HENKE_CONFIG_DIR` e `HENKE_CACHE_DIR`.
- **Pacote Regular e Folhas de Infraestrutura (`Lote 1`):** `henke/__init__.py` sem efeitos colaterais em import-time, `henke/winpath.py::resolve_filesystem_path` / `safe_regular_file`, `henke/rs_git.py::git_clean` e `henke/gate_registry.py` com registro acíclico (`Tarjan SCC = 0`) dos 17 portões mecânicos.
- **Governança de Cobertura, Mutação e Arquitetura (`Lote 3`):** `evals/coverage_ci.py` com proveniência criptográfica SHA-256 por fragmento e pisos de `85%` nos módulos críticos, recibo verificável de carga (`execution_evidence`) em `henke/metricas/mutant_hunt.py`, `.henke/fence.json` validando 3 camadas (`tests -> evals -> henke`) e `docs/audit/coverage_ledger.json` (`100%` das unidades elegíveis auditadas).
- **Governança SemVer, Manual Oficial de Operação e Registro de Dívida Técnica:** adição e empacotamento em `henke_data/` de `VERSIONING.md`, `CHANGELOG.md`, `ROADMAP.md` (incluindo o planejamento arquitetural futuro do `Henke Guard`), `RELEASE_POLICY.md`, `docs/USO_OFICIAL_E_OPERACAO.md` (comandos oficiais Windows PowerShell e Linux/macOS Bash para instalação, atualização, ativação, diagnóstico/higiene e uso cotidiano em `ANALISAR`/`PLANEJAR`/`EXECUTAR`) e `docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md` + `ADR-007`/`ADR-008` em `.henke/DECISOES.md` (distinguindo formalmente o passivo histórico aceito dos scanners AST/léxicos das mudanças novas da Operação Fênix sem desligar portões nem relaxar `--ceiling 6.0`/`--budget 5.0`/`--threshold 6.0`).

### Changed
- **Supervisão Unificada de Processos (`ChildSupervisor`):** unificação de `cli_exec_proc.py`, `henke_gates.py` e `auto_driver.py` sobre `process_supervisor.py` (Job Objects no Windows / process groups em POSIX, `TIMEOUT_RETURNCODE = 124` e detecção `capture_incomplete`), mantendo a fachada pública `process_runner.run_process()` retrocompatível.
- **Chaveamento Composto nas 4 Famílias de Sidecars:** `exec-tips/`, `anchors/`, `evidence-manifest/` (`rs_custody.py`) e `events-tips/` (`event_store.py`) chaveados simetricamente por `(repo_anchor_key, canonical_state_dir_hash)` sob `_file_lock`, mantendo fallback de leitura para chaves `5.0.0` no `.henke` padrão.
- **Performance do Roteador e Cache de Portões:** compilação cacheada de padrões (`lru_cache`) e `lstat` reduzindo `test_router_corpus` de `~276s` para `~12s` (`henke_router` `McCabe 96 -> 63`), simplificação de `cli_ops` (`McCabe 16 -> 5`, `CRAP = 5,12 <= 6,0`) e endurecimento de `gate_cache.py` com `--no-optional-locks` e não-cacheamento de códigos `>= 2` / `124` / `125`.

### Fixed
- **Caminhos Windows `8.3` (`RUNNER~1`), Prefixo `\\?\` e CWD Externo:** normalização uniforme em `winpath.py`, `state_paths.py`, `cli_check.py`, `cli_ops.py` (`audit-copy`), `coverage_ci.py`, `rs_mutations.py` (`init_run` resolvendo `--spec` relativo contra `repo_root` fora do CWD — `DF-02`), `run_state.py` e `cli_runs.py` (`derive_run_outcome` ancorado via `_repo_root_for_run` fora do CWD — `DF-03`).
- **Pareamento Determinístico por `entry_hash` no Ledger (`VETO-M4-01` / `DF-01`):** `audit_ledger.py::verify_exec_log` preserva `entry_hash` em `verified_records`, aprovando reexecuções consecutivas legítimas (`pass -> pass` e `pass -> fail -> pass` com `stdout_sha256` idêntico) enquanto bloqueia `pass -> fail`, replay de `LEDGER.json` antigo e `entry_hash` forjado.
- **Compatibilidade Python 3.10–3.12:** vínculo `setattr(henke, _sib, _mod)` em `run_state.py` para `unittest.mock.patch` no Python 3.10, detecção de NTFS junctions via `FILE_ATTRIBUTE_REPARSE_POINT` sem depender de `Path.is_junction` (exclusivo do Python 3.12+), stripping de comentários TOML em `metaconfig_diff.py` no Python 3.10 e tratamento fail-closed de `EOFError` (`exit 2`) sob `stdin=NUL`.
- **Isolamento de Cobertura e Paridade POSIX no CI Remoto (`RC-CI-01` e `RC-POSIX-01`):** filtragem de variáveis `COVERAGE_*` e `COV_CORE_*` no ambiente `_attested_child_env` do sandbox efêmero em `henke/metricas/mutant_hunt.py` (mantendo o `guard` de `_BOOTSTRAP_TEMPLATE` `100%` ativo tanto mid-test quanto em callbacks `atexit` com `exit 89`), além de alinhamento `os.path.normcase` Windows/POSIX em `tests/test_fenix_lote2_kernel.py`.
- **Atomicidade e Concorrência no Windows:** `rs_io.atomic_write_bytes` com `.tmp` exclusivo por `(pid, thread_ident, monotonic_ns)`, `memoryview` + `os.fsync`, serialização intra-processo de `os.replace`, backoff limitado (`<= 160ms`) para `WinError 5/32` e reap seguro de lock órfão do mesmo PID.

### Security
- **Modo `ANALISAR` com Escrita-Zero Estrita:** bloqueio mecânico (`exit 2`) de qualquer escrita em `<repo>/.henke/` sob `HENKE_MODE=ANALISAR`, propagação de `-B` / `PYTHONDONTWRITEBYTECODE=1` em `_isoboot.py` e `state_paths.py` e suporte completo à auditoria externa isolada (`HENKE_STATE_DIR`) sem vazar sidecars para `%APPDATA%\henke` quando `HENKE_SECRET_DIR` ou `HENKE_CONFIG_DIR` estão definidos.
- **Confinamento contra Junções NTFS, Symlinks e Hardlinks:** validação `is_reparse_path` + `st_nlink == 1` em `runs/`, evidências físicas, `auto_custody.py` e `cli_ops.py`, além de recusa fail-closed de `ENV-COMMITTED` quando zero fontes restam no manifesto (`scan_manifest.py`) e de `ALL-GATES-N/A` (`exit 2` em `cli_check.py`).

---

## [5.0.0] - Baseline Pré-Fênix (`b54bb6d9`)

- Lançamento da Suíte Henke v5.0 com CLI global `henke`, máquina de estados (`ANALISAR`, `PLANEJAR`, `EXECUTAR`), portões determinísticos (`spec_drift`, `contract_closure`, `hazard_scan`, `assertless_scan`, `a11y_scan`, `mutant_hunt`, `metaconfig_diff`, `coverage_ledger`, `fence_check`, `ratchet`, `crap_score`), protocolo de sessões Wave 7 e empacotamento inicial de 58 macro-skills.
