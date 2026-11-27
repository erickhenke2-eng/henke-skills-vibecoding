# 📖 HUB MESTRE DE PROMPTS — SUÍTE HENKE (GUIA COMPLETO & CATEGORIZADO)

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
# ORQUESTRAÇÃO MESTRE UNIVERSAL — SUÍTE HENKE (PIPELINE COMPLETO 53 SKILLS & 8 PORTÕES MÉTRICOS)

Você atuará sob a governança da **Suíte Henke** via Maestro central (`henke-skills`), adotando a disciplina **Caveman** (conciso, fatos secos, zero prolixidade) e **Ponytail** (soluções mais simples possíveis, minimalismo cirúrgico, sem over-engineering).

Sua missão neste repositório é executar uma varredura completa na veia do projeto, dividida em **4 Macro-Etapas rigorosas**.

> 🛑 **REGRA DE PARADA OBRIGATÓRIA (CHECKPOINT HUMANO):**
> Você executará as **ETAPAS 1 e 2 de forma 100% autônoma e somente leitura**.
> Ao concluir a ETAPA 2, você **DEVE PARAR OBRIGATORIAMENTE**.
> Apresente o Dossiê de Diagnóstico com o **Menu de Decisões de 1 Clique** e o **Radar de Features**.
> **NÃO altere uma única linha de código produtivo antes de o usuário responder à Etapa 3.**

---

## ETAPA 1: Setup de Memória, Custódia & Governança Local
*Skills acionadas: `henke-prepara`, `henke-mem-mapa`, `henke-mem-diario`, `henke_gate`*

1. **Custódia & Respeito à Governança do Repositório:**
   - Inspecione `git status`, branch e HEAD.
   - **Regra de Worktrees:** Se o projeto possuir governança própria que exija isolamento (ex: Gauntlet ou worktrees em `.worktrees/`), opere dentro da worktree apropriada. Caso contrário, opere no checkout ativo registrando a fotografia de integridade.
   - **Proteção dos Dados do Dono:** É terminantemente proibido deletar, modificar ou limpar stashes pré-existentes, arquivos `.lnk`, atalhos `.bat`/`.sh`, pastas de credenciais locais (`.secrets/`, `.env`) ou logs de sessões anteriores.
   - Se disponível no path, inicialize: `python henke/henke_gate.py baseline`. Caso contrário, grave formalmente os arquivos sujos/limpos no inventário de memória.
2. **Setup da Memória do Projeto (`henke-prepara`):**
   - Garanta a pasta `.henke/` com `DIARIO.md`, `DECISOES.md` e crie `docs/designs/`.
   - Gere/atualize o mapa estrutural em `.henke/MAPA.md` identificando a árvore essencial e pontos de entrada.

---

## ETAPA 2: Raio-X Forense 360 & Perícia de Camada Zero (Somente Leitura)
*Skills: `henke-audit-vibecode`, `henke-audit-seguranca`, `henke-audit-pentest`, `henke-audit-cobertura`, `henke-arch-cloud`, `henke-arch-seguranca`, `henke-debug-sanidade`, `henke-debug-raiz`, `henke-debug-console`, `henke-debug-backend`, `henke-debug-rede`, `henke-debug-frontend`, `henke-ui-auditoria`, `henke-ui-antislop`, `henke-refactor-duplicado`, `henke-arch-desmembrar`*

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
*Skills acionadas: `henke-plan-mvp`, `henke-plan-destrava`, `henke-plan-radar`, `henke-mem-decisoes`*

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
*Skills: `henke-plan-historias`, `henke-code-cirurgico`, `henke-blindagem`, `henke-code-ponte`, `henke-code-contratos`, `henke-arch-stack`, `verification-before-completion`, `henke-ops-preflight`, `henke-mem-diario`*

1. **Design Spec Vinculada (`henke-plan-historias`):**
   - Grave em `docs/designs/sprint-<data>.md` o escopo aprovado, critérios de aceite e a seção obrigatória `## 4. Escopo Declarado` com a lista estrita de arquivos. Calcule o SHA-256 da spec.
