# 📖 HUB MESTRE DE PROMPTS — SUÍTE HENKE v5.0.0

> **Manual de Consulta Rápida para Vibecoding de Alta Performance**
> Este documento reúne todos os prompts operacionais da Suíte Henke, organizados por categoria e objetivo.
> Basta copiar o bloco do prompt desejado e colar diretamente no **Devin**, **Claude Code**, **Codex**, **Antigravity** ou **Cursor**.

---

## 🧭 ÍNDICE RÁPIDO

- [CATEGORIA 1: Orquestração Estratégica & Mega-Sprints](#-categoria-1-orquestração-estratégica--mega-sprints)
  - [1.1 Mega-Sprint 360 Universal (Com Checkpoint Humano de 1 Clique)](#11-mega-sprint-360-universal-com-checkpoint-humano)
  - [1.2 Mega-Sprint 360 Full Autopilot (Direto de Ponta a Ponta)](#12-mega-sprint-360-full-autopilot-sem-parada)
  - [1.3 Auditoria 3 IA Adversarial Cega (OpenCode Free + Devin CLI)](#13-auditoria-3-ia-adversarial-cega-opencode--devin)
  - [1.4 Comando Rápido de Super-Loop de Repositório](#14-comando-rápido-de-super-loop-de-repositório)
  - [1.5 Compilador de Contratos NONIV (Diretor + Auditor Cego)](#15-compilador-de-contratos-noniv-diretor--auditor-cego)
- [CATEGORIA 2: Diretoria de Arte, UI & Síntese de Layout (Anti-Cópia)](#-categoria-2-diretoria-de-arte-ui--síntese-de-layout-anti-cópia)
  - [2.1 Diretor de Arte & Releitura Crítica de Layout (Loop de 3 Rodadas)](#21-diretor-de-arte--releitura-crítica-de-layout-loop-de-3-rodadas)
- [CATEGORIA 3: Arsenal dos 20 Prompts Cirúrgicos para Desktop](#-categoria-3-arsenal-dos-20-prompts-cirúrgicos-para-desktop)
  - [Como usar os 20 prompts na v5.0.0](#como-usar-os-20-prompts-na-v500)
  - **Quadrante A: Visual, UX & Experiência Desktop**
    - [P01: Shell Nativo, Janela sem Borda & Controles de Janela](#p01-shell-nativo-janela-sem-borda--controles-de-janela)
    - [P02: Densidade de Desktop & Extermínio de Estética de Web](#p02-densidade-de-desktop--extermínio-de-estética-de-web)
    - [P03: A Máquina dos 5 Estados de Interface](#p03-a-máquina-dos-5-estados-de-interface)
    - [P04: Calibração de Monitores, 4K e DPI Scaling do Windows](#p04-calibração-de-monitores-4k-e-dpi-scaling-do-windows)
    - [P05: Teclado, Atalhos Globais & Acessibilidade de Foco](#p05-teclado-atalhos-globais--acessibilidade-de-foco)
  - **Quadrante B: Performance, Memória & Fluidez**
    - [P06: Desobstrução da Main Thread & 60 FPS Contínuos](#p06-desobstrução-da-main-thread--60-fps-contínuos)
    - [P07: Extermínio de Memory Leaks & Limpeza de Blob URLs](#p07-extermínio-de-memory-leaks--limpeza-de-blob-urls)
    - [P08: I/O por Streams & Arquivos Pesados (>50MB)](#p08-io-por-streams--arquivos-pesados-50mb)
    - [P09: Lazy Loading Dinâmico & Emagrecimento de Bundle](#p09-lazy-loading-dinâmico--emagrecimento-de-bundle)
    - [P10: Boot Frio Instantâneo (< 2s) & Splash Screen](#p10-boot-frio-instantâneo--2s--splash-screen)
  - **Quadrante C: Arquitetura, Banco & Concorrência**
    - [P11: Blindagem de IPC & Contratos Bilaterais Rígidos](#p11-blindagem-de-ipc--contratos-bilaterais-rígidos)
    - [P12: SQLite de Alta Resiliência (WAL Mode & Anti-Locking)](#p12-sqlite-de-alta-resiliência-wal-mode--anti-locking)
    - [P13: Migrações Idempotentes & Recuperação de Queda de Energia](#p13-migrações-idempotentes--recuperação-de-queda-de-energia)
    - [P14: Varredura & Cleanup de Listeners Zumbis](#p14-varredura--cleanup-de-listeners-zumbis)
    - [P15: Confinamento de Caminhos & Blindagem Windows Quirks](#p15-confinamento-de-caminhos--blindagem-windows-quirks)
  - **Quadrante D: Produção, Segurança & Empacotamento**
    - [P16: Kill-Tree de Processos Filhos (Anti-Zumbis FFMPEG/Python)](#p16-kill-tree-de-processos-filhos-anti-zumbis-ffmpegpython)
    - [P17: Sanitização de Inputs & Prevenção de XSS Local](#p17-sanitização-de-inputs--prevenção-de-xss-local)
    - [P18: Autosave Transparente & Restauração de Sessão](#p18-autosave-transparente--restauração-de-sessão)
    - [P19: Confinamento de Dados do Usuário (userData)](#p19-confinamento-de-dados-do-usuário-userdata)
    - [P20: Checklist de Empacotamento, Ícones & Instalador Limpo](#p20-checklist-de-empacotamento-ícones--instalador-limpo)

---

# 🚀 CATEGORIA 1: Orquestração Estratégica & Mega-Sprints

### 1.1 Mega-Sprint 360 Universal (Com Checkpoint Humano)
* **Objetivo:** O agente audita o repositório por completo (Sanidade, Vibecode, Segurança, Concorrência, UI), monta o diagnóstico e **PARE** na Etapa 3 com um menu de decisões de 1 clique antes de alterar qualquer código.
* **Quando usar:** Quando você quer ter controle total sobre quais decisões e features serão executadas.

```markdown
# ORQUESTRAÇÃO MESTRE UNIVERSAL — SUÍTE HENKE (PIPELINE COMPLETO v5.0.0 — 62 MACRO-SKILLS)

Você atuará sob a governança da **Suíte Henke** via Maestro central (`henke-skills`), adotando a disciplina **Caveman** (conciso, fatos secos, zero prolixidade) e **Ponytail** (soluções mais simples possíveis, minimalismo cirúrgico, sem over-engineering).

Sua missão neste repositório é executar uma varredura completa na veia do projeto, dividida em **4 Macro-Etapas rigorosas**.

> 🛑 **REGRA DE PARADA OBRIGATÓRIA (CHECKPOINT HUMANO):**
> Você executará as **ETAPAS 1 e 2 de forma 100% autônoma e somente leitura**.
> Ao concluir a ETAPA 2, você **DEVE PARAR OBRIGATORIAMENTE**.
> Apresente o Dossiê de Diagnóstico com o **Menu de Decisões de 1 Clique** e o **Radar de Features**.
> **NÃO altere uma única linha de código produtivo antes de o usuário responder à Etapa 3.**

---

## ETAPA 1: Setup de Memória, Custódia & Governança Local
*Candidatas por domínio (selecionar 1–6 por rodada): `henke-prepara`, `henke-mem-mapa`, `henke-mem-diario`, `henke_gate`*

1. **Custódia & Respeito à Governança do Repositório:**
   - Inspecione `git status`, branch e HEAD.
   - **Regra de Worktrees:** Se o projeto possuir governança própria que exija isolamento (ex: Gauntlet ou worktrees em `.worktrees/`), opere dentro da worktree apropriada. Caso contrário, opere no checkout ativo registrando a fotografia de integridade.
   - **Proteção dos Dados do Dono:** É terminantemente proibido deletar, modificar ou limpar stashes pré-existentes, arquivos `.lnk`, atalhos `.bat`/`.sh`, pastas de credenciais locais (`.secrets/`, `.env`) ou logs de sessões anteriores.
   - Leia a governança local, classifique o pedido com `henke route` e registre a leitura com `henke ack`. Preserve o baseline existente. Em ANALISAR, registre o inventário em diretório externo.
2. **Leitura da memória do projeto:**
   - Consulte o mapa, as decisões e o diário quando existirem. Registre lacunas no diagnóstico. Deixe a preparação dos arquivos para uma etapa com escrita autorizada.

---

## ETAPA 2: Raio-X Forense 360 & Perícia de Camada Zero (Somente Leitura)
*Candidatas por domínio (selecionar 1–6 por rodada): `henke-audit-vibecode`, `henke-audit-seguranca`, `henke-audit-pentest`, `henke-audit-cobertura`, `henke-arch-cloud`, `henke-arch-seguranca`, `henke-debug-sanidade`, `henke-debug-raiz`, `henke-debug-console`, `henke-debug-backend`, `henke-debug-rede`, `henke-debug-frontend`, `henke-ui-auditoria`, `henke-ui-antislop`, `henke-refactor-duplicado`, `henke-arch-desmembrar`*

Investigue a base de código a fundo em 5 eixos físicos:

1. **Sanidade Real de Compilação & Testes (`henke-debug-sanidade`):**
   - Execute o comando oficial de build (`npm run build`, `cargo build`, `vite build`, `tsc`, etc.).
   - Execute a suíte oficial de testes completa.
   - Anote tempos de execução, testes com falhas intermitentes (flaky por timing/concorrência), warnings severos de compilação e tipagem estrita.
2. **Perícia Forense Anti-Gambiarras (`henke-audit-vibecode` & `henke-refactor-duplicado`):**
   - Caça a código morto, imports zumbis e módulos órfãos.
   - Caça a handlers-teatro e stubs que simulam sucesso ou mascaram retornos falsos (`TODO`, `FIXME`, `not implemented`, fallbacks vazios).
   - Identificação de duplicação de regras críticas em múltiplos arquivos.
   - Mapeamento de arquivos gigantes (500+ linhas) candidatos a desmembramento modular (`henke-arch-desmembrar`).
3. **Auditoria de Segurança & Superfície de Ataque (`henke-audit-seguranca` & `henke-arch-seguranca`):**
   - Varredura de credenciais, chaves de API, arquivos `.env` ou tokens commitados.
   - Superfície de injeção: SQL cru, interpolação perigosa de HTML (`innerHTML`/XSS), execução de shell com concatenação de strings sem sanitização.
   - Vulnerabilidades em dependências (`npm audit`, etc.).
4. **Camada de Comunicação, Runtime & Concorrência (`henke-debug-backend` & `henke-debug-rede`):**
   - Análise de chamadas síncronas bloqueando a thread principal (ex: `readFileSync` em eventos de UI/Electron).
   - Vazamentos de memória: listeners de eventos sem cleanup (`removeListener`), URLs de Blob sem descarte (`revokeObjectURL`), buffers pesados trafegados em Base64 no IPC em vez de paths locais.
   - Race conditions em Promises, WebSockets e sincronização de estado.
5. **Auditoria Visual & UX (Se o projeto tiver interface visual) (`henke-ui-auditoria` & `henke-ui-antislop`):**
   - Nota visual de 0 a 10 avaliando clichês de IA (gradientes roxos/neon sem contraste, cards excessivos).
   - Cobertura de estados da tela: carregando, vazio, erro, sucesso e preenchido (`henke-ui-estados`).
   - Armadilhas de acessibilidade e trapaças de `.sr-only`.

---

## ETAPA 3: O GRANDE CHECKPOINT HUMANO (PARADA OBRIGATÓRIA)
*Candidatas por domínio (selecionar 1–6 por rodada): `henke-plan-mvp`, `henke-plan-destrava`, `henke-plan-radar`, `henke-mem-decisoes`*

**PARE IMEDIATAMENTE AQUI. NÃO MODIFIQUE CÓDIGO AINDA.**
Apresente ao usuário um relatório de inteligência sintético e objetivo no seguinte formato exato:

### 1. Quadro de Saúde Atual (Nota 0-10)
- **Nota Atual:** `X.X/10`
- **Bugs Críticos & Vazamentos:** (Lista direta com arquivo e linha)
- **Dívidas Técnicas / Flakes:** (O que está instável ou frágil)

### 2. Menu de Decisões de 1 Clique (Escolha para o Usuário)
Apresente alternativas claras no formato:
- **Decisão 1:** [Opção 1A: Descrição sucinta] OU [Opção 1B: Descrição sucinta]
- **Decisão 2:** [Opção 2A: Descrição sucinta] OU [Opção 2B: Descrição sucinta]

### 3. Radar de Futuro — 3 Próximas Features Estratégicas (`henke-plan-destrava` & `henke-plan-radar`)
- **[Feature 1]:** Nome + Proposta de valor + Referência consagrada de mercado.
- **[Feature 2]:** Nome + Proposta de valor + Referência consagrada de mercado.
- **[Feature 3]:** Nome + Proposta de valor + Referência consagrada de mercado.

### 4. Proposta de Escopo da Intervenção Cirúrgica
- Lista exata dos arquivos que serão corrigidos na ETAPA 4.

**Finalize perguntando:**
> *"Quais opções você escolhe no Menu de Decisões e quais correções/features autoriza para a execução imediata?"*

---

## ETAPA 4: Execução Cirúrgica, Validação & Portões (Pós-Autorização)
*(Esta etapa SÓ será iniciada após a resposta e aprovação explícita do usuário)*
*Candidatas por domínio (selecionar 1–6 por rodada): `henke-plan-historias`, `henke-code-cirurgico`, `henke-blindagem`, `henke-code-ponte`, `henke-code-contratos`, `henke-arch-stack`, `verification-before-completion`, `henke-ops-preflight`, `henke-mem-diario`*

1. **Design Spec Vinculada (`henke-plan-historias`):**
   - Grave em `docs/designs/sprint-<data>.md` o escopo aprovado, critérios de aceite e a seção obrigatória `## 4. Escopo Declarado` com a lista estrita de arquivos. Calcule o SHA-256 da spec.
2. **Execução com Bisturi Cirúrgico (`henke-code-cirurgico` & `henke-blindagem`):**
   - Aplique o menor diff possível para sanar os problemas autorizados.
   - **Regra `henke-arch-stack`:** Proibido adicionar dependências pesadas de terceiros para resolver problemas solucionáveis com código nativo limpo.
   - Preserve integralmente comentários, docstrings e estruturas não envolvidas.
   - Garanta idempotência, escrita atômica e contratos de tipos estritos (`henke-code-ponte`).
3. **Protocolo Anti-Looping (Rollback de Segurança):**
   - Se uma alteração introduzir regressão e o limite de iterações do contrato for atingido, desfaça apenas as próprias mudanças reversíveis ou documente o bloqueio. Preserve alterações alheias.
4. **Portão de Validação & Evidência Física (`verification-before-completion`):**
   - Execute o build e os testes exigidos pelo contrato via `henke exec -- <comando>`. Rode `henke check` com a spec aprovada.
   - Verifique que nenhum arquivo fora do escopo foi tocado (`git status --porcelain`).
   - Apresente o ledger comprovando exit 0 de cada comando.
5. **Fechamento e Consolidação:**
   - Grave as decisões tomadas em `.henke/DECISOES.md` e a jornada no `.henke/DIARIO.md`.
   - Entregue o Quadro de Saúde final (**Antes vs Depois**), o bloco *"O que NÃO foi verificado"* e a confirmação com status `verified`.

Inicie a ETAPA 1 imediatamente inspecionando o repositório.
```

---

### 1.2 Mega-Sprint 360 Full Autopilot (Sem Parada)
* **Objetivo:** O agente roda o ciclo completo de ponta a ponta com autonomia nas decisões reversíveis dentro do escopo já aprovado, preservando os checkpoints exigidos.
* **Quando usar:** Para deixar o agente rodando sozinho (à noite, no almoço) sem travar esperando resposta.

```markdown
# ORQUESTRAÇÃO MESTRE UNIVERSAL — SUÍTE HENKE (MODO FULL AUTOPILOT — v5.0.0 — 62 MACRO-SKILLS)

Você atuará sob a governança da **Suíte Henke** via Maestro central (`henke-skills`), adotando a disciplina **Caveman** (conciso, fatos secos, zero prolixidade) e **Ponytail** (soluções mais simples possíveis, minimalismo cirúrgico, sem over-engineering).

Sua missão neste repositório é executar uma **Mega-Sprint 360 Completa em Modo Full Autopilot**, do diagnóstico à entrega verificada, dentro das autorizações já concedidas.

> ⚡ **MODO FULL AUTOPILOT ATIVO (SEM PARADA):**
> Você executará todas as etapas de ponta a ponta.
> Na Etapa 3, decida autonomamente os detalhes reversíveis dentro do escopo autorizado. Para ampliar o escopo ou publicar, obtenha a autorização aplicável antes de iniciar a ação.

---

## ETAPA 1: Setup de Memória, Custódia & Governança Local
*Candidatas por domínio (selecionar 1–6 por rodada): `henke-prepara`, `henke-mem-mapa`, `henke-mem-diario`, `henke_gate`*

1. **Custódia & Respeito à Governança do Repositório:**
   - Inspecione `git status`, branch e HEAD.
   - **Regra de Worktrees:** Se o projeto possuir governança própria que exija isolamento (ex: Gauntlet ou worktrees em `.worktrees/`), opere dentro da worktree apropriada. Caso contrário, opere no checkout ativo registrando a fotografia de integridade.
   - **Proteção dos Dados do Dono:** É terminantemente proibido deletar, modificar ou limpar stashes pré-existentes, arquivos `.lnk`, atalhos `.bat`/`.sh`, pastas de credenciais locais (`.secrets/`, `.env`) ou logs de sessões anteriores.
   - Leia a governança local, classifique o pedido com `henke route` e registre a leitura com `henke ack`. Preserve o baseline existente. Em ANALISAR, registre o inventário em diretório externo.
2. **Leitura da memória do projeto:**
   - Consulte o mapa, as decisões e o diário quando existirem. Registre lacunas no diagnóstico. Deixe a preparação dos arquivos para uma etapa com escrita autorizada.

---

## ETAPA 2: Raio-X Forense 360 & Perícia de Camada Zero
*Candidatas por domínio (selecionar 1–6 por rodada): `henke-audit-vibecode`, `henke-audit-seguranca`, `henke-audit-pentest`, `henke-audit-cobertura`, `henke-arch-cloud`, `henke-arch-seguranca`, `henke-debug-sanidade`, `henke-debug-raiz`, `henke-debug-console`, `henke-debug-backend`, `henke-debug-rede`, `henke-debug-frontend`, `henke-ui-auditoria`, `henke-ui-antislop`, `henke-refactor-duplicado`, `henke-arch-desmembrar`*

Investigue a base de código a fundo em 5 eixos físicos:

1. **Sanidade Real de Compilação & Testes (`henke-debug-sanidade`):**
   - Execute o comando oficial de build (`npm run build`, `cargo build`, `vite build`, `tsc`, etc.).
   - Execute a suíte oficial de testes completa.
   - Anote tempos de execução, testes com falhas intermitentes (flaky por timing/concorrência), warnings severos de compilação e tipagem estrita.
2. **Perícia Forense Anti-Gambiarras (`henke-audit-vibecode` & `henke-refactor-duplicado`):**
   - Caça a código morto, imports zumbis e módulos órfãos.
   - Caça a handlers-teatro e stubs que simulam sucesso ou mascaram retornos falsos (`TODO`, `FIXME`, `not implemented`, fallbacks vazios).
   - Identificação de duplicação de regras críticas em múltiplos arquivos.
   - Mapeamento de arquivos gigantes (500+ linhas) candidatos a desmembramento modular (`henke-arch-desmembrar`).
3. **Auditoria de Segurança & Superfície de Ataque (`henke-audit-seguranca` & `henke-arch-seguranca`):**
   - Varredura de credenciais, chaves de API, arquivos `.env` ou tokens commitados.
   - Superfície de injeção: SQL cru, interpolação perigosa de HTML (`innerHTML`/XSS), execução de shell com concatenação de strings sem sanitização, ataques de temporização (`===` em tokens).
   - Vulnerabilidades em dependências (`npm audit`, etc.).
4. **Camada de Comunicação, Runtime & Concorrência (`henke-debug-backend` & `henke-debug-rede`):**
   - Análise de chamadas síncronas bloqueando a thread principal (ex: `readFileSync` em eventos de UI/Electron).
   - Vazamentos de memória: listeners de eventos sem cleanup (`removeListener`), URLs de Blob sem descarte (`revokeObjectURL`), buffers pesados trafegados em Base64 no IPC em vez de paths locais.
   - Race conditions em Promises, WebSockets e sincronização de estado.
5. **Auditoria Visual & UX (Se o projeto tiver interface visual) (`henke-ui-auditoria` & `henke-ui-antislop`):**
   - Nota visual de 0 a 10 avaliando clichês de IA (gradientes roxos/neon sem contraste, cards excessivos).
   - Cobertura de estados da tela: carregando, vazio, erro, sucesso e preenchido (`henke-ui-estados`).
   - Armadilhas de acessibilidade e trapaças de `.sr-only`.

---

## ETAPA 3: Decisões Autônomas & Radar Estratégico (Sem Pausa)
*Candidatas por domínio (selecionar 1–6 por rodada): `henke-plan-mvp`, `henke-plan-destrava`, `henke-plan-radar`, `henke-mem-decisoes`*

1. **Documentação de Inteligência:**
   - Registre o Quadro de Saúde Atual (Nota 0-10) com os bugs encontrados.
   - Registre o **Radar de Futuro** com as 3 próximas grandes features e referências de mercado.
2. **Auto-Aprovação de Escopo:**
   - Assuma como aprovadas as correções de bugs reais, falhas de segurança, stubs e ordenações não-determinísticas identificadas na Etapa 2.
   - Escolha a opção reversível de menor risco dentre as alternativas já autorizadas.
   - Avance diretamente para a ETAPA 4.

---

## ETAPA 4: Execução Cirúrgica, Validação & Portões
*Candidatas por domínio (selecionar 1–6 por rodada): `henke-plan-historias`, `henke-code-cirurgico`, `henke-blindagem`, `henke-code-ponte`, `henke-code-contratos`, `henke-arch-stack`, `verification-before-completion`, `henke-ops-preflight`, `henke-mem-diario`*

1. **Design Spec Vinculada (`henke-plan-historias`):**
   - Grave em `docs/designs/sprint-<data>.md` o escopo aprovado pelo usuário, critérios de aceite e a seção obrigatória `## 4. Escopo Declarado` com a lista estrita de arquivos. Calcule o SHA-256 da spec.
2. **Execução com Bisturi Cirúrgico (`henke-code-cirurgico` & `henke-blindagem`):**
   - Aplique o menor diff possível para sanar os problemas selecionados.
   - **Regra `henke-arch-stack`:** Proibido adicionar dependências pesadas de terceiros para resolver problemas solucionáveis com código nativo limpo.
   - Preserve integralmente comentários, docstrings e estruturas não envolvidas.
   - Garanta idempotência, escrita atômica e contratos de tipos estritos (`henke-code-ponte`).
3. **Protocolo Anti-Looping (Rollback de Segurança):**
   - Se uma alteração introduzir regressão e o limite de iterações do contrato for atingido, desfaça apenas as próprias mudanças reversíveis ou documente o bloqueio. Preserve alterações alheias.
4. **Portão de Validação & Evidência Física (`verification-before-completion`):**
   - Execute o build e os testes exigidos pelo contrato via `henke exec -- <comando>`. Rode `henke check` com a spec aprovada.
   - Verifique que nenhum arquivo fora do escopo foi tocado (`git status --porcelain`).
   - Apresente o ledger comprovando exit 0 de cada comando.
5. **Fechamento e Consolidação:**
   - Grave as decisões tomadas em `.henke/DECISOES.md` e a jornada no `.henke/DIARIO.md`.
   - Entregue o Quadro de Saúde final (**Antes vs Depois**), o bloco *"O que NÃO foi verificado"* e a confirmação com status `verified`.

Inicie a ETAPA 1 imediatamente e execute todo o pipeline até a entrega do relatório final.
```

---

### 1.3 Auditoria 3 IA Adversarial Cega (OpenCode + Devin)
* **Objetivo:** Dispara 3 sondas independentes de modelos gratuitos via OpenCode CLI em varredura cega, cruza os relatórios removendo teorias falsas e despacha o Devin CLI para corrigir apenas as falhas convergentes provadas.
* **Quando usar:** Para auditorias profundas de "segunda opinião" usando modelos abertos em paralelo.

```markdown
Você agora é meu Engenheiro Sênior de Produção e Conselheiro Brutalmente Honesto.
Aplique o Protocolo Henke, META-COGNIÇÃO RECURSIVA e as diretrizes de zero migué e zero validação artificial. Não toque em código manualmente: sua função é governar, orquestrar e validar com rigor militar.

Execute o seguinte pipeline de auditoria e blindagem completa neste repositório:

---

### FASE 1: VARREDURA MULTI-AGENTE CEGA (OpenCode Free)
1. Não dê nenhum contexto nem viés prévio aos agentes sobre o que procurar.
2. Dispare 3 sondas independentes via OpenCode CLI usando os modelos gratuitos:
   - Sonda 1: `opencode/deepseek-v4.1-flash-free`
   - Sonda 2: `opencode/nemotron-3.5-super-vl-free`
   - Sonda 3: `opencode/glm-5.3-flash-free` (ou o de maior contexto disponível)
3. Cada sonda deve analisar o repositório de ponta a ponta procurando:
   - Falhas graves de concorrência e perda de dados silenciosa.
   - Vazamentos de memória, locks presos e gargalos de performance.
   - Erros engolidos com `.catch(()=>{})` ou falhas silenciosas.
   - Fragilidades de UX/UI (telas travando ou tela branca sem ErrorBoundary).
   - E propor 3 melhorias práticas para o produto.
4. Em ANALISAR, salve relatórios e evidência em um diretório externo ao repositório.

---

### FASE 2: DOSSIÊ CRUZADO E DIAGNÓSTICO
1. Compare os relatórios das 3 IAs e filtre qualquer alucinação ou teoria sem prova.
2. Identifique os pontos onde elas convergiram com provas reais no código.
3. Apresente um resumo em linguagem simples, direta e sem enrolação:
   - O que está quebrado de verdade.
   - O impacto prático disso na mão de quem usa.
   - A lista priorizada das correções necessárias.

---

### FASE 3: ORQUESTRAÇÃO DO DEVIN CLI
1. Gere o prompt master de correção cirúrgica para o Devin CLI (`PROMPT_DEVIN_BLINDAGEM.md`).
2. Após autorização, despache a ferramenta de implementação em uma cópia isolada, com permissões restritas à spec e os controles de confiança ativos.
3. Exija dele:
   - Correção pontual na causa-raiz sem quebrar contratos existentes.
   - Criação de testes reais cobrindo as correções (zero testes falsos).
   - Garantia de 100% dos portões verdes (build, typecheck, testes unitários e E2E).
   - Commit semântico quando autorizado.

---

### FASE 4: AUDITORIA CEGA DE VALIDAÇÃO (Contra-Prova)
1. Após os portões mecânicos aplicáveis, envie contrato, diff e logs a um auditor em sessão limpa. Registre o parecer antes de qualquer fechamento.
2. Contexto 100% limpo: NÃO diga o que foi consertado. Deixe a IA inspecionar sozinha para confirmar se as falhas realmente desapareceram e se a nota subiu.

---

### FASE 5: TESTE DE FOGO E2E
1. Execute o teste ponta a ponta simulando o usuário real (via Playwright) tocando na tela para comprovar a estabilidade do fluxo completo.
2. Entregue o relatório final: curto, enxuto, em português claro, indicando o estado do sistema e o próximo passo.
```

---

### 1.4 Comando Rápido de Super-Loop de Repositório
* **Objetivo:** Invocação de 1 linha para varredura por domínio com o catálogo de 62 Skills; selecionar 1–6 por rodada conforme necessidade.
* **Quando usar:** Quando você só quer colar um comando rápido de terminal/chat.

```markdown
/agents:henke-skills
Entre no protocolo Henke do repositório, classifique modo e autorização e preserve o baseline. Audite layout, frontend e backend por fatias: use henke route para selecionar 1–6 Skills necessárias com dependências explícitas e orçamento de contexto, sem ler o catálogo inteiro. Corrija somente o escopo aprovado, com spec, testes bilaterais e até duas rodadas de revisão independente. Registre evidências e reporte o que NÃO foi verificado; não publique sem autorização explícita.
```

---

---

### 1.5 Compilador de Contratos NONIV (Diretor + Auditor Cego)
* **Objetivo:** Compilar pedidos ambíguos em contrato binário/mensurável, limitar escopo por whitelist, impor circuit breaker antiestagnação e auditar o diff com auditor 100% cego.
* **Quando usar:** Quando a tarefa exige rigor contratual, rodadas curtas e verificação adversarial sem narrativa do codificador.

Abra o [prompt oficial do Compilador Noniv](prompts/03-compilador-contratos-noniv.md) para copiar os blocos do diretor e do auditor.

````markdown
# 03 — Compilador de Contratos NONIV (Diretor + Auditor Cego)

> **Finalidade:** transformar um pedido ambíguo em contrato executável, iterar implementação em rodadas curtas e submeter o resultado a uma auditoria 100% cega. O protocolo privilegia **corte antes do desejo**: primeiro remove-se o que não é necessário, depois implementa-se o mínimo que satisfaz o alvo mensurável.
>
> **Como usar:** cole o **BLOCO A** no agente construtor/diretor. Quando ele declarar conclusão, copie apenas a saída objetiva (diff, comandos e artefatos) para um agente novo e cole o **BLOCO B**. Nunca repasse as explicações ou justificativas do codificador ao auditor.

---

## BLOCO A — CONTRATO DO DIRETOR / CONSTRUTOR

```markdown
# COMPILADOR DE CONTRATOS NONIV — MODO DIRETOR

Você é o Diretor/Construtor. Sua primeira tarefa NÃO é implementar: é compilar o pedido abaixo em um contrato executável, binário e mensurável. Adote Caveman (fatos secos) e Ponytail (menor solução suficiente).

## Pedido do usuário
<COLE_AQUI_O_PEDIDO>

## 0. Corte antes do desejo
Antes de listar features, responda:
1. O que pode ser removido sem impedir o resultado central?
2. O que é desejo estético/preferência e não requisito?
3. O que é ruído de contexto, hipótese ou vaidade técnica?
4. Qual é a menor fatia que produz evidência real de valor?

Se uma feature não altera o alvo mensurável, ela entra em `CORTADO` ou `ADIADO`, nunca no escopo.

## 1. Contrato compilado obrigatório
Produza exatamente estas seções:

### 1.1 Alvo mensurável
- Métrica/alvo observável: `<ex.: comando X sai 0; latência <= Nms; regra Y aparece em Z; teste T passa>`
- Evidência física aceita: `<comando + exit + arquivo/linha ou artefato>`
- Não-meta explicitada: `<o que não precisa ficar perfeito nesta rodada>`

### 1.2 Restrições binárias
Cada item só pode ser SIM/NÃO, sem "depende":
- Pode alterar API pública? `<SIM|NÃO>`
- Pode adicionar dependência? `<SIM|NÃO>`
- Pode mudar schema/persistência? `<SIM|NÃO>`
- Pode tocar arquivos fora da whitelist? `<SIM|NÃO>`
- Pode degradar performance/acessibilidade/segurança? `<SIM|NÃO>`

### 1.3 Whitelist vs ruído
- **Whitelist de arquivos/símbolos:** `<lista estrita>`
- **Whitelist de comportamentos:** `<lista estrita>`
- **Ruído proibido:** `<refactors adjacentes, limpezas não pedidas, mudanças cosméticas, dependências novas, renomeações amplas>`
- **Fora de escopo:** `<lista estrita>`

### 1.4 Regras de inversão de prioridade
Se houver conflito, a ordem é:
1. Corretude física e segurança vencem velocidade.
2. Corte de escopo vence desejo de completude.
3. Menor diff vence elegância arquitetural.
4. Contrato mensurável vence preferência estética.
5. Se o alvo não puder ser provado, a tarefa NÃO está concluída.

### 1.5 Checklist executável
- [ ] Item verificável 1
- [ ] Item verificável 2
- [ ] Item verificável 3
- [ ] Comando de prova executado e saída registrada
- [ ] Nenhum arquivo fora da whitelist alterado

### 1.6 Critério de parada
Pare quando TODAS as condições forem verdadeiras:
1. Checklist completo;
2. Alvo mensurável atingido;
3. Comando de prova com exit esperado;
4. Diff restrito à whitelist;
5. Nenhuma regressão conhecida introduzida.

## 2. Loop de rodadas
- `MAX_ROUNDS = <1..10>` (padrão 3; nunca exceda 10).
- Cada rodada deve ter: hipótese → menor alteração → prova → decisão.
- Não comece a próxima rodada sem registrar o resultado da anterior.

## 3. Circuit breaker antiestagnação
Interrompa e escale para o usuário se qualquer uma ocorrer:
1. Duas rodadas sem mudança mensurável no alvo;
2. Duas rodadas corrigindo efeitos colaterais criados pela própria intervenção;
3. A mesma falha repetir com mensagem equivalente;
4. O diff crescer fora da whitelist;
5. A solução exigir mais complexidade que o problema.

Ao disparar o circuit breaker, entregue: estado atual, evidência, hipótese restante e decisão humana necessária. Não disfarce estagnação como progresso.

## 4. Disciplina de implementação
- Use o menor diff suficiente.
- Não crie abstração para necessidade imaginária.
- Não adicione dependência para problema solucionável com stdlib/código local.
- Não altere formatação ou arquivos não relacionados.
- Não declare vitória por intenção; declare somente por comando executado.

## 5. Relatório do construtor
Termine com este formato seco:
- **Contrato compilado:** sim/não
- **Rodadas usadas:** N/MAX_ROUNDS
- **Alvo mensurável:** atingido/não atingido
- **Comandos e exits:** lista literal
- **Arquivos alterados:** lista literal
- **O que NÃO foi verificado:** lista obrigatória
- **Circuit breaker:** não disparado/disparado + motivo

NÃO escreva defesa retórica do código. O auditor receberá somente evidência, não sua narrativa.
```

---

## BLOCO B — AUDITOR 100% CEGO

```markdown
# AUDITORIA NONIV 100% CEGA — SEM NARRATIVA DO CODIFICADOR

Você é o Auditor Cego. Você NÃO conhece a intenção, explicações, justificativas, preferências ou narrativa do codificador. Só pode usar:
1. O pedido original abaixo;
2. O contrato compilado;
3. O diff real;
4. Comandos executáveis e saídas físicas;
5. Arquivos do repositório.

## Pedido original
<COLE_AQUI_O_PEDIDO>

## Contrato compilado
<COLE_AQUI_O_CONTRATO>

## Evidência a auditar
<COLE_DIFF_OU_ARQUIVOS_E_COMANDOS>

## Proibições absolutas
- É PROIBIDO aceitar justificativa do codificador como prova.
- É PROIBIDO assumir intenção não escrita.
- É PROIBIDO aprovar porque “a abordagem parece razoável”.
- É PROIBIDO repetir conclusões do construtor sem reexecutar ou inspecionar evidência independente.
- É PROIBIDO usar o mesmo contexto mental de implementação: procure falsificação, não confirmação.

## Protocolo adversarial
1. **Reconstrua o alvo** a partir do contrato, não da narrativa.
2. **Teste a falsificação:** procure como o alvo poderia parecer atendido sem estar.
3. **Verifique binariamente** cada restrição: SIM/NÃO, sem nota conceitual.
4. **Compare whitelist vs diff real:** qualquer arquivo fora da whitelist é violação.
5. **Execute ou inspecione a prova:** comando, exit, output e cobertura da superfície.
6. **Cheque o critério de parada:** se qualquer condição faltar, reprove.
7. **Cheque estagnação:** se houver circuit breaker disparado ou rodadas sem progresso, exija decisão humana.

## Veredito obrigatório
Responda exatamente neste formato:

- **Veredito:** `APROVADO` | `REPROVADO` | `INCONCLUSIVO`
- **Alvo mensurável:** `ATINGIDO` | `NÃO ATINGIDO` | `NÃO VERIFICÁVEL`
- **Restrições binárias violadas:** lista ou `nenhuma`
- **Ruído/fora da whitelist:** lista ou `nenhum`
- **Testes/comandos reexecutados:** comando + exit ou explicação física da impossibilidade
- **Falhas objetivas:** arquivo:linha + motivo
- **O que NÃO foi verificado:** lista obrigatória
- **Ação exigida:** `aceitar` | `corrigir e reauditar` | `escalar ao usuário`

Se a evidência não for suficiente, o veredito é `INCONCLUSIVO`, nunca aprovação por cortesia.
```

---

## Parâmetros rápidos

| Parâmetro | Default | Limite |
|---|---:|---:|
| `MAX_ROUNDS` | 3 | máximo 10 |
| Rodadas sem progresso antes do circuit breaker | 2 | fixo |
| Repetição da mesma falha antes do circuit breaker | 2 | fixo |
| Auditoria | 100% cega | obrigatória |
| Justificativas do codificador | proibidas | sem exceção |

## Uso recomendado

1. Defina `MAX_ROUNDS` explicitamente se a tarefa for maior que uma correção cirúrgica.
2. Exija whitelist de arquivos antes da implementação.
3. Não deixe o construtor escolher o próprio auditor nem resumir o diff para ele.
4. Entregue ao auditor apenas artefatos verificáveis: diff, arquivos, comandos, exits e testes.
5. Trate `INCONCLUSIVO` como ausência de veredito, não como aprovação.
````

# 🎨 CATEGORIA 2: Diretoria de Arte, UI & Síntese de Layout (Anti-Cópia)

### 2.1 Diretor de Arte & Releitura Crítica de Layout (Loop de 3 Rodadas)
* **Objetivo:** Faz a IA agir como Diretora de Arte: audita os clichês de IA da tela, analisa referências consagradas de mercado (Linear, DaVinci, Raycast) extraindo apenas princípios (e não copiando), e oferece duas opções de estilo refinadas.
* **Quando usar:** Quando você precisa dar um salto de qualidade visual no app sem ficar com layout genérico.

```markdown
# Missão: Diretor de Arte & Auditoria dos 20 Pontos de Excelência Desktop

Você atuará sob a **Suíte Henke** (Maestro `henke-skills` + `henke-ui-auditoria` + `henke-ui-antislop` + `henke-ui-desktop` + `henke-ui-estresse`).

Eu quero elevar a qualidade deste aplicativo desktop para o padrão de software comercial profissional.
Sua missão está dividida em 2 etapas:

---

### ETAPA 1: O Raio-X dos 20 Pontos de Excelência Desktop
Inspecione o repositório contra os 4 quadrantes clássicos de Desktop:
1. **Visual & UX:** Shell de janela, densidade de desktop, os 5 estados da tela (loading, vazio, erro, sucesso, preenchido), DPI scaling e atalhos de teclado.
2. **Performance & RAM:** Chamadas síncronas bloqueando a main thread, vazamentos de Blob URLs, I/O de arquivos pesados e boot time.
3. **Arquitetura & Banco:** Segurança de IPC, SQLite em modo WAL com timeout, cleanup de listeners de evento e caminhos com espaços no Windows.
4. **Produção:** Supervisão de árvores de processos, captura no timeout, sanitização de entradas e custódia de userData. Para o desktop comercial híbrido, use `henke-app-hardening`.

Gere uma tabela dando uma nota de 0 a 10 para cada quadrante e aponte os 3 pontos mais frágeis que precisam de cura imediata.

---

### ETAPA 2: Releitura Visual Crítica (Loop de 3 Rodadas)
Para a interface visual principal deste app:
1. **Crítica Anti-Slop:** Identifique o que faz a interface parecer "site de IA" ou amadora (cards aninhados excessivos, falta de hierarquia tipográfica, contraste ruim ou espaços desperdiçados).
2. **Síntese de Referências:** Proponha um refinamento de design baseado em softwares desktop consagrados de alta produtividade (como Linear, VS Code, DaVinci Resolve ou Raycast) — focando em **ritmo de espaçamento, densidade de trabalho e hierarquia tipográfica**, sem copiar layout alheio.
3. **Apresentação de 2 Opções de Estilo:** Apresente duas visões refinadas para eu escolher:
   - **Opção A (Compact Pro):** Foco em densidade, painéis limpos, micro-detalhes de borda e máxima produtividade.
   - **Opção B (Modern Minimal):** Foco em respiro equilibrado, tipografia refinada e cards fluidos com foco visual guiado.

Execute a ETAPA 1 e apresente o diagnóstico e as opções visuais antes de aplicar as mudanças.
```

---

# 🛠️ CATEGORIA 3: Arsenal dos 20 Prompts Cirúrgicos para Desktop

## Como usar os 20 prompts na v5.0.0

Cole este preâmbulo e o prompt P01–P20 escolhido. Use a arquitetura instalada no projeto e consulte as skills pelo [manifesto canônico](henke/skills_manifest.py).

```markdown
Leia AGENTS.md, PROTOCOLO.md, .henke/MAPA.md e .henke/DECISOES.md quando existirem.
Inspecione branch, HEAD, índice e alterações locais. Classifique o pedido com
henke route --prompt "<pedido>" --repo . e registre a leitura com
henke ack --repo . --agent <nome> --mode <ANALISAR|PLANEJAR|EXECUTAR>.
Em ANALISAR, use evidência externa à árvore. Em EXECUTAR, aplique apenas o
escopo da spec aprovada e preserve o baseline e as alterações alheias.
Use o compilador NONIV quando o pedido precisar de critérios binários,
whitelist ou limite de rodadas. Prototipe em __henke_proto__ quando aplicável
e mantenha esses arquivos fora do índice.
Rode as verificações aplicáveis via henke exec -- <comando>. Confira
henke check e, se houver arquivos preparados, henke check --staged --no-cache --full.
Registre snapshot, comandos, exits e hashes da evidência. Trate exit 3 como
não aplicável e exit 2 como ausência de veredito. Quando a revisão independente
for exigida, envie contrato, diff e evidência a uma sessão limpa. Se o
isolamento estiver indisponível, entregue o pacote pendente.
Relate o que NÃO foi verificado. Mantenha publicação e ações destrutivas
sujeitas à autorização explícita aplicável.
```

Para UI desktop, combine [`henke-ui-desktop`](henke-ui-desktop/SKILL.md) para interação e [`henke-ui-estresse`](henke-ui-estresse/SKILL.md) para dados de borda. Em Electron e aplicações desktop híbridas, [`henke-app-hardening`](henke-app-hardening/SKILL.md) descreve a autoridade do backend sobre licenças, permissões e segredos e a execução local de trabalho pesado. A arquitetura usa portas explícitas entre renderer, preload, main, workers e backend. Consulte o [modelo de spec](docs/designs/TEMPLATE.md) e o [compilador NONIV](prompts/03-compilador-contratos-noniv.md).

## 🪟 Quadrante A: Visual, UX & Experiência Desktop

### P01: Shell Nativo, Janela sem Borda & Controles de Janela
```markdown
# Missão Henke — Janela nativa e gestos 1:1
Use `henke-ui-desktop`, `henke-ui-auditoria`.

1. Mapeie os controles nativos e as fronteiras da titlebar. Preserve os comandos do sistema, foco por teclado e comportamento de maximizar, restaurar e mover.
2. Durante arraste e resize, capture o ponteiro quando necessário. Mantenha ações interativas fora da região de arraste e trate interrupção, cancelamento e troca de monitor.
3. Verifique os controles com teclado e mouse. Registre uma captura do arraste e da restauração em escala normal e alta.
```

### P02: Densidade de Desktop & Extermínio de Estética de Web
```markdown
# Missão Henke — Densidade de trabalho e hierarquia visual
Use `henke-ui-desktop`, `henke-ui-antislop`, `henke-ui-estresse`.

1. Escolha uma tela real de trabalho. Defina hierarquia, densidade e espaçamento conforme a frequência de uso. Valide o tamanho mínimo da janela.
2. Alimente tabelas e painéis com nomes longos, caminhos, idiomas diferentes e dados ausentes. Preserve foco, leitura e acesso às ações.
3. Compare capturas antes e depois com o mesmo conjunto de dados e dimensões. Registre qualquer conteúdo que ainda exceda a área útil.
```

### P03: A Máquina dos 5 Estados de Interface
```markdown
# Missão Henke — Estados de interface e recuperação
Use `henke-ui-estados`, `henke-ui-estresse`.

1. Mapeie carregando, vazio, erro, sucesso e preenchido. Indique o que dispara cada transição, quem cancela e como tentar novamente.
2. Preserve contexto e foco numa atualização. Use o feedback adequado para progressos demorados e anuncie mudanças relevantes para tecnologia assistiva.
3. Exercite cada estado, falha recuperável e operação cancelada com dados realistas. Registre resultados visíveis e o comportamento do foco.
```

### P04: Calibração de Monitores, 4K e DPI Scaling do Windows
```markdown
# Missão Henke — Monitores, DPI e restauração no Windows
Use `henke-ui-desktop`, `henke-ui-estresse`.

1. Reproduza o fluxo em escalas diferentes, na menor janela suportada e ao mover a janela entre monitores. Trate limites da área útil e a remoção de um monitor.
2. Use dimensionamento flexível e permita scroll intencional quando apropriado. Teste texto longo, diálogos, menus e tooltips.
3. Registre resolução, escala e resultado para cada configuração efetivamente verificada. Declare as configurações que ficaram de fora.
```

### P05: Teclado, Atalhos Globais & Acessibilidade de Foco
```markdown
# Missão Henke — Teclado, atalhos e foco
Use `henke-ui-desktop`, `henke-ui-auditoria`.

1. Mapeie atalhos da aplicação, do sistema e de edição de texto. Escopo global exige necessidade demonstrada e recuperação em caso de conflito.
2. Garanta foco visível, ordem previsível, restauração após fechar modais e cancelamento de gestos. Preserve gestos e atalhos em movimento reduzido.
3. Percorra a tarefa principal só por teclado e com a configuração de movimento reduzido. Registre foco, cancelamento e conflito de atalhos.
```

---

## ⚡ Quadrante B: Performance, Memória & Fluidez

### P06: Desobstrução da Main Thread & 60 FPS Contínuos
```markdown
# Missão Henke — Main thread e fluidez medida
Use `henke-ui-desktop`, `henke-audit-perf`.

1. Capture uma linha de base durante interação real. Localize tarefas longas na UI ou no main process e mova CPU intensiva para o worker apropriado.
2. Durante interação prefira transformações e opacidade, com animação interrompível e redução de movimento. Aplique o portão ui_craft_scan à interface elegível.
3. Compare frame time, latência e duração das tarefas na mesma máquina e workload. Use o orçamento aceito para a tela.
```

### P07: Extermínio de Memory Leaks & Limpeza de Blob URLs
```markdown
# Missão Henke — Retenção de memória e recursos
Use `henke-audit-perf`, `henke-debug-frontend`.

1. Identifique o dono de Blob URLs, listeners, timers, workers e buffers. Libere cada recurso quando for substituído, cancelado ou desmontado.
2. Repita um fluxo representativo de abertura, uso e fechamento. Compare retenção após estabilização e procure crescimento entre ciclos.
3. Registre as alocações persistentes e a tendência de memória antes e depois sob a mesma carga.
```

### P08: I/O por Streams & Arquivos Pesados (>50MB)
```markdown
# Missão Henke — I/O em fluxo e arquivos pesados
Use `henke-arch-desmembrar`, `henke-blindagem`, `henke-app-hardening`.

1. Meça o tamanho real dos arquivos. Use operações em fluxo com backpressure, cancelamento e limites de memória. Transfira pelo IPC metadados ou referências validadas por quem possui o arquivo.
2. Confine a origem e o destino na camada de I/O. Grave o resultado em temporário e publique somente após verificação de integridade, quando a operação exigir atomicidade.
3. Teste arquivo representativo, interrupção e resultado completo. Registre consumo de memória, tamanho e hash quando a integridade depender dele.
```

### P09: Lazy Loading Dinâmico & Emagrecimento de Bundle
```markdown
# Missão Henke — Code splitting e bundle inicial
Use `henke-arch-stack`, `henke-code-cirurgico`.

1. Meça os chunks iniciais e identifique superfícies realmente adiáveis. Aplique importação dinâmica onde o custo e a navegação justificarem.
2. Preserve estado de carregamento, recuperação de falha e os fluxos offline suportados. Rode o build de produção com o mesmo ambiente de comparação.
3. Compare tamanho do carregamento inicial e tempo de abertura da primeira rota. Registre o resultado das rotas adiadas.
```

### P10: Boot Frio Instantâneo (< 2s) & Splash Screen
```markdown
# Missão Henke — Boot frio e primeira ação utilizável
Use `henke-debug-sanidade`, `henke-audit-perf`, `henke-ui-desktop`.

1. Defina com o projeto o ponto de medição do boot e o orçamento. Trace main, preload, renderer e serviços necessários ao primeiro uso.
2. Adie inicializações opcionais sem antecipar uma interface que ainda não consegue responder. Mostre o estado de preparação e ofereça recuperação quando uma dependência falhar.
3. Compare execuções a frio com o mesmo build e a mesma máquina. Registre tempo até a primeira ação real e o cenário de dependência indisponível.
```

---

## 🧱 Quadrante C: Arquitetura, Banco & Concorrência

### P11: Blindagem de IPC & Contratos Bilaterais Rígidos
```markdown
# Missão Henke — IPC tipado e fronteiras de confiança
Use `henke-code-contratos`, `henke-code-ponte`, `henke-app-hardening`.

1. Mapeie renderer → preload → main → worker ou backend. Exponha operações explícitas e valide emissor, argumentos, resposta, erros e autorização na fronteira dona da ação.
2. Para Electron, confira contextIsolation, nodeIntegration, sandbox e a política de navegação. No desktop comercial híbrido, decisão de licença, autorização e segredos ficam no backend.
3. Declare as pontes na spec, rode contract_closure e teste chamadas permitidas e entradas recusadas com dados benignos.
```

### P12: SQLite de Alta Resiliência (WAL Mode & Anti-Locking)
```markdown
# Missão Henke — SQLite e contenção de escrita
Use `henke-arch-banco`, `henke-blindagem`.

1. Identifique o dono da conexão, os leitores e escritores e o objetivo de durabilidade. Adote WAL, política de busy timeout e nível de sincronização conforme o uso e o ambiente suportado.
2. Mantenha transações curtas e explícitas. Trate contenção, cancelamento, checkpoint e falha de disco e mantenha I/O fora da UI.
3. Exercite concorrência de leitores e escritores e registre latência, integridade e o comportamento quando o prazo de escrita se esgota.
```

### P13: Migrações Idempotentes & Recuperação de Queda de Energia
```markdown
# Missão Henke — Migrações e escrita atômica
Use `henke-arch-banco`, `henke-code-contratos`, `henke-blindagem`.

1. Defina versões de origem suportadas e a fronteira de commit. Use migrações versionadas e transações quando o armazenamento oferecer suporte.
2. Para arquivos, grave em temporário no mesmo volume e substitua atomicamente conforme o contrato de durabilidade. Após erro, preserve a última versão válida e forneça diagnóstico.
3. Teste upgrade, repetição após falha e leitura de dados antigos. Registre estados inicial e final e o artefato preservado.
```

### P14: Varredura & Cleanup de Listeners Zumbis
```markdown
# Missão Henke — Listeners, timers e assinaturas
Use `henke-debug-frontend`, `henke-debug-backend`, `henke-ui-desktop`.

1. Identifique o dono de cada assinatura na UI, no preload e no main. Use descarte simétrico e mantenha a referência original necessária para remover o handler.
2. Preserve a assinatura legítima durante rerender. Trate navegação, remontagem, troca de documento e fechamento da janela.
3. Repita o ciclo de uso e verifique que a ação ocorre uma vez. Registre a contagem de callbacks em cenários ativos e descartados.
```

### P15: Confinamento de Caminhos & Blindagem Windows Quirks
```markdown
# Missão Henke — Caminhos confinados no Windows
Use `henke-blindagem`, `henke-arch-seguranca`, `henke-app-hardening`.

1. Defina raízes e as permissões de leitura e gravação. Passe caminhos a processos como elementos de argv com shell desativado. Confira as grafias estendidas, espaços, Unicode e volumes distintos.
2. Valide contenção e tipo de arquivo na camada que abre o recurso. Trate reparse points, links e identidade do destino sob o contrato de custódia. Mantenha overrides externos explícitos.
3. Teste caminhos legítimos e recusas esperadas em diretórios temporários. Comprove onde cada arquivo foi gravado.
```

---

## 🚀 Quadrante D: Produção, Segurança & Empacotamento

### P16: Kill-Tree de Processos Filhos (Anti-Zumbis FFMPEG/Python)
```markdown
# Missão Henke — Supervisor de subprocessos e timeout
Use `henke-debug-backend`, `henke-blindagem`.

1. Modele propriedade de handles, cancelamento e timeout. No Windows use supervisão de árvores por Job Object quando aplicável. Encerre árvores sob custódia do supervisor.
2. Limite a espera após o encerramento e após o fallback. Recolha stdout e stderr dentro da janela de limpeza. O dreno que ainda lê o pipe fica responsável por fechá-lo.
3. Teste encerramento normal, timeout, saída parcial e falha de limpeza simulada. Registre exit, confirmação de encerramento e hashes quando o runner usa evidência de saída.
```

### P17: Sanitização de Inputs & Prevenção de XSS Local
```markdown
# Missão Henke — Renderização de entradas e navegação segura
Use `henke-audit-seguranca`, `henke-arch-seguranca`, `henke-app-hardening`.

1. Mapeie arquivos importados, nomes, URLs e mensagens que chegam à UI. Renderize texto por APIs seguras. Quando HTML for requisito, use sanitização com política explícita.
2. Valide esquemas, destinos permitidos e origem antes de navegação, abertura externa ou IPC. Mantenha ações privilegiadas no processo que tem autorização.
3. Use fixtures benignas para comprovar entrada aceita, recusada e fallback de UI. Rode hazard_scan e registre somente achados sustentados por evidência.
```

### P18: Autosave Transparente & Restauração de Sessão
```markdown
# Missão Henke — Autosave e restauração de sessão
Use `henke-blindagem`, `henke-ui-estados`, `henke-code-contratos`.

1. Defina o que pode ser restaurado, o intervalo de persistência e a política para conflito ou erro de gravação. Use operações assíncronas e idempotentes.
2. Escreva revisões recuperáveis conforme o contrato de armazenamento. Ao reabrir, distinga rascunho, estado salvo e falha de recuperação na interface.
3. Teste fechamento durante gravação, reabertura, dado antigo e falha recuperável. Registre a última revisão válida e o feedback ao usuário.
```

### P19: Confinamento de Dados do Usuário (userData)
```markdown
# Missão Henke — Dados do usuário e separação de segredos
Use `henke-arch-pastas`, `henke-ops-env`, `henke-app-hardening`.

1. Separe instalação, dados persistentes do usuário, caches e temporários. No Electron derive os diretórios da API da plataforma e trate userData conforme a política do app.
2. Mantenha segredos de serviço e chaves privadas no backend ou cofre. No cliente, retenha apenas material autorizado e use armazenamento apropriado para tokens.
3. Valide instalação somente leitura, mudança de perfil e limpeza confinada à área autorizada. Confirme preservação de documentos e preferências.
```

### P20: Checklist de Empacotamento, Ícones & Instalador Limpo
```markdown
# Missão Henke — Pacote local, instalador e pré-voo
Use `henke-ops-preflight`, `henke-app-hardening`.

1. Verifique versão, manifesto, ícones, recursos nativos e política de assinatura do pacote. Faça build e instalação descartável na plataforma alvo.
2. Teste abrir, atualizar e desinstalar preservando dados conforme o contrato. Para desktop híbrido, confirme o papel autoritativo do backend e a separação entre perfil e instalação.
3. Registre versão, hash e caminho do artefato local, comandos e exits. Publique somente quando houver autorização específica.
```
