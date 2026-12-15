# Roadmap Técnico e Evolutivo (`ROADMAP.md`)

Este documento (`ROADMAP.md`) estabelece o horizonte planejado de evolução da **Suíte Henke** a partir da série `5.1.0-rc.2` (PEP 440: `5.1.0rc2`), integrada na `main` com a Wave 9 (`80dc5ea`), Licença Proprietária de Uso Gratuito (`cbb9d7f`) e os 4 hotfixes cumulativos de estabilidade e performance (`7ec3471`, `125325c`, `81a79e1`, `0ad81b6`), separando entregas imediatas de estabilização, evoluções compatíveis da série `5.x`, o horizonte arquitetural do **Henke Guard** e mudanças estruturais reservadas à futura série `6.0.0`.

---

## 1. Curto Prazo — Fechamento `5.1.0` GA (Série Estável Atual)

1. **Wave 9 + Hotfixes Integrados na `main` (Homologação Windows-first):**
   - Wave 9 (`80dc5ea`) validada em Windows 11 + Python 3.12 (`1.293+` testes, `85,13%` de cobertura global, `>= 92%` nos 8 módulos críticos, `93/93` canários bilaterais, Red Team `8/8 PASS`), seguida pela adoção da Licença Proprietária de Uso Gratuito e pelos hotfixes de cache/`scan-excludes`, `--version`/`--refresh-baseline`, `ledger reset`/`node --test` e otimização O(N) de `hazard_scan`/`polyglot`.
2. **Endurecimento do Fluxo Manual & Matriz CI Multi-SO (Pré-GA):**
   - Quando priorizado para emissão de `5.1.0-rc.3` / `5.1.0` GA: isolar `HENKE_STATE_DIR` em `tests/test_gate_exec_binding.py` sob `.github/workflows/ci.yml` para recolocar a matriz Linux/Windows (`3.10`/`3.11`/`3.12`) verde, e fechar o pacote de hardening do fluxo manual (`henke run init`, `henke report` filtrado por `run_id`, alinhamento de `risk_level`).
3. **Promoção `5.1.0-rc.N` -> `5.1.0` GA:**
   - Após aprovação humana explícita da Release Candidate e do registro transparente de dívida técnica (`docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md`), atualização única de `version = "5.1.0"` em `pyproject.toml`, tag `v5.1.0` e publicação controlada conforme `RELEASE_POLICY.md`.

---

## 2. Médio Prazo — Série `5.2.0` / `5.3.0` (Evoluções MINOR Retrocompatíveis)

Todas as entregas abaixo manterão 100% de compatibilidade retroativa com repositórios e scripts da série `5.0.0` / `5.1.0` (`VERSIONING.md` §5):

1. **Verificação Determinística de Otimizações de Performance (`5.2.0`):**
   - Incorporação revisada de portão dedicado de equivalência semântica + holdout oculto + benchmark pareado supervisionado (`perf_verify.py` e macro-skill `henke-refactor-perf`) em ciclo próprio da série `5.2.0`.
2. **Redução Orgânica de Complexidade e Hotspots de Cobertura Interna (`Ratchet` Contínuo):**
   - Expansão de testes unitários diretos sobre `henke/auto_audit.py`, `henke/auto_gates.py` e `henke/cli_banca.py`, aliada à refatoração semântica planejada por tabelas declarativas (nunca por fatiamento artificial — `ADR-007`) nos scanners históricos de `henke/metricas/`.
3. **Materialização Mecânica de Regras `[PROSA]` / `[A CONSTRUIR]` e `henke banca`:**
   - Conversão gradual de itens documentais remanescentes em verificadores estáticos opcionais e adaptadores externos opcionais sob `ChildSupervisor` para rodadas adversariais multi-modelo com quórum `>= 2/3`.
4. **Suporte Estendido a WSL2 e Ambientes Containerizados:**
   - Validação automatizada de repositórios montados em fronteiras NTFS/drvfs e containers rootless Linux.

