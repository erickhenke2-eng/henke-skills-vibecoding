# Design Spec — catálogo 61 e seleção visual proporcional

## 1. Contexto & Problema

Fora de escopo: redesenhar produtos, ler os 61 corpos completos, instalar Skills no harness,
alterar a fonte F:, reset/stash, backups, commit, push, publicação e integração anti-REA.
Preservar integralmente o dirty Wave 9 do checkout original. Esta entrega existe apenas na
worktree `fix/ui-routing-20261202`, derivada de `398046f` com overlay conferido de 254 arquivos.

O catálogo físico contém 61 Skills; textos ativos ainda dizem 58/53. A seleção atual corta
em três, perde UI nova e não resolve dependências nem limita o contexto entregue ao agente.
Prioridades: 1. autorização/custódia; 2. domínio e dependências corretos; 3. contexto limitado;
4. menor mudança completa; 5. preferências visuais do usuário.

## 2. Decisões Técnicas & Arquitetura

Manter o manifesto canônico e 61 diretórios. Ler apenas frontmatter/pontos de partida para
descoberta; corpos completos somente das Skills UI relevantes e do Maestro. Reutilizar as
Skills existentes para construção de landing/site e apps desktop/híbridos. Dependências
explícitas e condicionais por tarefa; relação na seção de integração não significa dependência
obrigatória. Ajuste simples usa uma Skill, composto pode alcançar seis, nunca preencher cota.

Comparar `google-gemini/demolab` em commit fixo com UI local. Incorporar apenas lacuna
distinta, com adaptação identificada, atribuição e licença Apache preservadas no pacote;
rejeitar dogmas visuais e duplicação. Sem nova Skill nem dependência de software.

## 3. Contratos de Tipos, Entrada & Saída

- Rota bem-sucedida: fora de engenharia retorna zero Skills; dentro retorna 1–6 nomes únicos,
  todos pertinentes ao pedido ou dependências explícitas com motivo auditável.
- UI nova/landing: direção visual + composição/tipografia + adaptação e estados quando cabíveis.
  Desktop/híbrido: ergonomia/teclado, foco, semântica acessível, estados visuais. Autenticação
  e hardening só quando solicitados, sem confundir acessibilidade com login.
- Preservar `mode`, `requires_human_auth`, `MODE_GATES`, aprovação, path confinement e custódia.
  Pergunta/auditoria não autoriza construção; composto preserva os portões reforçados.
- Contexto de Skills: máximo 98.304 bytes UTF-8, contados antes de despacho, SKILL.md verbatim
  com SHA-256. Envelope JSON completo: máximo 262.144 bytes UTF-8. São limites de bytes,
  não estimativas de tokens. Sem truncar corpos nem omitir dependência silenciosamente.
- Metadados de seleção sobrevivem CLI/normalização. Conteúdo/rota adulterados, dependência
  ausente, mais de seis ou orçamento excedido recusam despacho com erro explícito.
- Duplicatas não geram múltipla injeção. Determinismo e ordem de prioridade verificáveis.

## 4. Escopo Declarado (Arquivos e Símbolos a Tocar)

Revisão de fechamento: whitelist ajustada ao delta concreto; sem ampliação funcional.
Os caminhos marcados herdados são SOMENTE-LEITURA: constam aqui para o gate
comparar o checkout completo contra 398046f. Sua inclusão não autoriza alterações;
o manifesto de 254 hashes e o índice original impõem a preservação independente.

- `.henke/DECISOES.md`
- `.henke/DIARIO.md`
- `.henke/MAPA.md`
- `HUB_DE_PROMPTS_HENKE.md`
- `PROTOCOLO.md`
- `README.md`
- `docs/designs/skills-visuais-selecao-61.md`
- `docs/research/demolab-frontend-comparacao.md`
- `evals/router_corpus.jsonl`
- `henke-skills/SKILL.md`
- `henke-ui-antislop/LICENSE.demolab`
- `henke-ui-antislop/NOTICE.demolab`
- `henke-ui-antislop/SKILL.md`
- `henke-ui-desktop/SKILL.md`
- `henke-ui-estados/SKILL.md`
- `henke-ui-estresse/SKILL.md`
- `henke-ui-responsivo/SKILL.md`
- `henke/auto_driver.py`
- `henke/auto_policy.py`
- `henke/cli_base.py`
- `henke/henke_router.py`
- `henke/skill_selection.py`
- `prompts/01-mega-sprint-360-universal.md`
- `prompts/02-mega-sprint-360-autopilot.md`
- `pyproject.toml`
- `tests/test_metric_gates.py`
- `tests/test_router_corpus.py`
- `tests/test_skill_catalog.py`
- `tests/test_skill_selection.py`

Dirty herdado fora do novo delta (somente leitura e cust?dia):

