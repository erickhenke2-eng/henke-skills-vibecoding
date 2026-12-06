# Design Spec — Governança SemVer 2.0.0, Dívida Técnica Aceita, Manual de Operação e Release Candidate `5.1.0-rc.1` (`5.1.0rc1`)

**Spec-hash binding:** este documento é a spec de referência do `spec_drift.py` e do `contract_closure.py`. Alterá-la após aprovação invalida a aprovação.

## 1. Contexto & Problema

Após a certificação remota `7/7 SUCCESS` da matriz GitHub Actions do PR #14 (`run 47688726289`, `1050/1050` testes aprovados na união `ubuntu-latest` ∪ `windows-latest`) e sua integração integral na `main` (`8f8a35e48dc6bc8047e667aae9e75af8de369ef7`), este lote dedicado na branch `release/5.1.0-rc.1` consolida sobre `origin/main`:
1. Governança normativa SemVer 2.0.0 e Release Candidate `5.1.0-rc.1` (`VERSIONING.md`, `CHANGELOG.md`, `RELEASE_POLICY.md`, `pyproject.toml` com `version = "5.1.0rc1"`).
2. Formalização explícita e transparente da dívida técnica residual aceita para a série `5.1.0` (`docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md` e `ADR-007`/`ADR-008` em `.henke/DECISOES.md`), sem desabilitar portões e sem relaxar `--ceiling 6.0`, `--budget 5.0` ou `--threshold 6.0`.
3. Registro de planejamento arquitetural futuro (zero código) do **Henke Guard** em `ROADMAP.md`.
4. Documentação oficial completa de instalação, atualização, ativação, diagnóstico/higiene e uso cotidiano em Windows PowerShell e Linux/macOS Bash (`README.md` e `docs/USO_OFICIAL_E_OPERACAO.md`).

### 1.1 Fora de Escopo (Proibido Tocar)

- Proibido alterar qualquer módulo Python em `henke/`, `evals/`, `tests/`, workflows `.github/workflows/` ou arquivos `henke-*/SKILL.md`.
- Proibido desabilitar portões mecânicos (`ratchet.py`, `crap_score.py` ou equivalentes) ou alterar seus limiares padrão.
- Proibido executar `git push`, publicar em PyPI, criar GitHub Release ou criar tag estável (`Trava de PUBLISH`).
- Proibido tocar em `E:\Repositorios\ACTIVE\henke-skills`, `henke-skills-pr13-sprint` ou `%APPDATA%\henke` real.

### 1.2 Prioridades de Desempate

1. Honestidade técnica e custódia estrita (zero portão desligado, zero threshold alterado, zero comando inventado) > 2. Rigor SemVer 2.0.0 + PEP 440 e preservação das invariantes do catálogo de 61 skills > 3. Escopo fechado exatamente nos 10 arquivos declarados.

### 1.3 Alvo Objetivo & Critério de Parada

