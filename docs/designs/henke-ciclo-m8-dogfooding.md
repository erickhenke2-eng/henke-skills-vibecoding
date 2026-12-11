# Design Spec — Ciclo M8: defeitos de dogfooding, ENV template e cobertura real

**Spec-hash binding:** este documento é a spec de referência do `spec_drift.py` e do `contract_closure.py`. Alterá-la após aprovação invalida a aprovação.

## 1. Contexto & Problema

O fechamento M7d provou quatro defeitos estruturais do próprio `henke-skills` (dossiê M7 congelado, `MANIFESTO.sha256` `A7117D09...`) e um falso-positivo de segurança:

1. **Impasse `metaconfig_diff` × `contract_closure --require-touched`:** `henke exec` escreve `.henke/LEDGER.json` (`henke/cli_exec.py:480-507`), que `henke/metricas/metaconfig_diff.py:114` trata como custódia exigindo declaração no §4 (`:510,:530`), mas `henke/spec_drift.py` exclui `LEDGER.json` dos tocados. Declarar no §4 quebraria o `contract_closure`.
2. **`ratchet` sem waiver estruturado:** com baseline por-arquivo correto (`metrics --per-file`), `ratchet.py` sai `rc=1` (`BUDGET-BUST 78/81 = 96.3% > 5.0%`, teto 6) mesmo sem regressão — a dívida histórica aceita (`docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md` / ADR-007) não tem forma executável, então qualquer run com `ratchet` obrigatório deriva `failed`.
3. **`henke check --record-run` grava só 7 portões:** `ratchet`, `fence_check`, `metaconfig_diff` e `mutant_hunt` nunca são registrados, e `derive_run_outcome` fica `blocked` por obrigatórios ausentes.
4. **`gate_pipeline.py -Es` em checkout não instalado:** a forma manual do pipeline funciona, mas sob `-Es` o subprocesso não encontra o pacote `henke` no checkout isolado.
5. **Falso-positivo `ENV-COMMITTED`:** `henke/cli_check.py:556-569` e `henke/metricas/hazard_scan.py:1724-1732` bloqueiam qualquer `.env*` rastreado, inclusive `.env.example` 100% vazio (confirmado no `anime-build`: 27/27 chaves vazias). O hook precisou ser removido do `anime-build`.
6. **Cobertura real não medida na candidata:** a tentativa M7 de suíte sob coverage terminou `rc=0` nos testes mas `coverage json/lcov rc=1` (`No source for code` em temporário removido); sem baseline oficial comparável, `coverage=0` segue NÃO-VERIFICADO.

### 1.1 Fora de Escopo (Proibido Tocar)

- `E:/Repositorios/ACTIVE/henke-skills`, CLI global `pipx`, hooks instalados e `anime-build`: intocados até `APPROVED` em auditoria cega da Argos sobre o dossiê congelado.
- Relaxar `--ceiling 6.0`, `--budget 5.0`, pisos de cobertura 60/85, população ou fórmula CRAP.
- Destrackear `.env.example` do Git ou afrouxar bloqueio para segredo real, `.env`, `.env.local`, `.env.production`, chaves/certificados.
- `push`, PR, merge remoto, CI remoto, tag; `codex` (402).
- Mutação completa `76/76`, POSIX/Linux/macOS, Python `< 3.12` (fora da rodada; registrar em "O que NÃO foi verificado").

### 1.2 Prioridades de Desempate

1. Corretude/segurança (nenhum falso-verde novo; adulteração manual continua vermelha).
2. Corte de escopo (só os 6 itens do §1; menor diff que resolve por completo).
3. Contrato mensurável (cada item com prova bilateral: caminho permitido `rc=0` e proibido `rc=1`).
4. Preferência estética por último.

### 1.3 Alvo Objetivo & Critério de Parada

Parada quando, na candidata isolada, com Python 3.12 local:

1. `henke exec` seguido de `metaconfig_diff` e `contract_closure --require-touched` saem `rc=0`; adulteração manual de `.henke/LEDGER.json` sem entrada no `exec_log` sai `rc=1`.
2. `ratchet` com waiver estruturado sai `rc=0` sobre a dívida ADR-007 declarada e `rc=1` diante de regressão/novo arquivo não waivado; `--ceiling 6.0 --budget 5.0` intactos no código e no `--help`.
3. `henke check --record-run <run>` grava os 10 portões `EXECUTAR` (6 M6 + `ratchet`, `fence_check`, `metaconfig_diff`, `mutant_hunt`), cada um com linha no `exec_log.jsonl` e `stdout_sha256` conferível; insumo ausente vira erro explícito, nunca `verified` silencioso.
4. `gate_pipeline.py` (`ratchet` e `fence`) sob `-Es` em checkout não instalado sai `rc=0` com veredito do portão; coletor falho/`SKIP-PARSE` continua `rc=2`.
5. `.env.example`/`.env.sample`/`.env.template` com 100% das chaves vazias ou placeholder inócuo não geram `ENV-COMMITTED` nos dois sítios; qualquer valor preenchido gera; `.env*` real e sufixos de chave geram sempre.
6. Cobertura oficial (`evals/coverage_ci.py`) mede `> 0` na candidata com `coverage.json` final; suíte completa `rc=0`; `henke run verify` deriva `verified` real.
7. Nenhum arquivo fora do §4 tocado (`spec_drift` e `contract_closure --require-touched` `rc=0` contra a base `ad6180f`).

