# Design Spec — Wave 9 Hardening, Bootstrap e Contratos Noniv

**Spec-hash binding:** este documento é a spec de referência do `spec_drift.py` e do `contract_closure.py`. Alterá-la após aprovação invalida a aprovação.

## 1. Contexto & Problema

O HEAD deste checkout contém 58 skills. A Wave 9 traz os arquivos originais de `henke-ui-desktop` e `henke-ui-estresse` do worktree de integração da Wave 8 (`integrate_desktop_skills`) e acrescenta `henke-app-hardening`, chegando a 61 skills. A Wave 9 fecha cinco lacunas operacionais: pendências P1/P2/P3/P4/P6 do dogfooding, ausência de trava universal de leitura para agentes, ausência de hardening defensivo para apps desktop comerciais híbridos, leis de motion/desktop ainda sem portão mecânico e falta de um contrato Noniv com poda de contexto e auditor cego.

A implementação usa somente Python stdlib e dependências já declaradas. Nenhuma trava anti-forja F-01/F-02, ISO-BOOT, `_isoboot.py`, `state_paths.py`, `winpath.py`, `rs_custody.py`, `rs_mutations.py` ou `audit_ledger.py` será enfraquecida.

### 1.1 Fora de Escopo (Proibido Tocar)

- Não apagar, enfraquecer ou fazer skip em testes, canários, travas anti-forja ou skills existentes.
- Não apagar dados do dono, stashes, `.env`, `.secrets/`, outras worktrees ou diretórios antigos de `.agents/teamwork/`.
- Não adicionar dependências em `requirements.txt` ou `pyproject.toml`.
- Não implementar pentest ofensivo, bypass de licença, evasão ou vocabulário exploratório; a skill nova é estritamente defensiva.
- Não commitar nem publicar automaticamente.

### 1.2 Prioridades de Desempate

1. Imposição mecânica real e anti-forja intacta.
2. Coerência interna dos portões P1–P4.
3. Zero regressão Windows/Linux, Python 3.10+.
4. Contexto enxuto, idempotência e preservação do conteúdo do usuário fora dos marcadores.

## 2. Decisões Técnicas & Arquitetura

1. **P1:** `.henke/gate-baseline.json` continua estado local gitignored. Os três portões tratam de forma consistente uma baseline legítima gerada por `henke_gate.py baseline`; um digest externo da emissão autentica os bytes da baseline canônica. Os portões recusam conteúdo alterado, recibo divergente ou ausente e âncora Git incompatível.
2. **P2:** roteador e `security_signals.py` ganham calibração cirúrgica: verbos de construção/integração entram no composto, prototipação entra em execução, e `estoura` deixa de ser destrutivo em contexto de layout sem perder sinais destrutivos reais.
3. **P3:** `henke/skills_manifest.py` é a fonte única do catálogo. Validador, doctor, testes, instalador, Maestro e `pyproject.toml` derivam ou são conferidos contra ela; o número 61 nunca fica solto como constante operacional.
4. **P4:** `henke check --record-run <run_id>` captura saída física confinada dos portões executados e registra tríade por API interna com `manual=False`. A superfície `henke run record-gate` continua `manual=True`.
5. **P6:** arquivos sob `**/__henke_proto__/**` são sandbox explícito de desenvolvimento somente com `--allow-proto` ou política equivalente; staged/pre-commit bloqueiam com `exit 1`.
6. **Bootstrap:** `henke/agent_bootstrap.py` sincroniza sete entrypoints com marcadores `<!-- HENKE:PROTOCOLO:BEGIN/END -->`, sem destruir conteúdo fora deles. `henke ack` grava recibo hash-chain local. O portão `bootstrap` falha fechado quando `.henke/POLICY.json` tiver `enforce_bootstrap: true`, exceto bypass auditável de CI.
7. **Hardening/UI:** skill #61 documenta defesa comercial em camadas. `hazard_scan.py` ganha quatro detectores defensivos. `ui_craft_scan.py` detecta cinco anti-padrões de motion/desktop e retorna `exit 3` sem arquivos de UI.
8. **Noniv:** `prompts/03-compilador-contratos-noniv.md` define contrato enxuto, whitelist/ruído, teto configurável até 10 rodadas, circuit breaker e briefing cego.

