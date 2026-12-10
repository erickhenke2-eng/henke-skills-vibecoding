# Design Spec [G] — Henke RC3: Fortalecimento de Governança (R2)

**Spec-hash binding:** este documento é a spec de referência do `spec_drift.py` e do `contract_closure.py`. Alterá-la após aprovação invalida a aprovação.

**Versão alvo:** `5.1.0rc3` | **Base:** `144af5e4cec282d4f5809d161f25dac97cd9f617`
**Modo de execução:** EXECUTAR | **requires_human_auth:** `true`
**Data:** 2026-12-08 | **Autoria do plano:** MiniMax M4 | **Revisão:** R2

> **Escopo desta spec: GOVERNANÇA (G).** Licenciamento tem spec própria:
> `SPEC_MIGRACAO_APACHE2.md`. Os 5 ports de Island-Dev-Crew **não** estão no
> escopo desta spec — ver §4.2.

---

## 1. Contexto & Problema

Duas auditorias independentes (MiniMax M4, 14 achados; Amazon Ergo, 8 achados)
convergiram: **o Henke impõe bem o que registra, e registra o que não impõe.**

Consolidado R2b: **22 achados — 3 P0, 5 P1, 9 P2, 5 P3.** Enumeração
verificável em `MATRIZ_CONSOLIDADA_ERGO_M4.md` §1.1. Esta spec cobre os 13
C-IDs de governança; os 9 achados M4 remanescentes (P2-01..P2-05, P3-01..P3-04)
não são escopo da RC3.

Três P0:

1. **C-01** — run inteira forjável. **Três causas independentes**, provadas
   separadamente em `probes/poc_c01_three_causes.py`.
2. **C-02** — `derive_run_outcome` nunca lê `review_status`; `henke goldfish`
   nunca executa revisão; quórum M/N inexistente.
3. **C-03** — reparse point (junction) oculta payload; `files_scanned` reporta
   cobertura completa; veredito verde.

Dois falso-vermelho que corroem confiança:

4. **C-12** — `historical_debt_waived` produz `exit 3`, que `rs_verify` rejeita
   para `hazard_scan`. O waiver nunca funciona.
5. **C-13** — `event_store.verify` acusa "âncora ausente" com log íntegro quando
   a custódia diverge entre sessões.

### 1.1 Fora de Escopo (Proibido Tocar)

- **Reescrita de arquitetura.** Não redesenhar `gate_registry`, `run_state` ou a
  cadeia de custódia. 17 portões e 61 skills preservados.
- **Novas dependências.** Zero. `PyYAML` e `coverage` permanecem.
- **Classificador semântico de intenção.** C-10/C-11 resolvem-se por vocabulário
  + estado de ambiguidade.
- **HMAC/segredo local como separação de autoridade.** Provado insuficiente:
  executor roda sob a mesma identidade de SO. Ver §2.2.
- **Infraestrutura externa obrigatória.** L2 é opt-in. Usuário comum não precisa.
- **`mission_classifier` como fonte de risco.** Não tem campos de risco (§2.6).
- **Renomear `goldfish_certified`.** Quebra runs históricas. Muda-se a
  interpretação, não a chave (§2.7).
- **Remover fallback legacy de `load_tip`.** É migração legítima.
- **Recriar âncora ausente.** Proibido explicitamente (§2.4).
- **Selo HMAC v2→v3.** Lido, não exercitado. Não tocar sem teste dedicado.
- **InfiniDeep.** Não modificar.
- **Texto das 61 skills.** Economia de contexto é invariante (95,1% medido).
- **Os 5 ports de Island-Dev-Crew.** Escopo de licenciamento — §4.2.
- **Históricos e runs RC2.** Migração idempotente; sem sidecar → `unverified`.

**Caminhos proibidos (declarados, fora do §4):**

> Lista fora de '## 4. Escopo Declarado'. Dentro do §4 o parser
> canônico a leria como **autorizada** — o oposto do pretendido.
> Não é verificada por spec_drift/contract_closure; é convenção
> legível por humano e por revisão independente.

> **EMENDA E2 (2026-12-08).** `henke/cli_exec.py` foi **removido** desta lista
> e **declarado** no §4, por autorização explícita do mantenedor. É o único
> escritor de `exec_log.jsonl` e a §2.14.2 exige `run_id` + `gate` na linha.
> Ver §4.3 para a justificativa completa. Os demais caminhos permanecem
> proibidos.

- `henke/exec_contract.py`
- `henke/_isoboot.py`
- `henke/gate_cache.py`
- `henke/process_supervisor.py`
- `henke/audit_ledger.py`
- `henke/metricas/contract_closure.py`
- `henke/metricas/coverage_ledger.py`
- `henke/metricas/mutant_hunt.py`
- `henke/mission_classifier.py`
- `henke/rs_git.py`
- `henke-*/SKILL.md`
- `install.sh`
- `install.ps1`
- `bin/henke`
- `bin/henke.cmd`


### 1.2 Prioridades de Desempate

corretude/segurança > não-regredir invariantes > corte de escopo > menor diff >
contrato mensurável > preferência estética.

Conflitos resolvidos antecipadamente:

- **Segurança vs. usabilidade** (C-03 torna junction em `exit 2`): segurança vence.
  `exit 2` ≠ `failed`; operador decide com informação honesta.
- **Endurecer vs. quebrar histórico** (C-01 sidecar): run sem sidecar =
  `unverified`, não `failed`.
- **Cobertura vs. falso-vermelho** (C-12): waiver exige **evidência**, não booleano.
  `hazard_scan` **não** entra em `_NA_CAPABLE_GATES`.
- **Cobertura incompleta vs. dispensa**: `exit 2` **nunca** vira dispensa. Eixos
  distintos (§2.5).
- **Ambiguidade vs. conveniência**: intenção ambígua **bloqueia**, não concede
  escrita (§2.9).

### 1.3 Alvo Objetivo & Critério de Parada

Métrica: os PoCs de `ISOLATED/henke-rc3-plan/probes/` **invertem** seu resultado,
e controles negativos continuam passando.

