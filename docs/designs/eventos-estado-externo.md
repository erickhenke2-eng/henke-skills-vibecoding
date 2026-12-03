# Event store — âncora por diretório de estado

## 1. Problema

Um estado externo vazio é recusado se a cadeia padrão do mesmo repositório já
tem âncora. O log usa `HENKE_STATE_DIR`, mas a chave da âncora usa somente a
identidade do repositório. A colisão foi reproduzida em diretórios temporários.

## 2. Contrato

- A cadeia padrão mantém os nomes de âncora e compatibilidade existentes.
- Um diretório de estado externo tem âncora independente vinculada à identidade
  do repositório e ao caminho canônico do estado. Um override que resolve para
  o estado padrão usa a âncora padrão.
- Um estado externo novo e vazio pode iniciar sua cadeia sem alterar a âncora
  padrão ou de outro estado. Um log externo não vazio sem âncora própria é
  recusado: nunca migrar nem reancorar automaticamente uma cadeia não provada.
- Detectar truncamento, adulteração e remoção da âncora em cada estado. Preservar
  as cadeias e recibos existentes; migração manual de cadeias legadas não faz
  parte deste ciclo. A identificação usa caminho resolvido, com erro fechado se
  não puder ser resolvido. O lock e a verificação anterior ao append continuam.

## 3. Validação

Testar padrão e dois estados externos independentes, alias do estado padrão,
cadeia externa preexistente sem âncora, truncamento, âncora removida e
concorrência. Verificar migração e compatibilidade padrão no Windows. Não
considerar um evento espelhado ausente como falha do comando principal.

## 4. Escopo Declarado

- `docs/designs/eventos-estado-externo.md`
- `docs/designs/metaconfig-custodia-run.md`
- `docs/designs/timeout-prontidao-windows.md`
- `docs/designs/wave9-planner-no-skill-gates.md`
- `henke/event_store.py`
- `henke/henke_gates.py`
- `henke/henke_router.py`
- `henke/metricas/metaconfig_diff.py`
- `tests/test_event_store.py`
- `tests/test_process_runner.py`
- `tests/test_router_corpus.py`
- `tests/test_wave9_core.py`

## 5. Pontes de Contrato

- ponte: `henke/event_store.py::append_event -> tests/test_event_store.py`
- ponte: `henke/henke_router.py::route_request -> tests/test_router_corpus.py`
- ponte: `henke/henke_gates.py::run_gates -> tests/test_wave9_core.py`
- ponte: `henke/metricas/metaconfig_diff.py::check_metaconfig -> tests/test_wave9_core.py`
- ponte: `henke/process_runner.py::run_process -> tests/test_process_runner.py`

## 6. Limites

Não editar os logs e âncoras existentes, os outros repositórios ou o formato
de eventos. Não alterar Linux, serviços externos ou políticas de publicação.

## 7. Evidência esperada

Testes de isolamento e adulteração, suíte Windows com cobertura, portões da
run e auditoria independente; exits n/a ou inconclusivos não são verdes.

## 8. O que NÃO será verificado

Linux, migração automática de estados legados e serviços externos.
