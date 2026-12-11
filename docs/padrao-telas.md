# Padrão de telas

Regras de comportamento e de layout para toda tela nova do sistema e para as telas que forem reformadas. A referência visual é a tela **Almoxarifado → Gerenciar cadastro → Requisições** (`core_almox/templates/home/produtos_almox.html`).

Stack usada aqui: Django templates, Bootstrap 5.2.3, Bootstrap Icons 1.11, JavaScript sem framework (`fetch`), SweetAlert2 (já carregado no `base.html`).

**Base comum (use em vez de reescrever)** — já carregada em todas as telas pelo `templates/base.html`:

| Onde | O quê |
|---|---|
| `static/js/ui-padrao.js` | `window.UI`: `toast(texto, tipo)`, `enviar(url, dados, {botao})`, `carregarParcial(elemento, url)`, `marcarErros(form, erros)`, `limparErros(form)`, `validarObrigatorios(form)`, `confirmar({titulo, texto, botao, perigo})`, `debounce(fn, ms)` |
| `static/css/ui-padrao.css` | classes `ui-*` da seção 5 (página, barra de ferramentas, botões, card, tabela, pills, progresso, menu "⋯", paginação, barra de seleção, campos inválidos) |
| `core/respostas.py` | `resposta_ok(mensagem, **dados)`, `resposta_erro(mensagem, erros=..., status=...)`, `requisicao_fetch(request)` |

Os exemplos de código abaixo mostram a ideia; na prática, chame as funções do `UI`.

---

## 1. Ações sem recarregar a página

Adicionar, editar, excluir, ativar/desativar e qualquer outra ação acontecem **na própria tela**, sem recarregar.

**Como fazer**
- A ação chama uma API com `fetch` e o servidor responde **JSON**, nunca um redirect ou HTML de página inteira.
- Depois da resposta, atualize **só o que mudou**: a linha editada, a linha nova no topo, a linha removida, os contadores do topo.
- Enquanto a requisição está em andamento, **desabilite o botão** que disparou a ação e mostre um spinner nele (evita clique duplo).
- Formulários de criação e edição abrem em **modal** e fecham sozinhos quando o servidor confirma.

**Resposta da API**

| Situação | Status HTTP | Corpo |
|---|---|---|
| Deu certo | 200 (ou 201 ao criar) | `{"ok": true, "mensagem": "Produto salvo.", "item": {...}}` |
| Erro de validação | 400 | `{"ok": false, "mensagem": "Corrija os campos destacados.", "erros": {"codigo": "Já existe um produto com esse código."}}` |
| Sem permissão | 403 | `{"ok": false, "mensagem": "Sem permissão."}` |
| Não encontrado | 404 | `{"ok": false, "mensagem": "Registro não encontrado."}` |
| Conflito (alguém já alterou) | 409 | `{"ok": false, "mensagem": "..."}` |

- `erros` usa o **`name` do campo** como chave, para a tela destacar o campo certo (ver seção 4).
- Toda API exige login (`@login_required` ou checagem de `request.user.is_authenticated`, pois rotas `/api/` passam direto pelo middleware de rotas) e valida o método (`@require_POST` para alterações).
- Alterações em lote ou com concorrência usam `transaction.atomic()` e `select_for_update()`.

**Exemplo (JS)**
```js
async function enviar(url, dados, botao) {
    botao.disabled = true;
    try {
        const resp = await fetch(url, {
            method: 'POST',
            headers: { 'X-CSRFToken': CSRF },
            body: dados,               // FormData ou JSON.stringify(...)
        });
        const json = await resp.json().catch(() => ({}));
        if (!resp.ok) throw Object.assign(new Error(json.mensagem || 'Não foi possível concluir.'), { erros: json.erros });
        return json;
    } finally {
        botao.disabled = false;
    }
}
```

**Exclusão**: sempre pede confirmação antes (SweetAlert2, com o nome do registro na pergunta). Nunca use `confirm()`/`alert()` do navegador.

---

## 2. Filtros sem recarregar a página

