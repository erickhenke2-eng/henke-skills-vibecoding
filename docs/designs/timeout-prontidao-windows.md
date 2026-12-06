# Testes de timeout — prontidão do processo

## 1. Problema

Na suíte Windows com cobertura, dois testes aguardam 0,5 e 0,8 segundo desde
o início da espera e pressupõem que o processo Python já imprimiu ou criou
outro processo. Sob carga essa premissa falhou. A execução completa ficou
vermelha; uma execução isolada posterior passou. A causa exata não foi provada.

## 2. Contrato

Os testes continuam exercitando `run_process`, timeout, captura de saída e
encerramento do filho e do neto. O teste aguarda, com prazo independente e
limitado, um marcador escrito pelo filho após imprimir ou criar o neto; só
então inicia a espera de timeout original. Se o marcador não surgir, o teste
falha e o supervisor ainda limpa a árvore. Não alterar código de produção nem
omitir asserções existentes. Testes negativos devem provar que uma saída
ausente, árvore viva ou marcador ausente não são aceitos.

## 3. Validação

Executar testes focados com e sem cobertura no Windows e os portões aplicáveis.
Suíte completa com cobertura deve ser repetida no diff final; seu resultado é
independente dos testes focados. A auditoria independente continua necessária.

## 4. Escopo Declarado

- `docs/designs/timeout-prontidao-windows.md`
- `docs/designs/metaconfig-custodia-run.md`
- `docs/designs/wave9-planner-no-skill-gates.md`
- `henke/henke_gates.py`
- `henke/henke_router.py`
- `henke/metricas/metaconfig_diff.py`
- `tests/test_process_runner.py`
- `tests/test_router_corpus.py`
- `tests/test_wave9_core.py`

## 5. Pontes de Contrato

- ponte: `henke/henke_router.py::route_request -> tests/test_router_corpus.py`
- ponte: `henke/henke_gates.py::run_gates -> tests/test_wave9_core.py`
- ponte: `henke/metricas/metaconfig_diff.py::check_metaconfig -> tests/test_wave9_core.py`
- ponte: `henke/process_runner.py::run_process -> tests/test_process_runner.py`

## 6. Limites

Sem mudanças no supervisor, nos tempos do produto, em Linux ou em serviços
externos. Os dois diffs anteriores e suas âncoras permanecem preservados.

## 7. Evidência esperada

Resultados físicos dos testes, suite, spec drift, fechamento de contrato e
demais portões, com exits e hash dos logs; n/a não equivale a aprovação.

## 8. O que NÃO será verificado

Linux, serviços externos e a origem exata das falhas anteriores sob carga.
