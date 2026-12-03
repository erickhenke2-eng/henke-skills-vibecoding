# Wave 9 closeout — 4 bugs dos probes + 2 SESSION-ACK-MISSING

Aprovacao: Dedalo (delegada por Mark, autorizacao Erick). Modo: EXECUTAR.
Base: `398046f` em `fix/adversarial-2026-11-11` + dirty aprovado (6 arquivos, 4 specs). Nunca descartar dirty.

## 1. Problema

Closeout Windows (`E:/Temp/henke-wave9-closeout/fechamento-windows.md`): suite 799, 797 ok, 2 falhas, 9 skips, sem merge. 4 probes reproduzem bug real. Ver `closeout-probes.json`.

## 2. Contrato (fix minimo, raiz, sem enfraquecer teste)

1. `henke/gate_cache.py:513` `_verify_entry_hmac`: assinatura stored nao-ASCII nao pode propagar `TypeError` de `hmac.compare_digest`. Entrada malformada = cache miss (`False`), nunca excecao. Fix: comparar bytes UTF-8 ou guardar `TypeError/UnicodeError` -> `False`.
2. `henke/rs_io.py:40` `_atomic_write_json`: `os.write` parcial nao pode virar destino truncado via `os.replace`. Loop ate escrever payload inteiro; escrita curta/erro = aborta, tmp descartado, destino anterior intacto.
3. `evals/bench_wave7.py:61-62` `bench_gates`: `gate_errors` inclui sequencial E paralelo (uniao por nome, sem duplicar). Erro so no paralelo reprova `--strict` igual ao sequencial.
4. `evals/coverage_ci.py:62-68` `_fragment_hash` (so no candidato `2b85609`, ausente em `398046f`): sem evento `exec` observado, fallback NAO hasheia bytes atuais do disco. Retorna `None` (sem prova = sem hash). Volund importa o arquivo do snapshot `E:/Temp/henke-wave9-closeout/test-clone-462c131b` byte-identico exceto este fix; Argos confere procedencia por SHA-256.
5. `SESSION-ACK-MISSING` (`tests/test_wave7_integration.py:21-23` `_cli` remove `HENKE_STATE_DIR`; falhas `test_check_jobs_and_full`, `test_manifest_files_created_on_check`): estado externo vazio nao colide com ancora da cadeia padrao do mesmo repo. Seguir contrato ja escrito em `docs/designs/eventos-estado-externo.md` (ancora por diretorio de estado canonico). Sem reancorar cadeia legada sem prova.

## 3. Validacao

- Cada bug: teste novo/existente falha antes, passa depois (bilateral: caso valido vizinho continua verde).
- Probes do closeout (`run_closeout_probes.py`) rerodados na copia: 4 resultados corrigidos.
- Suite completa Windows numa unica execucao autenticada via `henke exec` (ledger valido, nao `not_test_command`): 0 falhas.
- Portoes: `spec_drift`, `contract_closure --require-touched`, `hazard_scan`, `assertless_scan` no diff.

## 4. Escopo Declarado

- `docs/designs/wave9-closeout-fixes.md`
- `henke/gate_cache.py`
- `henke/rs_io.py`
- `henke/event_store.py`
- `evals/bench_wave7.py`
- `evals/coverage_ci.py`
- `tests/test_gate_cache.py`
- `tests/test_wave9_core.py`
- `tests/test_wave7_integration.py`
- `tests/test_event_store.py`
- `tests/test_coverage_ci.py`

## 5. Pontes de Contrato

- ponte: `henke/gate_cache.py::get_cached_gate -> tests/test_gate_cache.py`
- ponte: `henke/rs_io.py::_atomic_write_json -> tests/test_wave9_core.py`
- ponte: `evals/bench_wave7.py::bench_gates -> tests/test_wave9_core.py`
- ponte: `evals/coverage_ci.py::_fragment_hash -> tests/test_coverage_ci.py`
- ponte: `henke/event_store.py::append_event -> tests/test_event_store.py`

## 6. Limites

Trabalho so em copia/worktree isolada em `E:/Temp/` a partir do estado atual com dirty aplicado. Repo original intocado ate dossie aprovado pelo Mark. Sem merge, sem push, sem GPT, deps so em E:. MAX_REWORK=2.

## 7. Evidencia esperada

Diff da copia, SHA-256 dos arquivos tocados, probes rerodados, ledger `henke exec` da suite, exits dos portoes. Nao-veredito nao e verde.

## 8. O que NAO sera verificado

Linux, merge (decisao do Mark com dossie), publicacao.