2. **Execução com Bisturi Cirúrgico (`henke-code-cirurgico` & `henke-blindagem`):**
   - Aplique o menor diff possível para sanar os problemas autorizados.
   - **Regra `henke-arch-stack`:** Proibido adicionar dependências pesadas de terceiros para resolver problemas solucionáveis com código nativo limpo.
   - Preserve integralmente comentários, docstrings e estruturas não envolvidas.
   - Garanta idempotência, escrita atômica e contratos de tipos estritos (`henke-code-ponte`).
3. **Protocolo Anti-Looping (Rollback de Segurança):**
   - Se qualquer alteração introduzir quebra de build ou falha em testes que antes passavam, e não for sanada em até 2 iterações, reverta o diff do arquivo para o baseline e documente o impedimento. Jamais faça gambiarras em cascata para mascarar quebras.
4. **Portão de Validação & Evidência Física (`verification-before-completion`):**
   - Execute novamente o build completo e a suíte inteira de testes.
   - Verifique que nenhum arquivo fora do escopo foi tocado (`git status --porcelain`).
   - Apresente o ledger comprovando exit 0 de cada comando.
5. **Fechamento e Consolidação:**
   - Grave as decisões tomadas em `.henke/DECISOES.md` e a jornada no `.henke/DIARIO.md`.
   - Entregue o Quadro de Saúde final (**Antes vs Depois**), o bloco *"O que NÃO foi verificado"* e a confirmação com status `verified`.

Inicie a ETAPA 1 imediatamente inspecionando o repositório.
```

---

### 1.2 Mega-Sprint 360 Full Autopilot (Sem Parada)
* **Objetivo:** O agente roda o ciclo completo de ponta a ponta sem pedir confirmação no meio, auto-aprovando as opções mais seguras e entregando tudo testado e corrigido.
* **Quando usar:** Para deixar o agente rodando sozinho (à noite, no almoço) sem travar esperando resposta.

```markdown
# ORQUESTRAÇÃO MESTRE UNIVERSAL — SUÍTE HENKE (MODO FULL AUTOPILOT — 53 SKILLS & 8 PORTÕES MÉTRICOS)

Você atuará sob a governança da **Suíte Henke** via Maestro central (`henke-skills`), adotando a disciplina **Caveman** (conciso, fatos secos, zero prolixidade) e **Ponytail** (soluções mais simples possíveis, minimalismo cirúrgico, sem over-engineering).

Sua missão neste repositório é executar uma **Mega-Sprint 360 Completa em Modo Full Autopilot**, do diagnóstico à entrega final verificada, sem interrupções humanas.

> ⚡ **MODO FULL AUTOPILOT ATIVO (SEM PARADA):**
> Você executará todas as etapas de ponta a ponta.
> Na Etapa 3 (Decisões & Radar), documente o diagnóstico e assuma como **automaticamente aprovadas** as opções de menor risco e maior solidez arquitetural.
> Selecione os bugs, vulnerabilidades e dívidas críticas encontradas e avance imediatamente para a Etapa 4 (Execução Cirúrgica & Portões) sem aguardar aprovação externa.

---

## ETAPA 1: Setup de Memória, Custódia & Governança Local
*Skills acionadas: `henke-prepara`, `henke-mem-mapa`, `henke-mem-diario`, `henke_gate`*

1. **Custódia & Respeito à Governança do Repositório:**
   - Inspecione `git status`, branch e HEAD.
   - **Regra de Worktrees:** Se o projeto possuir governança própria que exija isolamento (ex: Gauntlet ou worktrees em `.worktrees/`), opere dentro da worktree apropriada. Caso contrário, opere no checkout ativo registrando a fotografia de integridade.
   - **Proteção dos Dados do Dono:** É terminantemente proibido deletar, modificar ou limpar stashes pré-existentes, arquivos `.lnk`, atalhos `.bat`/`.sh`, pastas de credenciais locais (`.secrets/`, `.env`) ou logs de sessões anteriores.
   - Se disponível no path, inicialize: `python henke/henke_gate.py baseline`. Caso contrário, grave formalmente os arquivos sujos/limpos no inventário de memória.
2. **Setup da Memória do Projeto (`henke-prepara`):**
   - Garanta a pasta `.henke/` com `DIARIO.md`, `DECISOES.md` e crie `docs/designs/`.
   - Gere/atualize o mapa estrutural em `.henke/MAPA.md` identificando a árvore essencial e pontos de entrada.