- `spec_drift.py`, `contract_closure.py --require-touched` (10/10 arquivos tocados e 11/11 pontes literais fechadas), `metaconfig_diff.py --spec`, `coverage_ledger.py verify --min-pct 90`, `validate_skills.py`, `hazard_scan.py .` e `assertless_scan.py tests` retornam `exit 0`.
- `tests.test_skill_catalog` e `tests.test_cli_pack` retornam `exit 0`.
- `henke_skills-5.1.0rc1-py3-none-any.whl` e `henke_skills-5.1.0rc1.tar.gz` regenerados, empacotando os novos `.md` em `henke_data/`, arquivados com manifesto SHA-256 em `E:\Repositorios\ACTIVE\henke-skills-fenix-archive\rc\` e validados via `henke doctor --json` em `venv` limpa temporária fora do CWD fonte (`exit 0`).

## 2. Decisões Técnicas & Arquitetura

1. **Classificação SemVer 2.0.0 (`5.1.0` precedida por `5.1.0-rc.1`, PEP 440 `5.1.0rc1`):**
   - Frente à `5.0.0` (`b54bb6d9`), todas as adições na `main` (`8f8a35e4`) são retrocompatíveis e aditivas (`MINOR`): CLI 100% aditiva (`sync-agents`, `ack`, `ledger reset`, `--record-run`, `--allow-proto`, `--state-dir`), Ledger v3 com leitura retroativa de cadeias íntegras v2/v1, sidecars compostos nas 4 famílias com fallback de leitura `5.0.0` no `.henke` padrão, `run_state` `version: 1`, `process_runner.run_process()` preservado, `requires-python >= 3.10` mantido e catálogo expandido de `58 -> 61` macro-skills.
2. **Formalização da Dívida Técnica Residual Sem Contorno de Portões (`Cláusula 2`):**
   - `docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md` e `.henke/DECISOES.md` (`ADR-007`) separam objetivamente (a) o passivo histórico herdado nos scanners AST/léxicos de passe único (`68/74 = 91,89%` arquivos acima do teto `6,0` em `ratchet.py`, `448/996` funções `> 6,0` e `79/996` `CRAP > 30,0` em `crap_score.py`, aceitos sem desligar portões, sem alterar limiares e rejeitando o fatiamento artificial Anti-Goodhart) das (b) mudanças novas da Operação Fênix (`b2f8f649..8f8a35e4`, zero regressões funcionais, melhora global `39,20% -> 38,65%` em funções `> 6` e média `9,24 -> 9,22`, quedas `henke_router 96->63` e `cli_ops 16->5`, guardas *fail-closed* sustentadas por `79,87%` de cobertura, `93/93` canários e `80%–100%` kill rate de mutação).
3. **Planejamento do `Henke Guard` (`Cláusula 7`) e Manual Oficial de Operação (`Cláusula 8`):**
   - `ROADMAP.md` registra o **Henke Guard** como evolução arquitetural futura (serviço *headless* residente, `henke guard enable/disable/status`, adaptadores nativos de harnesses, governança 100% externa aos projetos e *runtime enforcement* determinístico), sem introduzir código.
   - `README.md` e `docs/USO_OFICIAL_E_OPERACAO.md` documentam os comandos reais de Windows PowerShell e Linux/macOS Bash preservando integralmente `## 🧭 O Catálogo das 61 Macro-Skills`.

## 3. Contratos de Tipos, Entrada & Saída

- `pyproject.toml`: `[project].version = "5.1.0rc1"` e `[tool.setuptools.data-files]` empacotando `VERSIONING.md`, `CHANGELOG.md`, `ROADMAP.md` e `RELEASE_POLICY.md` em `henke_data`, `docs/USO_OFICIAL_E_OPERACAO.md` em `henke_data/docs` e `docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md` em `henke_data/docs/audit`.
- Artefatos gerados: `henke_skills-5.1.0rc1-py3-none-any.whl`, `henke_skills-5.1.0rc1.tar.gz` e `rc-5.1.0rc1-manifest.json` (SHA-256).

## 4. Escopo Declarado (Arquivos e Símbolos a Tocar)

- `docs/designs/spec-governanca-semver-5-1-0-rc1.md`
- `VERSIONING.md`
- `CHANGELOG.md`
- `ROADMAP.md`
- `RELEASE_POLICY.md`
- `docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md`
- `.henke/DECISOES.md`
- `docs/USO_OFICIAL_E_OPERACAO.md`
- `README.md`
- `pyproject.toml`

## 5. Pontes de Contrato