Filtrar, buscar, ordenar e paginar atualizam **só a tabela** (ou o bloco de conteúdo), não a página inteira.

**Como fazer**
- A listagem vem de uma API (`GET`, com os filtros na query string) que devolve JSON com os itens e os dados de paginação:
  ```json
  {"itens": [...], "pagina": 2, "por_pagina": 20, "total": 1145, "total_paginas": 58}
  ```
  Também é aceito o servidor devolver só o **HTML parcial** da tabela (um template `_tabela.html`), quando a tela já é renderizada no servidor.
- **Busca de texto**: dispara sozinha com *debounce* de 300 ms (sem botão obrigatório). Mínimo de 2 caracteres, ou vazio para limpar.
- **Selects e filtros de status**: disparam ao mudar.
- Ao filtrar, volta para a **página 1**.
- Atualize a URL com `history.replaceState` para que atualizar a página (F5) ou copiar o link mantenha os filtros.
- Enquanto carrega, mantenha a tabela no lugar com opacidade reduzida (ou um esqueleto) — não troque por um spinner que faça a tela "pular".
- Cancele a requisição anterior se o usuário digitar de novo (`AbortController`), para não mostrar resultado velho.
- Seleções feitas pelo usuário (checkboxes) **não se perdem** ao filtrar ou trocar de página.

---

## 3. Feedback com toasts

Toda ação dá um retorno visível ao usuário. O padrão é o **toast** (aviso pequeno no canto superior direito que some sozinho).

| Tipo | Quando | Duração |
|---|---|---|
| Sucesso (verde) | Ação concluída: "Produto salvo.", "3 etiquetas enviadas." | 3 s |
| Erro (vermelho) | Falha do servidor, de rede ou de validação | 6 s, com botão de fechar |
| Aviso (amarelo) | Concluiu com ressalva: "Salvo, mas 2 itens foram ignorados." | 5 s |
| Info (azul) | Processos em segundo plano: "Exportação iniciada." | 3 s |

**Regras**
- Mensagem curta, em português, dizendo **o que aconteceu** (não "Sucesso!" nem "Erro 500").
- Erro de rede/servidor sem mensagem: "Não foi possível concluir. Tente de novo."
- Não empilhe vários toasts iguais; um por ação.
- Erros de validação de campo vão **no campo** (seção 4) e o toast só resume: "Corrija os campos destacados."
- Confirmações que exigem decisão (excluir, desativar) usam modal de confirmação, não toast.

**Exemplo (SweetAlert2, já disponível em todas as telas)**
```js
const Toast = Swal.mixin({
    toast: true, position: 'top-end', showConfirmButton: false,
    timer: 3000, timerProgressBar: true,
});
Toast.fire({ icon: 'success', title: 'Produto salvo.' });
Toast.fire({ icon: 'error', title: 'Não foi possível salvar.', timer: 6000, showCloseButton: true });
```

---

## 4. Campos obrigatórios e erros de validação

Campo obrigatório vazio ou com erro fica **destacado com borda vermelha em volta do campo inteiro**, com a mensagem logo abaixo.

**Regras**
- Campo obrigatório tem `*` vermelho no rótulo: `<label>Código <span class="text-danger">*</span></label>`.
- A validação roda **ao enviar**. O formulário não é enviado com obrigatórios vazios.
- Cada campo inválido recebe `is-invalid` (borda vermelha + ícone do Bootstrap) e uma `invalid-feedback` com o motivo ("Informe o código.", "Já existe um produto com esse código.").
- O foco vai para o **primeiro campo inválido** e a tela rola até ele.
- O destaque some assim que o usuário corrige aquele campo (evento `input`/`change`).
- Erros vindos do servidor (`erros` no JSON, seção 1) usam o mesmo destaque.
- Vale para **todo tipo de campo**: `input`, `select`, `textarea`, data/hora, checkbox/radio de grupo obrigatório, e também os componentes **Select2** e **Choices.js** — nesses, a borda vai no elemento visível que o componente cria (`.select2-selection` / `.choices__inner`), porque o `<select>` original fica escondido.
- O servidor **sempre valida de novo** — a validação da tela é para conforto, não para segurança.

