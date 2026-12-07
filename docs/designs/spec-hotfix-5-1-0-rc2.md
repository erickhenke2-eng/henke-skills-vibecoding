# Design Spec — Hotfix de Compatibilidade & Custódia (`5.1.0-rc.2` / PEP 440 `5.1.0rc2`)

**Spec-hash binding:** este documento é a spec vinculada de referência para `henke/spec_drift.py`, `henke/metricas/contract_closure.py` e `henke/metricas/metaconfig_diff.py` no lote de recuperação `5.1.0-rc.2` (`release/5.1.0-rc.2`). Qualquer alteração pós-aprovação humana invalida a aprovação.

## 1. Contexto & Problema

Na tentativa de homologação da Release Candidate `5.1.0-rc.1` (`5.1.0rc1`, `main` em `7590b632f35dfdb82fe5eb9a831eeb10b2704e5e`) sobre o repositório consumidor **InfiniDeep Studio** (`E:\Repositorios\ISOLATED\missao-06-infinideep-consolidacao\workspace`, commit `26bc0cb2`), o dossiê físico `E:\Repositorios\ISOLATED\missao-06-infinideep-consolidacao\henke-fenix\QUALIFICACAO_HENKE_FENIX_5_1_0RC1.md` reprovou a promoção devido a regressões oriundas da bifurcação após `398046f`: a linha Fênix (`b2f8f64 -> PR #14 -> PR #17 -> PR #15`) não incorporou as correções estruturais consolidadas na **Wave 10** (`274828fbf17b588644ee8cdbbaeda2add50a63c7`) nem na **Wave 11 R2** (`4aad402c5ff53b91247b390b5c8075ea29391fa7`, `origin` em `missao-03-infinideep-recovery/henke/henke-candidate`).

Defeitos objetivos confirmados na origem `7590b632` (a corrigir preservando todos os ganhos legítimos da Operação Fênix):

### P0 — Verificação Falsa em Execução de Testes e UI
1. **`henke/cli_exec_proc.py::parse_test_runner_output`:** ausentes o stripping ANSI (`_ANSI_RE`) e o parser multi-ordem para Vitest 5 (`_VITEST_LINE_RE`, `_VITEST_COUNT_RE`, `errors`, `no tests`, contagem livre e rejeição de decoys/only-skipped); mantém-se o executor `ChildSupervisor` + `_STDLIB_POPEN` introduzido pela Fênix.
2. **`henke/metricas/a11y_scan.py`:** arquivo permaneceu no parser regex legado pré-Wave 10, gerando `0` violações falsas sobre `src/renderer` onde Wave 11 R2 detecta `70` violações reais. Exige restauração do parser estrutural HTML/Vue/JSX AST com suporte a `.ds-sr*`, `:class`/`className`, ancestrais ocultos, rejeição de `title` isolado, `<details>`/`<summary>`, limites `<template>` e saída `3` (`n/a`) sem UI elegível.

### P1 — Custódia Manual, Vinculação, Retrocompatibilidade `exec_log` v2 e Sidecars Históricos
3. **`approval_binding`, `manual_scope_sha256`, `confine_repo_path` e flags de vínculo (`rs_custody.py`, `rs_mutations.py`, `rs_verify.py`, `rs_git.py`, `run_state.py`, `henke_cli.py`):** `init_run` não grava `approval_binding` nem `manual_scope_sha256`, omitindo `confine_repo_path`, `--scope`/`--prompt`/`--driver`/`--test-cmd` e `--expected-head`/`--expected-spec-sha256`, causando deadlock `APPROVAL-BINDING-MISSING` (`exit 2`) em runs manuais com `--requires-human-auth`. A restauração deve coexistir com `state_dir`, bloqueio de escrita interna em `ANALISAR`, `resolve_filesystem_path`, `is_reparse_path` e verificação `st_nlink == 1`.
4. **`exec_log.jsonl` v2 (`audit_ledger.py`, `henke_cli.py`, `cli_exec.py`, `rs_custody.py`):** as `289` entradas válidas em v2 (`piped v2` + `_CTX_FIELDS` + `snapshot` válido) de `workspace/.henke/exec_log.jsonl` são rejeitadas incondicionalmente por `audit_ledger.py` (`exit 2`), impedindo `henke exec` e `audit_ledger` sem apagar histórico (`ledger reset` destrutivo ao histórico contínuo). Requer mecanismo explícito, auditável, reversível e criptograficamente validado sem enfraquecer `tests/test_adversarial_round5.py` (`r4-A` / `snapshot` forjado segue rejeitado).
5. **Sidecars, âncoras históricas e normalização Windows (`rs_custody.py`, `event_store.py`):** `_legacy_repo_key` usa apenas `os.path.normcase`, perdendo chaves históricas gravadas com caixa Windows real (`e6b62976f4ad`), e `_anchor_filename_candidates` ainda inclui curinga `{safe}.json`. A restauração deve suportar chaves legadas com caixa real e normalizada mantendo estrito isolamento de ambiente (`state_dir`) e repositório (`repo_identity` + `_same_repo_path`), impedindo reutilização indevida entre clones, cópias ou ambientes distintos.