| # | Prova | Esperado |
|---|---|---|
| 1 | `poc_c01_three_causes.py` — causa 1 | Mutação de veredito detectada |
| 2 | `poc_c01_three_causes.py` — causa 2 | `record_gate` sem `exec_log_seq` → recusado |
| 3 | `poc_c01_three_causes.py` — causa 3 | Binding sem `approved_by` → recusado |
| 4 | `poc_f01_reparse.py` | `exit 2` **e** `coverage_complete=False` |
| 5 | `poc_f05_f06_goldfish.py` (F-05) | Zero bytes escritos em ANALISAR |
| 6 | `poc_f02_evidence.py` | Externo byte-idêntico **durante e depois** |
| 7 | `poc_f03_config.py` | Custódia fora do `--repo`; dentro → recusada |
| 8 | `poc_infinideep_tip3.py` | 4 cenários → `CUSTODY-LOCATION-MISMATCH` explícito, sem recriar |
| 9 | `poc_infinideep_debt.py` | Waiver com evidência → `verified`; sem → `blocked` |
| 10 | `poc_f04_revised.py` TESTE A | Mutar alvo externo **não** muda `tree_sha256` |
| 11 | `p01_router.py` | `audita o rebase` → ANALISAR; `lixeira` → ANALISAR + `INTENT-AMBIGUOUS` |
| 12 | `pytest` | `1080 passed + 5 failed + 10 skipped` (execução integral). Os 5 passam em ambiente neutro, mas **não há execução integral neutra** — §1.2 de `MATRIZ_DE_REGRESSAO.md` |
| 13 | Invariantes | `shell=True`=0, ciclos=0, traversal 10/10, skills 61, portões 17 |
| 14 | `git status` repo ativo | 0 linhas, HEAD `144af5e4` |

**Parada:** todos os 14 verdes. Falha em qualquer um interrompe — não prosseguir
ao item seguinte sem fechar o anterior.

---

## 2. Decisões Técnicas & Arquitetura

### 2.1 `is_reparse_entry` — Windows e POSIX

```python
def is_reparse_entry(p) -> bool:
    """Symlink (ambos) ou reparse point (Windows). Fail-closed."""
    try:
        if p.is_symlink():
            return True
        if os.name == "nt":
            return bool(os.lstat(p).st_file_attributes & 0x400)
        return False
    except (OSError, AttributeError):
        return True   # falha de leitura NUNCA é ausência segura de reparse
```

**Correção R2d (item G-1).** A versão anterior retornava `False` em
`OSError`/`AttributeError`. Isso contradiz o contrato fail-closed já vigente em
`winpath.is_reparse_path` (`winpath.py:342-343`: `except OSError: return True`;
só `FileNotFoundError` → `False`). Um `lstat` que falha por permissão, handle
invalido ou corrida devolveria "não é reparse" e o scanner desceria num
diretório que pode ser junction. **Falha de leitura é presença presumida.**

`FileNotFoundError` é a única exceção que prova ausência — a entrada não existe,
logo não há o que atravessar. `OSError` genérico não prova nada.

Medido no Windows: junction tem `st_file_attributes = 0x410`,
`is_symlink() = False`. `st_file_attributes` não existe em POSIX — guard
necessário.

**Teste negativo obrigatório** (`tests/test_reparse_coverage.py`): monkeypatch
`os.lstat` para levantar `PermissionError` em caminho que **é** junction
real. Contrato: `is_reparse_entry` retorna `True` e a poda de descida remove o
diretório. Sem esse teste, a regressão para `return False` não é detectável —
o caminho normal passa nos dois casos.

**34 call sites de `is_symlink()`** em 12 arquivos. `is_reparse_path` (54 sites)
já cobre parte — reusar onde cobre.

### 2.2 Dois níveis de garantia

| Nível | Nome | Mecanismo | Prova | Não prova |
|---|---|---|---|---|
| **L1** | Governança local cooperativa | Integridade de registros + segredo local | Registros não alterados depois; aprovação não transferível entre repo/run | Que o aprovador é distinto do executor |
| **L2** | Autoridade externa independente | Assinatura assimétrica (chave privada fora do executor) **ou** aprovação externa autenticada vinculada à operação | Aprovação veio de autoridade que o executor não controla | — |

**L1 padrão. L2 opt-in, nunca obrigatório.**

**Por que sanitizar env não é L2:** `_CHILD_ENV_STRIP_PREFIX`
(`state_paths.py:78-87`) filtra `GIT_`, `PYTHON`, `LD_`, `DYLD_`, `NODE_`, …
**não** filtra `HENKE_*`. E mesmo filtrando: o executor roda sob a mesma
identidade de SO e lê o mesmo filesystem. Sanitizar env resolve herança
acidental, não acesso deliberado.

**Regra de rotulagem obrigatória:** sem prova L2, a saída declara
`approval_level: local-cooperative`. **Nunca emitir certificação forte baseada
apenas em atestação local.**

**L2 — verificar antes de assumir:** se `cryptography` já estiver disponível, usar;
senão `openssl` via subprocess (já há 76 chamadas de subprocesso, 0 `shell=True`).
**Não adicionar dependência sem verificar.**

### 2.3 C-01 — três fixes independentes

| # | Fix | Contrato |
|---|---|---|
| 1 | Sidecar de veredito | Escrito **uma vez** na transição terminal. Ancora `outcome` + `human_approval` + snapshot de `gates`. `gates` segue mutável na run. |
| 2 | `exec_log_seq` | `record_gate` exige seq de `exec_log.jsonl` cujo `stdout_sha256` corresponde ao `evidence_sha256`. Senão `GATE-EXEC-UNLINKED`. |
| 3 | Identidade autorizada | `approval_binding` ganha `approved_by` + `purpose`, ambos validados. |

Binding completo: `repo` + `run_id` + `head` + `spec_sha256` + `scope_sha256` +
`driver` + `approved_by` + `purpose`.

Runs sem sidecar → `unverified` + `VERDICT-SIDECAR-MISSING`. **Nunca `failed`.**


### 2.3.1 Chamadores de `record_gate` e restrição de design (R2c)

**Por que não há ponte de `record_gate`.** Cada destino importa o símbolo de um
módulo intermediário **distinto**, então nenhuma ponte
`rs_mutations.py::record_gate -> X` satisfaz `_has_valid_import`
(`contract_closure.py:303-328`):

| Destino | Importa de | Linha |
|---|---|---|
| `henke/auto_gates.py` | `henke.auto_kernel` | `auto_gates.py:12-24` |
| `henke/henke_gates.py` | `henke.run_state` | `henke_gates.py:62` |
| `henke/cli_check.py` | `henke.rs_mutations` (dentro de função) | `cli_check.py:321` |

A fonte canônica é `henke/rs_mutations.py:243`; `run_state.py:110-115` e
`auto_kernel` reexportam. Declarar a ponte contra a fonte canônica **reprova**
em todos os três. O contrato fica nesta tabela — mais forte que uma ponte que
falha, porque registra a linha exata e o efeito.

