# Design Spec — Custódia do estado do henke exec

## 1. Contexto e objetivo

O diretório padrão `.henke` pode ser uma junction ou symlink para fora do
repositório. A execução também pode trocar o diretório durante o comando filho.
Nessas condições, ledger, log e eventos podem ser gravados fora do destino
implícito. Os dois cenários foram reproduzidos em diretórios temporários no
Windows. O objetivo é recusar esses redirecionamentos sem executar o filho no
primeiro caso e sem gravar evidência no destino trocado no segundo.

### 1.1 Fora de escopo

Merge de históricos, publicação, alteração do ledger histórico e mudanças em
outras partes da suíte. A execução Linux não integra esta rodada.

## 2. Decisões e invariantes

O executor compartilhado deve validar o destino implícito de estado antes de
executar o comando e novamente antes de gravar log, ledger ou eventos. Um
reparse point, symlink, arquivo de tipo inesperado ou hardlink em componente
de estado implícito provoca recusa. O executor identifica troca do diretório
de estado durante o comando. Caminhos externos escolhidos explicitamente por
`HENKE_STATE_DIR`, `--ledger` ou `--exec-log` continuam disponíveis.

A implementação deve tratar erros de inspeção como não-veredito e preservar
as evidências preexistentes. A revisão independente deve avaliar também a
janela entre validação e abertura dos arquivos; o resultado da revisão não é
presumido por este documento.

## 3. Contrato

O executor retorna exit 2 e informa o motivo quando não consegue confiar no
estado implícito. A execução normal mantém seus códigos de saída. No caso de
troca durante o filho, nenhuma evidência é gravada na árvore redirecionada.

Ao encerrar a árvore por timeout, o supervisor dá aos drenos uma janela
limitada para recolher os bytes já emitidos antes de montar o resultado.
A âncora de execução por identidade define o commit. Falha anterior a esse
commit preserva a ponta antiga, e falha da cópia legada após o commit gera
aviso sem reverter o log ancorado.

## 4. Escopo Declarado (Arquivos e Símbolos a Tocar)

- `docs/designs/wave9-exec-state-confinement.md`
- `henke/cli_exec.py`
- `henke/rs_io.py`
- `henke/event_store.py`
- `tests/test_wave9_core.py`
- `henke/process_supervisor.py`
- `tests/test_process_supervisor.py`
- `henke/rs_custody.py`

## 5. Pontes de Contrato

- ponte: `henke/cli_exec.py::_cmd_exec -> henke/henke_cli.py`
- ponte: `henke/rs_io.py::_file_lock -> henke/cli_exec.py`
- ponte: `henke/event_store.py::append_event -> henke/cli_exec.py`
- ponte: `henke/rs_custody.py::record_exec_tip -> henke/run_state.py`

## 6. Casos de borda

1. Estado ausente pode ser criado na localização implícita legítima.
2. Estado existente e regular mantém a execução e o registro de evidência.
3. Junction existente e troca por junction pelo filho são recusadas.
4. Links de arquivo e hardlinks não podem redirecionar a evidência implícita.
5. Overrides explícitos continuam gravando em seus destinos autorizados.
6. Um erro de acesso não pode ser tratado como um caminho seguro.

## 7. Evidência esperada

- Testes bilaterais de estado regular, junction e troca durante o filho.
- Testes de links e do override explícito, conforme suporte do Windows.
- `henke check` e testes pertinentes via `henke exec`, com logs e exits.
- Auditoria independente em contexto limpo sobre o diff e a custódia.

## 8. Limites

A rodada é executada no Windows. A integridade da baseline histórica e dos
ledgers anteriores deve ser preservada e seus resultados relatados separadamente.
