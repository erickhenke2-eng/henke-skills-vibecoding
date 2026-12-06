# Demolab: comparação e corte de escopo

Consulta: 2026-12-02. Origem primária: [Google Gemini Frontend Design](https://github.com/google-gemini/demolab/blob/6a5e364114af46a31afd64f833a41e3d83271da6/skills/gemini-frontend-design/SKILL.md).
Commit consultado: `6a5e364114af46a31afd64f833a41e3d83271da6`.
Licença declarada no frontmatter e no [LICENSE raiz](https://github.com/google-gemini/demolab/blob/6a5e364114af46a31afd64f833a41e3d83271da6/LICENSE): Apache-2.0.
O diretório raiz consultado não contém NOTICE separado. Nenhum script upstream foi executado.

| Capacidade | Henke existente | Decisão |
|---|---|---|
| Tokens, cores e tipografia | ui-paleta, ui-tipografia | Reutilizar; nenhuma importação |
| Anti-template e conteúdo específico | ui-antislop | Reutilizar; nenhuma nova Skill |
| Motion reduzido e gestos | ui-desktop, ui-feedback | Reutilizar; nenhuma importação |
| Verificação visual e overflow | ui-auditoria, ui-responsivo, ui-estresse | Reutilizar |
| Abertura por finalidade e continuidade após rolagem | Não era uma etapa explícita da ui-antislop | Adaptar um parágrafo em ui-antislop |

A contribuição distinta é decidir a abertura pelo uso e conferir a continuidade visual após
a primeira rolagem. Isso cobre a lacuna de construção de landing sem impor apresentação
comercial a ferramentas. A adaptação está identificada na Skill, com atribuição, commit,
data de mudança e Apache integral em LICENSE.demolab/NOTICE.demolab; pyproject inclui ambos.

Descartado: importar a Skill inteira, limite universal de três tamanhos tipográficos, proibição
universal de composição em duas colunas, ferramentas de geração de imagem específicas e regras
absolutas sobre cor/hero. São duplicação ou preferências que podem conflitar com marca, conteúdo,
arquitetura e pedido explícito. Não houve prova de ganho que justificasse essas restrições.

A defesa contra clonagem permanece fora da implementação: segredos no servidor, assinatura,
licenciamento e detecção de adulteração são recomendações legítimas. Nenhum anti-REA foi integrado.
Esta comparação não prova qualidade de uma UI gerada nem testa serviços de imagem.