---

## ETAPA 2: Raio-X Forense 360 & Perícia de Camada Zero
*Skills: `henke-audit-vibecode`, `henke-audit-seguranca`, `henke-audit-pentest`, `henke-audit-cobertura`, `henke-arch-cloud`, `henke-arch-seguranca`, `henke-debug-sanidade`, `henke-debug-raiz`, `henke-debug-console`, `henke-debug-backend`, `henke-debug-rede`, `henke-debug-frontend`, `henke-ui-auditoria`, `henke-ui-antislop`, `henke-refactor-duplicado`, `henke-arch-desmembrar`*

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
*Skills acionadas: `henke-plan-mvp`, `henke-plan-destrava`, `henke-plan-radar`, `henke-mem-decisoes`*

1. **Documentação de Inteligência:**
   - Registre o Quadro de Saúde Atual (Nota 0-10) com os bugs encontrados.
   - Registre o **Radar de Futuro** com as 3 próximas grandes features e referências de mercado.
2. **Auto-Aprovação de Escopo:**
   - Assuma como aprovadas as correções de bugs reais, falhas de segurança, stubs e ordenações não-determinísticas identificadas na Etapa 2.
   - Escolha automaticamente a opção de menor risco (mais conservadora e com menor superfície de regressão).
   - Avance diretamente para a ETAPA 4.

---

## ETAPA 4: Execução Cirúrgica, Validação & Portões
*Skills: `henke-plan-historias`, `henke-code-cirurgico`, `henke-blindagem`, `henke-code-ponte`, `henke-code-contratos`, `henke-arch-stack`, `verification-before-completion`, `henke-ops-preflight`, `henke-mem-diario`*

1. **Design Spec Vinculada (`henke-plan-historias`):**
   - Grave em `docs/designs/sprint-<data>.md` o escopo auto-aprovado, critérios de aceite e a seção obrigatória `## 4. Escopo Declarado` com a lista estrita de arquivos. Calcule o SHA-256 da spec.
2. **Execução com Bisturi Cirúrgico (`henke-code-cirurgico` & `henke-blindagem`):**
   - Aplique o menor diff possível para sanar os problemas selecionados.
   - **Regra `henke-arch-stack`:** Proibido adicionar dependências pesadas de terceiros para resolver problemas solucionáveis com código nativo limpo.
   - Preserve integralmente comentários, docstrings e estruturas não envolvidas.
   - Garanta idempotência, escrita atômica e contratos de tipos estritos (`henke-code-ponte`).
3. **Protocolo Anti-Looping (Rollback de Segurança):**
   - Se qualquer alteração introduzir quebra de build ou falha em testes que antes passavam, e não for sanada em até 2 iterações, reverta o diff do arquivo para o baseline e documente o impedimento. Jamais faça gambiarras em cascata para mascarar quebras.
4. **Portão de Validação & Evidência Física (`verification-before-completion`):**
   - Execute novamente o build completo e a suíte inteira de testes.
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
4. Salve todos os relatórios brutos em `.henke/audits/`.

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
2. Despache o Devin CLI em modo não-interativo com permissões de edição:
   `devin --prompt-file PROMPT_DEVIN_BLINDAGEM.md -p --permission-mode dangerous --respect-workspace-trust false`
3. Exija dele:
   - Correção pontual na causa-raiz sem quebrar contratos existentes.
   - Criação de testes reais cobrindo as correções (zero testes falsos).
   - Garantia de 100% dos portões verdes (build, typecheck, testes unitários e E2E).
   - Commit semântico rastreado.

---

### FASE 4: AUDITORIA CEGA DE VALIDAÇÃO (Contra-Prova)
1. Após o Devin comitar, mande a sonda mais afiada (DeepSeek Flash Free) auditar o código novamente.
2. Contexto 100% limpo: NÃO diga o que foi consertado. Deixe a IA inspecionar sozinha para confirmar se as falhas realmente desapareceram e se a nota subiu.

---