9. **Portão de mutação:** resolver nomes alternativos em pacotes namespace pela origem encontrada no filesystem. A cobertura de mutação usa os imports reais dos testes, com um controle para módulos homônimos.

## 3. Contratos de Tipos, Entrada & Saída

### 3.1 CLI nova ou alterada

- `henke sync-agents --repo <dir> [--check] [--dry-run]`: `0` sincronizado ou escrita concluída; `1` entrada ausente/corrompida em `--check`; `2` uso inválido.
- `henke ack --repo <dir> --agent <id> --mode <ANALISAR|PLANEJAR|EXECUTAR>`: `0` recibo gravado; `2` uso inválido, entrypoint ausente/corrompido ou estado inseguro.
- `henke check --record-run <run_id>`: preserva o exit agregado normal e, quando portões executam, grava evidência confinada em `.henke/evidence/<run_id>/` pela API interna `record_gate(..., manual=False)`.
- `python henke/metricas/ui_craft_scan.py <path> [--json]`: `0` sem violações; `1` violação; `2` entrada/infra inválida; `3` sem arquivo de UI elegível.

### 3.2 Regras novas do `hazard_scan.py`

- `ELECTRON-INSECURE-CONFIG`
- `ELECTRON-DEVTOOLS-PROD`
- `DESKTOP-WILDCARD-BIND`
- `CLIENT-LICENSE-TRUST`

Todas aceitam supressão justificada `hazard-ok:` pelo mecanismo já existente e possuem canários positivo/negativo.

### 3.3 Regras do `ui_craft_scan.py`

- `UI-TRANSITION-ALL`
- `UI-EASE-IN-ENTER`
- `UI-SCALE-ZERO`
- `UI-LAYOUT-PROP-ANIM`
- `UI-KEYFRAMES-NO-REDUCED-MOTION`

Justificativa local usa `ui-craft-ok:` ou `hazard-ok:` conforme o mecanismo implementado, com canários bilaterais.

### 3.4 Recibo de leitura

`.henke/session_ack.json` é estado local, ignorado pelo Git, contendo `agent`, `mode`, `protocol_sha256`, `mapa_sha256` e `decisoes_sha256` quando aplicáveis, `head_sha`, `created_at` e hash-chain. O bootstrap exclui a baseline e o recibo pelo `info/exclude` local do Git. O recibo expira após 12h ou se o conteúdo reconhecido ou HEAD mudar. O pre-commit exige `EXECUTAR` e compara os bytes dos documentos no índice efetivo de `git commit` e de `git commit --all`, normalizando CRLF e LF. Índices externos e commits seletivos por caminho são recusados. Com `HENKE_AGENT` fornecido pelo executor, o portão exige o mesmo agente no recibo.

## 4. Escopo Declarado (Arquivos e Símbolos a Tocar)

<!-- spec_drift.py exige touched ⊆ declared; contract_closure.py exige declared ⊆ existing -->
- `docs/designs/wave9-hardening-bootstrap.md`
- `docs/designs/TEMPLATE.md`
- `HUB_DE_PROMPTS_HENKE.md`
- `prompts/README.md`
- `prompts/03-compilador-contratos-noniv.md`
- `PROTOCOLO.md`
- `AGENTS.md`
- `README.md`
- `pyproject.toml`
- `.gitignore`
- `.henke/POLICY.json`
- `CLAUDE.md`
- `.cursor/rules/henke-protocolo.mdc`
- `.windsurfrules`
- `.kiro/steering/henke-protocolo.md`
- `.github/copilot-instructions.md`
- `.gemini/GEMINI.md`
- `henke/spec_drift.py`
- `henke/henke_gate.py`
- `henke/metricas/metaconfig_diff.py`
- `henke/metricas/contract_closure.py`
- `henke/henke_router.py`
- `henke/security_signals.py`
- `henke/skills_manifest.py`
- `henke/validate_skills.py`
- `henke/cli_base.py`
- `henke/cli_check.py`
- `henke/cli_kernel.py`
- `henke/cli_pipeline.py`
- `henke/henke_cli.py`
- `henke/henke_gates.py`
- `henke/rs_verify.py`
- `henke/install_skills.py`
- `henke/agent_bootstrap.py`
- `henke/metricas/hazard_scan.py`
- `henke/metricas/ui_craft_scan.py`
- `henke/metricas/mutant_hunt.py`
- `henke/mission_classifier.py`
- `henke-ui-desktop/SKILL.md`
- `henke-ui-estresse/SKILL.md`
- `henke-app-hardening/SKILL.md`
- `henke-skills/SKILL.md`
- `henke-prepara/SKILL.md`
- `evals/router_corpus.jsonl`
- `evals/hazard_fixtures_manifest.json`
- `evals/canaries_metricas.py`
- `tests/test_wave9_core.py`
- `tests/test_agent_bootstrap.py`
- `tests/test_desktop_hardening.py`
- `tests/test_ui_craft_scan.py`
- `tests/test_security_signals.py`
- `tests/test_validator.py`
- `tests/test_install_hook.py`
- `tests/test_cli_pack.py`
- `tests/test_check_aggregation.py`
- `tests/test_mission_classifier.py`