### P2 — Pipeline `auto`, Propagação de `repo_root`, Registro de Portões e `pre-commit`
6. **Mutação de `spec_path` pós-ancoragem (`henke/henke_auto.py:384-397`):** atualizar `spec_path`/`spec_sha256` em `<run>.json` após `write_anchor_sidecar` provoca `SIDECAR-FIELD-TAMPERED`.
7. **Escrita interna em `ANALISAR` (`henke/auto_gates.py:268`, `henke/cli_check.py:316,512`, `henke/henke_gates.py:376`):** paths hardcoded para `repo_root / ".henke"` ignoram `state_dir` externo / `--state-dir` e burlam `ANALISAR`.
8. **Propagação de `repo_root`, `--resume` e `sys.path` (`auto_kernel.py:165`, `auto_custody.py`, `auto_driver.py`, `cli_pipeline.py:57`, `henke_report.py:146`, `metaconfig_diff.py`):** `derive_run_outcome` omitia `repo_root`, `auto_custody` omitia `_sync_unstale_anchor`/`_load_resumed_auto_run`/`flow="auto"`, `auto_driver` falhava em `--resume` de `route_snapshot` sem `sha256`/`scope_paths`, e `metaconfig_diff.py` não forçava `_PKG_ROOT` na posição `0` de `sys.path`.
9. **Reconciliação `gate_registry.py` x `MODE_GATE_KEYS` (`gate_registry.py`, `cli_check.py`, `AGENTS.md`):** `MODE_GATE_KEYS` omitia `ui-craft` (apesar de executado por `cli_check.py` e previsto em `_NA_CAPABLE_GATES`), `tornado` declarava `takes_repo_positional=True` incorretamente (pois consome TSV + `--order`), e faltava partição exaustiva dos 17 portões de `GATES` entre portões por modo e portões auxiliares/sob demanda.
10. **`pre-commit --staged` em projetos consumidores existentes (`cli_check.py`, `hazard_scan.py`, `install_hook.py`):** `--staged` extraía e varria integralmente 10.266 arquivos (`> 2min`), travando commits limpos por passivo histórico em `.agents/skills/*` (`351` achados `hazard` e `41` `ui_craft`) e `src/` legado (`118` `hazard` e `82` `ui_craft`), além de deixar commits só de documentação em `ALL-GATES-N/A` ou desavisar baseline pré-hook existente.

### 1.1 Fora de Escopo (Proibido Tocar)
- Nenhuma inclusão de **Henke Guard** (`ROADMAP.md` §3) nem de funcionalidades do **Marco 5 / `5.2.0`** (PR `#16`).
- Nenhuma alteração retroativa na `5.1.0-rc.1` (`release/5.1.0-rc.1`, manifesto RC1 nem commits históricos).
- Nenhuma exclusão generalizada de diretórios (como `.agents/` ou `src/renderer`), nenhum reset destrutivo automático de ledger, nenhum relaxamento de thresholds (`--ceiling 6.0`, `--budget 5.0`, `--threshold 6.0`, pisos `60%`/`85%`/`90%`/`80%`), e nenhuma desativação de portões.
- Nenhuma alteração em repositórios protegidos (`workspace` de Missão 06, `ACTIVE/nucleon`, `missao-03-infinideep-recovery`, `henke-candidate-wave11`, `henke-skills`, `henke-skills-pr13-sprint`). Zero `git push`, merge remoto, criação de tag/release ou upload PyPI.

