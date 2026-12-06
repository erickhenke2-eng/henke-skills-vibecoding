# Changelog (`CHANGELOG.md`)

Todas as mudanças relevantes da **Suíte Henke** são documentadas neste arquivo (`CHANGELOG.md`).

O formato baseia-se em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e este projeto adere estritamente ao [Semantic Versioning 2.0.0](https://semver.org/lang/pt-BR/) conforme detalhado em `VERSIONING.md` (com correspondência PEP 440 `5.1.0rc1` em `pyproject.toml`).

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
