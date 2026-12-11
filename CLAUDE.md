# CLAUDE.md

Sistema de apontamento da produção (Django 4.2 + Postgres, templates Django, Bootstrap 5.2.3, JS sem framework).

## Telas: siga o padrão

Toda tela nova, ou tela que for alterada, segue **[docs/padrao-telas.md](docs/padrao-telas.md)**:

1. Ações (criar, editar, excluir, ativar) sem recarregar a página.
2. Filtros, busca e paginação atualizam só a tabela/bloco.
3. Feedback com toast de sucesso/erro.
4. Campos obrigatórios e erros destacados no próprio campo (inclusive Select2/Choices).
5. Tabelas no layout padrão (referência: `core_almox/templates/home/produtos_almox.html`).

Use a base comum em vez de reescrever:

- Front: `static/js/ui-padrao.js` (`window.UI`: `toast`, `enviar`, `carregarParcial`, `marcarErros`, `limparErros`, `validarObrigatorios`, `confirmar`, `debounce`) e `static/css/ui-padrao.css` (classes `ui-*`). Os dois já são carregados no `templates/base.html`.
- Back: `core/respostas.py` (`resposta_ok`, `resposta_erro`, `requisicao_fetch`).
- Não use `alert()` / `confirm()` do navegador.

## Padronização das telas existentes

O andamento está em **[docs/checklist-padronizacao.md](docs/checklist-padronizacao.md)**. Uma tela por vez; ao terminar, envie ao usuário um relatório do que foi feito na tela e **aguarde a aprovação** antes de marcá-la como concluída ou subir.

## Convenções

- Responder ao usuário em português (pt-BR).
- `staticfiles/` é gerado pelo `collectstatic`: não editar à mão.