---

## 3. Horizonte Arquitetural Futuro — `Henke Guard` (Apenas Planejamento, Zero Código Nesta Release)

> **Escopo estritamente documental:** o **Henke Guard** está registrado neste `ROADMAP.md` exclusivamente como diretriz arquitetural futura pós-`5.1.0`; nenhum daemon, serviço residente ou código de interceptação integra a série `5.1.0`.

O **Henke Guard** projetará a evolução da Suíte Henke de uma CLI invocada sob demanda para uma camada opcional de governança contínua fora da árvore dos repositórios, estruturada sobre cinco pilares:

1. **Serviço *Headless* Residente:**
   - Processo local leve, sem interface gráfica obrigatória e sem privilégios administrativos de kernel, operando em espaço de usuário com ciclo de vida auditável, consumo mínimo em ociosidade e encerramento limpo.
2. **Ativação e Desativação Global Explícita (`henke guard enable/disable/status`):**
   - Controle determinístico e reversível em 1 comando pelo operador humano (`enable`, `disable`, `status`), sem auto-inicialização oculta nem persistência furtiva após `disable`.
3. **Adaptadores Nativos para *Harnesses* de Agentes:**
   - Conectores padronizados para *hooks*, MCP e eventos de ferramentas de **Claude Code**, **Codex**, **Google Antigravity**, **Gemini CLI**, **Cursor** e equivalentes, traduzindo ações de edição/execução para o protocolo de modos (`ANALISAR`, `PLANEJAR`, `EXECUTAR`) sem exigir patches manuais em cada projeto.
4. **Governança Externa aos Projetos (Zero Pegada nos Repositórios Auditados):**
   - Armazenamento de políticas globais, ledgers encadeados (`LEDGER.json`, `exec_log.jsonl`, `events.jsonl`), sentinels de sessão, tokens de aprovação e manifestos de custódia **100% fora dos diretórios dos projetos**, preservando repositórios de terceiros completamente limpos de `.henke/` local quando desejado.
5. **Fiscalização Determinística em Tempo de Execução (*Runtime Enforcement*):**
   - Mediação *fail-closed* antes e depois de comandos/edições sensíveis: bloqueio em tempo real de escrita durante `ANALISAR`, validação de escopo contra a spec congelada em `EXECUTAR`, confinamento contra junções/symlinks/hardlinks, supervisão de subprocessos (`ChildSupervisor`) e exigência de autorização humana em operações `PUBLISH`.

---

## 4. Longo Prazo — Série `6.0.0` (Mudanças MAJOR Planejadas — Janela 2027+)

Mudanças incompatíveis agrupadas para minimizar atrito de migração (`VERSIONING.md` §4):

1. **Migração PEP 639 em `pyproject.toml` (`setuptools >= 77.0`):**
   - Substituição da tabela legada `license = { text = "LicenseRef-Henke-Proprietary-FreeUse ..." }` pelo formato PEP 639 (`license = "LicenseRef-Henke-Proprietary-FreeUse"` + `license-files = ["LICENSE", "henke-ui-antislop/LICENSE.demolab", "henke-ui-antislop/NOTICE.demolab"]`, preservando integralmente a Licença Proprietária de Uso Gratuito) antes do prazo de remoção do `setuptools` previsto para 2027.
2. **Revisão do Piso `requires-python` Pós-EOL do Python 3.10:**
   - Avaliação de elevação do piso mínimo para `requires-python >= 3.11` (permitindo uso nativo de `tomllib` da stdlib sem parser auxiliar Py 3.10 em `metaconfig_diff.py`).
3. **Remoção do Fallback Legado de Sidecars `5.0.0`:**
   - Encerramento definitivo da leitura de arquivos de chave simples sem hash de `state_dir` em `_config_dir()/{exec-tips,anchors,evidence-manifest}/`, exigindo exclusivamente o formato composto introduzido na `5.1.0` com utilitário prévio de migração.