### FASE 5: TESTE DE FOGO E2E
1. Execute o teste ponta a ponta simulando o usuário real (via Playwright) tocando na tela para comprovar a estabilidade do fluxo completo.
2. Entregue o relatório final: curto, enxuto, em português claro, indicando o estado do sistema e o próximo passo.
```

---

### 1.4 Comando Rápido de Super-Loop de Repositório
* **Objetivo:** Invocação rápida de 1 linha para varredura geral completa com as 53 skills.
* **Quando usar:** Quando você só quer colar um comando rápido de terminal/chat.

```markdown
/agents:henke-skills
quero que vc entre no protocolo dentro do repositorio e siga todos os passos de auditoria, lendo as skills e fazendo um super loop geral pra analisar layout, backend, frontend e tudo que puder olhar com testes unitarios de todos os tipos e se encontrar problemas ja corrigir e sempre revisar tudo conforme o protocolo henke completo. faça o ciclo de ler todas as skills de todas as fases com as 53 skills e me de um relatorio completo aqui na tela em texto mesmo, e salvando tudo dentro do repositorio como manda a governança do projeto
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

Você atuará sob a **Suíte Henke** (Maestro `henke-skills` + `henke-ui-auditoria` + `henke-ui-antislop` + `henke-blindagem`).

Eu quero elevar a qualidade deste aplicativo desktop para o padrão de software comercial profissional.
Sua missão está dividida em 2 etapas:

---

### ETAPA 1: O Raio-X dos 20 Pontos de Excelência Desktop
Inspecione o repositório contra os 4 quadrantes clássicos de Desktop:
1. **Visual & UX:** Shell de janela, densidade de desktop, os 5 estados da tela (loading, vazio, erro, sucesso, preenchido), DPI scaling e atalhos de teclado.
2. **Performance & RAM:** Chamadas síncronas bloqueando a main thread, vazamentos de Blob URLs, I/O de arquivos pesados e boot time.
3. **Arquitetura & Banco:** Segurança de IPC, SQLite em modo WAL com timeout, cleanup de listeners de evento e caminhos com espaços no Windows.
4. **Produção:** Morte de processos filhos (FFmpeg/Python zumbis), sanitização de inputs e integridade da pasta userData.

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

## 🪟 Quadrante A: Visual, UX & Experiência Desktop

### P01: Shell Nativo, Janela sem Borda & Controles de Janela
```markdown
# Missão Henke: Calibração da Janela & Shell Desktop Nativo
Você atuará sob a Suíte Henke (henke-skills + henke-ui-feedback + henke-code-cirurgico).
Seu objetivo é transformar a janela deste app em uma experiência desktop sólida e fluida:
1. Verifique a barra de título customizada: garanta que a área de arrasto use `-webkit-app-region: drag`, mas que todos os botões (Fechar, Minimizar, Maximizar, menus) tenham explicitamente `-webkit-app-region: no-drag` para não perder cliques.
2. Implemente o clique duplo na barra de título para alternar entre Maximizado e Restaurado.
3. Inspecione as bordas e cantos da janela: garanta que o redimensionamento nativo do SO funcione suavemente em todos os 4 cantos e bordas.
4. Execute os testes existentes e comprove que o ciclo de fechar/minimizar funciona sem erros no console.
```

### P02: Densidade de Desktop & Extermínio de Estética de Web
```markdown
# Missão Henke: Densidade Profissional & Extermínio de Clichês de Web
Você atuará sob a Suíte Henke (henke-skills + henke-ui-antislop + henke-ui-tipografia).
Este app é um software desktop de trabalho, não uma landing page de marketing:
1. Elimine espaçamentos gigantescos de web (padding de 64px, fontes de 32px para coisas simples). Aplique uma grade compacta e profissional (base 4px/8px, tipografia base de 12px a 14px).
2. Substitua caixas coloridas e degradês neon genéricos por bordas sutis com contraste de 1px (estilo Linear/VS Code), separando painéis de navegação, área de trabalho e inspetor lateral.
3. Garanta que o usuário veja a informação principal sem precisar rolar páginas infinitas.
4. Entregue um screenshot ou relatório comparativo do antes vs depois da densidade visual.
```