### 1.2 Prioridades de Desempate
1. Inviolabilidade de custódia e negação fail-closed contra evidências forjadas/inválidas > 2. Preservação integral dos ganhos da Operação Fênix (`ChildSupervisor`, `SCC=0`, isolamento externo `ANALISAR`, seleção de 61 skills, `winpath`, `coverage_ci`, `mutant_hunt`) > 3. Recuperação integral dos contratos Wave 10/11 R2 e operação real sem falso bloqueio em consumidores existentes > 4. Menor diff cirúrgico e limpo.

### 1.3 Alvo Objetivo & Critério de Parada
- Versão empacotável definida como **SemVer `5.1.0-rc.2`** / **PEP 440 `5.1.0rc2`** em `pyproject.toml`, `VERSIONING.md`, `CHANGELOG.md`, `ROADMAP.md`, `docs/USO_OFICIAL_E_OPERACAO.md`, `docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md` e `.henke/DECISOES.md`.
- Suíte completa `tests/` (com `coverage` e `PyYAML` ativos) + `tests/test_wave10_missao03_fixes.py` + `tests/test_wave11_approval_binding.py` + `tests/test_hotfix_5_1_0_rc2.py` + `validate_skills.py` + `evals/canaries*.py` + `evals/bench_corpus.py --strict` + `evals/coverage_ci.py` aprovados com `0` falhas.
- Bateria completa `RELEASE_POLICY.md` §1 (`spec_drift`, `contract_closure --require-touched`, `metaconfig_diff --spec`, `fence_check`, `coverage_ledger verify --min-pct 90`, `hazard_scan`, `assertless_scan`, `mutant_hunt --min-kill-rate 80`) verde (`exit 0`), grafo `SCC = 0`, `wheel` + `sdist` construídos em ambiente isolado com manifesto SHA-256 e validados fora do checkout + cópia descartável do InfiniDeep + parecer Goldfish independente em contexto limpo (Hydrogen XHigh).

## 2. Decisões Técnicas & Arquitetura

1. **P0 — `cli_exec_proc.py` + `metricas/a11y_scan.py`:**
   - Em `cli_exec_proc.py`, restaurar `_ANSI_RE`, `_strip_ansi`, `_extract_vitest_line`, `_VITEST_LINE_RE`, `_VITEST_COUNT_RE` e toda lógica multi-runner com rejeição de decoys/only-skipped da Wave 10 (`4aad402`), mantendo `_STDLIB_POPEN` e a delegação para `ChildSupervisor` em `_run_capture_tree`.
   - Em `a11y_scan.py`, restaurar o parser estrutural de tokens/pilha HTML/Vue/JSX da Wave 10/11 R2, preservando `_isoboot.py`.
2. **P1 — Custódia Manual & Vinculação (`rs_git.py`, `rs_custody.py`, `rs_mutations.py`, `rs_verify.py`, `run_state.py`, `henke_cli.py`):**
   - Mover `_tracked_dirty_snapshot` e helpers de parsing NUL para `henke/rs_git.py` usando `winpath.is_reparse_path`, reutilizados por `auto_kernel.py` e `rs_mutations.py` (`SCC = 0`, sem duplicação).
   - Restaurar `confine_repo_path`, `read_spec_digest_and_scope`, `manual_scope_sha256` e `amend_anchor_binding_scope` em `rs_custody.py` integrados a `resolve_filesystem_path`/`is_reparse_path`.
   - Em `rs_mutations.py` e `rs_verify.py`: manter `state_dir`, `_assert_not_analisar_internal` e `_validate_run_target` da Fênix, adicionando os parâmetros `scope_paths`, `prompt`, `driver`, `test_cmd` em `init_run` (`flow="manual"`), `expected_head` e `expected_spec_sha256` em `approve_run`, `_validate_approval_spec_and_binding` (comparando `repo` por `_same_repo_path`) e validação completa de `approval_binding` + spec + token em `verify_run_file`. Expor os flags em `run_state.py` e `_dispatch_approve_cli` em `henke_cli.py`.
