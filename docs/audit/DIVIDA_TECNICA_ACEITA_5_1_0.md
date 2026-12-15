# Dívida Técnica Residual Aceita — Série `5.1.0` (`docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md`)

- **Versão Alvo:** `5.1.0-rc.2` (PEP 440: `5.1.0rc2`) -> `5.1.0` GA
- **Commit Base na `main`:** `7590b632` (integração controlada Fênix RC1 + PR #15 + PR #17; origem `release/5.1.0-rc.2`)
- **Decisão Vinculada:** `ADR-007` em `.henke/DECISOES.md` e política normativa em `RELEASE_POLICY.md`
- **Fonte Primária das Medições:** relatório forense `RELATORIO_RATCHET_CRAP_DIVIDA_TECNICA.md` e `ratchet_crap_metrics.json` (comparando `main` `5.0.0` `b54bb6d9`, `PR #13` `b2f8f649` e a árvore certificada da Operação Fênix)

---

## 1. Princípio de Custódia: Aceite Explícito Sem Desligar Portões Nem Relaxar Limiares

Em conformidade estrita com o **Protocolo Henke v5.0** (`PROTOCOLO.md` §1, §6 e §10), este documento (`docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md`) formaliza de maneira transparente a dívida técnica estrutural herdada pela série `5.1.0` sob quatro garantias invioláveis:

1. **Zero portões desabilitados:** `henke/metricas/ratchet.py` e `henke/metricas/crap_score.py` permanecem ativos, íntegros e distribuídos na suíte.
2. **Zero relaxamento de thresholds:** os limiares canônicos `--ceiling 6.0`, `--budget 5.0` (`ratchet.py`) e `--threshold 6.0` / `30.0` (`crap_score.py`) permanecem inalterados no código-fonte.
3. **Zero fatiamento mecânico artificial (Anti-Goodhart):** foram integralmente rejeitados os 29 arquivos picotados da sprint anterior (`sprint_mechanical_slicing_rejected = true`), nos quais a complexidade essencial havia sido apenas pulverizada em dezenas de micro-funções acopladas (como relays de 16 argumentos posicionais em `auto_gates.py` e 33 micro-wrappers de 3 linhas em `mutant_hunt.py`).
4. **Zero camuflagem de falhas:** a distinção entre passivo histórico herdado e código introduzido na Operação Fênix é registrada publicamente com números verificáveis.

---

## 2. Distinção Obrigatória: Passivo Histórico Aceito vs. Mudanças Novas da Operação Fênix

### 2.1 (a) Passivo Histórico Aceito (Herdado de `main` `b54bb6d9` / `PR #13` `b2f8f649`)

Os motores de análise estática poliglota, auditoria criptográfica de cadeia e orquestração transacional da Suíte Henke já operavam acima do teto estrito `6.0` antes da Operação Fênix, pois inspecionam dezenas de padrões ortogonais de AST/tokens em passe único sobre o mesmo cursor léxico/sintático:

- **`ratchet.py --ceiling 6.0 --budget 5.0`:**
  - Runtime `henke/`: **`68/74` arquivos (`91,89%`)** acima do teto `6,0` (frente ao orçamento nominal `--budget 5.0` de `5,0%`), reduzido em relação a `main` (`66/68 = 97,06%`) e ao `PR #13` (`68/71 = 95,77%`).
  - Escopo expandido `henke/` + `evals/`: **`74/81` arquivos (`91,36%`)** acima do teto `6,0`.
- **`crap_score.py` sobre as `996` funções pontuadas em `henke/`:**
  - Limiar `--threshold 6.0` (regime agente): **`448/996` funções (`44,98%`)** acima de `6,0` pela cobertura por arquivo (`repo_signals.py`), ou **`453/996` (`45,48%`)** pela cobertura exata de linhas AST (`476/1071 = 44,44%` em `henke/` + `evals/`). Pela identidade $\text{CRAP}(m) = \text{comp}(m)^2(1 - \text{cov}/100)^3 + \text{comp}(m)$, toda função com `McCabe >= 7` possui `CRAP >= 7,0 > 6,0` mesmo com `100%` de cobertura.
  - Limiar `--threshold 30.0` (referência clássica Savoia & Evans): **`79/996` funções (`7,93%`)** com `CRAP > 30,0` pela cobertura por arquivo (`100/996 = 10,04%` pela cobertura exata de linhas AST).
- **Concentração nos analisadores e verificadores monolíticos de passe único:**
  - `henke/metricas/hazard_scan.py::scan_file` (`McCabe = 167`, `cov = 83,0%`) e `_py_ast_findings` (`McCabe = 130`, `cov = 83,0%`);
  - `henke/cli_check.py::_cmd_check` (`McCabe = 158`, `cov = 74,0%`);
  - `henke/metricas/coverage_ledger.py::verify_ledger` (`McCabe = 133`, `cov = 74,0%`);
  - `henke/cli_exec.py::_cmd_exec` (`McCabe = 116`, `cov = 76,0%`);
  - `henke/auto_audit.py::_audit_driver_changes` (`McCabe = 94`), `henke/rs_verify.py::verify_run_file` (`McCabe = 87`, `cov = 74,0%`), `henke/henke_cli.py::main` (`McCabe = 87`, `cov = 86,0%`), `henke/metricas/scan_manifest.py::run_incremental_scan` (`McCabe = 75`, `cov = 86,0%`) e `henke/metricas/assertless_scan.py::classify` (`McCabe = 57`, `cov = 82,0%`).

**Status de Governança:** **Formalmente aceito para a série `5.1.0`**, mantido sob vigilância contínua sem desabilitar portões nem adulterar limiares, com plano de redução orgânica por tabelas declarativas na série `5.2.0+` (`ROADMAP.md` §2).

---

### 2.2 (b) Mudanças Novas da Operação Fênix (`b2f8f649..8f8a35e4`)

A auditoria diferencial das mudanças introduzidas pela Operação Fênix comprova **zero regressões funcionais ou arquiteturais** e evolução global positiva dos indicadores estruturais:

| Indicador Estrutural (`henke/`) | `main` (`5.0.0`, `b54bb6d9`) | `PR #13` (`b2f8f649`) | `Fênix` / `main` (`8f8a35e4`) | Direção |
|---|---:|---:|---:|---|
| Mediana de complexidade (`p50`) | `5,0` | `5,0` | **`5,0`** (`611/996 = 61,35% <= 6`) | Estável (`<= 6,0`) |
| Média global de complexidade | `9,24` | `9,15` | **`9,22`** | Melhora vs `main` (`9,24 -> 9,22`) |
| Fração de funções `McCabe > 6` | `314/801` (`39,20%`) | `359/918` (`39,11%`) | **`385/996` (`38,65%`)** | Melhora (`39,20% -> 38,65%`) |
| Módulos `worst_crap > 6,0` | `66/68` (`97,06%`) | `68/71` (`95,77%`) | **`68/74` (`91,89%`)** | Melhora (`97,06% -> 91,89%`) |

1. **Reduções reais e orgânicas de complexidade máxima:**
   - `henke/henke_router.py`: **`96 -> 63`** (`-33` vs `PR #13`, `-29` vs `main`, `cov = 87,0%`) via extração coesa de `henke/skill_selection.py` (`cov = 99,0%`) e cache de padrões (`~276s -> ~12,1s`).
   - `henke/cli_ops.py`: **`16 -> 5`** (`-11`, `cov = 83,0%`, **`worst_crap = 5,12 <= 6,0`**).
   - `evals/bench_corpus.py`: **`59 -> 51`** (`-8`), `henke/security_signals.py`: **`24 -> 20`** (`-4`, `cov = 96,0%`) e `henke/metricas/mutant_hunt.py`: **`28 -> 27`** (`-1`, `cov = 84,0%`).
   - Novos módulos fundacionais criados abaixo do teto `6,0`: `henke/__init__.py` (`CRAP = 0,0`), `henke/gate_registry.py` (`CRAP = 3,0`, `Tarjan SCC = 0`) e `henke/skills_manifest.py` (`CRAP = 4,0`).
2. **Natureza estritamente defensiva dos ramos adicionados:**
   - Nos módulos onde `max_complexity` aumentou (`+1` a `+26` ramos), 100% dos incrementos correspondem exclusivamente a guardas determinísticas *fail-closed* de segurança, custódia externa, normalização Win32 `8.3`/reparse points, atomicidade e pareamento criptográfico (`RC-01..RC-10`, `VETO-01..05`, `VETO-M4-01`, `DF-01..03`, `RC-CI-01`, `RC-POSIX-01`).
3. **Sustentação empírica das mudanças novas:**
   - **Cobertura global física de `henke/`:** **`79,87%`** (`15.795 / 19.775` statements, piso mínimo `60%`), cumprindo todos os pisos críticos de `>= 85%` (`agent_bootstrap.py = 90,89%`, `skills_manifest.py = 100,00%`, `ui_craft_scan.py = 91,93%`).
   - **Canários e Benchmarks:** **`93/93`** canários métricos bilaterais + **`17/17`** Wave 7 + **`5/5`** comportamentais, e **`23/23`** defeitos detectados + **`4/4`** controles aprovados em `bench_corpus.py --strict`.
   - **Mutação AST focada no diff:** **`80%–100%`** de *kill rate* comprovado nos módulos reabilitados.
   - **Matriz CI Multi-SO real (`run 47688726289`):** **`7/7` jobs `success`** (`ubuntu-latest` e `windows-latest` × Python `3.10`, `3.11`, `3.12` + `packaging`), exercitando **`1050/1050` testes (`100,00%`)** na união Linux ∪ Windows.

---

### 2.3 Hotfix `5.1.0-rc.2` (`7590b632..release/5.1.0-rc.2`)

O hotfix `5.1.0-rc.2` manteve integralmente os thresholds originais (`ratchet --ceiling 6.0 --budget 5.0`, `crap_score --threshold 6.0` / `30.0` e pisos de cobertura) sem relaxar portões (Garantia 6):

| Métrica Medida em `henke/` (`5.1.0-rc.2`) | Valor Observado | Escopo / Fórmula |
|---|---:|---|
| Funções coletadas (`repo_signals.py metrics --root henke`) | **`1067`** (`1142` no repo total) | AST / lexer poliglota |
| Complexidade mediana (`p50`) / média | **`5,0`** / **`9,40`** | `649/1067 (60,82%) <= 6`; `418/1067 (39,18%) > 6` |
| `crap_score.py` a `cov = 0%` (pior caso sem `--coverage`) | **`808/1067 > 6`** · **`485/1067 > 30`** | Repo total: `848/1142 > 6` · `510/1142 > 30` |
| `ratchet.py --ceiling 6.0 --budget 5.0` vs `7590b632` | **`74` tocados · `10` regressões · `0` novos > teto** | `72/74` arquivos acima de `6,0` (`97,3% > 5,0%`) |
| Cobertura física real (`evals/coverage_ci.py`) | **`81%`** (`21.260` stmts, `4.105` misses, `1085` testes) | `agent_bootstrap 90,89%`, `skills_manifest 100,00%`, `ui_craft_scan 92,42%` |

1. **Regressões pontuais de `ratchet` vs `7590b632` (todas em módulos já pré-existentes acima do teto, zero módulos novos violando `6,0`):**
   - `henke/cli_check.py` (complexidade max `158 -> 171`, `crap 25122 -> 29412`), `henke/audit_ledger.py` (`53 -> 88`, `2862 -> 7832` — selo HMAC v2 e classificação `anchored_exec_tip` vs `unanchored_exception_unverified`), `henke/metricas/a11y_scan.py` (`22 -> 43`, `506 -> 1892` — detecção Vue/SFC/JSX restaurada), `henke/auto_driver.py` (`26 -> 30`, `702 -> 930`), `henke/henke_cli.py` (`87 -> 90`, `7656 -> 8190`), `henke/rs_verify.py` (`87 -> 90`, `7656 -> 8190`), `henke/cli_exec.py` (`116 -> 123`, `13572 -> 15252`), `henke/cli_exec_proc.py` (`20 -> 22`, `420 -> 506`), `henke/auto_custody.py` (`37 -> 38`, `1406 -> 1482`) e `henke/install_hook.py` (`17 -> 18`, `306 -> 342`).
2. **Reduções simultâneas obtidas no mesmo hotfix (`cov = 0%` no `ratchet`):**
   - `henke/run_state.py`: `crap 2070,00 -> 992,00`; `henke/rs_custody.py`: `1056,00 -> 992,00`; `henke/henke_auto.py`: `4422,00 -> 3782,00`; `henke/auto_kernel.py`: `342,00 -> 30,00`.
3. **Justificativa aceita:** os acréscimos de ramos são 100% atribuíveis à restauração de retrocompatibilidade e custódia criptográfica do Hotfix `5.1.0-rc.2` (selo HMAC v2 com chave isolada, recusa fail-closed de exceções não-ancoradas, delta `--staged` com `-U0`, varredura Vue no `a11y_scan` e reexportações bilaterais), ficando a decomposição orgânica de `cli_check.py`, `audit_ledger.py` e `a11y_scan.py` endereçada no horizonte `5.2.0+`.

---

### 2.4 Wave 9 (`80dc5ea`) e Hotfixes Pós-Wave 9 (`cbb9d7f..0ad81b6`)

A integração da **Wave 9 (`M8` + `M9A` + `M9B`)** e dos 4 hotfixes de estabilidade/performance na `main` elevou substancialmente a cobertura física e reduziu CRAP nos módulos tocados sem nenhuma regressão no `ratchet`:

- **Cobertura e testes certificados em Windows 11 + Python 3.12 (`80dc5ea` + hotfixes):** **`85,13%` global** (`21.014/24.685` statements), `>= 85%` nos 3 pisos legados, **`>= 92%` nos 8 módulos críticos**, **`93/93` canários bilaterais**, Red Team Windows **`8/8 PASS`** e testes bilaterais dedicados adicionados em `tests/test_hotfix_cache_and_version.py`.
- **Reduções verificadas no `ratchet` (`0` regressões nos 4 hotfixes):** `hazard_scan.py` (`28056 -> 25760`), `cli_check.py` (`29412 -> 29070`), `auto_audit.py` (`8930 -> 8742`), `henke_cli.py` (`8190 -> 8010`), `gate_cache.py` (`870 -> 342`), `cli_exec_proc.py` (`506 -> 342`) e `install_hook.py` (`342 -> 306`).
- **Ressalvas explícitas aceitas nesta janela Windows-first:**
  1. **Matriz CI multi-SO (`ubuntu-latest`/`windows-latest` × `3.10`/`3.11`/`3.12`):** o run `49281359483` aprovou o job `packaging`, mas falhou na matriz de cobertura porque `tests/test_gate_exec_binding.py` herda `HENKE_STATE_DIR` do ambiente do `ci.yml`; Linux/CI seguem fora do escopo desta pré-release Windows-first até o ciclo `5.1.0-rc.3`/`5.1.0` GA.
  2. **Fluxo manual (`henke run init`) e camada de relatório:** recomenda-se passar `--mandatory-gates` e exigir `henke gate ledger --require-exec-log` (`exit 0`) + revisão independente (`Goldfish`); o alinhamento de `risk_level` (`low|medium|high` vs `"alto"`), filtragem de `henke report` por `run_id` e `_cap_by_verifier` em `cli_runs`/`report_generator` ficam rastreados para o próximo ciclo.
  3. **Operadores de mutação para `_guard_dispatch` (`P2-1`):** as guardas de confinamento de `henke/metricas/mutant_hunt.py` são cobertas por testes bilaterais ao vivo em `tests/test_m9a_p0_toctou.py`, ficando a expansão de operadores AST de mutação sobre esse bloco como melhoria futura.

---

## 3. Itens Residuais Não-Bloqueantes Rastreáveis para `5.2.0` / `6.0.0`

1. **Hotspots de cobertura interna por função (`5.2.0`):** expansão de suíte unitária direta para `henke/auto_audit.py::_audit_driver_changes` (`0,92%` de linhas na função), `henke/auto_gates.py::_execute_project_tests` (`2,63%`) e `henke/cli_banca.py::_cmd_dossier` (`4,0%`), reduzindo CRAP sem fatiamento artificial.
2. **Itens futuros `[A CONSTRUIR]` e `[PROSA]` em `PROTOCOLO.md` (`5.2.0+`):** vinculação criptográfica de binários nativos compilados em projetos consumidores Rust/C++ (`PROTOCOLO.md:126`), mutação poliglota externa JS/TS/Rust (`PROTOCOLO.md:289`; em Python `mutant_hunt.py` já está ativo) e `13` diretrizes semânticas `[PROSA]` auditadas por revisão Goldfish.
3. **Orquestração externa em `henke banca` (`5.2.0+`):** montagem de dossiê (`init`) e apuração de quórum $M/N$ (`tally`) são determinísticas e locais; chamadas pagas a provedores LLM externos permanecem desacopladas sem chaves embutidas.
4. **Migração PEP 639 em `pyproject.toml` (`6.0.0` / janela 2027):** transição futura da tabela `license = { text = "LicenseRef-Henke-Proprietary-FreeUse ..." }` para o formato PEP 639 (`license = "LicenseRef-Henke-Proprietary-FreeUse"` + `license-files`, mantendo a Licença Proprietária de Uso Gratuito) sob `setuptools >= 77.0` (`VERSIONING.md` §4 e `ROADMAP.md` §4).

---

## 4. Registro Estruturado de Waivers do `ratchet` (Ciclo M8 / `ADR-007`)

A lista executável dos `78` arquivos de passivo histórico acima do teto `6.0` na base `ad6180f` está declarada em `.henke/POLICY.json` sob a chave `ratchet_waivers` (cada item com `path`, `adr: "ADR-007"`, `doc` e `reason`). O portão `henke/metricas/ratchet.py` preserva integralmente `--ceiling 6.0 --budget 5.0` e desconta do orçamento exclusivamente entradas válidas que casam baseline e atual sem regressão; qualquer regressão, arquivo novo acima do teto ou waiver sem justificativa continua falhando com `rc=1`.
