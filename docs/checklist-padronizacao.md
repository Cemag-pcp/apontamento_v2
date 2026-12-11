# Checklist da padronização das telas

Acompanhamento da aplicação do [padrão de telas](padrao-telas.md) em todo o sistema. Os números da coluna **Hoje** vêm de uma varredura automática dos templates e dos JS de cada tela (11/12/2026) e servem só como ponto de partida.

**Legenda das colunas do padrão:** 1 = ações sem recarregar · 2 = filtros sem recarregar · 3 = toasts · 4 = obrigatórios destacados · 5 = layout de tabela. Use `☐` pendente, `☑` feito, `—` não se aplica.

## Como cada tela é feita

1. Escolher a próxima tela da onda atual (uma por vez).
2. Aplicar os itens 1 a 5 que se aplicam a ela, sem mudar regra de negócio.
3. Testar no ambiente local com o BASE_TESTE: fluxo completo de criar, editar, excluir e filtrar, layout no celular, e as permissões de quem usa a tela.
4. **Enviar o relatório da tela para aprovação**, contendo:
   - o que mudou para o usuário (antes → depois), item a item do padrão;
   - arquivos alterados e APIs novas ou alteradas;
   - o que foi testado e como;
   - o que ficou de fora e por quê (itens marcados `—`, pendências, riscos).
5. **Só depois do “aprovado”**: marcar a tela aqui como aprovada (com a data), commitar e subir quando for pedido.
6. Se não for aprovada: ajustar e reenviar o relatório.

## Onda 0 — Base comum (antes das telas)

- [x] Criar `static/js/ui-padrao.js` com as funções comuns: `toast()`, `enviar()` (fetch + CSRF + tratamento de erro), `marcarErros()` / `limparErros()`, `validarObrigatorios()`, `confirmar()` (SweetAlert2) e `debounce()`.
- [x] Criar `static/css/ui-padrao.css` com os tokens e as classes da tabela padrão (as `pa-*` saíram do template de produtos e viraram as globais `ui-*`), pills de status, menu “⋯”, paginação e o destaque vermelho de Select2/Choices.
- [x] Carregar os dois arquivos no `templates/base.html` (depois do Bootstrap e do SweetAlert2).
- [x] Padronizar o formato de resposta JSON das APIs (`core/respostas.py`: `resposta_ok()` / `resposta_erro()` / `requisicao_fetch()`).
- [x] Criar o `CLAUDE.md` na raiz apontando para `docs/padrao-telas.md` e este checklist.
- [x] Tela piloto: adequar **Almoxarifado → Gerenciar cadastro (Requisições/Transferência)** aos itens 1 a 4 (o 5 já está feito) usando a base comum, e validar a base com ela.
- [x] Aprovação da base comum e da tela piloto (aprovado em 11/12/2026).

## Onda 1 — Cadastros (CRUD simples, maior ganho rápido)

| # | Tela | Arquivo | Hoje | 1 | 2 | 3 | 4 | 5 | Aprovado em |
|---|---|---|---|---|---|---|---|---|---|
| 1 | core_almox · produtos almox (piloto) | `core_almox/templates/home/produtos_almox.html` | feito na Onda 0 | ☑ | ☑ | ☑ | ☑ | ☑ | 11/12/2026 |
| 2 | core_almox · funcionarios almox | `core_almox/templates/home/funcionarios_almox.html` | 2 form POST (recarrega); 1 confirm(); 1 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 3 | core_almox · configuracoes sla | `core_almox/templates/home/configuracoes_sla.html` | 2 form POST (recarrega); 1 confirm(); 1 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 4 | cadastro · maquinas | `cadastro/templates/maquinas/maquinas.html` | 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 5 | cadastro · operadores | `cadastro/templates/operadores/operadores.html` | 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 6 | cadastro · chapas corte | `cadastro/templates/chapas_corte.html` | 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 7 | cadastro · cadastro pecas | `cadastro/templates/cadastro_pecas.html` | 1 alert(); 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 8 | cadastro · cadastro conjuntos | `cadastro/templates/cadastro_conjuntos.html` | 1 alert(); 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 9 | cadastro · cadastro tubos | `cadastro/templates/cadastro_tubos.html` | 1 confirm(); 1 alert(); 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 10 | cadastro · cadastro carretas explodidas | `cadastro/templates/cadastro_carretas_explodidas.html` | 1 alert(); 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 11 | cadastro · cadastro itens explodidos | `cadastro/templates/cadastro_itens_explodidos.html` | 3 form POST (recarrega); 1 confirm(); 1 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 12 | cadastro · configuracoes | `cadastro/templates/configuracoes/configuracoes.html` | já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | — | |
| 13 | inspecao · conjuntos inspecionados | `inspecao/templates/conjuntos_inspecionados.html` | 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 14 | inspecao · cadastro pecas estanqueidade | `inspecao/templates/cadastro_pecas_estanqueidade.html` | 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 15 | core · acessos | `core/templates/acessos/acessos.html` | 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |

