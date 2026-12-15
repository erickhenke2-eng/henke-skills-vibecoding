# Política de Versionamento (`VERSIONING.md`)

Este documento (`VERSIONING.md`) define a governança oficial de versionamento da **Suíte Henke** segundo o padrão **Semantic Versioning 2.0.0 (SemVer 2.0.0)** e sua correspondência determinística com o padrão **PEP 440** em pacotes Python (`pyproject.toml`).

---

## 1. Correspondência SemVer 2.0.0 <-> PEP 440

| Estágio | Versão SemVer 2.0.0 | Tag Git Planejada | Versão PEP 440 (`pyproject.toml`) | Artefato Wheel Esperado |
|---|---|---|---|---|
| Release Base (Wave 8/main) | `5.0.0` | `v5.0.0` | `5.0.0` | `henke_skills-5.0.0-py3-none-any.whl` |
| Release Candidate 1 (Operação Fênix) | `5.1.0-rc.1` | `v5.1.0-rc.1` | `5.1.0rc1` | `henke_skills-5.1.0rc1-py3-none-any.whl` |
| Release Candidate 2 (Hotfix Retrocompatibilidade) | `5.1.0-rc.2` | `v5.1.0-rc.2` | `5.1.0rc2` | `henke_skills-5.1.0rc2-py3-none-any.whl` |
| Release Estável Planejada (GA) | `5.1.0` | `v5.1.0` | `5.1.0` | `henke_skills-5.1.0-py3-none-any.whl` |

> **Regra de Empacotamento:** O arquivo `pyproject.toml` registra sempre o identificador canônico PEP 440 (ex.: `5.1.0rc2`), enquanto tags Git, changelogs e comunicados de release utilizam a notação SemVer 2.0.0 com hífen (`5.1.0-rc.2` / `v5.1.0-rc.2`).

---

## 2. Superfície Pública Versionada

Para fins de SemVer 2.0.0 (`MAJOR.MINOR.PATCH`), constituem contratos públicos estáveis da Suíte Henke:

1. **CLI Unificada (`henke`):** subcomandos documentados (`init`, `doctor`, `route`, `ack`, `sync-agents`, `exec`, `check`, `watch`, `run`, `ledger`, `session`, `report`, `status`, `clean`, `audit-copy`, `auto`, `goldfish`, `banca`, `setup`), suas flags públicas e a semântica dos códigos de saída (`0` verde físico, `1` falha física, `2` erro de uso/bloqueio de segurança/inconclusivo, `3` não-aplicável `n/a`, `124` timeout supervisionado).
2. **Schemas Persistentes de Custódia e Estado:** estrutura e leitura retroativa de `.henke/LEDGER.json` (v2/v3), `exec_log.jsonl`, `events.jsonl`, `.henke/runs/<run_id>.json` (`version: 1`), `.henke/PROJECT.json`, `.henke/POLICY.json`, `.henke/fence.json` e sidecars locais sob `_config_dir()`.
3. **Catálogo de Macro-Skills (`henke-*/SKILL.md`):** presença, identificadores de diretório e frontmatter YAML válido das macro-skills distribuídas em `henke_data/`.
4. **Contrato de Plataforma e Instalação:** compatibilidade com `requires-python >= 3.10` (Python `3.10`, `3.11` e `3.12` em Windows e Linux), instaladores `install.ps1` / `install.sh` e resolução de dados empacotados em `henke_data/`.

Módulos auxiliares internos prefixados por `_` (como `henke/_isoboot.py`, `henke/_paths.py` e helpers privados `_rs_*`) são detalhes internos de implementação e não integram a API pública externa, desde que preservem os contratos da CLI e dos artefatos de estado.

---

## 3. Determinação Formal: Por que a Operação Fênix + RC2 é `5.1.0` (`5.1.0-rc.2`) e NÃO `6.0.0`

A auditoria comparativa entre a base `5.0.0` (commit `b54bb6d9`) e a `main` pós-Operação Fênix (`8f8a35e48dc6bc8047e667aae9e75af8de369ef7`, merge de `433df7e48b2205a3a87748efed985ff9d0c9f4cd`) comprova que todas as mudanças públicas são **100% aditivas ou endurecimentos contra estados forjados**, enquadrando-se estritamente na Cláusula 7 do SemVer 2.0.0 (**MINOR**):