**Chamadores que passam `command`** (os únicos afetados pelo fix de C-01 causa 2):

| Chamador | `command`? | Em escopo G? |
|---|---|---|
| `henke/auto_gates.py:290` | sim — `command=str(test_cmd)` | sim |
| `henke/henke_gates.py:287` | sim — `command=command` | sim |
| `henke/cli_check.py:353` | sim — via `internal_record_gate` | sim |
| `henke/auto_audit.py` (5×) | não — `manual=True` | sim, não afetado |
| `henke/auto_kernel.py:191` | não — `manual=True` | **não** em escopo, não afetado |
| `henke/henke_auto.py:332` | não — `manual=True` | **não** em escopo, não afetado |
| `henke/run_state.py:282` | não — `manual=True` | **não** em escopo, não afetado |

**Restrição de design consequente.** `exec_log_seq` é obrigatório **somente
quando `command` está presente**, espelhando a regra já existente
`has_cmd != has_ev` (`rs_mutations.py:255-259`). Com isso os três chamadores
`manual=True` fora do escopo **não quebram** e não precisam entrar em G.

Se `exec_log_seq` fosse obrigatório sempre, `auto_kernel.py`, `henke_auto.py` e
`run_state.py` ficariam com assinatura quebrada sem estar em escopo — a spec
seria inexequível.

### 2.4 Custódia — confinamento ≠ identidade entre sessões

| Problema | Fix |
|---|---|
| Custódia dentro do repo auditado | `_config_dir(repo_root)` — valida contra o repo certo |
| Custódia em local diferente entre sessões | `custody_location` + `custody_identity` na run; `verify()` **reporta** divergência |

**`repo_root` sozinho não resolve o segundo.** Medido: com `repo_root` explícito,
`HENKE_CONFIG_DIR` divergente ainda produz `tip = NONE`.

```
CUSTODY-LOCATION-MISMATCH: custódia desta run está em <X>, sessão atual usa <Y>.
   Não é evidência de adulteração. Verifique HENKE_CONFIG_DIR/APPDATA.
```

**Quatro famílias de tip** recebem o tratamento:
`event_store` (`_tip_path`), `rs_custody` (`_exec_tip_path`),
`henke_gate`/`spec_drift` (`_baseline_tip_path`),
`agent_bootstrap` (`_ack_tip_path`).

**`_config_dir()` — 22 call sites em 4 arquivos:** `rs_custody.py` (14),
`event_store.py` (4), `rs_io.py` (3), `cli_check.py` (1).

**Proibições absolutas:**
- Recriar silenciosamente âncora ausente.
- Procurar âncoras alternativas até obter verde.
- Fallback legacy que "tenta tudo".

Fallback legacy atual é **restrito** (`_uses_default_state` + checagem de
`state_dir`/`repo_identity`/`repo`) — migração legítima. **Manter.** Se nem
primary nem legacy casarem: `CUSTODY-ANCHOR-NOT-FOUND` com a localização
esperada. **Nunca criar.**

### 2.5 Cinco estados de portão — nunca colapsar

| # | Estado | Exit | Outcome |
|---|---|---|---|
| 1 | Portão aprovado | 0 | `verified` |
| 2 | Dívida histórica comprovada e dispensada | 3 + waiver com evidência | `verified` |
| 3 | Portão não aplicável | 3 | `verified` se n/a-capaz |
| 4 | **Cobertura incompleta** | **2** | **`blocked`** |
| 5 | Portão reprovado | 1 | `failed` |

**`hazard_scan` não entra em `_NA_CAPABLE_GATES`** — aceitaria `exit 3` em
qualquer circumstance, convertendo lacuna de cobertura em dispensa.

**Estado 4 nunca vira estado 2.** Eixos distintos.

**Waiver exige evidência, não booleano** (§2.8).

### 2.6 Risco ≠ `requires_human_auth`

Medido (`henke_router.py:684,692`): `requires_human_auth` =
`has_publish_only or is_destructive_cmd`. É **veto de publicação/destruição**.

**Dois eixos independentes:**

| Eixo | Semântica | Fonte |
|---|---|---|
| `requires_human_auth` | Veto de publicação/destruição — **não muda** | `PUBLISH_ONLY_SIGNALS` + `DESTRUCTIVE_SIGNALS` |
| `risk_level` | Risco da operação — **novo** | Política determinística |

**`mission_classifier` não serve:** `MissionClassification`
(`mission_classifier.py:80-87`) = `detected_stacks`, `configured_stacks`,
`unconfigured_stacks`, `active_gates`, `active_test_commands`. **Zero campos de
risco.** Classifica stack do repositório, não risco da operação.

`risk_level` = máximo entre `has_publish_only`, `is_destructive_cmd`,
`touches_sensitive_path` (auth/secrets/migrations por `scope_paths`).
**Sem classificador novo.**

### 2.7 Goldfish — seis eixos + transição

| # | Eixo | Prova hoje | Alvo |
|---|---|---|---|
| 1 | Revisão registrada | `review_status` + envelope | ✅ Mantido |
| 2 | Independência declarada | `agent_id` (string) | ✅ Mantido, rotulado **declarado** |
| 3 | Independência com evidência externa | ❌ | L2 opt-in |
| 4 | Quórum atingido | ❌ (`len > 0`) | M/N explícito ou remover alegação |
| 5 | Aprovação da revisão | ❌ | Campo próprio |
| 6 | Resultado mecânico dos portões | ✅ `derive_run_outcome` | ✅ Mantido |

**Revisão registrada ≠ revisão aprovada. Nome distinto ≠ independência.**

**Política por risco:**

| Risco | Operação | Revisão | Quórum | L2 |
|---|---|---|---|---|
| Baixo | ANALISAR, leitura, docs | Não | Não | Não |
| Médio | EXECUTAR em `src/`, testes | Registrada | Não | Não |
| Alto | PUBLISH, deleção, migração, auth, secrets | Registrada **e aprovada** | M/N se banca | Opt-in |

**Preservar Elephant-Goldfish.** Arquitetura de dois agentes mantida.
`PROTOCOLO.md:4` mantém pin `f0ba151b252c9abf1318d9fe857a43265d06de89`
(verificado contra clone, Apache-2.0). Muda a **rotulagem**, não a arquitetura.

**Transição de `goldfish_certified`:**

| Fase | Comportamento |
|---|---|
| Leitura | Continua **válido**. Runs RC2 não quebram. |
| Escrita nova | `review_status` + `review_level` explícito. |
| Derivação | `goldfish_certified` tratado como `review_recorded` — mesma semântica. |
| Saída pública | `review_level: recorded`; com prova L2, `external-evidence`. |

