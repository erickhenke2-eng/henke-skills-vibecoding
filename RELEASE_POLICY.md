# Política de Release e Publicação (`RELEASE_POLICY.md`)

Este documento (`RELEASE_POLICY.md`) estabelece os portões obrigatórios, critérios de promoção, governança de dívida técnica, garantias de custódia e procedimentos de contingência para qualquer candidato a lançamento (como `5.1.0-rc.1` / PEP 440 `5.1.0rc1`) e versão estável (GA) da **Suíte Henke**.

---

## 1. Fluxo Obrigatório em Dois Estágios (`RC -> GA`)

Nenhuma versão `MINOR` ou `MAJOR` da Suíte Henke pode ser marcada diretamente como estável sem passar por pelo menos uma **Release Candidate (`X.Y.Z-rc.N` / PEP 440 `X.Y.ZrcN`)** que cumpra integralmente as cinco etapas abaixo:

1. **Congelamento de Código e Escopo:**
   - Branch dedicada `release/X.Y.Z-rc.N` criada a partir de um commit certificado na `main`, com árvore Git 100% limpa (`git status --porcelain=v1` vazio, `0` arquivos `.pyc` e `0` diretórios `__pycache__`).
   - `VERSIONING.md`, `CHANGELOG.md` e `docs/USO_OFICIAL_E_OPERACAO.md` sincronizados e verificáveis contra a última versão estável.
2. **Bateria Determinística de Portões Locais (`exit 0` obrigatório):**
   - `spec_drift.py`, `contract_closure.py --require-touched`, `metaconfig_diff.py --spec`, `fence_check.py`, `coverage_ledger.py verify --min-pct 90`, `validate_skills.py`, `hazard_scan.py .` e `assertless_scan.py tests`.
   - `mutant_hunt.py` com `kill_rate >= 80%` nos módulos Python alterados e `evals/coverage_ci.py` com cobertura global `>= 60%` e pisos `>= 85%` nos módulos críticos de segurança/custódia.
3. **Matriz Multi-SO e Multi-Python no CI:**
   - Execução verde (`conclusion == "success"`) em todas as células suportadas (`ubuntu-latest` e `windows-latest` × Python `3.10`, `3.11` e `3.12`, incluindo `%TEMP%` em alias curto Win32 `8.3` no Windows, `install.ps1 -DryRun`, `install.sh --dry-run` e testes POSIX no Linux) + job `packaging`.
4. **Empacotamento Limpo e Dogfooding Fora do CWD Fonte:**
   - Construção reprodutível de `bdist_wheel` (`.whl`) e `sdist` (`.tar.gz`), registro de hashes em manifesto `SHA-256` e validação física em `venv` limpa temporária a partir de diretório neutro fora do repositório (`henke doctor --json` reportando `status == "ok"` e `skills_count == 61`, sem tocar `%APPDATA%\henke` do host).
5. **Auditoria Independente (Regra dos Dois Agentes) + Portão Humano (`Trava de PUBLISH`):**
   - Parecer independente (`Goldfish`) emitido em contexto limpo sobre os artefatos congelados.
   - **Autorização humana prévia e explícita** antes de qualquer `git push`, criação de tag remota (`vX.Y.Z-rc.N` / `vX.Y.Z`), abertura/merge de PR em `main`, criação de GitHub Release ou upload em índice de pacotes (`AGENTS.md` §2).

---

## 2. Governança de Dívida Técnica Residual (Proibição de Desligar Portões ou Relaxar Limiares)

Quando um repositório possuir passivo estrutural histórico herdado (como complexidade McCabe intrínseca em analisadores estáticos de passe único medida por `ratchet.py` e `crap_score.py`), a política de release proíbe terminantemente qualquer contorno silencioso:

1. **Proibido desabilitar portões ou afrouxar limiares:** `ratchet.py` (`--ceiling 6.0`, `--budget 5.0`) e `crap_score.py` (`--threshold 6.0` / `30.0`) nunca podem ser removidos, comentados nem ter seus parâmetros padrão relaxados para fabricar aprovação artificial.
2. **Proibido fatiamento mecânico artificial (Anti-Goodhart):** é vedado picotar funções coesas em dezenas de micro-wrappers acoplados apenas para baixar contadores sintáticos sem ganho real de modularidade (`ADR-007` em `.henke/DECISOES.md`).
3. **Registro transparente e segregado obrigatório:** toda dívida técnica residual aceita para uma release deve ser documentada explicitamente (para a série `5.1.0`, em `docs/audit/DIVIDA_TECNICA_ACEITA_5_1_0.md` e `.henke/DECISOES.md`), separando com métricas auditáveis o **passivo histórico herdado** das **mudanças novas da release** (que devem comprovar zero regressões funcionais, cobertura física `>= 60%`/`85%`, canários `100%` verdes e *kill rate* de mutação `>= 80%`).

---

## 3. Critérios de Promoção `RC -> GA` (Ex.: `5.1.0-rc.1` -> `5.1.0`)

- Se **nenhum** defeito funcional ou de segurança for encontrado durante a validação da `X.Y.Z-rc.N`, a promoção para `X.Y.Z` GA altera exclusivamente a string de versão (`5.1.0rc1` -> `5.1.0` em `pyproject.toml`) e o cabeçalho da seção correspondente em `CHANGELOG.md`, regerando `wheel` + `sdist` + manifesto `SHA-256`.
- Se **qualquer** correção de código for necessária após `rc.1`, é proibido reescrever ou mover `rc.1`: emite-se `X.Y.Z-rc.2` (`rc2`) passando novamente pelo ciclo completo da Seção 1.

---

## 4. Higiene de Artefatos e Custódia

- Pacotes `.whl` e `.tar.gz` jamais devem conter `.henke/runs/`, `.henke/LEDGER.json`, `exec_log.jsonl`, `__pycache__/`, `*.pyc`, `.env*` ou chaves/segredos locais.
- Todo manifesto de release deve registrar para cada artefato distribuído: nome exato do arquivo, tamanho em bytes, hash `SHA-256` em hexadecimal minúsculo, commit `HEAD` de origem e versão exata do Python usada na construção.

---

## 5. Resposta a Incidentes, Rollback e Hotfix (`5.1.x`)

1. **Pré-GA (durante RC):** em caso de regressão detectada numa RC, a RC é declarada superada em `CHANGELOG.md` e substituída por `rc.(N+1)` — nunca por force-push ou deleção silenciosa de histórico auditado.
2. **Pós-GA:** tags estáveis publicadas são imutáveis. Regressões críticas recebem release `PATCH` imediata (`5.1.1`) em branch de hotfix com teste bilateral de não-regressão e parecer independente antes da publicação autorizada pelo proprietário.