3. **P1 — Transição Criptográfica Explícita, Auditável e Reversível para `exec_log.jsonl` v2:**
   - **Preservação byte-a-byte:** nem `henke ledger migrate-v2`, nem `cli_exec`, nem `henke ledger rollback-v2` reescrevem os bytes históricos de `.henke/exec_log.jsonl` ou `.henke/LEDGER.json`.
   - **`henke ledger migrate-v2 [--repo R] [--exec-log P] [--state-dir D] --reason <txt> [--allow-unanchored]`:**
     1) Valida estritamente as linhas `1..K` existentes em `exec_log.jsonl`: JSON íntegro, `prev_hash` encadeado desde `"0"*64`, `entry_hash` válido (`cand_pipe_v2` / `cand_pipe` legado / `cand_json1/2`), `stdout_sha256` hexa-64, `exit` inteiro, padrões não perigosos e, em toda linha v2 com `_CTX_FIELDS` que possua `snapshot`, **verificação criptográfica real** de que `snapshot == sha256(json({argv_resolvido, cwd, executavel_resolvido}, sort_keys=True))` (recusando entradas forjadas como `snapshot="aaaa..."` de `r4-A`).
     2) Verifica proveniência pelo `load_exec_tip(repo, state_root)` igual a `last_ehash` de `1..K` (`provenance="anchored_exec_tip"`, `certified=True`). Caso `--allow-unanchored` seja passado por ausência de prova histórica, exige autorização humana explícita (`--human-approved` e `--yes`/confirmação interativa + `--approver` + `--reason`) e grava `provenance="unanchored_exception_unverified"`, `certified=False` e `unverified=True`.
     3) Calcula `prefix_sha256` e `prefix_bytes` sobre os exatos bytes das linhas `1..K` e grava selo externo **HMAC-SHA256** (chave máquina-local em `secret_dir(repo)` e arquivo em `_config_dir()/ledger-v2-seals/<composite_key>.json`, custódia independente do repositório e dos arquivos protegidos) + registra evento `ledger_v2_migrated` em `events.jsonl` (respeitando confinamento `ANALISAR`). Atualiza o `exec-tip` composto primário apenas quando `provenance=="anchored_exec_tip"`, somente legado existia e `tip == sealed_tip`.
   - **`audit_ledger.py` & `cli_exec.py`:** sem selo válido para `(eff_repo, eff_state)`, qualquer v2+`_CTX_FIELDS` segue recusado (`"cadeia v2..."`, mantendo 100% de `tests/test_adversarial_round5.py:81`). Com selo HMAC válido, `verify_prefix_bytes_sha256 == seal["prefix_sha256"]` e `tip_at_K == seal["sealed_tip"]` validam o prefixo `1..K` em `cand_pipe_v2` **somente quando `seal["certified"] is True` e `seal["provenance"] == "anchored_exec_tip"`** (linhas `> K` exigem estritamente **v3 JSON** `cand_json1`/`cand_json2`). Selos `--allow-unanchored` (`certified=False`) **jamais** convertem ausência de prova histórica em certificação: `audit_ledger` e `verify_exec_log` permanecem identificando explicitamente `UNANCHORED-HISTORY-EXCEPTION [UNVERIFIED]` e falhando a certificação (`exit 1`). Qualquer adulteração em bytes `1..K`, substituição do selo, replay em prefixo truncado/alterado ou uso cruzado entre repositórios/`state_dir`s falha fechado (coberto em `tests/test_hotfix_5_1_0_rc2.py`).
   - **`henke ledger rollback-v2 [--repo R] [--state-dir D] --reason <txt>`:** remove o selo externo e registra evento `ledger_v2_rollback`, revertendo a verificação imediatamente ao modo estrito v3 sem alterar `.henke/exec_log.jsonl`.
4. **P1 — Sidecars Históricos, Isolamento Cross-Repo/Ambiente & Normalização Windows (`rs_custody.py`, `event_store.py`):**
   - Gerar variantes históricas de chave de caminho tanto com `resolve_filesystem_path` (preservando caixa Windows real, ex.: `E:\...` -> `e6b62976f4ad`) quanto com `os.path.normcase` (`e:\...`).
   - Preservar isolamento estrito por `(repo, state_dir)` para todos os sidecars `5.1.0+` (registros contendo `"state_dir"` em `anchors/`, `exec-tips/`, `evidence-manifest/`, `events-tips/`), rejeitando qualquer divergência em `state_dir`, `repo_identity` ou `_same_repo_path`.
   - Para sidecars **históricos pré-`5.1.0` sem `"state_dir"`**: proibir leitura a partir de qualquer `state_dir` não-padrão (`_uses_default_state_dir` obrigatório), remover o curinga `{safe}.json` sem prefixo quando `repo_root` for informado e exigir simultaneamente `repo_identity == repo_identity(repo_r)` (quando presente) e `_same_repo_path(data["repo"], repo_r)` em `anchors/`, `exec-tips/`, `events-tips/` e `evidence-manifest/`, bloqueando reutilização indevida entre outros repositórios, clones ou ambientes.
