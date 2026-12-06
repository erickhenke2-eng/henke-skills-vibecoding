# Design Spec — Lote 1: Fundações de Custódia, Pacote Regular, Caminhos Windows, Isolamento de Sidecars e IO Atômico

**Spec-hash binding:** este documento é a spec de referência do `spec_drift.py` e do `contract_closure.py`. Alterá-la após aprovação invalida a aprovação.

## 1. Contexto & Problema

Na baseline `b2f8f649d07494b1fbd9581289f34f6b8647c9d2` do PR #13, quatro famílias de defeitos estruturais na camada base de custódia e sistema de arquivos causam falhas reproduzíveis em Python 3.10/3.11/3.12, sob aliases curtos `8.3` / prefixo `\\?\` / junções NTFS (`mklink /J`), sob concorrência multi-thread e em ambientes de auditoria isolados:
1. **`RC-01` (`QUAL-01` / PEP 420):** `henke/__init__.py` inexiste e `henke/run_state.py:41-50` carrega `henke.rs_*` via `spec_from_file_location` sem `setattr(sys.modules["henke"], _sib, _mod)`, quebrando `unittest.mock.patch("henke.rs_custody...")` no Python 3.10, causando `AttributeError` em acesso pontilhado nos 3 interpretadores e gerando 15 arestas `unresolved_internal:henke` em `repo_signals.py`.
2. **`RC-02` & `RC-03` (Caminhos `8.3`, `\\?\`, Junções e Hardlinks):** `state_paths.py:13-20,54-65` retorna overrides sem normalizar `8.3`/`\\?\` e aceita `HENKE_CACHE_DIR` relativo; `event_store.py:68-80` sofre split-brain com `\\?\`; `rs_mutations.py:108-112,187-208`, `rs_verify.py:344-345` e `auto_custody.py:41,168-174` usam `.is_symlink()` / `is_junction` (inexistente em Py 3.10/3.11) e não validam `st_nlink == 1`.
3. **`RC-05` & `VETO-05` (Vazamento de `_config_dir` em `%APPDATA%\henke` e Colisão em Sidecars incluindo `events-tips/`):** `rs_io._config_dir()` (`rs_io.py:244-288`) ignora `HENKE_SECRET_DIR`, vazando sidecars (`anchors/`, `events-tips/`, `exec-tips/`, `evidence-manifest/`) para `%APPDATA%\henke` real do operador mesmo quando `HENKE_STATE_DIR`, `HENKE_SECRET_DIR` e `HENKE_CACHE_DIR` estão isolados; além disso, `rs_custody.py:165-186,277-296,353-378` e `event_store.py:83-101` (`events-tips/`) colidem entre clones/worktrees distintos no `.henke` padrão e mutam sidecars sem `rs_io._file_lock`.
4. **`RC-06` (Concorrência `rs_io`, `henke_session`, `event_store` e `approve`):** `rs_io._atomic_write_json` (`rs_io.py:34,51`) usa `.tmp` apenas com `pid` (`WinError 32` sob múltiplas threads) e `os.replace` sem backoff curto para `WinError 5`; `rs_io._file_lock` (`rs_io.py:164,228-230`) trava em lock órfão do mesmo PID; `henke_session.py:77-81,184-187` usa `.tmp` fixo sem `pid`/`fsync`; `event_store.py:426,503-534` contamina `migrate()` com `exec_log` local e omite `_CTX_FIELDS` em `rebuild_derived()`; `run_state.py:242` não trata `EOFError` sob `stdin=NUL`.

### 1.1 Fora de Escopo (Proibido Tocar)

- Proibido editar qualquer módulo da CLI superior, roteador, pipeline de portões ou scanners (`cli_*`, `henke_cli.py`, `audit_ledger.py`, `agent_bootstrap.py`, `henke_router.py`, `henke/metricas/*`, `evals/*`) — reservados exclusivamente aos Lotes 2 e 3.
- Proibido aplicar fatiamento artificial de funções para reduzir McCabe (`GAMING_COMPLEXIDADE_SUSPEITO` rejeitado) ou alterar qualquer threshold de cobertura, mutação ou canários.
- Proibido adicionar dependências externas ou encerrar processos por PID (`AGENTS.md` §5).

### 1.2 Prioridades de Desempate

1. Confinamento hermético fail-closed (rejeição de symlinks/junctions/hardlinks, zero vazamento em `%APPDATA%\henke` quando isolado e proibição de escrita interna em `ANALISAR`) > 2. Compatibilidade Windows/POSIX em Python 3.10, 3.11 e 3.12 > 3. Atomicidade e ausência de race conditions (`fsync` + locks) > 4. Menor diff cirúrgico.

### 1.3 Alvo Objetivo & Critério de Parada

- `henke/__init__.py` presente e `mock.patch('henke.rs_custody._atomic_write_json')` retorna `exit 0` em Python 3.10, 3.11 e 3.12.
- Com `HENKE_SECRET_DIR` (ou `HENKE_CONFIG_DIR`) isolado em diretório temporário externo, operações de `run_state`, `rs_custody` e `event_store` gravam **0 arquivos** em `%APPDATA%\henke` real.
- `python -m unittest tests.test_approval_input tests.test_fenix_lote1_custody tests.test_winpath tests.test_event_store tests.test_run_state_security tests.test_isoboot_guard -v` retorna `exit 0` em Python 3.10, 3.11 e 3.12.
- `python henke/spec_drift.py --spec docs/designs/spec-lote1-custodia-paths-io.md --against b2f8f649d07494b1fbd9581289f34f6b8647c9d2` e `python henke/metricas/contract_closure.py --spec docs/designs/spec-lote1-custodia-paths-io.md --repo . --require-touched` retornam `exit 0`.

## 2. Decisões Técnicas & Arquitetura

1. **Pacote Regular e Vínculo de Submódulos (`henke/__init__.py` + `henke/run_state.py` + `henke/rs_git.py`):**
   - Criar `henke/__init__.py` mínimo sem efeitos colaterais em import-time.
   - Em `run_state.py:41-50`, importar `henke` e executar `setattr(_henke_pkg, _sib, _mod)` após carregar cada `rs_*` por caminho físico resolvido (`resolve_filesystem_path`); em `run_state.py:242`, capturar `EOFError` retornando `exit 2` fail-closed.
   - Em `rs_git.py`, consolidar helper puro de invocação Git sanitizada (`git_clean`) sem importar `henke_gate` ou `agent_bootstrap`, servindo como folha acíclica para o Lote 2.
2. **Primitiva Única de Caminhos e Confinamento (`henke/winpath.py` + `henke/state_paths.py` + `henke/_isoboot.py`):**
   - Expor `resolve_filesystem_path(path)` em `winpath.py` (expande ancestrais `8.3`/reparse existentes via `Path.resolve(strict=False)` e remove prefixos `\\?\UNC\` / `\\?\` para chaves/comparações uniformes) e `safe_regular_file(path, root)` verificando `is_reparse_path` em toda a cadeia relativa + `st_nlink == 1`.
   - Em `state_paths.py`, normalizar `state_dir`, `secret_dir` e `cache_root` com `resolve_filesystem_path`, exigir `Path(override).is_absolute()` também em `HENKE_CACHE_DIR` (`ValueError` se relativo) e preservar `PYTHONDONTWRITEBYTECODE=1` quando `HENKE_MODE == "ANALISAR"`.
   - Em `_isoboot.py:228`, propagar `"B"` junto a `("S", "P")` quando presente em `orig_argv` ou `sys.flags.dont_write_bytecode`, mantendo `BOOT_FLAG = "-Es"` e `CANONICAL_GUARD` verbatim inalterados (`test_isoboot_guard.py`).
3. **Escritor Atômico, Lock e Isolamento de `_config_dir()` (`henke/rs_io.py` + `henke/henke_session.py`):**
   - Em `rs_io._config_dir()` (`rs_io.py:244-288`): aceitar `HENKE_CONFIG_DIR` explícito (exigindo `Path(override).is_absolute()` e fora do repo auditado, lançando `ValueError` se relativo) e, quando `HENKE_SECRET_DIR` estiver definido (com `HENKE_CONFIG_DIR` ausente), derivar `_config_dir()` de `resolve_filesystem_path(HENKE_SECRET_DIR).parent` (simétrico a `state_paths.cache_root:64`), impedindo qualquer vazamento de sidecars em `%APPDATA%\henke` durante execuções/testes isolados.
   - Expor `atomic_write_bytes` e `_atomic_write_json` em `rs_io.py` com `.tmp` único `.{name}.{pid}.{thread_ident}.{monotonic_ns}.tmp`, loop `memoryview` + `os.fsync(fd)`, limpeza garantida do `.tmp` em exceção e backoff curto no Windows (`winerror in (5, 32)`, até 6 tentativas de `5ms..80ms`) em `os.replace`.
   - Adicionar `threading.Lock` por caminho canônico + registro `_UNLINK_FAILED` intra-processo em `rs_io._file_lock`; delegar `henke_session._atomic_write_json` para `rs_io._atomic_write_json`.
4. **Chaveamento Composto Simétrico nas 4 Famílias de Sidecars (`henke/rs_custody.py`, `henke/event_store.py`, `rs_mutations.py`, `rs_verify.py`, `auto_custody.py`):**
   - Chavear simetricamente **todas as 4 famílias de sidecars** — `exec-tips/`, `anchors/`, `evidence-manifest/` (em `rs_custody.py`) **e `events-tips/` (em `event_store.py:83-101`)** — por `(repo_anchor_key, canonical_state_dir_hash)` usando `resolve_filesystem_path(state_dir)`, protegendo leitura/escrita de todos os sidecars com `rs_io._file_lock` (mantendo fallback de leitura para a chave legada apenas quando o arquivo composto ainda não existir no `.henke` padrão e `repo_root` coincidir).
   - Fazer `rs_mutations.py`, `rs_verify.py` e `auto_custody.py` respeitarem `state_paths.state_dir(repo)`, recusarem escrita interna quando `HENKE_MODE == "ANALISAR"` e validarem `winpath.is_reparse_path` + `st_nlink == 1` em Python 3.10–3.12.
   - Em `event_store.py`, usar `resolve_filesystem_path` em `_uses_default_state`, impedir `migrate()` de puxar `<repo>/.henke/exec_log.jsonl` quando `state_dir` é externo, exigir `verify(repo)` antes de `rebuild_derived()`, preservar todos os `_CTX_FIELDS` v3 no `LEDGER.json` reconstruído e alinhar cache a `state_paths.cache_root(repo)`.

## 3. Contratos de Tipos, Entrada & Saída

- `winpath.resolve_filesystem_path(path: Path | str) -> Path` e `winpath.safe_regular_file(path: Path, root: Path) -> Path`.
- `rs_io._config_dir() -> Path`, `rs_io.atomic_write_bytes(path: Path, data: bytes) -> None` e `rs_io._atomic_write_json(path: Path, data: Any) -> None`.
- `rs_custody.load_exec_tip(repo_root: Path | str, state_root: Path | None = None) -> str | None` e `rs_custody.record_exec_tip(repo_root: Path | str, entry_hash: str, state_root: Path | None = None) -> None`.
- Vínculo normativo e bilateralidade (`M1-04`, `M1-05`, `M1-06`, `M1-10`): `PROTOCOLO.md` §5, §6, §10 e `AGENTS.md` §2, §4, §5; zero redução de thresholds; testes bilaterais cobrindo alias `8.3`/`\\?\`/multi-clone/isolamento `HENKE_SECRET_DIR` (`exit 0`, zero sidecars em `%APPDATA%\henke`) vs junction `mklink /J`, hardlink `st_nlink > 1`, `HENKE_CACHE_DIR`/`HENKE_CONFIG_DIR` relativos, truncamento de log em `exec-tips`/`events-tips` e `EOFError` (`exit 1`/`2`).

## 4. Escopo Declarado (Arquivos e Símbolos a Tocar)

- `docs/designs/spec-lote1-custodia-paths-io.md`
- `henke/__init__.py`
- `henke/_isoboot.py`
- `henke/auto_custody.py`
- `henke/event_store.py`
- `henke/henke_session.py`
- `henke/rs_custody.py`
- `henke/rs_git.py`
- `henke/rs_io.py`
- `henke/rs_mutations.py`
- `henke/rs_verify.py`
- `henke/run_state.py`
- `henke/state_paths.py`
- `henke/winpath.py`
- `tests/test_approval_input.py`
- `tests/test_fenix_lote1_custody.py`

## 5. Pontes de Contrato

- ponte: `henke/winpath.py::resolve_filesystem_path -> henke/state_paths.py`
- ponte: `henke/winpath.py::is_reparse_path -> henke/rs_verify.py`
- ponte: `henke/rs_io.py::_atomic_write_json -> henke/henke_session.py`
- ponte: `henke/rs_io.py::_config_dir -> henke/event_store.py`
- ponte: `henke/rs_custody.py::record_exec_tip -> tests/test_fenix_lote1_custody.py`
- ponte: `henke/run_state.py::main -> tests/test_approval_input.py`

## 6. Casos de Borda & Matriz Pre-Mortem de 40 Anos (Estadista)

1. **Queda de Energia / Crash Parcial** (`[MECÂNICO]`): `rs_io.atomic_write_bytes` grava em `.tmp` exclusivo por `(pid, thread_id, ns)`, executa loop `memoryview` + `os.fsync(fd)` antes de `os.replace` e remove `.tmp` em qualquer exceção.
2. **Escala 100x / Efeito Tornado** (`[MECÂNICO]`): serialização intra-processo via `threading.Lock` combinada ao lock `O_CREAT | O_EXCL` com deadline finito (`TimeoutError`) e backoff limitado (`<= 160ms` acumulado).
3. **Direção de Dependência (3 Gavetas)** (`[MECÂNICO: fence_check.py]`): `winpath.py`, `state_paths.py`, `rs_io.py` e `rs_git.py` permanecem folhas puras de infraestrutura (`fan_out = 0` para camadas superiores), nunca importando CLI, roteador, `evals/` ou `tests/`.
4. **Evolução & Migração de Estado** (`[MECÂNICO]`): fallback controlado de leitura em `rs_custody` e `event_store` preserva compatibilidade com checkouts existentes sem permitir colisão entre clones ou vazamento para fora de `HENKE_SECRET_DIR`.
5. **Fronteira de Falsificabilidade** (`[MECÂNICO: canários bilaterais]`): `tests/test_fenix_lote1_custody.py` e `tests/test_approval_input.py` testam ambos os lados (caminhos `8.3`, multi-thread, multi-clone e isolamento hermético de `_config_dir` aprovados; junções NTFS, hardlinks, overrides relativos, truncamento de `exec-tips`/`events-tips` e `EOFError` bloqueados).

## 7. Ledger Esperado de Comandos

- `python henke/spec_drift.py --spec docs/designs/spec-lote1-custodia-paths-io.md --expected-hash <sha256> --against b2f8f649d07494b1fbd9581289f34f6b8647c9d2`
- `python henke/metricas/contract_closure.py --spec docs/designs/spec-lote1-custodia-paths-io.md --repo . --require-touched`
- `python -m unittest tests.test_approval_input tests.test_fenix_lote1_custody tests.test_winpath tests.test_event_store tests.test_run_state_security tests.test_isoboot_guard -v`
- `python henke/metricas/hazard_scan.py .`
- `python henke/metricas/assertless_scan.py tests`

## 8. O que NÃO será verificado

- Execução física em kernel Linux nativo / macOS APFS no host local (ausência de distribuição WSL2 instalada localmente).
- Sistemas de arquivos SMB/CIFS ou FAT32 sem suporte a `st_ino` / hardlinks e corte físico de energia elétrica em hardware real.
