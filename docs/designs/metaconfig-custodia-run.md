# Metaconfiguração — spec e custódia da run

## 1. Problema

O executor automático chama `metaconfig_diff` sem a spec vinculada à run;
uma metaconfiguração declarada é recusada. O portão também classifica todo
arquivo protegido ignorado como adição, inclusive quando já existia sem
alteração no início da run. Ambos os casos foram reproduzidos no Windows.

## 2. Contrato proposto

- O executor passa a spec e sua âncora de conteúdo ao portão. A spec só pode
  autorizar caminhos se seu hash corresponder ao valor ancorado; ausência ou
  divergência de âncora não pode conceder autorização.
- Com identidade de run explícita, o portão consulta o sidecar local vinculado
  ao repositório e ao HEAD inicial. Um arquivo protegido ignorado existente no
  início só deixa de ser uma adição se for arquivo regular e seu tamanho e
  SHA-256 coincidirem com o snapshot ancorado. Arquivos novos, modificados,
  ilegíveis, links, âncora ausente ou inconsistente não recebem essa exceção.
- Chamadas independentes sem run mantêm o comportamento conservador atual.
  A superfície staged continua sendo verificada separadamente.
- A spec do roteador e seu diff existentes são preservados; esta spec não
  certifica o trabalho anterior nem altera suas âncoras.

## 3. Casos de prova

Testar spec autorizada e adulterada, arquivo ignorado idêntico, modificado,
novo, removido ou substituído por link, ausência de âncora, run de outro repo,
HEAD divergente e alterações staged. Testar a chamada pelo executor real e o
comando isolado. Um resultado sem evidência não é verde.

## 4. Escopo Declarado

- `docs/designs/metaconfig-custodia-run.md`
- `docs/designs/wave9-planner-no-skill-gates.md`
- `henke/henke_router.py`
- `tests/test_router_corpus.py`
- `henke/henke_gates.py`
- `henke/metricas/metaconfig_diff.py`
- `tests/test_wave9_core.py`

## 5. Pontes de Contrato

- ponte: `henke/henke_router.py::route_request -> tests/test_router_corpus.py`
- ponte: `henke/henke_gates.py::run_gates -> tests/test_wave9_core.py`
- ponte: `henke/metricas/metaconfig_diff.py::check_metaconfig -> tests/test_wave9_core.py`

## 6. Limites

Não alterar o ledger existente, a matriz de portões ou o mecanismo de âncoras.
Não usar baseline sem hash de conteúdo para autorizar um arquivo. Falhas de
custódia permanecem visíveis. A validação deste ciclo ocorre somente no Windows.

## 7. Evidência esperada

Registrar os testes de regressão, spec drift, fechamento de contrato, portões
aplicáveis e auditoria independente. Anotar n/a e não-vereditos sem chamá-los
de aprovação.

## 8. O que NÃO será verificado

Linux e serviços externos estão fora deste ciclo.