**CSS de apoio** (para Select2/Choices, que o Bootstrap não cobre):
```css
.is-invalid + .select2-container .select2-selection,
.choices.is-invalid .choices__inner {
    border-color: #dc3545 !important;
    box-shadow: 0 0 0 .2rem rgba(220, 53, 69, .15);
}
```

**Exemplo (JS)**
```js
function marcarErros(form, erros) {          // erros = {name: mensagem}
    form.querySelectorAll('.is-invalid').forEach(el => el.classList.remove('is-invalid'));
    let primeiro = null;
    Object.entries(erros).forEach(([nome, msg]) => {
        const campo = form.querySelector(`[name="${nome}"]`);
        if (!campo) return;
        campo.classList.add('is-invalid');
        let fb = campo.parentElement.querySelector('.invalid-feedback');
        if (!fb) { fb = document.createElement('div'); fb.className = 'invalid-feedback'; campo.after(fb); }
        fb.textContent = msg;
        primeiro ??= campo;
    });
    primeiro?.focus();
    primeiro?.scrollIntoView({ block: 'center', behavior: 'smooth' });
}

function obrigatoriosVazios(form) {
    const erros = {};
    form.querySelectorAll('[required]').forEach(c => {
        if (c.disabled) return;
        const vazio = c.type === 'checkbox' ? !c.checked : !String(c.value).trim();
        if (vazio) erros[c.name] = 'Campo obrigatório.';
    });
    return erros;
}
```

---

## 5. Layout de tabelas

Toda listagem segue o mesmo layout. Referência pronta: `core_almox/templates/home/produtos_almox.html` + `_produtos_almox_lista.html`, usando as classes `ui-*` de `static/css/ui-padrao.css` (`ui-pagina`, `ui-titulo`, `ui-subtitulo`, `ui-resumo`, `ui-toolbar`, `ui-busca`, `ui-btn ui-btn-primario|claro|perigo`, `ui-card`, `ui-tabela`, `ui-destaque`, `ui-cinza`, `ui-num`, `ui-pill ui-pill-verde|azul|laranja|vermelho|cinza`, `ui-progresso`, `ui-acoes`, `ui-menu`, `ui-vazio`, `ui-rodape`, `ui-paginas`, `ui-paginacao-item`, `ui-barra-selecao`).

### Estrutura da tela (de cima para baixo)

1. **Cabeçalho**: título à esquerda (22px, negrito 700) com subtítulo curto em cinza (13px) abaixo. À direita, um resumo discreto em texto (12px, cinza, números em negrito): `1145 produtos · 1143 ativos · 2 inativos`. Nada de badges coloridos para contagem.
2. **Barra de ferramentas** (uma linha):
   - **Esquerda**: filtros — select de status/categoria ("Todos os produtos"), busca com ícone de lupa dentro do campo (placeholder "Buscar código ou nome"), outros filtros.
   - **Direita**: ação principal em botão azul sólido com ícone `+` ("+ Novo produto"). Ações secundárias em botão branco com borda.
3. **Card da tabela**.
4. **Rodapé**: "Resultados: 1 - 20 de 1145" à esquerda; paginação à direita.

### Tokens visuais

| Elemento | Valor |
|---|---|
| Fonte base da tela | 13px |
| Texto principal | `#101828` |
| Texto secundário (cinza) | `#667085` |
| Bordas e divisórias | `#eaecf0` |
| Bordas de campos e botões brancos | `#d0d5dd` |
| Fundo do cabeçalho da tabela | `#f9fafb` |
| Azul da ação principal | `#1570ef` (hover `#175cd3`) |
| Altura de botões, selects e busca | 32px, raio 6px, sombra leve `0 1px 2px rgba(16,24,40,.05)` |
| Card da tabela | fundo branco, borda 1px `#eaecf0`, raio 10px, sombra mínima |

### Tabela