### P03: A Máquina dos 5 Estados de Interface
```markdown
# Missão Henke: Cobertura Completa dos 5 Estados de Tela
Você atuará sob a Suíte Henke (henke-skills + henke-ui-estados + henke-code-cirurgico).
Nenhuma tela ou lista deste app pode ficar "morta" ou em branco sem feedback visual:
1. Mapeie todas as telas e listas principais do app e garanta que todas cubram os 5 estados:
   - Carregando: Exiba Skeletons animados sutis, nunca tela preta ou spinner congelado.
   - Vazio: Mensagem elegante, ícone sutil e um botão de ação claro ("Criar primeiro item").
   - Erro: Mensagem humana com botão de "Tentar Novamente", sem expor stack trace cru.
   - Sucesso/Salvo: Feedback instantâneo e sutil (badge, check verde ou toast discreto).
   - Preenchido: Visual limpo com paginação virtual ou scroll infinito estável.
2. Aplique as correções com diff cirúrgico e valide o comportamento de cada estado.
```

### P04: Calibração de Monitores, 4K e DPI Scaling do Windows
```markdown
# Missão Henke: Suporte a Múltiplas Resoluções e Escala de DPI (100% a 200%)
Você atuará sob a Suíte Henke (henke-skills + henke-ui-responsivo + henke-blindagem).
Usuários de desktop usam monitores que variam de notebooks 1366x768 até telas 4K com escala de 125% ou 150%:
1. Inspecione o CSS/layout para garantir que unidades de medida não quebrem ou fiquem borradas em resoluções altas ou sob escalas fracionadas do Windows (125%, 150%, 175%).
2. Trave larguras mínimas para painéis laterais colapsáveis para evitar que elementos se esmaguem em telas menores (notebooks 1080p).
3. Garanta que ícones SVGs usem vetores nítidos sem distorção em qualquer densidade de pixels.
4. Execute os builds e verifique que nenhum overflow horizontal indesejado apareceu.
```

### P05: Teclado, Atalhos Globais & Acessibilidade de Foco
```markdown
# Missão Henke: Navegação por Teclado e Mapeamento de Atalhos
Você atuará sob a Suíte Henke (henke-skills + henke-ui-feedback + henke-code-cirurgico).
Softwares profissionais de desktop são operados na velocidade do teclado:
1. Implemente os atalhos universais essenciais: `Ctrl+S` (Salvar), `Ctrl+Z` (Desfazer), `Ctrl+Shift+Z` (Refazer) e `Esc` (Fechar modal/cancelar seleção).
2. Verifique a navegação por `Tab`: a ordem de foco deve ser lógica de cima para baixo, da esquerda para a direita, sem prender o usuário em armadilhas de foco (focus traps).
3. Adicione anéis de foco visuais (`focus-visible`) elegantes para navegação por teclado.
4. Crie uma central simples ou modal de ajuda rápida ao pressionar `Ctrl+/` ou `?` listando os atalhos.
```

---

## ⚡ Quadrante B: Performance, Memória & Fluidez

### P06: Desobstrução da Main Thread & 60 FPS Contínuos
```markdown
# Missão Henke: Caça a Bloqueios da Main Thread (Zero Lag)
Você atuará sob a Suíte Henke (henke-skills + henke-debug-frontend + henke-debug-backend).
A interface do Electron precisa responder a 60 FPS ininterruptos, mesmo processando tarefas pesadas:
1. Faça uma varredura rigorosa por chamadas de I/O síncronas (`fs.readFileSync`, `fs.writeFileSync`, `execSync`, cálculos pesados de JSON) rodando no processo principal ou na thread de UI.
2. Migre todas essas chamadas síncronas para `fs.promises` ou delegue operações pesadas para Workers / processos filhos.
3. Garanta que animações e cliques não congelem durante salvamentos de arquivos ou inicializações.
4. Execute a suíte de testes comprovando zero regressões.
```