**Não renomear o campo.**

### 2.8 Waiver — evidência, não booleano

`_evaluate_historical_debt` (`cli_check.py:835+`) já comprova: 100% dos achados
inalterados desde HEAD, hunks não tocados, mapeamento de linha. **Nada relaxado.**

**Contrato novo:**

| Campo | Verificado contra |
|---|---|
| `gate` | Lista de portões autorizados |
| `baseline_sha256` | Recalculável |
| `head` | `git rev-parse` |
| `findings_sha256` | Recalculável |
| `staged_rc` | Deve ser `1` |
| `findings_count` | Deve casar com `findings_sha256` |
| `waiver_proof` | Deve existir + hash |

**Portões autorizados:** `_STAGED_DEBT_SCANNERS` (`cli_check.py:466-469`) =
`hazard_scan`, `assertless_scan`, `a11y_scan`, `ui_craft_scan`. **Nenhum outro.**

`_exit_ok(gate, info)` centraliza os **3** pontos de decisão
(`rs_verify.py:82`, `:107`, `:151` — R1 omitiu o 82):

```python
def _exit_ok(gate: str, info: dict) -> bool:
    ec = info.get("exit_code")
    if ec == 0:
        return True
    if ec == 2:            # cobertura incompleta — nunca dispensa
        return False
    if ec != 3:
        return False
    if gate in _NA_CAPABLE_GATES:
        return True
    return _waiver_evidence_valid(gate, info)
```

### 2.9 Roteamento — ambiguidade bloqueia

**Correção R2:** R1 propôs inverter polaridade (verbo desconhecido → EXECUTAR).
**Errado — concede escrita a intenção ambígua.**

| Situação | Modo | Escrita | Saída |
|---|---|---|---|
| Clara, segura | ANALISAR | Não | — |
| Clara, destrutiva/publicação | EXECUTAR | Sim + `requires_human_auth` | — |
| **Ambígua** | **ANALISAR** | **Não** | `INTENT-AMBIGUOUS: <termo> — esclareça ou aprove explicitamente` |

**Não inventar modo.** ANALISAR já é sem escrita. Ambiguidade passa a ser
**reportada**.

**C-11 (direção corrigida):** `rebase`/`revert`/`undo`/`stash drop` estão em
`DESTRUCTIVE_SIGNALS` mas não em `_AUDIT_NOMINAL_DESTRUCTIVE`
(`henke_router.py:105-116`). A condição `matched_destructive <=
_AUDIT_NOMINAL_DESTRUCTIVE` (`:678`) falha → `EXECUTAR` + auth.
`audita o rebase` vira EXECUTAR — **falso-vermelho**.

**Fix:** incluir verbos git de operação em `_AUDIT_NOMINAL_DESTRUCTIVE`, desde
que não sejam comando shell explícito nem verbo imperativo inicial.
`_LEADING_NOMINAL_DESTRUCTIVE_RE` e `_COMPOUND_DESTRUCTIVE_RE` já fazem essa
distinção — estender aos git.

### 2.10 Contrato de saída dos scanners

| Exit | Significado |
|---|---|
| 0 | Cobertura completa, zero achados |
| 1 | Achados |
| 2 | **Cobertura incompleta** (reparse, oversize, erro) |
| 3 | Não-aplicável |

Dois campos distintos:

| Campo | Significado |
|---|---|
| `files_scanned` | Arquivos efetivamente lidos |
| `coverage_complete` | `bool` — nenhum reparse/oversize/erro |

`coverage_complete == False` → `exit 2`, **sempre**.

### 2.11 Poda antes da descida

`hazard_scan.py:1771` e `a11y_scan.py:792` usam `os.walk`. `cli_ops.py:17` usa
`rglob`. Todos **atravessam** antes de filtrar.

```python
for dirpath, dirnames, filenames in os.walk(target):
    dirnames[:] = [d for d in dirnames if not is_reparse_entry(Path(dirpath) / d)]
```

`os.walk` respeita a poda **antes** de descer. `rglob` → trocar por `os.walk`.

### 2.12 Confinamento durante a escrita de evidência

1. Validar diretório de evidência **antes** do `mkdir`.
2. Abrir destino com `O_NOFOLLOW` (POSIX) / verificar reparse no **handle**
   (Windows); escrever via handle, não via path re-resolvido.

**Teste:** junction no diretório de evidência → recusa antes de escrever;
externo byte-idêntico **durante e depois**.

### 2.13 `assertless_scan.py` — por que entra no escopo G

**Medido:** `assertless_scan.py:1621` usa
`os.walk(p, followlinks=True, onerror=halt_on_walk_error)`. É um scanner que
**atravessa** reparse points. Entra no escopo G por dois motivos:

1. **Contrato §2.10.** Não emite `coverage_complete` distinto de
   `files_scanned`. O contrato exige os dois campos, e `rs_verify.py:146-149`
   exige `assertless_scan == 0` em `EXECUTAR` — o exit code deste scanner
   decide veredito de run.
2. **Política de reparse a documentar.** Sua política **difere** da de
   `hazard_scan`/`a11y_scan`: segue links deliberadamente (para espelhar o
   `pytest`, que atravessa symlinked test trees) e recusa fuga por nome via
   `require_inside` (`assertless_scan.py:1581-1601`), que falha fechado.
   **Não é o defeito C-03** — cobertura ali é real, não mentirosa. Mas a
   diferença precisa ser declarada, não implícita.

**Não aplicar poda de descida em `assertless_scan`.** Podar quebraria o
propósito: o `pytest` atravessa a árvore symlinked e o scan reportaria verde sobre
testes que o runner executou e o scanner não leu — o falso-verde que §2.11
existe para impedir.

**Invariantes a preservar (não são novas, são confirmadas):**

| Invariante | Onde | Efeito |
|---|---|---|
| Falha de leitura **nunca** vira ausência segura | `halt_on_walk_error` (`:1560-1571`) | `raise` → `run` → **exit 2** (não-veredito, nunca verde) |
| Fuga de raiz falha **fechada**, por nome | `require_inside` (`:1581-1601`) | `OSError` nomeando o alvo; sem poda silenciosa |
| `is_reparse_path` fail-closed | `winpath.py:331-344` | `OSError` → **`True`**; só `FileNotFoundError` → `False` |

> **Confirmação exigida (requisito 4):** falha de leitura ou de inspeção de
> reparse point **nunca** é interpretada como ausência segura de reparse.
> Verificado em `winpath.py:342-343`: `except OSError: return True`.
> `FileNotFoundError` → `False` é correto (inexistente não é reparse).
> `assertless_scan.py:1560`: subdiretório ilegível **não** é tratado como vazio.

