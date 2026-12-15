# Guia Oficial de Instalação, Atualização e Operação (`docs/USO_OFICIAL_E_OPERACAO.md`)

Este guia (`docs/USO_OFICIAL_E_OPERACAO.md`) documenta os procedimentos oficiais da **Suíte Henke** (`5.1.0-rc.2` + hotfixes na `main`) para **Windows (PowerShell — plataforma homologada Windows-first)** e **Linux / macOS (Bash — experimental)**, cobrindo instalação, atualização, ativação em repositórios Git, `.henke/scan-excludes`, diagnóstico/higiene de custódia (incluindo `migrate-v2` / `rollback-v2`) e utilização cotidiana nos três modos da máquina de estados (`ANALISAR`, `PLANEJAR` e `EXECUTAR`).

---

## 1. Instalação Oficial (CLI Global `henke` + 61 Macro-Skills)

A instalação completa possui duas frentes complementares:
1. **CLI `henke` no `PATH`** via pacote Python (`pipx` ou `pip`), expondo o entrypoint `[project.scripts] henke = "henke.henke_cli:main"`.
2. **Publicação atômica das 61 Macro-Skills + portões + wrappers** nos quatro diretórios canônicos de agentes (`~/.gemini/config/skills`, `~/.claude/skills`, `~/.agents/skills` e `~/.gemini/skills`) via `install.ps1`, `install.sh` ou `python -m henke.install_skills`.

> **Nota de nomenclatura:** a publicação das skills nos diretórios de agentes do usuário é feita por `install.ps1` / `install.sh` / `python -m henke.install_skills` (enquanto `henke install-hook` instala o hook Git `pre-commit` dentro de um repositório específico).

### 1.1 Windows (PowerShell 5.1+)

```powershell
# 1. Clonar o repositório oficial
git clone https://github.com/erickhenke2-eng/henke-skills-vibecoding.git
Set-Location .\henke-skills-vibecoding

# 2. Instalar a CLI global 'henke' (recomendado via pipx ou em venv dedicada via pip)
pipx install .
# Alternativa com pip:
python -m pip install .

# 3. Validar previamente (dry-run) e publicar as 61 skills nos 4 diretórios de agentes
powershell -ExecutionPolicy Bypass -File .\install.ps1 -DryRun
powershell -ExecutionPolicy Bypass -File .\install.ps1

# Alternativa equivalente a partir de qualquer ambiente com o pacote wheel instalado:
python -B -m henke.install_skills --dry-run
python -B -m henke.install_skills

# 4. Verificar integridade da instalação
henke doctor --json
```

### 1.2 Linux / macOS (Bash)

```bash
# 1. Clonar o repositório oficial
git clone https://github.com/erickhenke2-eng/henke-skills-vibecoding.git
cd henke-skills-vibecoding

# 2. Instalar a CLI global 'henke' (via pipx ou venv com pip)
pipx install .
# Alternativa com pip:
python3 -m pip install .

# 3. Validar previamente (dry-run) e publicar as 61 skills nos 4 diretórios de agentes
chmod +x install.sh
./install.sh --dry-run
./install.sh

# Alternativa equivalente a partir do pacote wheel instalado:
python3 -B -m henke.install_skills --dry-run
python3 -B -m henke.install_skills

# 4. Verificar integridade da instalação
henke doctor --json
```

> **Isolamento de destino opcional:** tanto `install.ps1 -UserRoot "<dir>"` quanto `./install.sh --user-root "<dir>"` e `python -m henke.install_skills --user-root "<dir>"` aceitam raiz de usuário customizada (útil para sandboxes, containers e testes de homologação sem tocar no `$HOME` / `%USERPROFILE%` real).

---

## 2. Atualização Segura da Suíte e dos Projetos

O instalador mantém `.henke-manifest.json` (v2 com hashes `SHA-256` dos bytes instalados) sob lock exclusivo `.henke-install.lock`: arquivos obsoletos de versões anteriores só são removidos se o hash coincidir com o manifesto original (modificações locais do usuário nunca são apagadas silenciosamente).

### 2.1 Windows (PowerShell)

```powershell
# 1. Atualizar checkout e pacote Python
Set-Location E:\caminho\henke-skills-vibecoding
git pull --ff-only
pipx install --force .
# Ou, se instalado via pip:
python -m pip install --upgrade .

# 2. Republicar atomicamente as 61 skills e portões nos 4 destinos de agentes
powershell -ExecutionPolicy Bypass -File .\install.ps1
# Ou direto pelo módulo instalado:
python -B -m henke.install_skills

# 3. Atualizar os 7 entrypoints obrigatórios nos projetos consumidores
henke sync-agents --repo "E:\caminho\meu-projeto"
henke sync-agents --repo "E:\caminho\meu-projeto" --check
```