5. **P2 — Estabilização `auto`, `report`, `metaconfig`, `gate_registry` e `--staged`/`pre-commit`:**
   - **`henke_auto.py` / `auto_*` / `cli_pipeline.py` / `henke_report.py` / `metaconfig_diff.py`:** remover mutação de `spec_path`/`spec_sha256` após `init_run` (`henke_auto.py:384-397`); corrigir `tests_ev_dir` (`auto_gates.py:268`), `--record-run` (`cli_check.py:316,512`) e `load_anchor_sidecar(..., state_root=...)` (`henke_gates.py:376`) para honrar `state_dir` externo e bloquear escrita interna em `ANALISAR`; passar `repo_root` em todas as chamadas de `derive_run_outcome`; restaurar `_sync_unstale_anchor`, `_load_resumed_auto_run` e `"flow": "auto"` em `auto_custody.py`; tornar `_verify_route`/`_dispatch_driver` em `auto_driver.py` tolerantes a `route_snapshot` retomado após aprovação válida sem `sha256` mantendo falha fechada em entradas inválidas não-vinculadas; inserir `_PKG_ROOT` na posição `0` em `metaconfig_diff.py`.
   - **`gate_registry.py` + `AGENTS.md` + `henke_gates.py` + `cli_check.py`:** incluir `"ui-craft"` em `MODE_GATE_KEYS["ANALISAR"]`, `"EXECUTAR"` e `"EXECUTAR_COMPOUND"`; corrigir `GATES["tornado"].takes_repo_positional = False` e `_cmd_gate`; declarar `AUXILIARY_GATE_KEYS` (`bootstrap`, `custody`, `ledger`, `crap`, `tornado`) garantindo partição exaustiva dos `17` portões; espelhar na tabela de `AGENTS.md` §2.
   - **`cli_check.py --staged` + `hazard_scan.py --na-on-empty` + `install_hook.py`:** em `--staged` sobre repo com `HEAD` e `staged_list` não-vazia, manter todas as verificações integrais do índice (`write-tree`, `ls-tree` vs `archive` contra `export-ignore`, ADS/nomes reservados Win32, colisões Unicode/case, `__henke_proto__`, `bootstrap`, `spec_drift --staged-index`, `contract_closure`, bloqueio integral de `.env*`/chaves/credenciais em todos os rastreados do índice) e executar `hazard_scan --na-on-empty`, `assertless_scan`, `a11y_scan` e `ui_craft_scan` sobre `staged_only_root`, registrando `staged_integrity` (`exit 0` quando todas as invariantes passam), enquanto os comandos repo-wide (`henke check` sem `--staged` e `henke gate`) permanecem integrais. Caso qualquer arquivo novo (`A`) tenha achados, bloquear (`exit 1`). Em arquivo **modificado (`M`)** com achados, comparar o snapshot staged contra `git show HEAD:<rel>` combinando: (a) contagem multiconjunto `Counter[(arquivo_rel, regra, linha_codigo_strip)]` e total de severidade/ocorrências (`count_staged > count_head` ou agravamento -> `exit 1`), e (b) mapeamento de linhas alteradas via `git diff --cached -U0` (`added_hunk_lines`): **qualquer ocorrência em linha tocada/adicionada pelo diff ou qualquer duplicação/agravamento — inclusive de linhas textualmente idênticas — bloqueia o commit (`exit 1`)**; somente dívida preexistente intocada fora das hunks modificadas sem aumento de multiplicidade nem severidade é reportada como `[HISTORICAL-DEBT]`. Em `install_hook.py`, emitir aviso explícito quando `.henke/gate-baseline.json` pré-existir.

## 3. Contratos de Tipos, Entrada & Saída