**Separação funcional × documental (requisito 2):**

| Natureza | Onde | Licença |
|---|---|---|
| **Funcional** — `coverage_complete`, contrato de saída, invariantes | **Esta spec (G)** | MIT **preservada**; nenhum header tocado |
| **Documental** — header SPDX, copyright, atribuição upstream | **`SPEC_L_MIGRACAO_APACHE2.md` / P-0** | MIT |

**Licenciamento não impede manutenção de código.** O header MIT de
`assertless_scan.py` permanece intacto durante a alteração funcional de G.
Nenhuma mudança de licença ocorre nesta operação.

### 2.14 Vínculo de execução, `manual=True` e referência independente (R2d)

Três requisitos do mantenedor que a §2.3 e a §2.3.1 ainda não fechavam.

#### 2.14.1 `manual=True` nunca substitui evidência de execução obrigatória

`record_gate(..., manual=True)` marca um portão **declarado por humano**, não
executado. A §2.3.1 trata `manual=True` como "não afetado" pelo `exec_log_seq` —
correto quanto à **assinatura**, insuficiente quanto ao **veredito**.

**Contrato:** `manual=True` é proibido para qualquer portão em
`mandatory_gates`. `record_gate` recusa com `GATE-MANUAL-NOT-EXECUTABLE` quando
`manual=True` e `gate in mandatory_gates` da run. Um portão obrigatório
**sempre** tem execução efetiva — não existe "portão obrigatório pulado".

Os três chamadores `manual=True` fora do escopo (`auto_kernel.py:191`,
`henke_auto.py:332`, `run_state.py:282`) gravam portões de estágio
(`stage_*`/`dispatch`/`tests`), nunca `mandatory_gates`. A recusa não os afeta.
Se afetasse, seria sinal de que a run declara portão obrigatório que o fluxo
não executa — defeito a corrigir, não a acomodar.

**Teste:** `tests/test_gate_exec_binding.py` — run com
`mandatory_gates=["hazard_scan"]`; `record_gate("hazard_scan", manual=True)`
deve ser recusado; `manual=False` com `exec_log_seq` válido deve passar.

#### 2.14.2 Vínculo à execução efetiva, não só ao hash de stdout

A §2.3 causa 2 ancora `evidence_sha256` ao `stdout_sha256` de uma linha de
`exec_log.jsonl`. Isso prova que **aquele texto** foi produzido por **alguma**
execução — não que foi **este** portão, nesta run, com este comando.

**Contrato:** a linha de `exec_log.jsonl` referenciada por `exec_log_seq` precisa
carregar, e `record_gate` precisa conferir, **todos** os cinco:

| Campo | Confere contra |
|---|---|
| `run_id` | run corrente |
| `gate` | gate sendo registrado |
| `command` | `command` passado a `record_gate` (normalizado) |
| `exit_code` | `exit_code` passado a `record_gate` |
| `stdout_sha256` | `evidence_sha256` |

Divergência em qualquer um → `GATE-EXEC-UNLINKED` com o campo no motivo.
Ausência do campo → `GATE-EXEC-UNLINKED` (fail-closed), nunca aceito por
omissão.

Sem `command`/`exit_code` na linha do log, um executor pode reaproveitar o
stdout de outra execução — de outro portão, de outra run, ou de um comando
diferente que produziu bytes iguais. Hash de stdout sozinho não distingue.

**EMENDA E2 — origem do vínculo e compatibilidade histórica.**

O vínculo é produzido **no momento da execução efetiva**, pelo escritor
canônico de `exec_log.jsonl` (`henke/cli_exec.py`, agora em escopo). Não pelo
`record_gate`, que é posterior: se o executor escrevesse o próprio vínculo, a
prova seria circular — é exatamente o que a §2.14.2 existe para impedir.

`cli_exec.py` passa a aceitar `run_id` e `gate` (flag de CLI e/ou variável de
ambiente) e a gravá-los em `log_entry`. Regras:

| Regra | Efeito |
|---|---|
| Campos **novos** `run_id` + `gate` | Gravados quando informados |
| `cmd` e `exit` **não** são renomeados | `audit_ledger.py` (proibido) lê `stdout_sha256` e a cadeia `prev_hash`/`entry_hash`; renomear quebraria o verificador |
| Normalização | `record_gate` lê `cmd` como `command` e `exit` como `exit_code` |
| Registros históricos | Sem `run_id`/`gate` → `GATE-EXEC-UNLINKED` em `record_gate`. Execuções que **não** são de portão seguem funcionando: o log continua válido como log |

**Portão obrigatório nunca é aprovado por ausência.** Um portão em
`mandatory_gates` **não** pode ser aprovado sem `command`, `run_id`, `gate` e
evidência correspondente. `manual=True` com `gate in mandatory_gates` →
`GATE-MANUAL-NOT-EXECUTABLE` (§2.14.1). Ausência de qualquer um dos cinco
campos → `GATE-EXEC-UNLINKED`. Não existe caminho em que a falta de evidência
produza verde.

**Teste:** `tests/test_gate_exec_binding.py` — cinco casos, um por campo:
cada um com log válido nos outros quatro e divergente no quinto; todos devem
resultar em `GATE-EXEC-UNLINKED`.

#### 2.14.3 Ferramenta RC2 congelada como referência independente

A RC3 implementa os próprios mecanismos de governança (sidecar de veredito,
`exec_log_seq`, `approval_binding` estendido, `is_reparse_entry`). Se a única
evidência de conformidade for a **própria** RC3, a candidata aprova a si mesma.

**Contrato de processo:**

1. A árvore RC2 @ `144af5e4cec282d4f5809d161f25dac97cd9f617` permanece
   **congelada e intocada** durante toda a implementação. Nenhum arquivo dela é
   editado, nem para "corrigir depois".
2. A validação de conformidade roda **duas vezes**: uma com a ferramenta RC3
   (candidata) e outra com a ferramenta RC2 (congelada), sobre o mesmo diff.
3. Divergência entre as duas = **bloqueio**, não escolhe-se a mais permissiva.
4. Onde a RC2 não tem o mecanismo (sidecar de veredito, `exec_log_seq`,
   `is_reparse_entry`), a RC2 serve de **oráculo negativo**: ela deve acusar
   vermelho onde a RC3 acusa verde **se o mecanismo novo estiver desligado**.
   Se a RC2 também passar, o mecanismo novo não está sendo exercitado.