### 2.2 Linux / macOS (Bash)

```bash
# 1. Atualizar checkout e pacote Python
cd /caminho/henke-skills-vibecoding
git pull --ff-only
pipx install --force .
# Ou, se instalado via pip:
python3 -m pip install --upgrade .

# 2. Republicar atomicamente as 61 skills e portões
./install.sh
# Ou direto pelo módulo instalado:
python3 -B -m henke.install_skills

# 3. Atualizar os 7 entrypoints obrigatórios nos projetos consumidores
henke sync-agents --repo "/caminho/meu-projeto"
henke sync-agents --repo "/caminho/meu-projeto" --check
```

---

## 3. Ativação da Governança em um Repositório Consumidor

Para blindar um projeto existente sem poluir `.gitignore` compartilhado:

1. **`henke init --repo "<projeto>"`**: cria `.henke/runs/`, `.henke/POLICY.json` (`"enforce_bootstrap": true`), copia `docs/designs/TEMPLATE.md`, registra exclusões locais em `.git/info/exclude` (`.henke/gate-baseline.json` e `.henke/session_ack.json`), sincroniza os 7 entrypoints de agentes (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.github/copilot-instructions.md`, `.cursor/rules/henke-protocolo.mdc`, `.windsurfrules` e `.kiro/steering/henke-protocolo.md`) e grava o baseline Git inicial.
2. **`henke setup "<projeto>"`**: detecta a stack do repositório em `.henke/PROJECT.json` e cria stubs idempotentes (`.henke/DIARIO.md`, `.henke/DECISOES.md`, `.henke/CONFIG.json`) **sem sobrescrever** arquivos já existentes.
3. **`henke install-hook --repo "<projeto>" [--force] [--refresh-baseline]`**: instala o hook `pre-commit` nativo (fazendo backup `.legacy` se já houver hook prévio, salvo `--force`), que impõe `henke check --staged --no-cache --full` em todo commit. Com `--refresh-baseline`, atualiza de forma fail-closed os hashes de hooks e `git config` apenas sobre uma `.henke/gate-baseline.json` já autenticada pelo `.tip` externo.
4. **`.henke/scan-excludes` (opcional, recomendado em monorepos):** liste um caminho relativo por linha para podar diretórios pesados próprios do projeto (ex.: `vendor/`, `assets/`, `data/`, `research/`) em `gate_cache`, `run init`, `repo_signals`/`polyglot` e `hazard_scan`, mantendo ativa a proteção contra `.env*` e metaconfigs.

### Windows (PowerShell)

```powershell
$proj = "E:\Projetos\meu-app"
henke init --repo $proj
henke setup $proj
henke sync-agents --repo $proj --check
henke install-hook --repo $proj
```

### Linux / macOS (Bash)

```bash
PROJ="/home/dev/meu-app"
henke init --repo "$PROJ"
henke setup "$PROJ"
henke sync-agents --repo "$PROJ" --check
henke install-hook --repo "$PROJ"
```

---

## 4. Diagnóstico, Custódia e Higiene Operacional

| Operação | Comando Oficial (PowerShell / Bash) | Efeito e Garantias |
|---|---|---|
| **Versão da CLI / espelhos** | `henke --version` (ou `-V`) | Exibe a versão instalada (`henke 5.1.0rc2`), funcionando inclusive em espelhos isolados sob `-I -S` via `__version__` embutida. |
| **Diagnóstico completo** | `henke doctor --repo "<projeto>" --json` | Verifica Python `>= 3.10`, Git, integridade dos 17 portões, inventário exato das 61 skills (`status: "ok"`), stacks detectadas e inicialização `.henke/`. |
| **Estado real das runs** | `henke status --repo "<projeto>" --json` | Lista `.henke/runs/*.json` recalculando o `outcome` **derivado mecanicamente** (`verified`, `failed`, `blocked`), ignorando qualquer auto-atestado manual adulterado. |
| **Faxina segura (dry-run)** | `henke clean --repo "<projeto>"` | Lista artefatos temporários elegíveis na allowlist sem alterar nada; use `--execute` para mover à quarentena reversível, `--restore <batch_id>` para restaurar ou `--purge-expired --confirm-batch <batch_id>` para purgar. |
| **GC de sessões e efêmeros** | `henke session gc --workspace "<projeto>"` | Reapa exclusivamente sentinels de sessão expirados (`> 1h` sem heartbeat) e workspaces efêmeros vencidos do repositório; nunca toca em sessões vivas nem encerra processos por PID. |
| **Cópia congelada p/ auditoria** | `henke audit-copy --repo "<projeto>" --out "<dir_novo_externo>"` | Materializa cópia isolada fora do repositório com manifesto criptográfico `tree_sha256` (PROTOCOLO §2/§6), recusando reparse points, symlinks e destinos internos ao repo. |
| **Reinício auditado do Ledger** | `henke ledger reset --repo "<projeto>" --reason "<motivo>"` | Reinicializa `LEDGER.json`, `exec_log.jsonl` e todas as variantes de sidecars `exec-tips` (v2/v3) do repo alvo (preservando âncoras de outros repositórios), registrando `previous_tip` e justificativa (`>= 5` caracteres) em `events.jsonl` (bloqueado em `ANALISAR` sobre o próprio repo). |
| **Migração HMAC v2 -> v3** | `henke ledger migrate-v2 --repo "<projeto>" --reason "<motivo>"` | Sela prefixo histórico `pipe_v2` byte-a-byte em `_config_dir()/ledger-v2-seals/` + chave em `secret_dir(repo)` (com reversão via `rollback-v2`). Sem âncora `exec-tips`, `--allow-unanchored` exige `--human-approved --approver <id> --reason <>=10 chars> --yes` e mantém `certified=false` (`[UNVERIFIED]`) permanentemente no `audit_ledger`. |
| **Pré-commit `--staged` escopado** | `henke check --repo "<projeto>" --staged --no-cache --full` | Escaneia apenas arquivos modificados/adicionados do índice staged enquanto verifica `.env`/secrets em 100% do índice (`staged_integrity`) e bloqueia novos achados, duplicações ou agravamentos contra `HEAD`. |

Ciclo completo de sentinels de sessão (opcional para harnesses multi-agente):

```bash
SID=$(henke session start --agent codex --workspace "<projeto>" --run-id run-001)
henke session heartbeat "$SID" --workspace "<projeto>"
henke session end "$SID" --workspace "<projeto>"
henke session gc --workspace "<projeto>"
```

---

## 5. Utilização Cotidiana nos 3 Modos (`ANALISAR`, `PLANEJAR`, `EXECUTAR`)

Toda interação começa classificando o pedido com `henke route` e registrando o recibo físico de leitura dos documentos constitucionais (`PROTOCOLO.md`, `.henke/MAPA.md`, `.henke/DECISOES.md`) via `henke ack`.

### 5.1 Modo `ANALISAR` — Investigação, Auditoria e Banca (Escrita-Zero no Repo Auditado)

Em `ANALISAR`, é **proibido** gravar qualquer byte dentro do repositório inspecionado (`henke exec --mode ANALISAR` bloqueia com `exit 2` qualquer caminho interno ao repo). Todo estado e evidência vão para um `HENKE_STATE_DIR` externo:

**Windows (PowerShell):**

```powershell
$proj = "E:\Projetos\meu-app"
$extState = "E:\Temp\henke-audit-state"
New-Item -ItemType Directory -Force -Path $extState | Out-Null

$env:HENKE_MODE = "ANALISAR"
$env:HENKE_STATE_DIR = $extState
$env:PYTHONDONTWRITEBYTECODE = "1"

# 1. Roteamento (sem gravar no repo)
henke route "audita a segurança e cobertura de testes" --repo $proj --json

# 2. Execução auditada gravando LEDGER.json e exec_log.jsonl fora do repo
henke exec --mode ANALISAR --repo $proj -- python -B -m unittest discover -s tests -v

# 3. Bateria de portões em estado externo
henke check --repo $proj --state-dir $extState --no-cache

# 4. Auditoria criptográfica da cadeia externa (LEDGER.json <-> exec_log.jsonl <-> exec-tips)
henke gate ledger --ledger "$extState\LEDGER.json" --exec-log "$extState\exec_log.jsonl" --state-dir $extState --repo $proj --require-exec-log
# Equivalente direto via Python:
python -B -m henke.audit_ledger --ledger "$extState\LEDGER.json" --exec-log "$extState\exec_log.jsonl" --state-dir $extState --repo $proj --require-exec-log
```

**Linux / macOS (Bash):**

```bash
PROJ="/home/dev/meu-app"
EXT_STATE="/tmp/henke-audit-state"
mkdir -p "$EXT_STATE"

export HENKE_MODE="ANALISAR"
export HENKE_STATE_DIR="$EXT_STATE"
export PYTHONDONTWRITEBYTECODE="1"

henke route "audita a segurança e cobertura de testes" --repo "$PROJ" --json
henke exec --mode ANALISAR --repo "$PROJ" -- python3 -B -m unittest discover -s tests -v
henke check --repo "$PROJ" --state-dir "$EXT_STATE" --no-cache
henke gate ledger --ledger "$EXT_STATE/LEDGER.json" --exec-log "$EXT_STATE/exec_log.jsonl" --state-dir "$EXT_STATE" --repo "$PROJ" --require-exec-log
```

---

### 5.2 Modo `PLANEJAR` — Arquitetura e Congelamento de Design Spec

Em `PLANEJAR`, escritas são restritas a `docs/designs/` e `.henke/` (nenhum arquivo de código-fonte é tocado):

```bash
# 1. Classificar o pedido e registrar handshake em PLANEJAR
henke route "planeja a especificação do módulo de pagamentos" --repo "<projeto>" --json
henke ack --repo "<projeto>" --agent arquiteto --mode PLANEJAR

# 2. Redigir docs/designs/<feature>.md a partir de docs/designs/TEMPLATE.md
#    preenchendo "## 4. Escopo Declarado" (sem wildcards) e "## 5. Pontes de Contrato"

# 3. Validar fronteiras arquiteturais da proposta
henke gate fence --repo "<projeto>"
```

---

### 5.3 Modo `EXECUTAR` — Implementação Cirúrgica, Prova Física e Fechamento de Run

Em `EXECUTAR`, apenas os arquivos listados em `## 4. Escopo Declarado` da spec aprovada podem ser editados, toda execução de testes passa por `henke exec` e o fechamento da run é derivado mecanicamente por `henke run verify`.

**Windows (PowerShell):**

```powershell
$proj = "E:\Projetos\meu-app"
$spec = "docs/designs/minha-feature.md"
$runId = "feat-20261206-01"

Remove-Item Env:HENKE_MODE -ErrorAction SilentlyContinue
Remove-Item Env:HENKE_STATE_DIR -ErrorAction SilentlyContinue

# 1. Roteamento, recibo de leitura em EXECUTAR e inicialização da run ancorada na spec
henke route "implementa minha-feature conforme a spec" --repo $proj --json
henke ack --repo $proj --agent construtor --mode EXECUTAR
henke run init --repo $proj --run-id $runId --mode EXECUTAR --archetype CARPINTEIRO --spec $spec

# 2. [Editar estritamente os arquivos declarados em ## 4. Escopo Declarado]
#    Se surgir necessidade justificada de tocar mais 1 arquivo:
#    henke scope amend "$proj\.henke\runs\$runId.json" caminho/novo.py --reason "ajuste de contrato X"

# 3. Executar a suíte real de testes gravando stdout_sha256 e contagem auditada
#    (suporta unittest, pytest, node --test, jest, vitest, mocha, cargo test, go test)
henke exec --repo $proj -- python -B -m unittest discover -s tests -v

# 4. Rodar todos os portões obrigatórios gravando tríade física confinada na run
henke check --repo $proj --spec $spec --record-run $runId --no-cache --full

# 5. Verificar outcome derivado da run e gerar relatórios rastreáveis (Markdown + HTML)
henke run verify "$proj\.henke\runs\$runId.json" --json
henke report $runId --repo $proj
henke report-html --repo $proj --out "$proj\.henke\report.html"
```

**Linux / macOS (Bash):**

```bash
PROJ="/home/dev/meu-app"
SPEC="docs/designs/minha-feature.md"
RUN_ID="feat-20261206-01"

unset HENKE_MODE HENKE_STATE_DIR

henke route "implementa minha-feature conforme a spec" --repo "$PROJ" --json
henke ack --repo "$PROJ" --agent construtor --mode EXECUTAR
henke run init --repo "$PROJ" --run-id "$RUN_ID" --mode EXECUTAR --archetype CARPINTEIRO --spec "$SPEC"

# [Editar estritamente os arquivos declarados na spec]

henke exec --repo "$PROJ" -- python3 -B -m unittest discover -s tests -v
henke check --repo "$PROJ" --spec "$SPEC" --record-run "$RUN_ID" --no-cache --full
henke run verify "$PROJ/.henke/runs/$RUN_ID.json" --json
henke report "$RUN_ID" --repo "$PROJ"
henke report-html --repo "$PROJ" --out "$PROJ/.henke/report.html"
```

#### Operações Complementares de Aprovação Humana e Revisão Goldfish

```bash
# Aprovação humana explícita quando a run exigir autorização (PUBLISH / metaconfig)
henke approve "<projeto>/.henke/runs/<run_id>.json" --approver erick --yes

# Geração de envelope limpo (spec + diff, sem transcript da sessão) para revisor Goldfish independente
henke goldfish --repo "<projeto>" --spec "docs/designs/minha-feature.md" --run "<run_id>" --driver "<comando_revisor_isolado>"
```