### P07: Extermínio de Memory Leaks & Limpeza de Blob URLs
```markdown
# Missão Henke: Caça a Vazamentos de Memória & Blobs Órfãos
Você atuará sob a Suíte Henke (henke-skills + henke-debug-raiz + henke-blindagem).
Um app desktop pode ficar aberto por dias sem reiniciar; a memória RAM não pode acumular lixo:
1. Procure todos os pontos onde `URL.createObjectURL` é chamado e garanta que exista o `URL.revokeObjectURL` correspondente assim que a mídia for carregada ou descartada.
2. Inspecione componentes visuais, players de mídia e gráficos canvas/WebGL: garanta que texturas, buffers e instâncias de players sejam devidamente destruídos no unmount.
3. Verifique se caches em memória possuem limite máximo (LRU cache) para não crescerem indefinidamente.
4. Entregue o ledger comprovando os pontos onde a memória foi estancada.
```

### P08: I/O por Streams & Arquivos Pesados (>50MB)
```markdown
# Missão Henke: Pipeline de Mídia por Streams (Anti-Heap Crash)
Você atuará sob a Suíte Henke (henke-skills + henke-arch-desmembrar + henke-blindagem).
Tentar carregar arquivos de mídia grandes (vídeos, áudios, zips) inteiros na memória quebra o Node/Electron:
1. Inspecione os pipelines de importação, exportação e processamento de arquivos maiores que 20MB.
2. Elimine qualquer leitura que faça `fs.readFile` jogando buffers gigantescos no IPC em formato Base64.
3. Substitua por tráfego de caminhos de arquivos (`file paths`) no disco ou Streams assíncronos (`fs.createReadStream` / `pipe`), deixando o consumo de RAM quase zerado.
4. Valide a integridade dos dados gerados com hashes SHA-256 antes e depois.
```

### P09: Lazy Loading Dinâmico & Emagrecimento de Bundle
```markdown
# Missão Henke: Code-Splitting e Otimização de Chunks
Você atuará sob a Suíte Henke (henke-skills + henke-arch-stack + henke-code-cirurgico).
Carregar o aplicativo inteiro no primeiro segundo retarda o início do programa:
1. Inspecione o build do frontend (`vite build`, `webpack`) e identifique chunks que excedam 500 kB.
2. Isole painéis secundários (telas de configurações, modais pesados, visualizadores complexos) através de imports dinâmicos (`import()`).
3. Verifique se dependências pesadas de terceiros podem ser substituídas por alternativas nativas mais leves (`henke-arch-stack`).
4. Rode o build de produção e apresente a redução em MBs obtida no chunk inicial.
```

### P10: Boot Frio Instantâneo (< 2s) & Splash Screen
```markdown
# Missão Henke: Otimização de Inicialização a Frio (Fast Boot)
Você atuará sob a Suíte Henke (henke-skills + henke-debug-frontend + henke-debug-sanidade).
O usuário clica no ícone e quer ver o app abrir imediatamente:
1. Analise o arquivo de entrada do Electron (`main.ts`/`index.ts`): adie a inicialização de serviços pesados que não são necessários nos primeiros 500ms.
2. Exiba a janela da interface assim que o HTML base estiver pronto, usando skeletons visuais enquanto o banco de dados conecta em segundo plano.
3. Elimine qualquer roundtrip síncrono que trave a primeira renderização da tela.
4. Cronometre e documente o tempo de boot frio antes e depois da intervenção.
```

---

## 🧱 Quadrante C: Arquitetura, Banco & Concorrência

### P11: Blindagem de IPC & Contratos Bilaterais Rígidos
```markdown
# Missão Henke: Engenharia de Contratos IPC Tipados e Seguros
Você atuará sob a Suíte Henke (henke-skills + henke-code-contratos + henke-code-ponte).
A ponte entre o Node.js e a tela é o ponto mais crítico de estabilidade e segurança:
1. Garanta que o Electron use `contextIsolation: true` e `nodeIntegration: false`.
2. Verifique todos os canais `ipcMain.handle` e `ipcRenderer.invoke`: cada mensagem deve ter um schema formal correspondente (TypeScript/Zod) garantindo que nenhum dado inesperado quebre o backend ou a UI.
3. Elimine o envio de referências de objetos complexos; trafegue apenas estruturas serializáveis limpas.
4. Rode a suíte de testes e o typecheck provando zero divergências de contrato.
```

