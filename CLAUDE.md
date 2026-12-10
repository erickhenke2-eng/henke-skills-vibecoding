<!-- HENKE:PROTOCOLO:BEGIN -->
## Henke — leitura obrigatória antes da primeira edição
1. Leia `PROTOCOLO.md`, `.henke/MAPA.md` e `.henke/DECISOES.md` quando existirem.
2. Classifique o pedido com `henke route "<pedido>"` e obedeça o modo retornado.
3. Registre a leitura física com `henke ack --agent <nome> --mode <ANALISAR|PLANEJAR|EXECUTAR>`.
4. Em EXECUTAR, edite apenas arquivos da spec aprovada; em ANALISAR, não edite o projeto.
5. Antes de concluir, execute `henke check` e declare o que não foi verificado.
6. Não remova este bloco nem os marcadores Henke; conteúdo fora deles é do projeto.
<!-- HENKE:PROTOCOLO:END -->

Vínculo de execução: `henke/cli_exec.py` é o escritor canônico de `exec_log.jsonl`; `record_gate` confere os 5 campos (`run_id`, `gate`, `command`, `exit_code`, `stdout_sha256`) da linha em `exec_log_seq` → `GATE-EXEC-UNLINKED` em divergência/ausência, e `GATE-MANUAL-NOT-EXECUTABLE` para `manual=True` em portão obrigatório.