- `henke.cli_exec_proc.parse_test_runner_output(stdout_text: str, stderr_text: str = "") -> tuple[int, int]`
- `henke.metricas.a11y_scan.scan_a11y_content(content: str, loc_prefix: str) -> list[tuple[str, str, str]]`
- `henke.rs_custody`: `confine_repo_path`, `read_spec_digest_and_scope`, `manual_scope_sha256`, `amend_anchor_binding_scope`, `write_v2_seal`, `load_v2_seal`, `remove_v2_seal`.
- `henke.rs_mutations`: `init_run(..., *, scope_paths=None, prompt=None, driver=None, test_cmd=None) -> Path` e `approve_run(..., expected=None, expected_head=None, expected_spec_sha256=None) -> dict`.
- CLI `henke ledger migrate-v2` / `henke ledger rollback-v2`, `henke run init [--scope ... --prompt ... --driver ... --test-cmd ...]`, `henke approve [--expected-head ... --expected-spec-sha256 ...]`.
- `henke.gate_registry`: `GATES` (17 portões), `MODE_GATE_KEYS`, `MODE_GATES`, `AUXILIARY_GATE_KEYS` (união exata de chaves = `set(GATES)`).
- Bilateralidade e proveniência (`PROTOCOLO.md` §1/§2/§6/§10, `RELEASE_POLICY.md` §1/§3): zero exclusões generalizadas, zero reset destrutivo automático, zero relaxamento de thresholds, pares RED/GREEN obrigatórios por defeito corrigido em `tests/test_hotfix_5_1_0_rc2.py` + preservação Wave 10/11 R2 + Fênix.

## 4. Escopo Declarado (Arquivos e Símbolos a Tocar)

- `.henke/DECISOES.md`
- `.henke/DIARIO.md`
- `AGENTS.md`
- `CHANGELOG.md`
- `ROADMAP.md`
- `VERSIONING.md`
- `docs/USO_OFICIAL_E_OPERACAO.md`
- `docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md`
- `docs/audit/coverage_ledger.json`
- `docs/designs/spec-hotfix-5-1-0-rc2.md`
- `pyproject.toml`
- `henke/audit_ledger.py`
- `henke/auto_custody.py`
- `henke/auto_driver.py`
- `henke/auto_gates.py`
- `henke/auto_kernel.py`
- `henke/cli_check.py`
- `henke/cli_exec.py`
- `henke/cli_exec_proc.py`
- `henke/cli_pipeline.py`
- `henke/event_store.py`
- `henke/gate_registry.py`
- `henke/henke_auto.py`
- `henke/henke_cli.py`
- `henke/henke_gates.py`
- `henke/henke_report.py`
- `henke/install_hook.py`
- `henke/metricas/a11y_scan.py`
- `henke/metricas/hazard_scan.py`
- `henke/metricas/metaconfig_diff.py`
- `henke/rs_custody.py`
- `henke/rs_git.py`
- `henke/rs_mutations.py`
- `henke/rs_verify.py`
- `henke/run_state.py`
- `tests/test_fenix_lote2_kernel.py`
- `tests/test_hotfix_5_1_0_rc2.py`
- `tests/test_wave10_missao03_fixes.py`
- `tests/test_wave11_approval_binding.py`

## 5. Pontes de Contrato

- ponte: `henke/cli_exec_proc.py::parse_test_runner_output -> tests/test_wave10_missao03_fixes.py`
- ponte: `henke/metricas/a11y_scan.py::scan_a11y_content -> tests/test_wave10_missao03_fixes.py`
- ponte: `henke/rs_custody.py::confine_repo_path -> henke/rs_mutations.py`
- ponte: `henke/rs_custody.py::manual_scope_sha256 -> henke/rs_verify.py`
- ponte: `henke/rs_custody.py::write_v2_seal -> henke/henke_cli.py`
- ponte: `henke/rs_custody.py::load_v2_seal -> henke/audit_ledger.py`
- ponte: `henke/rs_git.py::_tracked_dirty_snapshot -> henke/auto_kernel.py`
- ponte: `henke/rs_mutations.py::approve_run -> tests/test_wave11_approval_binding.py`
- ponte: `henke/run_state.py::derive_run_outcome -> henke/cli_pipeline.py`
- ponte: `henke/run_state.py::derive_run_outcome -> henke/henke_report.py`
- ponte: `henke/run_state.py::derive_run_outcome -> henke/auto_gates.py`
- ponte: `henke/gate_registry.py::AUXILIARY_GATE_KEYS -> tests/test_fenix_lote2_kernel.py`
- ponte: `henke/rs_custody.py::remove_v2_seal -> tests/test_hotfix_5_1_0_rc2.py`