**A RC2 não é autoridade de veredito** — ela é anterior aos mecanismos. É
referência de comportamento-base e de regressão.

**Escopo desta regra:** processo de validação, não arquivo. Nenhum caminho da
RC2 entra no §4.

---

## 3. Contratos de Tipos, Entrada & Saída

### 3.1 `winpath.is_reparse_entry`

```python
def is_reparse_entry(p: Path) -> bool: ...
```

`OSError`/`AttributeError` → `True` (fail-closed). Só `FileNotFoundError` →
`False`. Ver §2.1.

### 3.2 `rs_mutations.record_gate`

```python
def record_gate(..., exec_log_seq: int | None = None) -> ...:
```

Linha de `exec_log.jsonl` em `exec_log_seq` deve casar `run_id`, `gate`,
`command`, `exit_code` e `stdout_sha256` == `evidence_sha256`. Divergência ou
ausência de qualquer um → `GATE-EXEC-UNLINKED`.

`manual=True` com `gate in mandatory_gates` → `GATE-MANUAL-NOT-EXECUTABLE`.
Ver §2.14.1 e §2.14.2.

### 3.3 `rs_custody` — sidecar de veredito

```python
_VERDICT_ANCHORED_FIELDS = ("outcome", "human_approval", "gates", "run_id")
```

### 3.4 `rs_custody.verify_approval_token` — binding

```python
want = {"head", "scope_sha256", "driver", "run_id", "repo",
        "spec_sha256", "approved_by", "purpose"}
```

### 3.5 `rs_verify._exit_ok` + `_waiver_evidence_valid`

```python
def _exit_ok(gate: str, info: dict) -> bool: ...
def _waiver_evidence_valid(gate: str, info: dict) -> bool: ...
```

### 3.6 `rs_io._config_dir`

```python
def _config_dir(repo_root: Path | None = None) -> Path: ...
```

### 3.7 Run — campos de custódia

```python
"custody_location": str   # caminho canonico do _config_dir()
"custody_identity": str   # hash do par (repo, state_dir)
```

### 3.8 Scanner — saída

```python
files_scanned: int
coverage_complete: bool
exit_code: int  # 0 | 1 | 2 | 3
```

### 3.9 Router — saída

```python
"intent_ambiguous": bool
"intent_ambiguous_terms": list[str]
"risk_level": "baixo" | "medio" | "alto"
```

### 3.10 Goldfish — saída

```python
"review_status": str        # inalterado (compat historica)
"review_level": "recorded" | "external-evidence"
"quorum_required": int | None
"quorum_met": bool
"review_approved": bool
"approval_level": "local-cooperative" | "external-authority"
```

---

## 4. Escopo Declarado (Arquivos e Símbolos a Tocar)

<!-- spec_drift.py exige touched ⊆ declared; contract_closure.py exige declared ⊆ existing -->
<!-- FORMATO CANÔNICO: bullets imediatamente após o heading. O parser encerra a seção em qualquer heading seguinte; subseções ### 4.x ficam fora do escopo lido. -->
- `henke/rs_io.py`
- `henke/rs_custody.py`
- `henke/rs_mutations.py`
- `henke/rs_verify.py`
- `henke/event_store.py`
- `henke/agent_bootstrap.py`
- `henke/state_paths.py`
- `henke/henke_router.py`
- `henke/security_signals.py`
- `henke/gate_registry.py`
- `henke/cli_pipeline.py`
- `henke/cli_banca.py`
- `henke/winpath.py`
- `henke/cli_ops.py`
- `henke/metricas/scan_manifest.py`
- `henke/metricas/hazard_scan.py`
- `henke/metricas/a11y_scan.py`
- `henke/metricas/ui_craft_scan.py`
- `henke/metricas/polyglot.py`
- `henke/metricas/assertless_scan.py`
- `henke/henke_gates.py`
- `henke/auto_gates.py`
- `henke/cli_check.py`
- `henke/auto_audit.py`
- `henke/henke_clean.py`
- `henke/henke_detect.py`
- `henke/install_hook.py`
- `henke/install_skills.py`
- `henke/henke_gate.py`
- `henke/spec_drift.py`
- `tests/test_reparse_coverage.py`
- `tests/test_reparse_posix.py`
- `tests/test_verdict_sidecar.py`
- `tests/test_gate_exec_binding.py`
- `tests/test_approval_identity.py`
- `tests/test_approval_levels.py`
- `tests/test_goldfish_six_axes.py`
- `tests/test_goldfish_transition.py`
- `tests/test_risk_vs_human_auth.py`
- `tests/test_historical_debt_evidence.py`
- `tests/test_gate_five_states.py`
- `tests/test_custody_location.py`
- `tests/test_custody_never_recreates.py`
- `tests/test_config_dir_repo.py`
- `tests/test_tree_hash_reparse.py`
- `tests/test_evidence_confinement_during_write.py`
- `tests/test_dossier_isolation.py`
- `tests/test_router_ambiguity.py`
- `tests/test_router_git_nominal.py`
- `henke/cli_exec.py`
- `tests/test_gates.py`
- `tests/test_auto.py`
- `tests/test_wave11_approval_binding.py`
- `tests/test_fenix_lote2_kernel.py`
- `tests/test_metric_gates.py`
- `tests/test_fenix_lote1_custody.py`
- `CHANGELOG.md`
- `PROTOCOLO.md`
- `AGENTS.md`
- `CLAUDE.md`
- `docs/designs/henke-rc3-governanca.md`

### 4.1 Notas de escopo (não declaram caminhos)

> Bloco preservado da versão anterior. Está **depois** dos bullets
> de propósito: o parser canônico encerra a seção aqui, então nada
> abaixo é lido como escopo autorizado.

### 4.1 Escopo G — governança

**Custódia e estado:**

- `henke/rs_io.py`
- `henke/rs_custody.py`
- `henke/rs_mutations.py`
- `henke/rs_verify.py`
- `henke/event_store.py`
- `henke/agent_bootstrap.py`
- `henke/state_paths.py`

**Roteamento e revisão:**

- `henke/henke_router.py`
- `henke/security_signals.py`
- `henke/gate_registry.py`
- `henke/cli_pipeline.py`
- `henke/cli_banca.py`

**Scanners e travessia:**

- `henke/winpath.py`
- `henke/cli_ops.py`
- `henke/metricas/scan_manifest.py`
- `henke/metricas/hazard_scan.py`
- `henke/metricas/a11y_scan.py`
- `henke/metricas/ui_craft_scan.py`
- `henke/metricas/polyglot.py`
- `henke/metricas/assertless_scan.py`