## 2. Decisões Técnicas & Arquitetura

### 2.1 LEDGER.json é artefato de runtime do próprio `henke exec`

`LEDGER.json` só é tolerado pelo `metaconfig_diff` quando a escrita é a do escritor canônico: entrada correspondente presente no `exec_log.jsonl` com cadeia válida (`audit_ledger.verify_exec_log`). Mudança manual sem esse vínculo continua `rc=1`. Não declarar `LEDGER.json` no §4 (o `spec_drift` o exclui dos tocados por desenho). Se o vínculo via `exec_log` for inviável, a alternativa exige a mesma prova bilateral e veto explícito da Argos — nunca exclusão cega do arquivo da custódia.

### 2.2 Waiver do ratchet é declaração estruturada, não booleano

A dívida aceita passa a ser declarada em dado estruturado versionado (`.henke/POLICY.json` e/ou o inventário de `docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md`): lista de arquivos, com referência ADR-007 e justificativa por arquivo. O `ratchet.py` desconta do orçamento somente arquivos waivados casando baseline e atual; arquivo novo acima do teto, regressão fora da lista e waiver sem justificativa continuam `rc=1`. População, fórmula e limites não mudam.

### 2.3 `check --record-run` registra tudo que executou — e executa os obrigatórios

`_record_check_evidence` (`cli_check.py:356`) já grava linha canônica + `stdout_sha256` por portão: o defeito é a seleção a montante. O `check` passa a incluir os 4 portões faltantes quando seus insumos existem (baseline `.henke/ratchet-baseline.tsv`, `.henke/fence.json`, spec+HEAD para `metaconfig_diff`, diff Python para `mutant_hunt` honesto `n/a`). Insumo obrigatório ausente quando a run exige o portão = erro explícito `rc≠0`, nunca ausência silenciosa.

### 2.4 `-Es` preservado; o caminho do checkout é que chega ao filho

Nenhum subprocesso perde `-Es`. O conserto garante que coletor e portão-filhos encontrem o código do próprio checkout (diretório do script/`sys.path` do checkout) sem depender de instalação nem do cwd. Controles de isolamento existentes (respawn `-Es`, recibos, `SKIP-PARSE → 2`) ficam intactos.

### 2.5 Template `.env` seguro é propriedade do conteúdo, não do nome

Permissão somente para exatamente `.env.example`, `.env.sample`, `.env.template` cujas chaves estão 100% com valor vazio ou placeholder inócuo declarado (ex.: vazio, `changeme`/`example`/`placeholder` sem valor real — lista fechada no código e no teste). Uma única chave preenchida reprova o arquivo inteiro. O parser é o mesmo conceito nos dois sítios; divergência entre eles é defeito.

### 2.6 Cobertura: causa antes de conserto

Diagnosticar a falha `No source for code`/travamento na coleta atual (provável fonte temporária removida antes do relatório) e só então corrigir o ponto exato — sem combinar fragmentos de tentativas distintas nem rebaixar pisos. Medição final é uma execução só, oficial, na candidata.

### 2.7 Emenda — Custódia de `.henke/ratchet-baseline.tsv` (Opção A, decisão do Mark)

O arquivo `.henke/ratchet-baseline.tsv` (capturado a partir do baseline congelado `ad6180f`) é exigido pelo `henke check --record-run` para executar o portão obrigatório `ratchet` sem falha por insumo ausente (`rc=2`). Conforme decisão do Mark (Opção A), o caminho entra no §4 desta spec e o vínculo criptográfico é refeito por uma nova run limpa (`m8-20261210-r2`) via `henke run init`, preservando intactos `m8-20261210.json` e seus sidecars.

## 3. Contratos de Tipos, Entrada & Saída