- ponte: `pyproject.toml::"5.1.0rc1" -> VERSIONING.md`
- ponte: `pyproject.toml::"VERSIONING.md" -> VERSIONING.md`
- ponte: `pyproject.toml::"CHANGELOG.md" -> CHANGELOG.md`
- ponte: `pyproject.toml::"ROADMAP.md" -> ROADMAP.md`
- ponte: `pyproject.toml::"RELEASE_POLICY.md" -> RELEASE_POLICY.md`
- ponte: `pyproject.toml::"docs/USO_OFICIAL_E_OPERACAO.md" -> docs/USO_OFICIAL_E_OPERACAO.md`
- ponte: `README.md::"docs/USO_OFICIAL_E_OPERACAO.md" -> docs/USO_OFICIAL_E_OPERACAO.md`
- ponte: `pyproject.toml::"docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md" -> docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md`
- ponte: `.henke/DECISOES.md::"docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md" -> docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md`
- ponte: `RELEASE_POLICY.md::"docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md" -> docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md`
- ponte: `CHANGELOG.md::"Henke Guard" -> ROADMAP.md`

## 6. Casos de Borda & Matriz Pre-Mortem de 40 Anos (Estadista)

1. **Queda de Energia / Crash Parcial** (`[MECÂNICO]`): artefatos `wheel` e `sdist` são verificados por hash SHA-256 em `rc-5.1.0rc1-manifest.json` e testados por instalação real em `venv` isolada fora do CWD fonte antes de qualquer promoção.
2. **Escala 100x / Efeito Tornado** (`[PROSA]`): lote puramente documental e de metadados de empacotamento, sem impacto em hot paths de runtime; validação enxuta conforme Cláusula 12.
3. **Direção de Dependência (3 Gavetas)** (`[MECÂNICO: fence_check.py]`): nenhum módulo Python em `henke/`, `evals/` ou `tests/` é alterado; `Tarjan SCC = 0` e cercas permanecem idênticos a `8f8a35e4`.
4. **Evolução & Migração de Estado** (`[MECÂNICO]`): `VERSIONING.md` codifica a matriz de compatibilidade retroativa `5.0 -> 5.1` e os gatilhos objetivos para `6.0.0`, enquanto `ROADMAP.md` isola o **Henke Guard** e `5.2.0` sem misturar escopos.
5. **Fronteira de Falsificabilidade** (`[MECÂNICO: canários bilaterais]`): `contract_closure.py --require-touched` reprova qualquer omissão nos 10 arquivos ou nas 11 pontes literais, `test_skill_catalog.py` barra qualquer corrupção do catálogo das 61 skills no `README.md`, e `henke doctor --json` em `venv` limpa valida o wheel empacotado.

## 7. Ledger Esperado de Comandos

- `python -B henke/spec_drift.py --repo . --spec docs/designs/spec-governanca-semver-5-1-0-rc1.md --against 8f8a35e48dc6bc8047e667aae9e75af8de369ef7`
- `python -B henke/metricas/contract_closure.py --repo . --spec docs/designs/spec-governanca-semver-5-1-0-rc1.md --against 8f8a35e48dc6bc8047e667aae9e75af8de369ef7 --require-touched`
- `python -B henke/metricas/metaconfig_diff.py --repo . --against 8f8a35e48dc6bc8047e667aae9e75af8de369ef7 --spec docs/designs/spec-governanca-semver-5-1-0-rc1.md`
- `python -B henke/metricas/coverage_ledger.py verify docs/audit/coverage_ledger.json --root . --min-pct 90`
- `python -B henke/validate_skills.py`
- `python -B henke/metricas/hazard_scan.py .`
- `python -B henke/metricas/assertless_scan.py tests`
- `python -B -m unittest tests.test_skill_catalog tests.test_cli_pack -v`

## 8. O que NÃO será verificado

- Publicação remota em PyPI / TestPyPI, criação de GitHub Release ou `git push` direto pelo worker (o push e a abertura dos PRs são centralizados pelo coordenador sob a Trava de PUBLISH).
- Reexecução integral da suíte de `1050` testes sobre o código Python inalterado (já certificada em `8f8a35e4` / `run 47688726289` `7/7 SUCCESS`, conforme Cláusula 12).