1. **CLI `henke` 100% Aditiva (Zero Remoção):**
   - Foram adicionados subcomandos e flags compatíveis (`henke sync-agents`, `henke ack`, `henke ledger reset --reason`, `--record-run`, `--allow-proto`, `--state-dir`), sem remover nem quebrar nenhuma invocação válida da `5.0.0`.
2. **Compatibilidade Retroativa de Leitura no Ledger v3 (`henke/audit_ledger.py`):**
   - O verificador `verify_exec_log` aceita cadeias íntegras gravadas nos formatos v2 (`5.0.0`) e v1 sem `_CTX_FIELDS`, bem como entradas legadas sem `entry_hash` (resolvidas em ordem reversa do mais recente para o mais antigo), bloqueando apenas adulterações de hash, truncamento de log e replays obsoletos (`pass -> fail` ou replay de `LEDGER.json` antigo).
3. **Fallback Controlado em Sidecars Compostos e `run_state` (`version: 1`):**
   - As quatro famílias de sidecars (`exec-tips/`, `anchors/`, `evidence-manifest/`, `events-tips/`) passaram a usar chave composta `(repo_anchor_key, canonical_state_dir_hash)` para eliminar colisões entre clones/worktrees, preservando fallback de leitura para chaves legadas `5.0.0` no `.henke` padrão quando o arquivo composto ainda não existe e `repo_root` coincide. Os arquivos de run mantêm `version: 1`.
4. **Fachada de Processos, Instaladores, Python e Expansão do Catálogo (`58 -> 61`):**
   - `henke/process_runner.py::run_process()` preservou integralmente o contrato da Wave 6 (`rc=1` em timeout; `kill_process_tree` já havia sido removido na `5.0.0`), `requires-python >= 3.10` e instaladores seguem compatíveis, `henke/__init__.py` regularizou o pacote sem efeitos colaterais e o catálogo cresceu de `58` para `61` macro-skills sem remover nenhuma skill existente.
5. **Migração Criptográfica Aditiva na `5.1.0-rc.2`:**
   - O utilitário `henke ledger migrate-v2` / `rollback-v2` sela prefixos históricos `pipe_v2` via HMAC-SHA256 externo sem alterar um byte de `exec_log.jsonl`, e `--allow-unanchored` exige autorização humana explícita sem jamais certificar histórico sem âncora (`unverified=true`).

---

## 4. Gatilhos Obrigatórios para `6.0.0` (MAJOR)

Qualquer uma das alterações abaixo exigirá obrigatoriamente incremento de versão **MAJOR (`6.0.0`)**, precedido por ciclo de pré-release (`6.0.0-rc.1`):

1. **Quebra na CLI ou Códigos de Saída:** remoção ou renomeação sem alias de subcomando/flag pública de `henke`, ou alteração incompatível dos códigos de saída documentados (`0`, `1`, `2`, `3`, `124`).
2. **Incompatibilidade de Estado Persistente:** introdução de `run_state` `version: 2` ou novo formato de `LEDGER.json` / `exec_log.jsonl` / `events.jsonl` que recuse leitura de repositórios íntegros gerados na série `5.x` sem comando automático de migração.
3. **Remoção dos Fallbacks Legados de Sidecars `5.0.0`:** desligamento definitivo da leitura de chaves simples legadas em `exec-tips/`, `anchors/` e `evidence-manifest/`.
4. **Remoção ou Renomeação de Macro-Skills:** exclusão ou troca de identificador de qualquer uma das 61 macro-skills distribuídas na série `5.1.x`.
5. **Elevação de Piso de Plataforma ou Build Backend:** remoção do suporte oficial ao Python `3.10` (`requires-python >= 3.11`) ou adoção obrigatória de metadados PEP 639 (`license = "LicenseRef-Henke-Proprietary-FreeUse"` / `license-files`) exigindo `setuptools >= 77.0`.

---

## 5. Regras para `PATCH` (`5.1.x`) e `MINOR` (`5.x.0`)

- **PATCH (`5.1.1`, `5.1.2`, ...):** correções cirúrgicas de bugs, ajustes de portabilidade Windows/POSIX (`8.3`, encoding UTF-8), refinamentos de regex anti-falso-positivo nos scanners e atualizações de documentação sem novos subcomandos nem mudança de schema.
- **MINOR (`5.2.0`, `5.3.0`, ...):** novas macro-skills, novos portões opcionais ou subcomandos aditivos na CLI, novos campos opcionais retrocompatíveis em `LEDGER.json` / `runs/*.json` e depreciações sinalizadas sem remoção imediata.