## 5. Pontes de Contrato

<!-- contract_closure.py valida cada ponte (modo identificador ou modo string/IPC entre aspas) -->
- ponte: `henke/skills_manifest.py::SKILL_MANIFEST -> henke/validate_skills.py`
- ponte: `henke/skills_manifest.py::expected_skill_count -> henke/cli_base.py`
- ponte: `henke/agent_bootstrap.py::sync_agent_entrypoints -> henke/cli_base.py`
- ponte: `henke/agent_bootstrap.py::ack_session -> henke/henke_cli.py`
- ponte: `henke/metricas/ui_craft_scan.py::scan_ui_craft_path -> tests/test_ui_craft_scan.py`
- ponte: `henke/metricas/hazard_scan.py::scan_path -> tests/test_desktop_hardening.py`

## 6. Casos de Borda & Matriz Pre-Mortem de 40 Anos (Estadista)

1. **Queda de Energia / Crash Parcial** (`[MECÂNICO]`): recibos, evidence e arquivos de estado usam escrita atômica já estabelecida; sync-agents reescreve por arquivo temporário e replace.
2. **Escala 100x / Efeito Tornado** (`[MECÂNICO]`): scanners respeitam podas, limites e extensões existentes; ui_craft_scan usa varredura simples sem dependência externa.
3. **Direção de Dependência (3 Gavetas)** (`[MECÂNICO: fence_check.py]`): portões ficam em `henke/`/`henke/metricas/` e não importam UI; skills são documento, não executor.
4. **Evolução & Migração de Estado** (`[MECÂNICO]`): repos sem `enforce_bootstrap` mantêm comportamento anterior; repos novos e este checkout optam por enforcement explícito.
5. **Fronteira de Falsificabilidade** (`[MECÂNICO: canários bilaterais]`): testes provam fluxo permitido e proibido para P1/P2/P4/P5/P6, bootstrap, hazard e ui_craft.

## 7. Ledger Esperado de Comandos

- `python henke/spec_drift.py --repo . --spec docs/designs/wave9-hardening-bootstrap.md --expected-hash <sha256> --against HEAD`
- `python henke/metricas/contract_closure.py --repo . --spec docs/designs/wave9-hardening-bootstrap.md --against HEAD --require-touched`
- `python henke/metricas/metaconfig_diff.py --repo . --against HEAD --spec docs/designs/wave9-hardening-bootstrap.md`
- `python henke/henke_cli.py exec --repo . -- python -m unittest discover -s tests -p "test_*.py"`

## 8. O que NÃO será verificado

- As duas skills restauradas da Wave 8 têm verificação SHA-256 contra o worktree de origem. A Wave 9 cobre as cinco entregas deste contrato.
- Não será verificado comportamento real de GPUs, apps Electron empacotados, binários Rust/C++ compilados nem backends externos de licenciamento.
- Não será verificado publish/deploy nem execução em projetos externos (`Deep Shadow Studio`, `AnimeBuild`, `DeepCut`) nesta Wave.