- `docs/designs/eventos-estado-externo.md` (herdado; n?o editar)
- `docs/designs/metaconfig-custodia-run.md` (herdado; n?o editar)
- `docs/designs/timeout-prontidao-windows.md` (herdado; n?o editar)
- `docs/designs/wave9-closeout-fixes.md` (herdado; n?o editar)
- `docs/designs/wave9-planner-no-skill-gates.md` (herdado; n?o editar)
- `evals/bench_wave7.py` (herdado; n?o editar)
- `evals/coverage_ci.py` (herdado; n?o editar)
- `henke/event_store.py` (herdado; n?o editar)
- `henke/gate_cache.py` (herdado; n?o editar)
- `henke/henke_gates.py` (herdado; n?o editar)
- `henke/metricas/metaconfig_diff.py` (herdado; n?o editar)
- `henke/rs_io.py` (herdado; n?o editar)
- `tests/test_coverage_ci.py` (herdado; n?o editar)
- `tests/test_event_store.py` (herdado; n?o editar)
- `tests/test_gate_cache.py` (herdado; n?o editar)
- `tests/test_process_runner.py` (herdado; n?o editar)
- `tests/test_wave7_integration.py` (herdado; n?o editar)
- `tests/test_wave9_core.py` (herdado; n?o editar)

## 5. Pontes de Contrato

- ponte: `henke/henke_router.py::route_request -> tests/test_router_corpus.py`
- ponte: `henke/skills_manifest.py::SKILL_MANIFEST -> tests/test_skill_catalog.py`

## 6. Casos de Borda & Matriz Pre-Mortem

1. Crash/escrita: nenhuma mutação no checkout original; pacote final e manifesto de hashes
   só após validação, sem sobrescrever dados do usuário.
2. Escala 100x: seleção até seis, dois limites de bytes, ciclos/dependências ausentes
   recusados; corpo completo só é carregado no despacho delimitado.
3. Dependências: seleção não importa executores; UI não ganha I/O nem permissão por associação.
4. Compatibilidade: preservar campos existentes e modos; campos de diagnóstico aditivos;
   nenhum estado ou catálogo instalado externo é migrado nesta tarefa.
5. Falsificabilidade: UI nova, landing, desktop, composto UI e não UI, overflow, pergunta e publish;
   controles fora de domínio, ajuste simples de uma Skill, deduplicação, seis e rejeição de sete,
   dependência ausente/ciclo e orçamento excedido. Assertar lista completa e envelope real.

## 7. Ledger Esperado de Comandos & Aceite

Validação inicial/final focada via `henke exec`: router_corpus, skill_selection, skill_catalog,
metric_gates, auto e driver_sandbox. Validar Skills (61), empacotamento/avisos e corpus inteiro.
Rodar spec_drift com hash aprovado, contract_closure --require-touched, hazard_scan,
assertless_scan, henke check --full e custódia. Registrar n/a/insumos ausentes sem falso-verde.
Argos audita diff congelado separadamente; Caronte registra resultados e hashes.
Parada: critérios acima com evidência, nenhum bloqueante aberto, original 254/254 e índice
preservados. Sem integrar esta entrega na branch original sem novo comando do Mark.

## 8. O que NÃO será verificado

Qualidade de uma interface real gerada por LLM, hardware, Linux, CI remota, serviços de
terceiros e instalação nos catálogos pessoais. Testes de roteamento provam seleção/contexto,
não garantem qualidade visual do produto final.

## 9. Autorização de retomada operacional — 2026-12-02

Erick autorizou terminar a entrega, conforme repasse de Mark recebido em 2026-12-03 UTC
(mensagem `dd3b2332-da6b-457c-965c-47f30f00db21`). Esta autorização supera a parada 2/2
anterior somente para este escopo. A candidata existente permanece como ponto de partida;
os laudos e baselines anteriores não podem ser substituídos ou recapturados.

Aceite adicional: composições site/login nas duas ordens preservam autenticação e a
dependência de estados; tela com banco de dados inclui banco; site com envio de email
inclui integração. A resolução deve preservar dependências após unir as tarefas e manter
negativas, homônimos físicos, modo, autorização, portões e os dois limites de contexto.
Volund implementa nos módulos de seleção/roteamento, corpus e testes já declarados.

Custódia e ledger: resolver pelos mecanismos existentes ou documentar a limitação
objetiva, sem enfraquecer portões, apagar âncoras ou reclassificar exit 1 como verde.
A validação determinística completa será registrada por Caronte na versão congelada,
com revisão independente de Argos exatamente do mesmo hash. Não há autoaprovação.

A integração local do delta em `E:/Repositorios/ACTIVE/henke-skills` fica autorizada
somente após revisão independente verde e decisão de fechamento fundamentada nos
portões. Até lá, os 254 arquivos originais e seu índice permanecem idênticos; na
integração, aplicar somente o delta auditado, preservando toda sujeira herdada e o índice.
Esta emenda supera apenas as vedações anteriores a essa integração local condicional.
Continuam proibidos reset, stash, apagar sujeira preexistente, alterar a fonte F:,
commit, push e publicação externa. Qualquer bloqueante restante impede declarar pronto.
