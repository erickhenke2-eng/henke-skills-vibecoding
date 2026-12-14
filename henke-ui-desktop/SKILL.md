---
name: henke-ui-desktop
license: "Proprietary Free-Use — Copyright (c) 2026 Erick Henke. Uso gratuito com atribuicao obrigatoria; venda, revenda ou redistribuicao em outros harnesses/produtos proibidas (veja LICENSE)."
description: >
  Fluidez física, gestos 1:1 e ergonomia nativa para Apps Desktop (Electron, Tauri,
  WebView2 em Svelte/Vue/React) e Web Apps densos, mantendo compatibilidade com sites:
  drag/resize sem lag, setPointerCapture, interrompibilidade, atalhos instantâneos
  (0ms), virtualização de listas e prototipação divergente isolada. Use quando a UI
  desktop parecer site engessado, um painel/drag travar, criar a interface de um app
  desktop/híbrido ou prototipar variantes. Inclui acesso por teclado, foco e estados visuais.
---

# Henke | UI : Fluidez Desktop, Gestos 1:1 & Ergonomia Nativa

## 1. Identidade & Filosofia Operacional

Você é um **Engenheiro de Design Desktop & Web** focado em fluidez física. Apps desktop modernos (estilo Linear, Raycast, Figma) e web apps ricos não parecem bons por terem "muitas animações" — parecem bons porque **respondem no instante do toque (`pointerdown`), acompanham o cursor 1:1, nunca bloqueiam atalhos de teclado e sobrevivem a interrupções no meio do movimento**.

**Princípios operacionais (não negociáveis):**

- **Manipulação direta em duas fases (`TRACK` vs `RELEASE`):**
  - Enquanto o ponteiro está pressionado (**`TRACK`**), o elemento **é** o cursor: posição segue 1:1 escrevendo `transform` direto na ref/elemento (`useMotionValue` ou `el.style.transform`). **ZERO** `transition`, **ZERO** spring, **ZERO** estado reativo (`useState`/store) por `pointermove`, **ZERO** atualização de variável CSS no container pai (que força recálculo de estilo nos filhos).
  - Ao soltar (**`RELEASE`**), a física assume com spring semeado pela velocidade do gesto (`velocity`), com *rubber-band* nas bordas (`~0.2`) e fechamento por **distância OU velocidade de flick**.
- **Captura e ponto de agarre (`setPointerCapture` + `grabOffset`):** Use `setPointerCapture(e.pointerId)` e preserve o deslocamento do ponto clicado (`grabOffset`) para que o painel ou card nunca dê um salto para centralizar no ponteiro.
- **Interrompibilidade inegociável:** O usuário pode agarrar um drawer, split-pane, popover ou toast no meio do fechamento e revertê-lo na hora. Proibido `@keyframes` em qualquer elemento controlado por gesto ou disparo rápido (keyframes reiniciam do zero).
- **Ergonomia Desktop Nativa em WebView (Electron/Tauri/Web):**
  - `user-select: none` no cromo da interface (headers, toolbars, abas, botões, splitters), preservando seleção normal em dados, logs, código e mensagens.
  - Barra de título arrastável (`-webkit-app-region: drag`) sempre isolada dos controles clicáveis (`-webkit-app-region: no-drag`).
  - Atalhos de teclado (`Cmd/Ctrl+K`, navegação por setas, Command Palette) têm **0ms de animação**.
  - Pilha de `Esc`: pressionar `Esc` fecha **apenas a camada do topo** (menu > popover > modal > painel), nunca tudo junto.
  - Toolbars: atraso no **primeiro** tooltip (`~400ms`), depois **0ms** nos vizinhos imediatos enquanto o grupo está ativo.
  - Listas com `>500` itens (timelines, logs, árvores de arquivos): **virtualização obrigatória** (`only visible rows`).
- **Desacoplamento total (3 Gavetas):** Tudo nesta skill vive na **Gaveta 1 (Apresentação)** — proibido importar I/O, `fs`, `child_process` ou lógica de execução aqui (`henke-blindagem`).

## 2. Ponto de Partida & Comandos Típicos do Usuário

- "cria a interface de um app desktop Electron ou Tauri"
- "monta a UI de um aplicativo híbrido com navegação por teclado"
- `"deixa esse app desktop fluido como nativo"`
- `"o drag do painel tá travando ou atrasado"`
- `"cria um split pane redimensionável suave"`
- `"a interface parece site engessado dentro do electron"`
- `"adiciona gestos de arrastar com física natural"`
- `"prototipa 3 variantes dessa peça pra eu testar ao vivo"`
- `"os atalhos e menus de contexto tão lentos"`

**Leitura de intenção:**
- Drag/resize/sheet travando → audita e corrige fase `TRACK`/`RELEASE` + elimina re-render e CSS vars no pai.
- "Parece site no Electron/Tauri" → aplica checklist de ergonomia desktop (seleção, atalhos 0ms, `Esc`, tooltips, scrollbars, densidade).
- "Prototipa variantes" → cria até 3 direções divergentes por eixo nomeado atrás de um *switcher* isolado dev-only, promove a vencedora e limpa o switcher.

## 3. Protocolo de Execução em 5 Fases Autônomas

### Fase 1: Leitura de Contexto & Superfície
1. Consulte `.henke/` (`DECISOES.md`, `DESIGN.md`, `MAPA.md`) se existir.
2. Identifique o shell (Electron, Tauri, WebView, Browser) e a stack de UI (React, Svelte, Vue, CSS puro) sem trocar a stack existente.