## Onda 2 — Almoxarifado (solicitações e históricos)

| # | Tela | Arquivo | Hoje | 1 | 2 | 3 | 4 | 5 | Aprovado em |
|---|---|---|---|---|---|---|---|---|---|
| 1 | solicitacao_almox · solicitacao | `solicitacao_almox/templates/solicitacao.html` | 4 form POST (recarrega); 1 alert(); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | — | |
| 2 | solicitacao_almox · solicitacao cadastro | `solicitacao_almox/templates/solicitacao-cadastro.html` | 2 form POST (recarrega); 4 alert(); 2 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 3 | solicitacao_almox · editar solicitacao | `solicitacao_almox/templates/editar_solicitacao.html` | 2 form POST (recarrega) | ☐ | ☐ | ☐ | ☐ | — | |
| 4 | core_almox · lista solicitacoes | `core_almox/templates/home/lista_solicitacoes.html` | 2 form POST (recarrega); 7 alert(); 3 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 5 | solicitacao_almox · historico requisicao | `solicitacao_almox/templates/historico-requisicao.html` | 1 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 6 | solicitacao_almox · historico transferencia | `solicitacao_almox/templates/historico-transferencia.html` | 1 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 7 | solicitacao_almox · log robo | `solicitacao_almox/templates/log_robo.html` | 1 reload/redirect no JS; 1 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 8 | solicitacao_almox · edit solicitacao cadastro | `solicitacao_almox/templates/item/edit-solicitacao-cadastro.html` | — | ☐ | ☐ | ☐ | ☐ | — | |
| 9 | solicitacao_almox · edit matricula cadastro | `solicitacao_almox/templates/matricula/edit-matricula-cadastro.html` | — | ☐ | ☐ | ☐ | ☐ | — | |

## Onda 3 — Históricos, consultas e relatórios (principalmente layout de tabela e filtros)

| # | Tela | Arquivo | Hoje | 1 | 2 | 3 | 4 | 5 | Aprovado em |
|---|---|---|---|---|---|---|---|---|---|
| 1 | apontamento_estamparia · historico | `apontamento_estamparia/templates/apontamento_estamparia/historico.html` | 2 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 2 | apontamento_serra · historico | `apontamento_serra/templates/apontamento_serra/historico.html` | 2 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 3 | apontamento_pintura · historico | `apontamento_pintura/templates/apontamento_pintura/historico.html` | 1 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 4 | apontamento_montagem · historico montagem | `apontamento_montagem/templates/apontamento_montagem/historico_montagem.html` | 1 reload/redirect no JS; 1 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 5 | apontamento_montagem · historico paradas montagem | `apontamento_montagem/templates/apontamento_montagem/historico_paradas_montagem.html` | 1 reload/redirect no JS; 1 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 6 | apontamento_montagem · ocupacao celula montagem | `apontamento_montagem/templates/apontamento_montagem/ocupacao_celula_montagem.html` | 1 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 7 | apontamento_corte · erp apontamentos corte | `apontamento_corte/templates/apontamento_corte/erp_apontamentos_corte.html` | 3 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 8 | apontamento_estamparia · erp apontamentos estamparia | `apontamento_estamparia/templates/apontamento_estamparia/erp_apontamentos_estamparia.html` | 2 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 9 | apontamento_montagem · erp apontamentos montagem | `apontamento_montagem/templates/apontamento_montagem/erp_apontamentos_montagem.html` | 2 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 10 | apontamento_usinagem · erp apontamentos usinagem | `apontamento_usinagem/templates/apontamento_usinagem/erp_apontamentos_usinagem.html` | 2 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 11 | apontamento_corte · nao conforme | `apontamento_corte/templates/apontamento_corte/nao_conforme.html` | 2 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 12 | apontamento_corte · duplicar op | `apontamento_corte/templates/apontamento_corte/duplicar-op.html` | 3 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 13 | cargas · historico | `cargas/templates/cargas/historico.html` | 3 alert(); 2 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 14 | apontamento_exped · relatorios | `apontamento_exped/templates/apontamento_exped/relatorios.html` | — | ☐ | ☐ | ☐ | ☐ | — | |
| 15 | core · pecas corte | `core/templates/core/pecas_corte.html` | 1 alert(); 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 16 | core · pecas estamparia | `core/templates/core/pecas_estamparia.html` | 1 alert(); 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 17 | core · pecas serra | `core/templates/core/pecas_serra.html` | 1 alert(); 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 18 | core · pecas usinagem | `core/templates/core/pecas_usinagem.html` | 1 alert(); 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 19 | core · propriedades ordem | `core/templates/core/propriedades_ordem.html` | 1 alert(); 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 20 | core · consulta peca | `core/templates/home/consulta-peca.html` | 1 alert(); 1 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 21 | comercial · conf pedido | `comercial/templates/comercial/conf_pedido.html` | 3 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 22 | compras · analise | `compras/templates/compras/analise.html` | 1 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 23 | compras · mat indireto | `compras/templates/compras/mat_indireto.html` | 1 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 24 | inspecao · indicadores inspetores | `inspecao/templates/indicadores_inspetores.html` | 1 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 25 | sucata · sucata | `sucata/templates/sucata.html` | 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 26 | reuniao · reuniao | `reuniao/templates/reuniao/reuniao.html` | 7 alert(); 2 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |

## Onda 4 — Inspeção / Qualidade

| # | Tela | Arquivo | Hoje | 1 | 2 | 3 | 4 | 5 | Aprovado em |
|---|---|---|---|---|---|---|---|---|---|
| 1 | inspecao · inspecao montagem | `inspecao/templates/inspecao_montagem.html` | 1 tabela(s); já usa Swal/toast; já marca is-invalid | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 2 | inspecao · inspecao serra usinagem | `inspecao/templates/inspecao_serra_usinagem.html` | 3 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 3 | inspecao · inspecao estamparia | `inspecao/templates/inspecao_estamparia.html` | 1 reload/redirect no JS; 2 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 4 | inspecao · inspecao corte | `inspecao/templates/inspecao_corte.html` | 1 reload/redirect no JS; 11 alert(); 2 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 5 | inspecao · inspecao pintura | `inspecao/templates/inspecao_pintura.html` | 1 tabela(s); já usa Swal/toast; já marca is-invalid | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 6 | inspecao · inspecao tanque | `inspecao/templates/inspecao_tanque.html` | 4 reload/redirect no JS; 1 alert(); 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 7 | inspecao · inspecao tubos cilindros | `inspecao/templates/inspecao_tubos_cilindros.html` | já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | — | |
| 8 | inspecao · inspecao recebimento | `inspecao/templates/inspecao_recebimento.html` | 1 reload/redirect no JS; 5 confirm(); 25 alert(); 6 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 9 | inspecao · inspecao garantia | `inspecao/templates/inspecao_garantia.html` | já usa Swal/toast; já marca is-invalid | ☐ | ☐ | ☐ | ☐ | — | |
| 10 | inspecao · inspecao banhos ezinger | `inspecao/templates/inspecao_banhos_ezinger.html` | 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 11 | inspecao · registro limpeza pintura | `inspecao/templates/registro_limpeza_pintura.html` | 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 12 | inspecao · verificacao funcional | `inspecao/templates/verificacao_funcional/verificacao_funcional.html` | 1 tabela(s); já usa Swal/toast; já marca is-invalid | ☐ | ☐ | ☐ | ☐ | ☐ | |

## Onda 5 — Planejamento e apontamento de produção (telas de chão de fábrica: mais complexas e mais usadas — fazer com cuidado e testar com operador)

