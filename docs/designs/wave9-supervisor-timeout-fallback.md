# Wave 9 — Espera no fallback do supervisor

## 1. Contexto

Depois de um timeout, o supervisor pode forçar o encerramento do filho e
esperar sem prazo. Fechar um pipe cujo dreno ainda está em leitura também
pode bloquear o chamador após o prazo de limpeza.

## 2. Contrato

Depois do timeout, a espera inicial pelo encerramento e a espera após o
kill de fallback têm até cinco segundos cada. Os drenos têm um prazo de
limpeza compartilhado de cinco segundos. Se o prazo acabar com um dreno
ativo, o dreno fecha o próprio stream ao sair. O resultado preserva os
bytes capturados e mantém `exit 124`. Se o encerramento do processo não
pôde ser confirmado, o resultado informa `timeout_cleanup_incomplete` e
`killed_tree=False`. A espera normal sem opção de timeout segue aberta.

## 3. Validação

Simular falha de encerramento nos dois caminhos de timeout, testar a limpeza
de um dreno ainda ativo e executar os testes do supervisor e do runner no
Windows. Conferir `henke check`, o índice e a auditoria em sessão limpa.

## 4. Escopo Declarado

- `docs/designs/wave9-supervisor-timeout-fallback.md`
- `henke/process_supervisor.py`
- `tests/test_process_supervisor.py`

## 5. Pontes de Contrato

- ponte: `henke/process_supervisor.py::ChildSupervisor -> tests/test_process_supervisor.py`