- **Cabeçalho**: fundo `#f9fafb`, texto 12px, peso 500, cinza `#667085`, sem caixa alta. Colunas ordenáveis mostram uma setinha (`bi-chevron-down`/`up`) ao lado do nome.
- **Linhas**: texto 13px, padding `10px 12px`, divisória de 1px entre linhas (sem listras zebradas), hover com fundo levíssimo (`#fcfcfd`). Altura aproximada de 48–52px.
- **1ª coluna** (quando há ações em lote): checkbox de seleção; o do cabeçalho marca/desmarca a página e fica "parcial" quando só alguns estão marcados.
- **Coluna de identificação** (código/nome principal): negrito 600. Pode ter uma miniatura/ícone à esquerda.
- **Colunas secundárias** (unidade, datas, IDs): cinza.
- **Números**: alinhados à direita, com separador de milhar (`1.234`).
- **Status**: *pill* arredondada, 12px, peso 500, fundo claro + texto escuro da mesma cor + borda 1px:

  | Cor | Uso | Fundo / Texto / Borda |
  |---|---|---|
  | Verde | Ativo, concluído, ok | `#ecfdf3` / `#067647` / `#abefc6` |
  | Azul | Em andamento, categoria | `#eff8ff` / `#175cd3` / `#b2ddff` |
  | Laranja | Atenção, em revisão | `#fffaeb` / `#b54708` / `#fedf89` |
  | Vermelho | Erro, não conforme | `#fef3f2` / `#b42318` / `#fecdca` |
  | Cinza | Inativo, rascunho, sem status | `#f9fafb` / `#344054` / `#eaecf0` |

- **Percentuais/progresso**: barra fina (6px, raio total) colorida pela faixa — verde (≥ 70%), laranja (30–69%), vermelho (< 30%) — com o número em negrito ao lado.
- **Ações da linha**: um único botão **"⋯"** (`bi-three-dots`, 32×32, sem borda, cinza) no fim da linha, abrindo um menu suspenso alinhado à direita com ícone + texto em cada opção. Ações destrutivas (Excluir, Desativar) ficam por último, em vermelho, separadas por uma linha. Use `data-bs-popper-config='{"strategy":"fixed"}'` para o menu não ser cortado pela tabela.
- **Vazio**: uma linha só, centralizada, cinza: "Nenhum produto encontrado." (se houver filtro, ofereça "Limpar filtros").
- **Seleção em lote**: com itens marcados, aparece uma barra flutuante no rodapé da tela: "**N selecionado(s)** · [ação] · Limpar".

### Paginação

- 20 itens por página (opcionalmente um select 20/50/100 ao lado de "Resultados").
- Botões de 32×32, sem borda, cinza; a página atual com fundo `#f2f4f7` e texto escuro.
- Setas `‹` `›` nas pontas (desabilitadas na primeira/última página), primeira e última página sempre visíveis, reticências (`…`) no meio: `‹ 1 2 3 … 58 ›`.

### Responsivo

- No celular, a barra de ferramentas quebra em linhas e a tabela rola na horizontal (`.table-responsive`) — a página em si nunca rola para o lado.
- Colunas pouco importantes podem sumir em telas pequenas (`d-none d-md-table-cell`).

---

## Checklist antes de subir uma tela

- [ ] Nenhuma ação recarrega a página; filtros e paginação atualizam só a tabela.
- [ ] Toda ação mostra toast de sucesso ou de erro.
- [ ] Botões ficam desabilitados durante a requisição.
- [ ] Obrigatórios marcados com `*`; vazios ficam com borda vermelha e mensagem, inclusive Select2/Choices.
- [ ] Erros do servidor aparecem no campo certo.
- [ ] Exclusão/desativação pede confirmação (sem `confirm()` do navegador).
- [ ] Tabela segue o layout da seção 5 (cabeçalho cinza, 13px, pills de status, menu "⋯", rodapé com resultados e paginação).
- [ ] APIs exigem login, validam o método e respondem JSON no formato da seção 1.
- [ ] Funciona na largura de celular sem rolagem lateral da página.