**Evidência:**

- `henke/henke_gates.py`
- `henke/auto_gates.py`
- `henke/cli_check.py`

**Outros `is_symlink()`:**

- `henke/auto_audit.py`
- `henke/henke_clean.py`
- `henke/henke_detect.py`
- `henke/install_hook.py`
- `henke/install_skills.py`

**Baseline de tip:**

- `henke/henke_gate.py`
- `henke/spec_drift.py`

**Testes (novos):**

- `tests/test_reparse_coverage.py`
- `tests/test_reparse_posix.py`
- `tests/test_verdict_sidecar.py`
- `tests/test_gate_exec_binding.py`
- `tests/test_approval_identity.py`
- `tests/test_approval_levels.py`
- `tests/test_goldfish_six_axes.py`
- `tests/test_goldfish_transition.py`
- `tests/test_risk_vs_human_auth.py`
- `tests/test_historical_debt_evidence.py`
- `tests/test_gate_five_states.py`
- `tests/test_custody_location.py`
- `tests/test_custody_never_recreates.py`
- `tests/test_config_dir_repo.py`
- `tests/test_tree_hash_reparse.py`
- `tests/test_evidence_confinement_during_write.py`
- `tests/test_dossier_isolation.py`
- `tests/test_router_ambiguity.py`
- `tests/test_router_git_nominal.py`

**Configuração / versionamento / documentação (existentes):**

- `CHANGELOG.md`
- `PROTOCOLO.md`
- `AGENTS.md`
- `CLAUDE.md`

**Documentação (nova):**

- `docs/designs/henke-rc3-governanca.md`

### 4.2 Escopo L — licenciamento (spec separada)

**NÃO tocar nesta spec.** Pertence a `SPEC_MIGRACAO_APACHE2.md`.

> **CORREÇÃO R2b.** Esta subseção listava os 12 caminhos do escopo L. Isso a
> tornava **declarante**: o comentário do §4 diz `spec_drift.py exige touched ⊆
> declared` — logo listar um arquivo aqui **autoriza** tocá-lo nesta spec,
> contradizendo o próprio título "NÃO tocar nesta spec". A lista foi removida.
> O escopo L é declarado **apenas** em `SPEC_MIGRACAO_APACHE2.md` §4.1.
> Nenhum caminho é declarado nesta subseção.

**Resolução do conflito R1.** R1 listou os ports no escopo de licenciamento **e**
em "Não-autorizado". `spec_drift` trabalha por arquivo, não por linha — conflito
real. Os 5 ports ficam **apenas** na spec de licenciamento. Esta spec não os
declara, não os autoriza e não os toca.

### 4.3 Não-autorizado

Não tocar em: `henke/exec_contract.py`, `henke/_isoboot.py`,
`henke/gate_cache.py`, `henke/process_supervisor.py`, `henke/audit_ledger.py`,
`henke/metricas/contract_closure.py`, `henke/metricas/coverage_ledger.py`,
`henke/metricas/mutant_hunt.py`, `henke/mission_classifier.py`,
`henke/rs_git.py`, as 61 skills `henke-*/SKILL.md`, `install.sh`, `install.ps1`,
`bin/henke`, `bin/henke.cmd`.

> **EMENDA E2 (2026-12-08, autorizada pelo mantenedor).** `henke/cli_exec.py`
> saiu desta lista e entrou no §4. Motivo: é o **único** escritor de
> `exec_log.jsonl` (`cli_exec.py:543-560`) e a §2.14.2 exige que a linha
> carregue `run_id` e `gate`, ausentes do registro atual e sem canal de CLI ou
> de ambiente para transportá-los. Sem esta emenda o contrato de cinco campos
> é inexequível e `record_gate` rejeitaria todo registro com `command`,
> bloqueando a run permanentemente. Escopo: 55 → **56 caminhos**.
> A spec original está arquivada em
> `henke-rc3-plan/arquivo_spec_original/henke-rc3-governanca.PRE-EMENDA.md`
> (`SPEC_SHA256` `296e8810…2929`), preservando a auditoria da run
> `rc3-g-20261208`.

> **EMENDA E3 (2026-12-10, autorizada por Erick via Mark, delegada).** Os 6 arquivos de teste acima entram no §4 por
> medição: todos chamavam `record_gate(..., command=…)` sem `exec_log_seq`
> (31 falhas medidas 2×, todas `GATE-EXEC-UNLINKED`). Esse dublê é a forja que
> a §2.14.2 remove — não há como deixá-los verdes sem quebrar a spec. A
> migração é mecânica (produtor canônico no lugar do forjador); nenhuma
> asserção foi afrouxada. Fora do §4, nenhum outro arquivo de teste é
> autorizado. Pacote preparado em `E3_emenda_escopo_testes.md`.
>
> **DECISÃO pyproject (2026-12-10).** `pyproject.toml` saiu do §4 sem ser
> tocado: estava declarado mas intocado, e `contract_closure
> --require-touched` apontava só essa pendência. Menor risco de custódia é
> emendar o escopo, não tocar versão/`requires-python` sem release. Sem
> mudança de versão.

> **CORREÇÃO R2b.** O item das skills estava escrito como `SKILL.md` — um token
> sem diretório. `contract_closure.py` exige `declared ⊆ existing`; `SKILL.md`
> na raiz não existe, então a spec **falharia na própria validação**. Reescrito
> como `henke-*/SKILL.md` (padrão explícito). O verificador de escopo trata
> padrões com `*` como não-verificáveis por existência — ver
> `VALIDACAO_ESCOPO_RC3.txt`.

---
## 5. Pontes de Contrato

<!-- contract_closure.py valida cada ponte (modo identificador ou modo string/IPC entre aspas) -->