| # | Tela | Arquivo | Hoje | 1 | 2 | 3 | 4 | 5 | Aprovado em |
|---|---|---|---|---|---|---|---|---|---|
| 1 | apontamento_corte · planejamento | `apontamento_corte/templates/apontamento_corte/planejamento.html` | 4 form POST (recarrega); 3 alert(); 7 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 2 | apontamento_estamparia · planejamento | `apontamento_estamparia/templates/apontamento_estamparia/planejamento.html` | 1 form POST (recarrega); 1 reload/redirect no JS; 6 alert(); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | — | |
| 3 | apontamento_serra · planejamento | `apontamento_serra/templates/apontamento_serra/planejamento.html` | 2 form POST (recarrega); 3 alert(); 4 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 4 | apontamento_usinagem · planejamento | `apontamento_usinagem/templates/apontamento_usinagem/planejamento.html` | 1 form POST (recarrega); 3 alert(); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | — | |
| 5 | apontamento_usinagem · processos | `apontamento_usinagem/templates/apontamento_usinagem/processos.html` | 1 form POST (recarrega); 3 alert(); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | — | |
| 6 | apontamento_montagem · planejamento | `apontamento_montagem/templates/apontamento_montagem/planejamento.html` | 4 reload/redirect no JS; 7 alert(); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | — | |
| 7 | apontamento_montagem · apontamento qrcode | `apontamento_montagem/templates/apontamento_montagem/apontamento_qrcode.html` | 2 reload/redirect no JS; já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | — | |
| 8 | apontamento_solda · planejamento | `apontamento_solda/templates/apontamento_solda/planejamento.html` | 5 reload/redirect no JS; 7 alert(); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | — | |
| 9 | apontamento_solda · apontamento solda qrcode | `apontamento_solda/templates/apontamento_solda/apontamento_solda_qrcode.html` | 3 reload/redirect no JS; já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | — | |
| 10 | apontamento_pintura · planejamento | `apontamento_pintura/templates/apontamento_pintura/planejamento.html` | 2 confirm(); 22 alert(); 3 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 11 | apontamento_pintura · programar producao | `apontamento_pintura/templates/apontamento_pintura/programar_producao.html` | 2 alert(); 1 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 12 | apontamento_pintura · controle pintura | `apontamento_pintura/templates/apontamento_pintura/controle_pintura.html` | 1 alert(); 1 tabela(s) | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 13 | apontamento_pintura · retrabalho | `apontamento_pintura/templates/retrabalho_pintura/retrabalho.html` | já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | — | |
| 14 | apontamento_prod_especiais · planejamento | `apontamento_prod_especiais/templates/apontamento_prod_esp/planejamento.html` | 1 form POST (recarrega); 1 alert(); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | — | |
| 15 | apontamento_exped · planejamento | `apontamento_exped/templates/apontamento_exped/planejamento.html` | 8 confirm(); 48 alert(); 3 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 16 | cargas · home | `cargas/templates/cargas/home.html` | 24 alert(); 2 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 17 | cargas · liberacao | `cargas/templates/cargas/liberacao.html` | 1 confirm(); 15 alert(); 4 tabela(s); já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | ☐ | |
| 18 | inventario · inventarios | `inventario/templates/inventario/inventarios.html` | 1 reload/redirect no JS; já usa Swal/toast; já marca is-invalid | ☐ | ☐ | ☐ | ☐ | — | |
| 19 | inventario · inventario detalhe | `inventario/templates/inventario/inventario_detalhe.html` | 1 reload/redirect no JS; já usa Swal/toast | ☐ | ☐ | ☐ | ☐ | — | |

## Onda 6 — Dashboards (só o padrão 5 nas tabelas e filtros sem recarregar)

| # | Tela | Arquivo | Hoje | 1 | 2 | 3 | 4 | 5 | Aprovado em |
|---|---|---|---|---|---|---|---|---|---|
| 1 | apontamento_corte · dashboard corte | `apontamento_corte/templates/dashboard/dashboard-corte.html` | — | — | ☐ | ☐ | — | — | |
| 2 | apontamento_estamparia · dashboard estamparia | `apontamento_estamparia/templates/dashboard/dashboard-estamparia.html` | 1 alert() | — | ☐ | ☐ | — | — | |
| 3 | apontamento_montagem · dashboard montagem | `apontamento_montagem/templates/dashboard/dashboard-montagem.html` | 1 alert(); 2 tabela(s) | — | ☐ | ☐ | — | ☐ | |
| 4 | apontamento_serra · dashboard | `apontamento_serra/templates/dashboard/dashboard.html` | — | — | ☐ | ☐ | — | — | |
| 5 | inspecao · estamparia | `inspecao/templates/dashboard/estamparia.html` | 5 alert(); 2 tabela(s) | — | ☐ | ☐ | — | ☐ | |
| 6 | inspecao · montagem | `inspecao/templates/dashboard/montagem.html` | 5 alert(); 6 tabela(s) | — | ☐ | ☐ | — | ☐ | |
| 7 | inspecao · pintura | `inspecao/templates/dashboard/pintura.html` | 12 alert(); 8 tabela(s) | — | ☐ | ☐ | — | ☐ | |
| 8 | inspecao · recebimento | `inspecao/templates/dashboard/recebimento.html` | 1 alert(); 1 tabela(s) | — | ☐ | ☐ | — | ☐ | |
| 9 | inspecao · serra | `inspecao/templates/dashboard/serra.html` | 5 alert(); 2 tabela(s) | — | ☐ | ☐ | — | ☐ | |
| 10 | inspecao · tanque | `inspecao/templates/dashboard/tanque.html` | 5 alert(); 2 tabela(s) | — | ☐ | ☐ | — | ☐ | |
| 11 | inspecao · tubos cilindros | `inspecao/templates/dashboard/tubos-cilindros.html` | 5 alert(); 2 tabela(s) | — | ☐ | ☐ | — | ☐ | |
| 12 | inspecao · usinagem | `inspecao/templates/dashboard/usinagem.html` | 5 alert(); 2 tabela(s) | — | ☐ | ☐ | — | ☐ | |

## Resumo

- Telas no checklist: **93** (fora login, home, página de erro, versão e o leitor de NF de teste).
- Fora do escopo: telas do Django Admin e o app mobile.
- Ao fim de cada onda, revisar este documento e atualizar a coluna **Hoje** das telas que faltam, se algo mudou.