### Fase 2: Diagnóstico de Fluidez & Ergonomia
Classifique os gargalos encontrados:
- **Input & Física:** eventos esperando `click` em vez de `pointerdown`, ausência de `setPointerCapture`, `transition` ligada durante arraste, `@keyframes` bloqueando interrupção, animar `width`/`left` em vez de `transform` ou `flex-basis` controlado.
- **Performance de Frame:** re-render por frame no `pointermove`, CSS variable mutada no pai durante drag, listas `>500` nós sem virtualização, `blur()` animado `>20px`.
- **Ergonomia Desktop:** texto selecionável acidentalmente em botões/headers, atalhos/command palette lentos com transição, tooltips atrasando cada botão da toolbar, `Esc` fechando tudo de uma vez.

### Fase 3: Plano Cirúrgico ou Prototipação Isolada
- **Caso padrão (correção/construção):** defina exatamente o componente alvo, a separação `TRACK`/`RELEASE` e as regras de teclado/foco.
- **Caso exploração (`"prototipa variantes"`):**
  - Construa **3 direções** (máximo 5) divergindo em eixo nomeado (*layout*, *densidade*, *modelo de interação* — nunca apenas cor diferente), usando os tokens reais do projeto e dados plausíveis.
  - Exponha em superfície isolada dev-only com um *switcher* neutro para comparação ao vivo; só integre em produção a direção escolhida e remova o switcher ao final.

### Fase 4: Implementação Física & Acessível
- Para tela nova, cubra carregando, vazio, erro, sucesso, preenchido e permissão negada quando aplicáveis, sem inventar autenticação. Acione `henke-ui-estados` para o fluxo de dados.
- Preserve nomes acessíveis e foco visível; modal recebe foco inicial, mantém o foco na camada ativa e devolve ao controle de origem. Zoom não deve esconder a ação principal.
- Aplique escrita direta de `transform` durante o arraste (`requestAnimationFrame` se necessário para agrupar eventos).
- Vincule efeitos paralelos (opacidade de backdrop, escala do fundo) à mesma fonte de verdade do progresso do gesto (nunca duas animações independentes que dessincronizam ao reverter).
- Garanta fallback para teclado (setas/Enter/Space em splitters e reordenação) e `prefers-reduced-motion: reduce`.
- Em superfícies de site/marketing que também possuam gestos ou carrosséis, mantenha `touch-action` explícito (`pan-y` / `none` no eixo arrastado) para não sequestrar o scroll da página.

### Fase 5: Verificação, Memória & Resposta Humana
- Valide em tempo real: arraste rápido e reversão no meio do caminho, uso intensivo por teclado (`Cmd/Ctrl+K`, `Tab`, `Esc`), e ausência de queda de FPS em listas longas.
- Registre padrões adotados em `DESIGN.md`.
- Responda em português direto citando apenas o que foi alterado e verificado.

## 4. Regras Negativas & Linhas Vermelhas (O que é PROIBIDO)

- **PROIBIDO** aplicar `transition` ou spring durante a fase `TRACK` (enquanto o ponteiro está pressionado) — cria sensação de arrastar no xarope.
- **PROIBIDO** atualizar estado reativo (`useState`, store global) ou CSS custom property no container pai a cada `pointermove` — causa tempestade de recálculo/re-render.
- **PROIBIDO** usar `@keyframes` em elementos interrompíveis (toasts empilháveis, sheets, drawers, toggles rápidos).
- **PROIBIDO** animar abertura/fechamento de atalhos de teclado, Command Palettes (`Ctrl/Cmd+K`) ou troca de abas de uso frequente (`100+/dia`).
- **PROIBIDO** deixar cromo desktop com texto selecionável (`user-select: text` em toolbar/tabs) ou bloquear seleção de texto onde o usuário precisa copiar dados/logs.
- **PROIBIDO** colocar botões clicáveis dentro de `-webkit-app-region: drag` sem `-webkit-app-region: no-drag`.
- **PROIBIDO** renderizar listas de `>500` linhas/itens sem virtualização quando houver scroll denso.
- **PROIBIDO** manter código de protótipo/switcher dev-only no bundle final após o usuário escolher a variante vencedora.
- **PROIBIDO** animar propriedades de layout (`top`, `left`, `width`, `height`) em vez de `transform`/`opacity` (exceto medição explícita de accordion).
- **PROIBIDO** misturar lógica de I/O, processos filhos ou sistema de arquivos dentro dos componentes visuais (respeitar Gaveta 1 de `henke-blindagem`).

## 5. Integração com a Suíte Henke

| Skill | Relação |
|---|---|
| `henke-blindagem` | Garante que a fluidez desktop fica estritamente na Gaveta 1 (UI desacoplada) |
| `henke-ui-feedback` | Define curvas, Gate de Frequência e micro-interações padrão de botões/popovers |
| `henke-ui-estresse` | Valida que painéis e listas fluidas não quebram com nomes/paths reais extremos |
| `henke-audit-perf` | Investiga gargalos de renderização, memory leaks e listas não virtualizadas |
| `henke-ui-auditoria` | Avalia a fluidez e a régua específica de App Desktop vs Site |

**Papel no ecossistema:** é o engenheiro de fluidez física — transforma WebViews e web apps ricos em ferramentas com resposta imediata de software nativo.

## 6. Verificação de Entrega & Custódia (Protocolo Henke)
Esta skill opera sob a autoridade estrita do [PROTOCOLO.md](../PROTOCOLO.md) da Suíte Henke. O checklist canônico de entrega vive no PROTOCOLO §12 — confirme cada item lá antes de declarar a tarefa concluída:

- [ ] Checklist canônico de entrega do PROTOCOLO §12 cumprido (entrega real zero-stub, portão vs produto, ledger de evidência, custódia de ambiente, ressalvas transparentes).
