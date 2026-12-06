# COFRE DE DECISÕES ARQUITETURAIS — SUÍTE HENKE

Este documento registra as decisões técnicas fundamentais para impedir que intervenções futuras de agentes desfaçam escolhas aprovadas.

| ID | Data | Contexto / Decisão | Justificativa Técnica | Status |
|---|---|---|---|---|
| ADR-001 | 2026-10-28 | Zero dependências externas pesadas nos scripts de governança (`scripts/`) | `scripts/` deve rodar em qualquer máquina com Python standard library pura (`unittest`, `urllib`, `hashlib`, `json`, `argparse`). | ✅ Ativo |
| ADR-001-E1 | 2026-11-09 | Emenda à ADR-001 ("stdlib pura"): exceção única — `scripts/validate_skills.py` requer PyYAML (`requirements.txt`) | O validador estrito depende de `yaml.SafeLoader` para rejeitar chaves duplicadas e adulterações de frontmatter. A exceção não viola o espírito da ADR-001: o script roda apenas na suíte e em CI (`install_skills.py` o executa na validação, mas **não o copia para os destinos**), portanto nenhum destino instalado passa a exigir dependência pip. ADR-001 permanece ✅ Ativo com esta ressalva registrada. | ✅ Ativo com ressalva |
| ADR-002 | 2026-10-29 | Spec-Hash Binding via `scripts/spec_drift.py` | Garante que nenhuma IA execute código sem Design Spec congelada por hash SHA-256. | ✅ Ativo |
| ADR-003 | 2026-10-29 | Portão de Baseline Físico via `scripts/henke_gate.py` | Impede que stashes, uncommitted changes ou arquivos do usuário sejam tocados sem baseline formal gravado. | ✅ Ativo |
| ADR-004 | 2026-10-30 | Inicialização formal da memória local `.henke/` para Mega-Sprint 360 | O próprio repositório da Suíte Henke deve adotar 100% da sua própria governança (dogfooding rigoroso). | ✅ Ativo |
| ADR-005 | 2026-12-02 | Catálogo canônico de 61; seleção de zero fora do domínio e 1–6 por necessidade, com dependências explícitas e deduplicação | Seis é teto, não meta. Contexto de Skills limitado a 98.304 bytes UTF-8 e envelope a 262.144 bytes; recusar excessos sem truncamento. | Implementação em validação na worktree fix/ui-routing-20261202 |
| ADR-006 | 2026-12-02 | Adaptação mínima de Google Gemini Demolab em ui-antislop, sem criar Skill adicional | Lacuna: composição da abertura por finalidade e continuidade após rolagem. Origem fixada em 6a5e364114af46a31afd64f833a41e3d83271da6, atribuição e licença Apache distribuídas junto. | Integrada na worktree; qualidade de UI gerada não medida |