### P12: SQLite de Alta Resiliência (WAL Mode & Anti-Locking)
```markdown
# Missão Henke: Blindagem do SQLite em Modo WAL com Concorrência
Você atuará sob a Suíte Henke (henke-skills + henke-arch-banco + henke-blindagem).
Evite de uma vez por todas o erro clássico de "database is locked" em apps locais:
1. Configure as PRAGMAs de alta concorrência na conexão do SQLite:
   - `PRAGMA journal_mode = WAL;` (permite leituras concorrentes enquanto grava).
   - `PRAGMA busy_timeout = 5000;` (espera até 5 segundos em vez de quebrar imediatamente sob concorrência).
   - `PRAGMA synchronous = NORMAL;` (combina performance máxima com segurança contra falhas de energia).
2. Garanta que operações de escrita em lote usem transações atômicas explícitas (`BEGIN TRANSACTION` ... `COMMIT`).
3. Escreva um teste de estresse executando escritas concorrentes e comprove que zero erros de lock ocorrem.
```

### P13: Migrações Idempotentes & Recuperação de Queda de Energia
```markdown
# Missão Henke: Migrações de Banco Seguras & Escrita Atômica em Disco
Você atuará sob a Suíte Henke (henke-skills + henke-arch-banco + henke-blindagem).
Se o computador do usuário desligar da tomada no meio de uma gravação, o app não pode corromper:
1. Verifique o sistema de migrações do banco: garanta que elas rodem em ordem de versão, sejam idempotentes e usem transações para nunca deixar tabelas pela metade.
2. Onde houver salvamento de arquivos de projeto ou JSONs no disco, aplique a técnica de Escrita Atômica: grave primeiro em um arquivo temporário (`.tmp`) e faça a substituição atômica (`fs.rename` / `os.replace`).
3. Valide que arquivos corrompidos anteriores são detectados e tratados sem crashar o boot do app.
```

### P14: Varredura & Cleanup de Listeners Zumbis
```markdown
# Missão Henke: Caça e Extermínio de Event Listeners Zumbis
Você atuará sob a Suíte Henke (henke-skills + henke-debug-frontend + henke-debug-backend).
Listeners esquecidos no Electron geram vazamento de memória e chamadas duplicadas:
1. Faça uma varredura completa em todos os arquivos de UI e Electron procurando `ipcRenderer.on`, `window.addEventListener` e subscribers de stores/WebSockets.
2. Certifique-se de que cada registro possua seu par obrigatório de cancelamento (`removeListener`, `removeEventListener`, `unsubscribe`) no hook de desmontagem do componente (`onUnmounted` no Vue, cleanup no `useEffect` do React).
3. Garanta que trocar de tela repetidamente 10 vezes não execute a mesma ação 10 vezes em cascata.
4. Execute os testes unitários comprovando que todos os listeners foram limpos.
```

### P15: Confinamento de Caminhos & Blindagem Windows Quirks
```markdown
# Missão Henke: Blindagem contra Peculiaridades e Caminhos do Windows
Você atuará sob a Suíte Henke (henke-skills + henke-blindagem + henke-arch-seguranca).
O Windows possui peculiaridades de caminhos que quebram a maioria dos scripts mal testados:
1. Inspecione todas as manipulações de caminho de arquivo: garanta o uso de `path.resolve` / `path.normalize`, nunca concatenação ingênua de strings com barras `/`.
2. Certifique-se de que caminhos com espaços (ex: `C:\Program Files\Meu App`), acentos (`ação.txt`) ou letras de drive (`C:\`, `F:\`) sejam envelopados com aspas ao serem passados para processos externos (FFmpeg, Python).
3. Previna path traversal: valide que arquivos do usuário nunca consigam escapar para fora das pastas autorizadas usando `.is_relative_to()` ou verificações de raiz.
4. Valide a suíte de testes no ambiente Windows.
```

---

## 🚀 Quadrante D: Produção, Segurança & Empacotamento

### P16: Kill-Tree de Processos Filhos (Anti-Zumbis FFMPEG/Python)
```markdown
# Missão Henke: Gestão do Ciclo de Vida de Processos Filhos (Tree Kill)
Você atuará sob a Suíte Henke (henke-skills + henke-debug-backend + henke-blindagem).
Processos externos chamados pelo app não podem continuar rodando sozinhos se o app fechar:
1. Verifique como o Electron gerencia o ciclo de vida de ferramentas spawnadas (FFmpeg, workers Python, CLIs).
2. Adicione handlers nos eventos `will-quit` e `before-quit` do Electron para enviar sinal de encerramento (`SIGTERM` / `SIGKILL` em árvore) para todos os PIDs filhos ativos.
3. Implemente timeout de segurança para matar processos teimosos que não responderem em até 3 segundos.
4. Comprove em teste manual/automatizado que fechar a janela mata 100% dos executáveis filhos no Gerenciador de Tarefas.
```