| Superfície | Contrato |
|---|---|
| `metaconfig_diff.py` | `rc=0` LEDGER de runtime vinculado ao `exec_log` válido; `rc=1` adulteração manual ou metaconfig tocado sem §4 |
| `ratchet.py` | defaults `--ceiling 6.0 --budget 5.0` intactos; `rc=0` só com waiver estruturado cobrindo exatamente a dívida; `rc=1` regressão/novo não waivado |
| `henke check --record-run` | 10 portões `EXECUTAR` registrados com `exec_log_seq` + `stdout_sha256`; obrigatório sem insumo = `rc≠0` explícito |
| `gate_pipeline.py` | `rc` = veredito do portão (0/1) ou `3` n/a fence; `2` = infra/coletor — sob `-Es`, sem instalação |
| `ENV-COMMITTED` (2 sítios) | template 100% vazio/inócuo = sem hit; valor preenchido, `.env*` real, chaves `.pem/.key/id_*` = hit sempre |
| `coverage_ci.py` | `coverage.json` final com percentual `> 0`; pisos 60/85 sem alteração |

## 4. Escopo Declarado (Arquivos e Símbolos a Tocar)

- `henke/metricas/metaconfig_diff.py`
- `henke/spec_drift.py`
- `henke/cli_exec.py`
- `henke/metricas/ratchet.py`
- `henke/gate_pipeline.py`
- `henke/henke_gates.py`
- `henke/cli_check.py`
- `henke/metricas/hazard_scan.py`
- `henke/repo_signals.py`
- `henke/rs_verify.py`
- `evals/coverage_ci.py`
- `.henke/POLICY.json`
- `.henke/ratchet-baseline.tsv`
- `docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md`
- `tests/test_m8_dogfooding.py`
- `tests/test_metric_gates.py`
- `tests/test_gates.py`
- `tests/test_check_aggregation.py`
- `tests/test_gate_exec_binding.py`
- `tests/test_exec_contract.py`
- `tests/test_coverage_ci.py`
- `docs/designs/henke-ciclo-m8-dogfooding.md`

## 5. Pontes de Contrato

- ponte: `henke/metricas/metaconfig_diff.py::main -> tests/test_m8_dogfooding.py`
- ponte: `henke/metricas/ratchet.py::main -> tests/test_m8_dogfooding.py`
- ponte: `henke/gate_pipeline.py::main -> tests/test_m8_dogfooding.py`
- ponte: `henke/cli_check.py::_check_staged_sensitive_paths -> tests/test_m8_dogfooding.py`
- ponte: `henke/cli_check.py::_record_check_evidence -> tests/test_m8_dogfooding.py`

## 6. Casos de Borda & Matriz Pre-Mortem de 40 Anos (Estadista)

1. **Crash parcial** (`[MECÂNICO]`): escrita de LEDGER/evidência continua atômica (tmp+replace, nome exclusivo); falha no meio não deixa verde nem LEDGER órfão aceito.
2. **Escala** (`[PROSA]`): waiver é lista finita lida uma vez; parse do template `.env` é por linha, sem carregar segredos para log/erro.
3. **Direção de dependência** (`[MECÂNICO: fence_check.py]`): camadas `tests→evals→henke` do `.henke/fence.json` intactas; portões não passam a importar testes.
4. **Migração de estado** (`[MECÂNICO]`): baselines/runs antigos seguem legíveis; waiver novo sem declaração = comportamento antigo `rc=1`, nunca `rc=0` por omissão.
5. **Falsificabilidade bilateral** (`[MECÂNICO]`): para cada item do §1.3 existe controle verde (permitido) e controle vermelho (proibido) no mesmo arquivo de teste; um lado só não fecha o item.

## 7. Ledger Esperado de Comandos

- `python -m pytest tests/test_m8_dogfooding.py -q`
- `python henke/spec_drift.py --spec docs/designs/henke-ciclo-m8-dogfooding.md --against ad6180f4a8be0525b7a1add23258871a12a62e65`
- `python henke/metricas/contract_closure.py --spec docs/designs/henke-ciclo-m8-dogfooding.md --repo . --require-touched`
- `python evals/coverage_ci.py --repo . --out <dir-externo>`
- `henke exec -- python -m pytest tests -q` (suíte completa via escritor canônico)
- `henke check --record-run <run-m8>` + `henke run verify <run-m8> --json`

## 8. O que NÃO será verificado

- Mutação completa `76/76`; POSIX/Linux/macOS; Python `< 3.12`.
- `push`, PR, CI remoto, merge e tag no GitHub.
- Instalação nos 4 repos, atualização do CLI global `pipx` e skills em `.gemini`: fora até `APPROVED` da Argos.
- GUI e comportamento do hook em commit real nos repos dos apps (Etapa 4, pós-auditoria).

## 9. Aprovação

- Run M8 iniciada sobre esta spec com binding aprovado antes da primeira edição de código (Etapa 1).
- Correções (Etapa 2): Volund, somente arquivos do §4, sem `codex`.
- Verificação física (Etapa 3): Caronte; dossiê congelado com `MANIFESTO.sha256`.
- Auditoria cega (Etapa 3): Argos recebe somente spec, diff, dossiê e manifesto. Sem `APPROVED`, nenhuma Etapa 4.
