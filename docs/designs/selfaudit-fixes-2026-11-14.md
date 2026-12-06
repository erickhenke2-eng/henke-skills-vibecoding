# Correções da Autoauditoria 2026-11-13 (F-01..F-09 + V-02)

## 1. Contexto

A autoauditoria de 2026-11-13 (`%TEMP%/henke-selfaudit-20261113-215048/RELATORIO_AUTOAUDITORIA_HENKE.md`)
confirmou 9 achados com `file:line`. Esta spec declara o escopo cirúrgico de correção.

## 2. Decisões

- `review_status` dividido em dois eixos: `human_approval` (`pending|approved|not_required`)
  e `review_status` (somente vocabulário Goldfish). `goldfish_certified` é mintado por
  `record_gate` ao receber portão físico `goldfish_review` com exit 0.
- Âncoras locais tornam-se portáteis: sidecar/tip de outro caminho é adotado quando o
  conteúdo ancora o objeto local (fields idênticos / tail-hash idêntico).
- `exec_log` passa a gravar `args`/`cwd`/`shell`/`executavel_resolvido`/`snapshot`
  sem alterar a fórmula da cadeia (compatível com `verify_log_chain`).
- `henke exec --mode ANALISAR` (ou `HENKE_MODE=ANALISAR`) exige evidência fora do repo
  (`HENKE_STATE_DIR` absoluto fora da árvore); `henke audit-copy --out <dir>` materializa
  a cópia isolada de `PROTOCOLO.md:33`.
- `sanitized_child_env` reseta ComSpec/PATHEXT/PSModulePath para defaults de sistema
  em vez de removê-los (corrige F-09 sem reabrir envenenamento).
- Versão única: todo rótulo de versão corrente vira `5.0` (docs históricos de waves
  anteriores permanecem como registro).

## 3. Contratos

- `verify_log_chain`/`verify` continuam aceitando registros legados (pipe v1/v2/json).
- Runs antigas com `review_status` no vocabulário de aprovação continuam válidas
  (fallback de leitura legado).

## 4. Escopo Declarado — arquivos a tocar

- `AGENTS.md`
- `PROTOCOLO.md`
- `README.md`
- `.github/workflows/ci.yml`
- `henke-skills/SKILL.md`
- `henke-prepara/SKILL.md`
- `docs/BRIDGES.md`
- `docs/designs/selfaudit-fixes-2026-11-14.md`
- `.henke/CONFIG.json`
- `.henke/DIARIO.md`
- `.henke/MAPA.md`
- `.workbuddy-ai/`
- `pyproject.toml`
- `install.ps1`
- `install.sh`
- `bin/henke`
- `bin/henke.cmd`
- `henke/cli_exec.py`
- `henke/henke_cli.py`
- `henke/cli_pipeline.py`
- `henke/cli_ops.py`
- `henke/rs_mutations.py`
- `henke/rs_verify.py`
- `henke/rs_custody.py`
- `henke/rs_git.py`
- `henke/rs_io.py`
- `henke/auto_kernel.py`
- `henke/auto_custody.py`
- `henke/event_store.py`
- `henke/audit_ledger.py`
- `henke/state_paths.py`
- `henke/henke_report.py`
- `henke/cli_runs.py`
- `henke/mission_classifier.py`
- `henke/report_generator.py`
- `henke/validate_skills.py`
- `henke/spec_drift.py`
- `henke/gate_cache.py`
- `henke/metricas/mutant_hunt.py`
- `henke/metricas/contract_closure.py`
- `henke/metricas/a11y_scan.py`
- `henke/install_hook.py`
- `henke/henke_router.py`
- `henke/henke_gates.py`
- `henke/henke_gate.py`
- `henke/henke_auto.py`
- `henke/run_state.py`
- `tests/test_auto.py`
- `tests/test_cli_pack.py`
- `tests/test_install.py`
- `tests/test_install_hook.py`

## 5. Casos de borda

- Cópia isolada: `verify`/`load_anchor_sidecar` adotam âncora somente quando o
  conteúdo confere (fields do sidecar = campos da run; tip = tail-hash do log).
- `record_gate` com `goldfish_review` manual/sem evidência NÃO minta `goldfish_certified`.
- `HENKE_STATE_DIR` relativo continua erro (`state_paths.py` já trata).

## 6. Ledger esperado

- `python -m pytest tests/test_auto.py tests/test_cli_pack.py tests/test_event_store.py tests/test_adversarial_round5.py -q`
- `python evals/canaries_metricas.py` → 85/85
- `python henke/metricas/hazard_scan.py .` → 0 achados
- `python henke/metricas/assertless_scan.py tests evals` → 0 achados
- `python henke/spec_drift.py --repo . --spec docs/designs/selfaudit-fixes-2026-11-14.md` → 0