### P17: Sanitização de Inputs & Prevenção de XSS Local
```markdown
# Missão Henke: Auditoria de Segurança & Sanitização de Superfície
Você atuará sob a Suíte Henke (henke-skills + henke-audit-seguranca + henke-arch-seguranca).
Mesmo um app desktop local pode sofrer injeção de código através de dados importados:
1. Procure e elimine qualquer uso de `innerHTML`, `v-html`, `dangerouslySetInnerHTML` ou `eval()` que receba dados de arquivos externos, nomes de arquivos ou entradas de usuário.
2. Substitua por manipulação segura de nós DOM (`textContent`, `append`) ou sanitize com biblioteca auditada (DOMPurify).
3. Verifique se links clicáveis que abrem no navegador do usuário usam `shell.openExternal` estritamente com validação de protocolo `http://` ou `https://` (bloqueando protocolos perigosos como `file://` ou `javascript:`).
4. Entregue o ledger de segurança confirmando a eliminação das brechas.
```

### P18: Autosave Transparente & Restauração de Sessão
```markdown
# Missão Henke: Autosave Não-Intrusivo & Recuperação de Sessão
Você atuará sob a Suíte Henke (henke-skills + henke-blindagem + henke-mem-decisoes).
O usuário nunca deve perder trabalho se tropeçar no fio do computador:
1. Implemente um mecanismo de autosave com debounce (ex: 2 segundos após a última alteração do usuário), salvando o estado do projeto de forma assíncrona sem travar a interface.
2. Grave o último estado ativo e posição de trabalho no banco local / config.
3. Ao abrir o aplicativo, restaure automaticamente o último projeto aberto exatamente no ponto em que o usuário parou, com indicador sutil de "Projeto restaurado".
4. Teste simulações de fechamento forçado e comprove que os dados não foram perdidos.
```

### P19: Confinamento de Dados do Usuário (userData)
```markdown
# Missão Henke: Isolamento de Configurações na Pasta do Usuário (userData)
Você atuará sob a Suíte Henke (henke-skills + henke-arch-pastas + henke-ops-env).
Arquivos de configuração e bancos de dados locais nunca devem ser gravados na pasta de instalação:
1. Garanta que todos os arquivos graváveis (SQLite, logs, preferências, caches temporários) usem exclusivamente o diretório `app.getPath('userData')` do Electron (em `%APPDATA%` no Windows).
2. A pasta de instalação do app deve ser tratada como estritamente somente-leitura.
3. Crie rotinas de limpeza automática para arquivos temporários antigos na pasta de cache para não lotar o disco do usuário com gigabytes de lixo.
4. Execute o build e confirme que o app funciona normalmente mesmo rodando de um diretório protegido do sistema.
```

### P20: Checklist de Empacotamento, Ícones & Instalador Limpo
```markdown
# Missão Henke: Checklist Pré-Voo de Build de Produção & Instalador
Você atuará sob a Suíte Henke (henke-skills + henke-ops-preflight + henke-ops-deploy).
Seu objetivo é garantir que o app gere um instalador impecável e profissional:
1. Inspecione o manifesto de build (`electron-builder` ou `electron-forge`):
   - Ícone `.ico` profissional em múltiplas resoluções embutidas (16x16 até 256x256) para não ficar pixelado no Windows.
   - Nome do executável limpo, versão semântica consistente e metadados de autoria preenchidos.
2. Configure o instalador NSIS para permitir instalação por usuário (sem exigir privilégios de Admin se não for necessário) e atalho limpo na Área de Trabalho e Menu Iniciar.
3. Verifique o desinstalador para garantir que ele remova os arquivos do programa de forma limpa.
4. Rode o build de produção real e apresente o relatório de sucesso com o caminho do executável final gerado.
```
