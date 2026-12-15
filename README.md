# ⚡ Suíte Henke — 61 Macro-Skills & Portões Métricos para Vibecoding de Respeito

> **"De um vibecoder para vibecoders: o kit definitivo para a sua IA parar de fazer cagada, não apagar metade do seu projeto, não forjar testes e finalmente codar como engenheiro sênior."**  
> *(E sejamos sinceros: a galera de TI 'raiz' adora torcer o nariz e zoar quem vibecoda... mas na primeira sexta-feira às 18h com o servidor caindo, até eles vão clonar esse repositório no sigilo pra salvar o dia).*

A **Suíte Henke** usa o padrão aberto **Agent Skills (`SKILL.md`)** e é compatível nativamente com **Google Antigravity**, **Gemini CLI**, **Claude Code**, **Codex**, **Devin**, **Cursor** e qualquer harness de IA agentic moderno.

> 📦 **Versão Atual (`main` — `v5.1.0-rc2` + Hotfixes):** [`Releases`](https://github.com/erickhenke2-eng/henke-skills-vibecoding/releases/tag/v5.1.0-rc2) · 🖥️ **Plataforma Homologada:** **Windows-first** (Windows 11 + Python 3.12 com `1.293+` testes, `93/93` canários bilaterais, `17` portões, `85,13%` de cobertura e Red Team `8/8 PASS`; Linux/macOS e CI multi-SO em fase experimental)  
> ⚡ **Instale pela branch `main`:** já inclui a Licença Proprietária e os **4 hotfixes cumulativos pós-Wave 9** (`--no-cache`, `.henke/scan-excludes`, `--version`/`-V`, `--refresh-baseline`, `ledger reset` v2/v3, suporte nativo a `node --test` e `hazard_scan`/`polyglot` em tempo linear O(N)).  
> 🔒 **Licença Proprietária de Uso Gratuito ([`LICENSE`](./LICENSE)):** **100% gratuita para usar** nos seus projetos com **atribuição obrigatória** a **Erick Henke**. **Proibido vender, revender ou embutir em outros harnesses/produtos.**

---

## 🎯 Por que essa suíte existe? (O pesadelo clássico do vibecoding)

Quem cria sistemas com IA no fluxo de vibecoding conhece bem o ciclo da loucura:
1. **O Apagão Silencioso:** Você pede para a IA ajustar um botão e ela deleta 400 linhas do seu backend, deixando um infame `// ... resto do seu código continua aqui`.
2. **O Visual de Template Cafona:** Ela cospe gradientes roxo-neon com ciano, botões cheios de emojis e cards aninhados que gritam: *"fui gerado por IA preguiçosa"*.
3. **A Amnésia de Sessão:** Você fica 3 dias sem abrir o repo, volta e nem você nem a IA lembram onde pararam, por que uma função existe ou o que falta testar.
4. **O Chute Aleatório no Debug:** O servidor dá erro 500 e a IA tenta 7 chutes no escuro, quebrando o banco, o contrato front-back e a sua paciência.
5. **A Vitória Teatral (Falso-Verde):** A IA afirma que "todos os testes passaram com 100% de sucesso", mas quando você vai ver, ela escreveu testes sem nenhuma asserção real (`assertless`), criou mocks circulares ou usou truques de CSS (`.sr-only`) para forçar o teste a passar.

A **Suíte Henke v5.1.0-rc2** reúne **61 Macro-Skills**, a **CLI unificada `henke`** (`henke/henke_cli.py`) e **17 portões mecânicos determinísticos**.

---

## 🏛️ A Filosofia dos 3 Arquétipos Operacionais

Não existe "uma IA genérica que faz tudo ao mesmo tempo". Para blindar o projeto, a Suíte Henke opera sob 3 posturas mentais distintas e complementares:

```mermaid
flowchart LR
    E["ESTADISTA (40 Anos)<br/>Planejamento & Fronteiras"] -->|Spec & Pontes Fechadas| C["CARPINTEIRO (Full-Stack)<br/>Código Cirúrgico & Contratos"]
    C -->|Diff & Testes Reais| S["SHERLOCK (Forense)<br/>Auditoria & Caça-Bugs"]
    S -.->|Causa Raiz & Transição| C
```

1. **🕵️ O SHERLOCK HOLMES (Perito Forense, Banca Adversarial & Auditor Implacável):**
   - **Postura:** Desconfiança metódica, raciocínio abdutivo, consenso multi-modelo e evidência física irrefutável.
   - **Regra:** Nunca acredita em afirmação sem prova, nunca altera código durante a investigação e proíbe "severidade teatral" sem cadeia de exploração real.
   - **Skills:** [`henke-audit-seguranca`](./henke-audit-seguranca/SKILL.md), [`henke-audit-banca`](./henke-audit-banca/SKILL.md), [`henke-audit-perf`](./henke-audit-perf/SKILL.md), [`henke-test-mutantes`](./henke-test-mutantes/SKILL.md), [`henke-debug-raiz`](./henke-debug-raiz/SKILL.md), [`henke-audit-vibecode`](./henke-audit-vibecode/SKILL.md).
   - **Portões Mecânicos:** [`repo_signals.py`](./henke/repo_signals.py), [`hazard_scan.py`](./henke/metricas/hazard_scan.py), [`coverage_ledger.py`](./henke/metricas/coverage_ledger.py), [`a11y_scan.py`](./henke/metricas/a11y_scan.py), [`mutant_hunt.py`](./henke/metricas/mutant_hunt.py).

2. **🔨 O CARPINTEIRO BRABO (Engenheiro Full-Stack Pragmático):**
   - **Postura:** O bisturi cirúrgico. Constrói com a menor mudança necessária (Minimal Diff), alinha contratos rígidos entre pontas, blinda integrações LLM/RAG e nunca quebra pontes por falta de cuidado.
   - **Regra:** Nem código a mais (`touched ⊆ declared` via `spec_drift`), nem código a menos (`declared ⊆ touched` via `contract_closure`).
   - **Skills:** [`henke-code-cirurgico`](./henke-code-cirurgico/SKILL.md), [`henke-code-ponte`](./henke-code-ponte/SKILL.md), [`henke-code-contratos`](./henke-code-contratos/SKILL.md), [`henke-code-llm`](./henke-code-llm/SKILL.md), [`henke-ops-observa`](./henke-ops-observa/SKILL.md), [`henke-blindagem`](./henke-blindagem/SKILL.md).
   - **Portões Mecânicos:** [`spec_drift.py`](./henke/spec_drift.py), [`contract_closure.py`](./henke/metricas/contract_closure.py), [`ratchet.py`](./henke/metricas/ratchet.py), [`assertless_scan.py`](./henke/metricas/assertless_scan.py), [`mutant_hunt.py`](./henke/metricas/mutant_hunt.py), [`run_state.py`](./henke/run_state.py).

3. **🏛️ O ESTADISTA DE 40 ANOS (Planejador de Longo Alcance):**
   - **Postura:** Visão de estadista. Premedita a arquitetura, desenha fronteiras limpas (3 Gavetas: UI $\to$ Core $\to$ Executores) e cria matrizes de pré-mortem antes de encostar no código.
   - **Regra:** Nenhum recurso é criado sem especificação clara de escopo, pontes de contrato e plano de reversão.
   - **Skills:** [`henke-plan-historias`](./henke-plan-historias/SKILL.md), [`henke-plan-mvp`](./henke-plan-mvp/SKILL.md), [`henke-prepara`](./henke-prepara/SKILL.md).
   - **Portões Mecânicos:** [`TEMPLATE.md`](./docs/designs/TEMPLATE.md), [`fence_check.py`](./henke/metricas/fence_check.py).

---

## 🚦 Os Portões Mecânicos & CLI Global (`henke`)

Texto em prosa não segura agente de IA sob pressão. O que protege código de verdade são **scripts com código de saída (`exit 0` = aprovado, `exit 1` = reprovado, `exit 2` = erro/fail-closed)**:

| Portão Mecânico | Script | O que ele barra fisicamente |
|---|---|---|
| **CLI Global & Runner Auditado** | [`henke_cli.py`](./henke/henke_cli.py) | **Execução sem prova (`henke exec`)**: roda os testes reais, extrai contagem, calcula `stdout_sha256` e grava em `.henke/exec_log.jsonl` (hash-encadeado) e `.henke/LEDGER.json`. Orquestra `init`, `doctor`, `route`, `exec`, `check`, `gate`, `approve`, `scope`, `goldfish`, `run`, `report`, `status`, `setup` e `auto`. |
| **Máquina de Estados por Run** | [`run_state.py`](./henke/run_state.py) | **Auto-atestado de vitória (`STATE-DERIVED-CONFLICT`)**: gerencia `.henke/runs/<run_id>.json` e deriva `outcome` (`verified\|failed\|blocked`) mecanicamente dos portões e do `exec_log.jsonl`. |
| **Fechamento de Contrato** | [`contract_closure.py`](./henke/metricas/contract_closure.py) | **Código de menos**: barra arquivos declarados ausentes, traversal em pontes (`PATH-TRAVERSAL-BRIDGE`) e pontes quebradas (símbolos sem export/import real `BROKEN-BRIDGE-IMPORT`, canais IPC literais `"clips:bake"` ou rotas `ROUTE:METHOD /path`). |
| **Deriva de Especificação** | [`spec_drift.py`](./henke/spec_drift.py) | **Código a mais / à toa**: barra qualquer arquivo alterado no `git status` que não conste na seção `## 4. Escopo Declarado` da spec, bloqueando escopos curingas (`WILDCARD-SCOPE-FORBIDDEN`). |
| **Dossiê de Cobertura & SHA-256** | [`coverage_ledger.py`](./henke/metricas/coverage_ledger.py) | **Pular arquivos difíceis**: indexa 100% dos arquivos com hash SHA-256. Reprova unidades `pending`, arquivos alterados pós-auditoria (`STALE-HASH`), diluição de `out_of_scope` ou cobertura abaixo de 90%. |
| **Metaconfiguração & Anti-TOCTOU** | [`metaconfig_diff.py`](./henke/metricas/metaconfig_diff.py) | **Mutação furtiva de build**: barra alterações em `scripts`, lifecycle hooks (`pretest`, `postinstall`), lockfiles, arquivos untracked (`??`), dependências e metaconfiguração (`package.json`, `pyproject.toml`, `Cargo.toml`, `conftest.py`, `Makefile`, CI) sem autorização humana explícita. |
| **Varredura de Perigos (Hazards)** | [`hazard_scan.py`](./henke/metricas/hazard_scan.py) | **Riscos em código, IaC, CI/CD e bundle**: análise intraprocedural (`XSS-RAW-HTML`, `UNBOUNDED-CONCURRENCY`, `IMDS-V1`), `SHELL-INJECTION`, `HARDCODED-SECRET`, `SQL-CONCAT`, `PATH-TRAVERSAL`, `WEAK-CRYPTO`, IaC Multi-Cloud, Pentest (`IDOR`, `SSRF`, `JWT`, `CORS`, `PROTO-POLLUTION`), CI/CD (`CI-PWN-REQUEST`, `CI-CURL-PIPE-SH`, `CI-SECRET-ECHO`) e proteção contra manifesto plantado. |
| **Caça a Testes Fantasmas** | [`assertless_scan.py`](./henke/metricas/assertless_scan.py) | **Testes teatrais**: reprova testes sem nenhuma asserção real, testes puramente `mock-only` e testes engolindo erros com `catch` (`HIT-AND-SWALLOW`). |
| **Caça a Mutantes no Diff** | [`mutant_hunt.py`](./henke/metricas/mutant_hunt.py) | **Testes fracos que aprovam código quebrado**: injeta mutações AST cirúrgicas nas linhas alteradas (`==` $\leftrightarrow$ `!=`, `+` $\leftrightarrow$ `-`, `True` $\leftrightarrow$ `False`) e barra se a suíte deixar mutantes sobreviverem (`SURVIVED-MUTANT`). |
| **Scanner Anti-Cheat de A11y** | [`a11y_scan.py`](./henke/metricas/a11y_scan.py) | **Trapaças visuais**: barra `.sr-only` duplicando texto visível (`A11Y-SR-ONLY-DUPLICATE`), elementos interativos ocultos (`A11Y-HIDDEN-INTERACTIVE`) e botões vazios (`A11Y-EMPTY-CONTROL`), preservando `.sr-only` legítimo em botões icon-only. |
| **Complexidade vs Cobertura (CRAP)** | [`crap_score.py`](./henke/metricas/crap_score.py) | **Código espaguete sem teste**: mede complexidade ciclomática poliglota (Python, TypeScript, Rust, Go) ponderada pela cobertura de testes. |
| **Catraca Anti-Regressão** | [`ratchet.py`](./henke/metricas/ratchet.py) | **Piora gradual**: barra qualquer commit que piore as métricas em relação ao baseline do repositório. |
| **Fronteira Arquitetural (Fence)** | [`fence_check.py`](./henke/metricas/fence_check.py) | **Violação de camadas**: garante que a UI nunca importe diretamente executores pesados de I/O ou backend interno (`ui -> core -> exec`). |

---

## 🧠 Como Funciona o Roteamento em 2 Estágios (`/henke-skills`)

Você **não precisa memorizar** 61 skills nem adivinhar qual chamar primeiro. Basta rodar:

```bash
/henke-skills "investiga por que o login tá dando timeout"
```

### O Despacho Inteligente:
1. **Estágio 0 (Descoberta Leve):** A IDE/CLI só injeta o nome e 1 linha de descrição no prompt. As 61 skills **não poluem o contexto de tokens**.
2. **Estágio 1 (Roteador Determinístico):** O script [`henke_router.py`](./henke/henke_router.py) (ou `henke route`) analisa a intenção em milissegundos contra a fonte única da verdade (`SKILL.md` frontmatters + pontos de partida):
   - Aplica word-boundaries `\b`, desambiguação de verbos compostos (`"audita e corrige"`), afinidade com arquivos modificados (`_touched_files`) e a tabela de **Desambiguação Negativa** (`NEGATIVE_DISAMBIGUATION`, padrão *NVIDIA Skills Finder*).
   - Trava o **Modo de Operação** (`ANALISAR` por padrão em perguntas/auditorias; `requires_human_auth: true` em comandos `PUBLISH` como deploy, rollback ou faxina destrutiva).
   - Devolve **apenas as 1 a 6 skills essenciais** para a rodada atual (ou `skills: []` se a pergunta for externa) — economia real de tokens de instrução, sem injetar o catálogo inteiro no contexto.
   - Resolve dependências explícitas, elimina duplicatas e limita o contexto a 98.304 bytes UTF-8 em Skills e 262.144 bytes no envelope completo. Recusa excesso ou dependência incompleta, sem cortar corpos. Um ajuste simples usa uma Skill; seis é teto, não meta.
3. **Transição Dinâmica de Domínio:** Se a investigação do `SHERLOCK` revelar que a falha não era na tela, mas sim no contrato IPC do backend, o protocolo faz o **handoff automático** para o `CARPINTEIRO` com [`henke-code-ponte`](./henke-code-ponte/SKILL.md) e [`henke-code-cirurgico`](./henke-code-cirurgico/SKILL.md).

---

## 📊 Benchmark Adversarial Oficial (`evals/bench_corpus.py`)

A eficácia da Suíte Henke é testada contra um corpus físico de **defeitos reais** e **controles legítimos**:

| Métrica | Base Original (`f2f9c64`) | Wave 1 (`f847f25`) | **Atual (`v5.1.0-rc2` — Wave 9)** |
|---|---|---|---|
| **Cobertura Instrumental de Defeitos** | `3/15` (20,0%) | `11/15` (73,3%) | **`100,0%`** |
| **Defeitos Detectados (Recall)** | `3/15` (20,0%) | `11/15` (73,3%) | **`100,0%`** |
| **Controles Legítimos Aprovados (Zero Falso-Positivo)** | `0` | `1/1` (100%) | **`100%`** |
| **Canários Bilaterais (`canaries_metricas.py`)** | `5/5` | `38/38` | **`93/93` (100% PASS)** |
| **Inventário Validado (`validate_skills.py`)** | `49/49` | `49/49` | **`61/61` (100% PASS)** |
| **Suíte Unitária & Cobertura Real (Windows 11 / Py 3.12)** | — | — | **`1.293+ passed` · `85,13%` global (`>= 92%` nos 8 módulos críticos)** |
| **Bateria Adversarial Red Team Windows (TOCTOU/NTFS/Hooks)** | — | — | **`8/8 PASS` (`17` portões ativos)** |

> **Provas físicas em repositórios reais (dogfooding pós-Wave 9):**
> - **`anime-build` (`833` arquivos + `.runtime/` de `24,3 GB`):** `compute_cache_key` em `~0,5s` (zero leitura de `.runtime/`), `hazard_scan` do backend (`76` arquivos Python) caiu de **`25,09s` para `3,87s` (`6,5x`)**, `fence_check` `894` arestas `GREEN` e `henke exec` contabilizando `node --test` + `unittest` no ledger canônico (`exit 0`).
> - **`VANGUARD CARD PROJETO`:** `henke run init` caiu de **`~12 min` (`7,36 MB`) para `1,39s` (`34,6 KB`)**, `repo_signals edges` em `8,81s` (`1.637` arestas, podando `research/` via `.henke/scan-excludes`) e `hazard_scan electron/` em `0,78s`.
> - **`virusclip` e `nucleon`:** com `.henke/scan-excludes` e o hotfix O(N), `compute_cache_key` saiu de timeout (`> 6s`) para `0,70s` e `3,29s`, respectivamente.

---

## 🧭 O Catálogo das 61 Macro-Skills

### 0. Orquestração Central & Governança (`henke-skills` / `henke-prepara`)
* [`henke-skills`](./henke-skills/SKILL.md): Orquestrador mestre e cérebro central da Suíte Henke. Recebe qualquer comando em linguagem natural e despacha automaticamente as macro-skills corretas na ordem exata (planejamento EGM, codificação cirúrgica, auditoria adversarial e blindagem de custódia). Economiza tokens ativando compressão inteligente (caveman/ponytail). Use com "/henke-skills [sua tarefa]", "henke [tarefa]" ou simplesmente chame este maestro para coordenar o projeto.
* [`henke-prepara`](./henke-prepara/SKILL.md): Prepara, padroniza e blinda o repositório em qualquer fase do projeto (do zero, no meio do caos ou pré-deploy). Inicializa a memória (.henke/), gera o mapa da codebase, configura o diretório de designs (docs/designs/) e detecta preferências de economia de tokens (caveman/ponytail). Use com "prepara o projeto", "inicia o henke", "organiza a memória" ou "/henke-prepara".

### 1. Concepção & Ideias (`henke-plan-*`)
* [`henke-plan-radar`](./henke-plan-radar/SKILL.md): Pesquisa referências reais na web (concorrentes, designs, mecânicas de jogos, fluxos de apps) e entrega um dossiê visual e prático para alimentar o projeto. Use quando o usuário pedir inspiração, referências ou "pesquisa como os outros fazem".
* [`henke-plan-ideias`](./henke-plan-ideias/SKILL.md): Transforma uma ideia vaga ou confusa em um conceito de produto viável e concreto: proposta de valor, público, mecânica central e primeiro passo. Use quando o usuário trouxer uma ideia crua tipo "quero fazer um app de...".
* [`henke-plan-destrava`](./henke-plan-destrava/SKILL.md): Mata o bloqueio criativo: analisa o estado atual do projeto e sugere as próximas 3 features mais lógicas, úteis e divertidas de implementar. Use quando o usuário disser "não sei o que fazer agora", "tô travado" ou "o que falta nesse app?".
* [`henke-plan-mvp`](./henke-plan-mvp/SKILL.md): Guilhotina de escopo: pega o conceito ou a lista de desejos e corta até sobrar só a versão mínima que já pode ser usada e testada hoje. Use quando o usuário pedir "define o MVP", "o que entra na primeira versão" ou quando a ideia estiver grande demais.
* [`henke-plan-historias`](./henke-plan-historias/SKILL.md): Traduz desejos e conceitos em cartões de tarefa mastigados, com critério de "está pronto" claro, para a IA executar sem errar o alvo. Use quando o usuário pedir "quebra isso em tarefas", "escreve as histórias" ou antes de começar uma feature grande.
* [`henke-plan-fluxo`](./henke-plan-fluxo/SKILL.md): Mapeia a jornada completa do usuário no produto: telas, botões, cliques, estados de transição e onde cada fluxo termina. Use quando o usuário pedir "desenha o fluxo", "quais telas eu preciso" ou antes de construir telas novas.

### 2. Memória Contínua & Diário (`henke-mem-*`)
* [`henke-mem-diario`](./henke-mem-diario/SKILL.md): Mantém o diário de bordo do projeto em .henke/DIARIO.md: o que foi feito, por quê e o que falta. Todas as outras skills Henke alimentam esse arquivo silenciosamente; esta skill organiza, consolida e corrige o diário quando chamada diretamente.
* [`henke-mem-retomada`](./henke-mem-retomada/SKILL.md): Responde "onde foi que eu parei?" em 1 minuto: lê o diário, checa o estado real do código e entrega um resumo do que funciona, do que está pela metade e do que fazer agora. Use no início de sessões ou quando o usuário voltar depois de dias.
* [`henke-mem-decisoes`](./henke-mem-decisoes/SKILL.md): Cofre das decisões do projeto em .henke/DECISOES.md: registra o "porquê" de cada escolha técnica para que nenhuma IA desfaça o que já foi decidido. Use quando uma decisão for tomada, quando o usuário disser "decidimos X" ou quando uma IA tentar refazer algo já acordado.
* [`henke-mem-mapa`](./henke-mem-mapa/SKILL.md): Desenha e mantém o mapa da codebase em .henke/MAPA.md: o papel de cada pasta e arquivo principal explicado em linguagem simples. Use quando o usuário pedir "me explica a estrutura", "onde fica o quê" ou quando o projeto crescer e ninguém mais souber onde as coisas moram.
* [`henke-mem-faxina`](./henke-mem-faxina/SKILL.md): Caçador de entulho: encontra arquivos mortos, rascunhos esquecidos, dependências zumbis e código órfão acumulados em sessões de vibecoding. Use quando o usuário pedir "limpa o projeto", "tem muito arquivo inútil" ou antes de organizar a casa.

### 3. Arquitetura & Blindagem Estrutural (`henke-arch-*`)
* [`henke-arch-stack`](./henke-arch-stack/SKILL.md): Seleção enxuta de tecnologias: recomenda as ferramentas mais leves e consolidadas que resolvem o problema, bloqueando frameworks pesados e hype desnecessário. Use quando o usuário perguntar "que tecnologia usar", "React ou Vue?" ou antes de adicionar qualquer dependência nova.
* [`henke-arch-pastas`](./henke-arch-pastas/SKILL.md): Monta ou reorganiza a estrutura de pastas do projeto de forma limpa e intuitiva: separa visual, lógica e dados em diretórios óbvios. Use quando o usuário pedir "organiza as pastas", "cria a estrutura do projeto" ou quando arquivos estiverem todos jogados na raiz.
* [`henke-arch-desmembrar`](./henke-arch-desmembrar/SKILL.md): Desmembra arquivos gigantes (500+ linhas) em módulos pequenos e independentes sem quebrar nada. Use quando o usuário reclamar de arquivo enorme, quando uma IA gerou arquivo de 2000 linhas, ou quando ninguém mais consegue achar nada dentro de um arquivo.
* [`henke-arch-monorepo`](./henke-arch-monorepo/SKILL.md): Organiza projetos com múltiplas partes (frontend + backend + shared) num monorepo limpo, com scripts de 1 comando que rodam tudo junto. Use quando o usuário tiver front e back em pastas separadas, pedir "junta os projetos" ou reclamar de rodar 3 terminais pra trabalhar.
* [`henke-arch-banco`](./henke-arch-banco/SKILL.md): Modelagem simples de banco de dados: desenha tabelas e relacionamentos em português claro, com migrações limpas e sem mistérios. Use quando o usuário pedir "cria o banco", "como guardo esses dados" ou quando dados estiverem espalhados em JSON/localStorage.
* [`henke-arch-seguranca`](./henke-arch-seguranca/SKILL.md): Blindagem estrutural do projeto: protege contra vazamento de senhas e chaves, injeção de dados, permissões abertas demais e configurações inseguras. Use antes de commitar, antes de deploy ou quando o usuário pedir "deixa isso seguro".
* [`henke-arch-cloud`](./henke-arch-cloud/SKILL.md): Arquitetura e blindagem Multi-Cloud agnóstica (AWS, Google Cloud GCP, Cloudflare e Containers/Serverless): desenha e audita IAM de menor privilégio (least privilege), autenticação OIDC sem chaves estáticas, buckets privados (S3/GCS/R2), proteção IMDSv2 contra SSRF, Secrets Manager e travas anti-custo infinito. Use quando o usuário pedir "deixa seguro na AWS/GCP/Cloudflare", "arquitetura cloud", "configura IAM/Terraform/Serverless" ou "blinda a infra".
* [`henke-blindagem`](./henke-blindagem/SKILL.md): Aplique as diretrizes universais de arquitetura em 3 gavetas, idempotência, escrita atômica, controle de concorrência e segurança para aplicativos locais de automação e processamento de mídia (Python, Rust, Node/TS, Electron/Tauri, Svelte/Vue).

* [`henke-app-hardening`](./henke-app-hardening/SKILL.md): Hardening defensivo para aplicativos desktop comerciais híbridos no modelo "Cérebro no Servidor, Músculo no PC": Electron+Vite/Vue com backend remoto, módulos Python compilados e validação nativa Rust/C++. Use quando o usuário pedir proteção comercial, anti-tampering, licenciamento defensivo, instalação portable segura, isolamento de segredos ou revisão de threat model de app desktop híbrido.

### 4. Visual Profissional & Anti-AI-Slop (`henke-ui-*`)
* [`henke-ui-antislop`](./henke-ui-antislop/SKILL.md): Direção visual para landing pages, sites e telas novas; remove clichês de IA em interfaces existentes. Use ao criar uma página ou protótipo visual, definir a composição de uma interface ou limpar um visual genérico. Preserva marca, stack e tokens existentes; combina tipografia, responsividade e estados por necessidade.
* [`henke-ui-paleta`](./henke-ui-paleta/SKILL.md): Define a identidade visual do app: paleta de 3-5 cores harmônicas com contraste garantido, modo claro/escuro impecável e legibilidade real. Use quando o usuário pedir "monta uma paleta", "as cores estão ruins" ou antes de criar qualquer tela nova.
* [`henke-ui-tipografia`](./henke-ui-tipografia/SKILL.md): Arruma a tipografia e o respiro da interface: escala de fontes, pesos, entrelinhas e espaçamentos consistentes que fazem o app parecer profissional. Use quando a tela estiver "apertada", sem hierarquia ou com textos difíceis de ler.
* [`henke-ui-estados`](./henke-ui-estados/SKILL.md): Cobre todos os estados de uma interface: carregando, vazio, erro, sucesso e preenchido. Garante que nenhuma tela fique "em branco" ou "travada" sem feedback. Use em telas novas com dados ou ações, quando a tela ficar branca ao carregar, sumir com erros ou não responder visualmente às ações; inclui offline e acesso negado quando aplicáveis.
* [`henke-ui-feedback`](./henke-ui-feedback/SKILL.md): Adiciona micro-interações e resposta instantânea aos elementos clicáveis: hover, clique, foco e transições suaves. Use quando a interface parecer "morta", cliques não derem resposta ou os elementos parecerem "apenas texto".
* [`henke-ui-responsivo`](./henke-ui-responsivo/SKILL.md): Adapta interfaces para celular, tablet e desktop sem quebrar o layout. Garante que o app funcione bem em qualquer tamanho de tela. Use quando o app estiver "só pra desktop", cortado no celular ou com elementos se esmagando.
* [`henke-ui-desktop`](./henke-ui-desktop/SKILL.md): Fluidez física, gestos 1:1 e ergonomia nativa para Apps Desktop (Electron, Tauri, WebView2 em Svelte/Vue/React) e Web Apps densos, mantendo compatibilidade com sites: drag/resize sem lag, setPointerCapture, interrompibilidade, atalhos instantâneos (0ms), virtualização de listas e prototipação divergente isolada. Use quando a UI desktop parecer site engessado, um painel/drag travar, criar a interface de um app desktop/híbrido ou prototipar variantes. Inclui acesso por teclado, foco e estados visuais.
* [`henke-ui-estresse`](./henke-ui-estresse/SKILL.md): Stress-test adversarial de UI com dados de pior caso plausíveis (worst-case data): nomes longos/CJK/RTL/emojis ZWJ, URLs/e-mails sem espaço, caminhos Windows longos, nomes de arquivos de mídia, contagens 0/1/1000+ e campos ausentes. Use quando quiser testar casos de borda na interface, verificar overflow, achar onde o layout estoura ou blindar componentes web e desktop sob zoom, texto longo e estados vazios.
* [`henke-ui-auditoria`](./henke-ui-auditoria/SKILL.md): Auditoria visual completa: dá uma nota de 0-10 pra interface avaliando clichês, contraste, responsividade, acessibilidade e acabamento. Use pra revisar o design antes de mostrar pro mundo ou quando o usuário pedir uma avaliação do visual.

### 5. Construção Cirúrgica, Contratos & LLMs (`henke-code-*`)
* [`henke-code-ponte`](./henke-code-ponte/SKILL.md): Conecta frontend e backend com tipos compartilhados e contratos claros: garante que o que a tela pede é exatamente o que o servidor responde. Use quando dados sumirem na tela, campos vierem errados ou front e back divergirem.
* [`henke-code-contratos`](./henke-code-contratos/SKILL.md): Engenharia e fechamento bilateral de contratos formais (Zod, TypeBox, Pydantic, OpenAPI, tRPC, JSON Schema e canais IPC): desenha schemas como fonte única da verdade e valida mecanicamente com contract_closure.py que nenhum símbolo, rota ou canal foi esquecido em nenhuma das pontas. Use quando o usuário pedir "cria o contrato de API/IPC", "valida os schemas com Zod/Pydantic/OpenAPI" ou "garante que front, back e banco usam o mesmo schema".
* [`henke-code-llm`](./henke-code-llm/SKILL.md): Engenharia segura e determinística de integrações com LLMs, RAG, Tool-Calling e Agentes de IA: bloqueia Prompt Injection direto e indireto, exige validação estrita de schema na saída do modelo (Structured Outputs com Pydantic, Zod ou JSON Schema), configura timeouts, limites de tokens/custo, concorrência com semáforo e fallback determinístico. Use quando o usuário pedir "integra llm", "prompt injection", "guardrails de ia", "structured output", "rag seguro", "tool calling" ou "agente de ia".
* [`henke-code-mock`](./henke-code-mock/SKILL.md): Cria dados falsos realistas pra desenvolvimento: perfis, listas, imagens e cenários que fazem a tela parecer viva antes do backend estar pronto. Use quando a tela estiver vazia em desenvolvimento ou o usuário pedir "dados de teste".
* [`henke-code-cirurgico`](./henke-code-cirurgico/SKILL.md): Realiza mudanças mínimas e precisas no código sem quebrar nada em volta: o bisturi que só toca onde precisa. Use quando o usuário quiser uma alteração pontual, corrigir um comportamento ou mudar algo específico sem reescrever tudo.
* [`henke-code-formulario`](./henke-code-formulario/SKILL.md): Constrói formulários completos com validação, máscaras e UX fluida: campos que respondem, erros que ajudam e envio que confirma. Use quando o usuário pedir "cria um formulário", quando campos não validarem ou o form estiver confuso.
* [`henke-code-autentica`](./henke-code-autentica/SKILL.md): Implementa autenticação completa e segura: login, cadastro, sessões, rotas protegidas e logout. Garante que só quem tem permissão acesse o que deve. Use quando o usuário pedir "adiciona login", "protege essas páginas" ou auth estiver faltando.
* [`henke-code-integracao`](./henke-code-integracao/SKILL.md): Integra APIs externas e serviços de terceiros com o projeto: pagamentos, emails, storage, auth social e outras APIs. Use quando o usuário pedir "integra com X", "conecta com a API Y" ou quando um serviço externo precisar funcionar.
* [`henke-code-comentarios`](./henke-code-comentarios/SKILL.md): Documenta o código de forma útil: docstrings que explicam o "porquê" e o "como usar", não o óbvio. Remove comentários ruins e adiciona documentação onde realmente ajuda. Use quando o usuário pedir "documenta isso" ou quando código estiver sem explicação.
* [`henke-code-3d-scene`](./henke-code-3d-scene/SKILL.md): Monta cenas 3D no navegador com Three.js/React Three Fiber: geometrias, luzes, câmera, controles e performance. Use quando o usuário pedir "adiciona 3D", "cria uma cena 3D" ou quando elementos 3D estiverem lentos ou quebrados.

### 6. Investigação & Debugging Forense (`henke-debug-*`)
* [`henke-debug-raiz`](./henke-debug-raiz/SKILL.md): Método universal de investigação: quando não se sabe onde está o bug, isola camadas, bissecta o código e persegue a trilha até a raiz real. Use quando o usuário disser "não sei onde tá o erro", "tá falhando mas não sei por quê".
* [`henke-debug-frontend`](./henke-debug-frontend/SKILL.md): Diagnóstico completo de bugs no frontend: tela branca, dados não aparecendo, clique sem resposta, estilos quebrando. Investiga console, rede e estado até achar a raiz. Use quando a interface falhar ou se comportar errado.
* [`henke-debug-backend`](./henke-debug-backend/SKILL.md): Diagnóstico completo de bugs no backend: APIs quebradas, erros 500, banco retornando errado, lógica falhando. Investiga logs, dados e fluxo até achar a raiz real. Use quando o servidor estiver falhando ou retornando coisa errada.
* [`henke-debug-console`](./henke-debug-console/SKILL.md): Análise profunda de console e logs: erros vermelhos, warnings amarelos, erros de fetch, mensagens de debug. Transforma ruído em diagnóstico claro. Use quando o console estiver cheio de erros ou o usuário pedir "olha o console".
* [`henke-debug-rede`](./henke-debug-rede/SKILL.md): Diagnóstico de problemas de comunicação front-back: fetch falhando, CORS, timeout, payload errado, resposta inesperada. Analisa a aba Network do DevTools até achar onde a conversa quebra. Use quando front e back não se entendem.
* [`henke-debug-sanidade`](./henke-debug-sanidade/SKILL.md): Check-up preventivo do projeto: roda build, testes, verifica console limpo, checa warnings e confirma que tudo funciona. Use antes de commitar, antes de deploy ou quando o usuário pedir "verifica se tá tudo certo".
* [`henke-debug-reversao`](./henke-debug-reversao/SKILL.md): Quando a melhor correção é voltar atrás: identifica o que quebrou, reverte a mudança problemática e estabiliza. Use quando "funcionava antes de X", "quebrou depois da última mudança" ou quando uma correção criou mais problemas.

### 7. Auditoria Adversarial, Banca Multi-Modelo, Mutação & Refatoração (`henke-audit-*` / `henke-test-*` / `henke-refactor-*`)
* [`henke-audit-banca`](./henke-audit-banca/SKILL.md): Banca adversarial multi-modelo (Protocolo Goldfish Todos-contra-Todos com quorum M/N): orquestra 2 ou mais modelos ou subagentes independentes sobre um dossiê físico determinístico (coverage_ledger.py, hazard_scan.py, repo_signals.py) em Rodada 1 (planos isolados em contexto limpo) e Rodada 2 (ataque técnico cruzado todos-contra-todos) até convergir por quorum >= 2/3 com prova file:line. Use quando o usuário pedir "banca adversarial", "debate entre modelos", "todos contra todos", "consenso multi-modelo", "auditoria em banca" ou "segunda opinião adversarial".
* [`henke-audit-vibecode`](./henke-audit-vibecode/SKILL.md): Auditoria forense e adversarial de código gerado por IA: caça gambiarras, trapaças de teste (.sr-only), métricas fabricadas, quebras de custódia de git/env e atalhos cognitivos. Use quando o usuário pedir "audita o código" ou "revisa a qualidade".
* [`henke-audit-seguranca`](./henke-audit-seguranca/SKILL.md): Auditoria de segurança profunda: vulnerabilidades, vetores de ataque, configurações perigosas, dependências comprometidas. Relatório completo com severidade e plano de correção. Use quando o usuário pedir "audita a segurança" ou antes de colocar o app no ar.
* [`henke-audit-pentest`](./henke-audit-pentest/SKILL.md): Red Team local e simulação adversarial controlada (pentest ético): caça quebras de autorização (IDOR/BOLA), bypass de JWT/autenticação, SSRF (IMDSv1, metadata interna), race conditions financeiras (TOCTOU), mass assignment e prototype pollution com prova de conceito reprodutível em localhost. Use quando o usuário pedir "faz um pentest", "red team", "teste de invasão", "tenta quebrar a autenticação/autorização" ou "acha brecha explorável".
* [`henke-audit-cobertura`](./henke-audit-cobertura/SKILL.md): Auditoria determinística de cobertura de código e repositório (>=90%) com coverage_ledger.py: indexa 100% dos arquivos elegíveis com SHA-256, prioriza por score de risco (hazards + fan-in + complexidade), exige dossiê de premissas (enforced/unenforced), aplica travas anti-diluição (Wave 4) e gera mecanicamente a seção "O que NÃO foi verificado". Use quando o usuário pedir "auditoria completa com ledger", "garante 90% de cobertura na auditoria" ou "mapeia o que falta auditar".
* [`henke-audit-perf`](./henke-audit-perf/SKILL.md): Diagnóstico e auditoria forense de performance, escalabilidade e consumo de recursos: caça hotspots de complexidade (crap_score.py), concorrência sem semáforo (UNBOUNDED-CONCURRENCY), queries N+1 em loops, I/O síncrono bloqueando event-loop async, memory leaks e re-renders desnecessários, exigindo medição determinística antes/depois via henke exec. Use quando o usuário pedir "audita a performance", "código lento", "gargalo de performance", "query N+1", "profiling", "otimizar hot path" ou "memory leak".
* [`henke-test-mutantes`](./henke-test-mutantes/SKILL.md): Caça a testes fracos e falsos-verdes por mutação cirúrgica de AST focada no diff (henke/metricas/mutant_hunt.py): injeta mutações controladas em operadores lógicos, relacionais, aritméticos e retornos nas linhas alteradas e exige que a suíte de testes mate os mutantes (kill_rate >= meta). Use quando o usuário pedir "teste de mutação", "mutant hunt", "mutantes", "kill rate", "teste fraco", "testar os testes" ou "mutação de código".
* [`henke-refactor-duplicado`](./henke-refactor-duplicado/SKILL.md): Encontra e unifica código duplicado: mesma lógica em vários lugares, cópias modificadas, funções idênticas com nomes diferentes. Extrai a lógica comum e reduz a manutenção. Use quando o usuário disser "tem código repetido", "mesma coisa em 3 lugares" ou pedir para unificar código.
* [`henke-refactor-nomes`](./henke-refactor-nomes/SKILL.md): Renomeia variáveis, funções e arquivos pra nomes que dizem o que fazem: substitui "data", "temp", "handleStuff", "x" por nomes claros. Garante que o código se explica sem legenda. Use quando o usuário pedir "renomeia essas variáveis", "melhora os nomes" ou quando nomes forem genéricos ou confusos.

### 8. Operações, Observabilidade & Publicação Segura (`henke-ops-*`)
* [`henke-ops-env`](./henke-ops-env/SKILL.md): Configura variáveis de ambiente e secrets: cria .env, .env.example, garante que segredos não vazam, organiza config por ambiente (dev/prod). Use quando o usuário pedir "configura o env", "onde ficam as chaves" ou quando secrets estiverem no código.
* [`henke-ops-observa`](./henke-ops-observa/SKILL.md): Observabilidade estruturada, telemetria e diagnóstico de produção: implementa logs JSON estruturados com correlação de trace_id e run_id, redaction de segredos/PII, healthchecks profundos (banco/filas/dependências), métricas de latência/erro e erradicação de blocos catch silenciosos que engolem falhas. Use quando o usuário pedir "observabilidade", "logs estruturados", "telemetria", "tracing", "correlação de logs", "monitoramento de erros" ou "sentry".
* [`henke-ops-preflight`](./henke-ops-preflight/SKILL.md): Checklist completo antes de subir pro ar: build verde, testes passando, env configurado, segurança verificada, funcionalidade testada. Garante que o app tá pronto pra produção. Use antes de deploy, antes de mostrar ou quando o usuário pedir "verifica se tá pronto".
* [`henke-ops-deploy`](./henke-ops-deploy/SKILL.md): Publica o projeto: build de produção, deploy pro serviço certo, verificação pós-deploy e rollback se algo der errado. Faz o app ir do "funciona local" pro "está no ar". Use quando o usuário pedir "faz deploy", "coloca no ar" ou "publica".

---

## ⚡ Instalação, Atualização e Operação Oficial

> **Guia operacional completo:** consulte [`docs/USO_OFICIAL_E_OPERACAO.md`](./docs/USO_OFICIAL_E_OPERACAO.md) para o manual detalhado de referência, [`VERSIONING.md`](./VERSIONING.md) / [`RELEASE_POLICY.md`](./RELEASE_POLICY.md) para a governança SemVer 2.0.0 e [`docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md`](./docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md) para o inventário auditado de dívida técnica.

### 1. Instalação Oficial (CLI `henke` + 61 Macro-Skills)

> 💡 **Recomendado:** instale diretamente da branch `main` (comandos abaixo) para receber a **Licença Proprietária** e todos os **hotfixes cumulativos de estabilidade e performance** pós-`v5.1.0-rc2`. Os pacotes congelados do checkpoint Wave 9 (`80dc5ea`) seguem arquivados em [**Releases (`v5.1.0-rc2`)**](https://github.com/erickhenke2-eng/henke-skills-vibecoding/releases/tag/v5.1.0-rc2).

**Windows (PowerShell — Plataforma Homologada Oficial):**
```powershell
git clone https://github.com/erickhenke2-eng/henke-skills-vibecoding.git
Set-Location .\henke-skills-vibecoding
pipx install .                                              # ou: python -m pip install .
powershell -ExecutionPolicy Bypass -File .\install.ps1      # ou: python -B -m henke.install_skills
henke doctor --json
```

**Linux / macOS (Bash — Experimental; foco atual homologado em Windows):**
```bash
git clone https://github.com/erickhenke2-eng/henke-skills-vibecoding.git
cd henke-skills-vibecoding
pipx install .                                              # ou: python3 -m pip install .
chmod +x install.sh && ./install.sh                         # ou: python3 -B -m henke.install_skills
henke doctor --json
```

> **O que o instalador faz:**  
> `install.ps1` / `install.sh` / `python -m henke.install_skills` valida todas as 61 skills, o `docs/designs/TEMPLATE.md`, os wrappers `bin/henke` e `bin/henke.cmd` e os portões mecânicos em `henke/`, publicando atomicamente com manifesto SHA-256 (`.henke-manifest.json`) nos 4 diretórios canônicos de agentes:
> - `~/.gemini/config/skills` (Google Antigravity e Gemini CLI)
> - `~/.claude/skills` (Anthropic Claude Code)
> - `~/.agents/skills` (OpenAI Codex / Padrão Aberto)
> - `~/.gemini/skills` (Mirror de Compatibilidade)
>
> Use `-DryRun` (PowerShell) ou `--dry-run` (Bash / `henke.install_skills`) para simular sem escrever, e `-UserRoot` / `--user-root` para sandboxes isolados.

---

### 2. Atualização da Suíte e Sincronização de Entrypoints

**Windows (PowerShell):**
```powershell
Set-Location .\henke-skills-vibecoding
git pull --ff-only
pipx install --force .                                      # ou: python -m pip install --upgrade .
powershell -ExecutionPolicy Bypass -File .\install.ps1      # ou: python -B -m henke.install_skills
henke sync-agents --repo "E:\Projetos\meu-app"
```

**Linux / macOS (Bash — Experimental; foco atual homologado em Windows):**
```bash
cd henke-skills-vibecoding
git pull --ff-only
pipx install --force .                                      # ou: python3 -m pip install --upgrade .
./install.sh                                                # ou: python3 -B -m henke.install_skills
henke sync-agents --repo "/home/dev/meu-app"
```

---

### 3. Ativação da Governança em um Projeto

Execute na raiz Git do projeto consumidor. O `henke init` registra exclusões locais em `.git/info/exclude` para `.henke/gate-baseline.json` e `.henke/session_ack.json` (preservando o `.gitignore` do projeto), cria `.henke/POLICY.json` com `"enforce_bootstrap": true`, sincroniza os 7 entrypoints de agentes (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.github/copilot-instructions.md`, `.cursor/rules/henke-protocolo.mdc`, `.windsurfrules`, `.kiro/steering/henke-protocolo.md`) e captura o baseline Git inicial:

```bash
henke init --repo "<projeto>"
henke setup "<projeto>"
henke sync-agents --repo "<projeto>" --check
henke install-hook --repo "<projeto>" --force --refresh-baseline
```

O hook `pre-commit` instalado por `henke install-hook` exige modo `EXECUTAR`, recusa índices alternativos externos / commits parciais por caminho e executa `henke check --staged --no-cache --full`. A flag `--refresh-baseline` atualiza com segurança os hashes de hooks e `git config` apenas sobre uma `.henke/gate-baseline.json` já autenticada pelo `.tip` externo (fail-closed); para recapturar do zero uma baseline antiga após revisão humana, rode `henke gate custody baseline --force`.

> **Dica de performance em repositórios grandes (`.henke/scan-excludes`):** além da poda automática de `.runtime`, `node_modules`, `.git`, `dist`, `build`, `.venv` e `.worktrees`, você pode listar diretórios pesados específicos do projeto (ex.: `vendor/`, `assets/`, `data/`, `research/`, `apps/desktop/resources/`) em `.henke/scan-excludes` (um caminho por linha). `gate_cache`, `run init`, `polyglot`/`repo_signals` e `hazard_scan` respeitam esse arquivo preservando sempre a fiscalização de `.env*` e metaconfigs.

---

### 4. Diagnóstico, Custódia e Higiene

```bash
henke --version                                             # Exibe a versão da CLI (-V funciona também em espelhos isolados)
henke doctor --repo "<projeto>" --json                      # Verifica Python, Git, 17 portões e 61 skills
henke status --repo "<projeto>" --json                      # Lista runs com outcome derivado mecanicamente
henke clean --repo "<projeto>"                              # Faxina segura (dry-run padrão; --execute move p/ quarentena)
henke session gc --workspace "<projeto>"                    # Reapa sentinels expirados e diretórios efêmeros vencidos
henke audit-copy --repo "<projeto>" --out "<dir_externo>"   # Cópia congelada isolada com manifesto tree_sha256
henke ledger reset --repo "<projeto>" --reason "<motivo>"   # Reinicia LEDGER, exec_log e âncoras exec-tips (v2/v3) do repo
```

> **Runners de teste suportados nativamente em `henke exec` / `LEDGER.json`:** `unittest`, `pytest`, `node --test` (saídas spec `ℹ` e TAP `#`, inclusive encadeadas com `&&`), `jest`, `vitest`, `mocha`, `cargo test` e `go test`.

---

### 5. Utilização Cotidiana nos Modos `ANALISAR`, `PLANEJAR` e `EXECUTAR`

#### Modo `ANALISAR` (Investigação e Auditoria — Escrita-Zero no Repo Auditado)

**Windows (PowerShell):**
```powershell
$env:HENKE_MODE = "ANALISAR"
$env:HENKE_STATE_DIR = "E:\Temp\henke-audit-state"
henke route "audita a segurança do projeto" --repo "E:\Projetos\meu-app" --json
henke exec --mode ANALISAR --repo "E:\Projetos\meu-app" -- python -B -m unittest discover -s tests -v
henke gate ledger --ledger "E:\Temp\henke-audit-state\LEDGER.json" --exec-log "E:\Temp\henke-audit-state\exec_log.jsonl" --state-dir "E:\Temp\henke-audit-state" --repo "E:\Projetos\meu-app" --require-exec-log
```

**Linux / macOS (Bash):**
```bash
export HENKE_MODE="ANALISAR" HENKE_STATE_DIR="/tmp/henke-audit-state"
henke route "audita a segurança do projeto" --repo "/home/dev/meu-app" --json
henke exec --mode ANALISAR --repo "/home/dev/meu-app" -- python3 -B -m unittest discover -s tests -v
henke gate ledger --ledger "/tmp/henke-audit-state/LEDGER.json" --exec-log "/tmp/henke-audit-state/exec_log.jsonl" --state-dir "/tmp/henke-audit-state" --repo "/home/dev/meu-app" --require-exec-log
```

#### Modo `PLANEJAR` (Concepção e Spec Congelada em `docs/designs/`)

```bash
henke route "planeja a arquitetura do módulo X" --repo "<projeto>" --json
henke ack --repo "<projeto>" --agent arquiteto --mode PLANEJAR
# Edite docs/designs/<feature>.md declarando "## 4. Escopo Declarado" e "## 5. Pontes de Contrato"
henke gate fence --repo "<projeto>"
```

#### Modo `EXECUTAR` (Construção Cirúrgica, Prova Física e Relatório)

```bash
henke route "implementa a feature X conforme a spec" --repo "<projeto>" --json
henke ack --repo "<projeto>" --agent construtor --mode EXECUTAR
henke run init --repo "<projeto>" --run-id run-01 --mode EXECUTAR --archetype CARPINTEIRO --spec docs/designs/feature-x.md
# Edite exclusivamente os arquivos listados em ## 4. Escopo Declarado
henke exec --repo "<projeto>" -- python -B -m unittest discover -s tests -v
henke check --repo "<projeto>" --spec docs/designs/feature-x.md --record-run run-01 --no-cache --full
henke run verify "<projeto>/.henke/runs/run-01.json" --json
henke report run-01 --repo "<projeto>"
henke report-html --repo "<projeto>" --out "<projeto>/.henke/report.html"
```

---

## 🧪 Como Rodar os Testes e o Benchmark da Suíte Localmente

Para provar a robustez dos portões mecânicos na sua máquina:

```bash
# 1. Valida estrutura das 61 skills
python henke/validate_skills.py

# 2. Roda os 5 canários comportamentais do PROTOCOLO
python evals/canaries.py

# 3. Roda os 93 canários bilaterais dos portões métricos (reprova o ruim e aprova o bom)
python evals/canaries_metricas.py

# 4. Executa a suíte de testes unitários de integração
python -m unittest discover -s tests -v

# 5. Roda o Benchmark Adversarial oficial
python evals/bench_corpus.py --suite-dir .
```

---

## ⚠️ Ressalvas e Limites Conhecidos (`v5.1.0-rc2`)

1. **Plataforma Homologada Windows-first:** a bateria completa Wave 9 (`1.293+` testes, cobertura `85,13%`, Red Team `8/8 PASS` e dogfooding em 5 repositórios reais) foi certificada em **Windows 11 + Python 3.12**. Linux/macOS e a matriz multi-SO do GitHub Actions seguem em fase experimental (isolamento de `HENKE_STATE_DIR` em `tests/test_gate_exec_binding.py` sob `ci.yml` está fora do escopo desta pré-release).
2. **Fluxo Manual (`henke run init`) vs `henke auto`:** no fluxo manual, passe explicitamente `--mandatory-gates`, valide o ledger com `henke gate ledger --require-exec-log` (`exit 0`) e aplique revisão funcional independente (`Goldfish`). O endurecimento adicional da camada de relatório/fluxo manual está mapeado para o próximo ciclo (`5.1.1` / Wave 10).
3. **Pastas Pesadas de Mídia/Build:** declare diretórios pesados próprios do projeto em `.henke/scan-excludes` para manter `compute_cache_key`, `run init`, `repo_signals` e `hazard_scan` rápidos sem abrir mão da fiscalização de `.env*` e metaconfigs.
4. **Tag `v5.1.0-rc2` Imutável:** conforme [`RELEASE_POLICY.md`](./RELEASE_POLICY.md), a tag histórica `v5.1.0-rc2` permanece congelada no checkpoint Wave 9 (`80dc5ea`). Use a branch **`main`** para obter a licença proprietária vigente e todos os hotfixes cumulativos posteriores.

---

## 📜 Licença Proprietária de Uso Gratuito & Atribuição

**Copyright (c) 2026 Erick Henke. Todos os direitos reservados.**  
Distribuído sob a **Licença Proprietária de Uso Gratuito — Suíte Henke** ([`LICENSE`](./LICENSE)):

- **✅ Uso 100% Gratuito para Desenvolvedores:** você pode baixar, instalar, estudar e usar a Suíte Henke e todas as suas **61 Macro-Skills** gratuitamente à vontade no seu fluxo de trabalho (inclusive para criar, auditar e publicar seus próprios projetos e softwares comerciais).
- **🙏 Atribuição Obrigatória (Respeito à Autoria):** qualquer cópia local, fork de estudo, vídeo, artigo, aula ou demonstração pública deve preservar os avisos de `Copyright (c) 2026 Erick Henke`, o arquivo [`LICENSE`](./LICENSE) e o metadado `license` de cada `SKILL.md`, atribuindo crédito visível a **Erick Henke** e a este repositório oficial.
- **🚫 Proibido Vender, Revender ou Embutir em Outros Harnesses:** ninguém vai vender o que foi feito para ser gratuito à comunidade. É estritamente **proibido** vender, revender, cobrar acesso (em cursos, pacotes, mentorias ou marketplaces pagos), oferecer como SaaS pago ou embutir/redistribuir estas skills, o `PROTOCOLO.md` ou a CLI `henke` dentro de outros harnesses, IDEs, plugins ou produtos de terceiros sem autorização prévia e por escrito de **Erick Henke**.
- **Componentes de Terceiros:** adaptações específicas preservam integralmente suas licenças e créditos originais (`henke-ui-antislop/LICENSE.demolab` sob Apache 2.0 e cinco portões métricos base em `henke/metricas/` portados de `Island-Dev-Crew/uncle-bob-skills` sob MIT). Leia os termos completos em [`LICENSE`](./LICENSE).