- ponte: `henke/winpath.py::is_reparse_entry -> henke/metricas/scan_manifest.py`
- ponte: `henke/winpath.py::is_reparse_entry -> henke/metricas/hazard_scan.py`
- ponte: `henke/winpath.py::is_reparse_entry -> henke/metricas/a11y_scan.py`
- ponte: `henke/winpath.py::is_reparse_entry -> henke/metricas/ui_craft_scan.py`
- ponte: `henke/winpath.py::is_reparse_entry -> henke/metricas/polyglot.py`
- ponte: `henke/winpath.py::is_reparse_entry -> henke/cli_ops.py`
- ponte: `henke/winpath.py::is_reparse_entry -> henke/henke_gates.py`
- ponte: `henke/winpath.py::is_reparse_entry -> henke/auto_gates.py`
- ponte: `henke/winpath.py::is_reparse_entry -> henke/auto_audit.py`
- ponte: `henke/winpath.py::is_reparse_entry -> henke/henke_clean.py`
- ponte: `henke/winpath.py::is_reparse_entry -> henke/henke_detect.py`
- ponte: `henke/winpath.py::is_reparse_entry -> henke/install_hook.py`
- ponte: `henke/winpath.py::is_reparse_entry -> henke/install_skills.py`
- ponte: `henke/rs_io.py::_config_dir -> henke/event_store.py`
- ponte: `henke/rs_io.py::_config_dir -> henke/rs_custody.py`
- ponte: `henke/rs_io.py::_config_dir -> henke/cli_check.py`
- ponte: `henke/rs_io.py::_config_dir -> henke/agent_bootstrap.py`
- ponte: `henke/rs_verify.py::_exit_ok -> henke/cli_check.py`
- ponte: `henke/rs_custody.py::verify_approval_token -> henke/rs_verify.py`
- ponte: `henke/security_signals.py::DESTRUCTIVE_SIGNALS -> henke/henke_router.py`
- ponte: `henke/gate_registry.py::MODE_GATE_KEYS -> henke/rs_verify.py`
- ponte: `henke/event_store.py::load_tip -> henke/henke_gate.py`
- ponte: `henke/event_store.py::load_tip -> henke/spec_drift.py`


## 6. Casos de Borda & Matriz Pre-Mortem de 40 Anos (Estadista)

1. **Queda de Energia / Crash Parcial** (`[MECÂNICO]`): sidecar de veredito com
   escrita atômica `.tmp` + rename (padrão `rs_io`). Sidecar parcial → `unverified`.
   `event_store` mantém cadeia + tip anchor; `truncate` rollback existente.

2. **Escala 100x / Efeito Tornado** (`[MECÂNICO]`): `is_reparse_entry` adiciona um
   `lstat` por entrada. Em repo de 100k arquivos, ~100k `lstat`. Medir; se >10% do
   tempo de scan, usar `os.scandir` com `DirEntry` (sem syscall extra no Windows).
   `scan_manifest` incremental já limita escopo.

3. **Direção de Dependência (3 Gavetas)** (`[MECÂNICO: fence_check.py]`):
   `winpath` é utilitário de baixo nível; scanners, `cli_ops`, evidência dependem
   dele. Sem UI nesta spec.

4. **Evolução & Migração de Estado** (`[MECÂNICO]`): runs RC2 sem sidecar e sem
   `exec_log_seq` → `unverified` com razão explícita. `event_store.migrate`
   idempotente preservado. `goldfish_certified` legível. Selo v2→v3 não tocado.

5. **Fronteira de Falsificabilidade** (`[MECÂNICO: canários bilaterais]`): cada
   item com par positivo/negativo. Ex.: waiver com evidência → `verified`;
   sem evidência → `blocked`. Sem o negativo, o fix troca falso-verde por
   falso-vermelho.

6. **Config dir divergente entre sessões** (`[MECÂNICO]`): `custody_location`
   explícito; divergência reportada, **nunca** resolvida por busca ou recriação.

7. **Junction em diretório de evidência** (`[MECÂNICO]`): validação antes do
   `mkdir` **e** no handle aberto. Externo byte-idêntico durante e depois.

8. **Junction em repo legítimo** (`[PROSA]`): `exit 2` sinaliza cobertura
   incompleta sem acusar achado. Documentar para o operador.

9. **Ambiguidade de intenção** (`[MECÂNICO]`): bloqueia com `INTENT-AMBIGUOUS`.
   Nunca concede escrita. Sem modo novo.

10. **Chave L2 indisponível** (`[PROSA]`): L2 é opt-in. Sem chave, saída declara
    `local-cooperative`. Nunca degradar silenciosamente para certificação forte.

---

## 7. Ledger Esperado de Comandos

- `python henke/spec_drift.py --spec docs/designs/henke-rc3-governanca.md --expected-hash <sha256> --against <base>`
- `python henke/metricas/contract_closure.py --spec docs/designs/henke-rc3-governanca.md --repo . --require-touched`
- `python henke/henke_cli.py exec --repo . -- pytest -q`
- `python henke/metricas/hazard_scan.py .`
- `python henke/metricas/assertless_scan.py tests`
- `python henke/metricas/a11y_scan.py .`
- `python henke/metricas/fence_check.py .`
- `python henke/metricas/mutant_hunt.py --target henke/rs_verify.py --diff --test-cmd "pytest tests/test_historical_debt_evidence.py -q"`

---

## 8. O que NÃO será verificado

- **Cobertura / CRAP** — sem medição válida. Fragmentos cobrem 31/74 módulos e
  omitem os módulos dos P0.
- **Kill rate de `mutant_hunt`** — não executado.
- **Concorrência** — locks lidos, não estressados.
- **POSIX** — 100% Windows nesta sessão. `is_reparse_entry` tem guard, mas o
  caminho POSIX **não foi exercitado**.
- **Python < 3.13** — `requires-python = ">=3.10"` não verificado.
- **Crash recovery mid-write** — não testado.
- **Migração v2→v3 do selo HMAC** — lida, não exercitada.
- **`henke approve` com humano real** — nunca executado.
- **L2 com chave real** — não testado; `cryptography`/`openssl` não verificados.
- **Independência de revisores** — `agent_id` é string. Limite do harness.
- **F-04 original (symlink de arquivo)** — inconclusivo; sem privilégio.
- **Wheel/sdist construídos** — não inspecionados.
- **Harnesses** — Claude Code, Cursor, Codex, Kiro: não revalidados.
- **Desempenho de modelos de IA** — nenhum modelo testado.
- **Tokens/créditos** — indisponíveis.
- **InfiniDeep** — não modificado.

---

## 9. Aprovação

`requires_human_auth: true`.

**Circularidade declarada:** a RC3 corrige o mecanismo de aprovação que
autorizaria a própria RC3. Esta spec **não** é auto-autorizada. Antes de
qualquer edição de produção:

1. Aprovação explícita do mantenedor sobre a proposta consolidada R2;
2. `henke approve` executado por humano em terminal separado;
3. `approval_binding` apontando para `head` + `spec_sha256` + `scope_sha256`
   desta spec, com `approved_by` + `purpose`.

Até lá: **nenhuma edição de produção.**

**Nível de garantia desta aprovação:** L1 (local cooperativa), salvo se o
mantenedor configurar L2. A saída deve declarar o nível — nunca certificar forte
com atestação local.