## 6. Casos de Borda & Matriz Pre-Mortem de 40 Anos (Estadista)

1. **Queda de Energia / Crash em Selagem v2 (`[MECÂNICO]`):** `write_v2_seal` usa `atomic_write_bytes` em `_config_dir()/ledger-v2-seals/` fora do repo; `.henke/exec_log.jsonl` e `.henke/LEDGER.json` nunca são reescritos in-place; falha antes do commit de selo deixa o estado 100% íntegro e reversível.
2. **Escala 100x / Repos Consumidores Grandes (`[MECÂNICO]`):** `--staged` evita materializar e escanear milhares de arquivos inalterados (ex.: `.agents/skills/*`), executando em ~segundos sobre o snapshot staged enquanto compara apenas arquivos modificados com exit 1 contra `HEAD`.
3. **Direção de Dependência (`[MECÂNICO: fence_check.py]` + `SCC=0`):** `rs_git.py` segue como folha de infraestrutura (`winpath`/`state_paths`); `gate_registry.py` segue folha acíclica; zero ciclo estático entre módulos de `henke/`.
4. **Adulteração ou Replay de Selo/Sidecar (`[MECÂNICO]`):** selo v2 porta HMAC-SHA256 com chave independente em `secret_dir(repo)` + `prefix_sha256` exato + `sealed_tip` + `provenance`/`certified` + validação `snapshot` linha a linha (`--allow-unanchored` exige autorização humana explícita e permanece `certified=False` / `[UNVERIFIED]`, nunca certificando histórico ausente); sidecars `5.1.0+` e legados mantêm isolamento estrito contra replay cross-repo e cross-`state_dir`.
5. **Falsificabilidade Bilateral (`[MECÂNICO]`):** todos os defeitos P0/P1/P2 têm provas RED->GREEN e controles negativos/hostis em `tests/test_wave10_missao03_fixes.py`, `tests/test_wave11_approval_binding.py` e `tests/test_hotfix_5_1_0_rc2.py`.

## 7. Ledger Esperado de Comandos

- `python henke/spec_drift.py --repo . --spec docs/designs/spec-hotfix-5-1-0-rc2.md --expected-hash <sha256> --against 7590b632f35dfdb82fe5eb9a831eeb10b2704e5e`
- `python henke/metricas/contract_closure.py --repo . --spec docs/designs/spec-hotfix-5-1-0-rc2.md --against 7590b632f35dfdb82fe5eb9a831eeb10b2704e5e --require-touched`
- `python henke/metricas/metaconfig_diff.py --repo . --against 7590b632f35dfdb82fe5eb9a831eeb10b2704e5e --spec docs/designs/spec-hotfix-5-1-0-rc2.md`
- `python henke/metricas/fence_check.py ...` e `python henke/metricas/coverage_ledger.py verify docs/audit/coverage_ledger.json --root . --min-pct 90`
- `python -m unittest discover -s tests -v` (com `coverage` + `PyYAML`), `python -m unittest tests.test_wave10_missao03_fixes tests.test_wave11_approval_binding tests.test_hotfix_5_1_0_rc2 -v`
- `python evals/canaries.py`, `python evals/canaries_metricas.py`, `python evals/canaries_wave7.py`, `python evals/bench_corpus.py --strict`, `python evals/coverage_ci.py`
- `python henke/metricas/mutant_hunt.py ... --min-kill-rate 80`
- `python -m build --sdist --wheel` em ambiente isolado + testes fora do checkout + cópia descartável do InfiniDeep Studio

## 8. O que NÃO será verificado (Limitações Conhecidas Pós-RC2)

- Execução remota no **GitHub Actions** (`ubuntu-latest` / `macos` / `windows-latest` × Python `3.10`/`3.11`/`3.12`) — bloqueada nesta etapa local sem `git push` autorizado.
- Execução nativa em **Linux** e **macOS** neste host Windows (apenas Windows `3.12` local poderá ser medido fisicamente aqui; Linux/macOS dependerão de CI remoto autorizado após entrega local).
- Suíte completa Node/Vitest ou build Electron empacotado completo do InfiniDeep Studio dentro desta entrega (salvo invocação focalizada autorizada em cópia descartável na validação).
