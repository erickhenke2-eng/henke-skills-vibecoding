# Wave 9 — Gates obrigatórios em PLANEJAR sem skill correspondente

## 1. Contexto & Problema

`henke_router.route_request` escolhe `PLANEJAR` pelo modo, mas o retorno final
troca a matriz obrigatória por `MINIMAL_GATES` quando nenhuma skill pontua.
Assim, prompts de planejamento fora do catálogo omitem `spec_drift`,
`contract_closure` e `fence_check`, embora `AGENTS.md` exija esses portões.

### 1.1 Fora de Escopo

- Não alterar `MODE_GATES`, a classificação de modo, o catálogo ou o ranqueamento
  de skills.
- Não alterar gates, custódia, instaladores, documentação geral ou outros testes.
- Não ampliar a execução para Linux.

### 1.2 Prioridades de Desempate

Corretude da política de gates > menor diff > preservar o roteamento atual de
skills. PLANEJAR sempre carrega a matriz PLANEJAR, com ou sem skill pontuada.

### 1.3 Alvo Objetivo & Critério de Parada

- Um prompt que roteia para `PLANEJAR` sem skill deve retornar exatamente a
  matriz `MODE_GATES["PLANEJAR"]`.
- Um teste de regressão deve falhar no comportamento anterior e passar após a
  correção.
- `spec_drift.py`, `contract_closure.py --require-touched` e os portões
  aplicáveis devem retornar seus vereditos físicos documentados.

## 2. Decisões Técnicas & Arquitetura

Usar o modo já calculado para selecionar os gates. Não inferir política a partir
da presença de skill, pois a matriz é uma propriedade do modo.

## 3. Contratos de Tipos, Entrada & Saída

`route_request(prompt)` mantém o formato de retorno atual. Para qualquer saída
com `mode == "PLANEJAR"`, `gates_required` será uma cópia de
`MODE_GATES["PLANEJAR"]`, independentemente de `skills`.

## 4. Escopo Declarado (Arquivos e Símbolos a Tocar)

- `docs/designs/wave9-planner-no-skill-gates.md`
- `henke/henke_router.py`
- `tests/test_router_corpus.py`

## 5. Pontes de Contrato

- ponte: `henke/henke_router.py::route_request -> tests/test_router_corpus.py`

## 6. Casos de Borda & Matriz Pré-Mortem

1. **Queda de Energia / Crash Parcial**: mudança local em retorno em memória;
   não há escrita de estado persistente.
2. **Escala 100x / Efeito Tornado**: custo constante, cópia da lista de gates.
3. **Direção de Dependência**: teste importa o roteador; o código de produção
   não importa testes.
4. **Evolução & Migração de Estado**: formato JSON permanece igual; somente
   conteúdo de `gates_required` para PLANEJAR sem match muda para o contrato
   já documentado.
5. **Fronteira de Falsificabilidade**: teste sem skill prova a matriz completa;
   o teste existente do corpus preserva cobertura do roteamento de skills.

## 7. Ledger Esperado de Comandos

- `python henke/henke_cli.py route --repo . --prompt 'planeje zyxwvut' --json`
- `python -m unittest tests.test_router_corpus -v`
- `python henke/spec_drift.py --repo . --spec docs/designs/wave9-planner-no-skill-gates.md`
- `python henke/metricas/contract_closure.py --repo . --spec docs/designs/wave9-planner-no-skill-gates.md --require-touched`
- `henke check --no-cache --full`

## 8. O que NÃO será verificado

- Execução Linux e integração com serviços externos; o ciclo foi autorizado
  somente para Windows.
