// Cadastro de conjuntos — segue docs/padrao-telas.md (usa window.UI de static/js/ui-padrao.js).
// A tela não edita as carretas do conjunto: só mostra os vínculos (o PATCH não envia carreta_ids).
document.addEventListener('DOMContentLoaded', () => {
    const app = document.getElementById('cadastro-conjuntos-app');
    if (!app) return;

    const API = app.dataset.apiUrl;

    const campoAtivo = document.getElementById('f-ativo');
    const campoBusca = document.getElementById('f-search');
    const btnLimpar = document.querySelector('#conjuntosFiltros [data-conjuntos-limpar]');
    const campoPorPagina = document.getElementById('page-size-cadastro');
    const lista = document.getElementById('conjuntosLista');
    const tbody = document.getElementById('conjuntos-cadastro-body');

    const modalEl = document.getElementById('cadastro-conjunto-modal');
    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    const form = document.getElementById('conjunto-form');
    const titulo = document.getElementById('cadastro-conjunto-modal-label');
    const btnSalvar = document.getElementById('create-conjunto-btn');
    const blocoCarretas = document.getElementById('c-carretas-bloco');
    const listaCarretas = document.getElementById('c-carretas');
    const c = {
        id: document.getElementById('c-id'),
        codigo: document.getElementById('c-codigo'),
        descricao: document.getElementById('c-descricao'),
        quantidade: document.getElementById('c-quantidade'),
    };

    const inicial = new URLSearchParams(location.search);
    const state = {
        page: Number(inicial.get('page')) || 1,
        pageSize: Number(inicial.get('page_size')) || 25,
        itens: new Map(),
    };
    campoAtivo.value = inicial.get('ativo') || 'true';
    campoBusca.value = inicial.get('search') || '';
    campoPorPagina.value = String(state.pageSize);

    let controlador = null;

    const escapeHtml = valor => String(valor ?? '')
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    const traco = '<span class="ui-cinza">-</span>';

    function temFiltro() {
        return !!(campoAtivo.value !== 'true' || campoBusca.value.trim());
    }

    function parametrosUrl() {
        const p = new URLSearchParams();
        if (campoAtivo.value !== 'true') p.set('ativo', campoAtivo.value);
        const busca = campoBusca.value.trim();
        if (busca) p.set('search', busca);
        if (state.page > 1) p.set('page', state.page);
        if (state.pageSize !== 25) p.set('page_size', state.pageSize);
        return p;
    }

    // ---------------- tabela ----------------
    function celulaCarretas(item) {
        const labels = item.carreta_labels || [];
        if (!labels.length) return traco;
        const dica = escapeHtml(labels.join('\n'));
        return `<span class="ui-pill ui-pill-azul" title="${dica}">${labels.length} ${labels.length === 1 ? 'carreta' : 'carretas'}</span>`;
    }

    function linha(item) {
        const ativo = item.ativo;
        return `
        <tr>
            <td class="ui-destaque">${escapeHtml(item.codigo)}</td>
            <td>${item.descricao ? escapeHtml(item.descricao) : traco}</td>
            <td class="ui-num">${item.quantidade != null ? escapeHtml(item.quantidade) : traco}</td>
            <td>${celulaCarretas(item)}</td>
            <td>${ativo ? '<span class="ui-pill ui-pill-verde">Ativo</span>' : '<span class="ui-pill ui-pill-cinza">Inativo</span>'}</td>
            <td class="text-end">
                <div class="dropdown">
                    <button type="button" class="ui-acoes" data-bs-toggle="dropdown" data-bs-popper-config='{"strategy":"fixed"}' aria-expanded="false" aria-label="Ações de ${escapeHtml(item.codigo)}">
                        <i class="bi bi-three-dots"></i>
                    </button>
                    <ul class="dropdown-menu dropdown-menu-end ui-menu">
                        <li><button type="button" class="dropdown-item" data-conjunto-editar="${item.id}"><i class="bi bi-pencil"></i> Editar</button></li>
                        <li><hr class="dropdown-divider"></li>
                        <li><button type="button" class="dropdown-item ${ativo ? 'text-danger' : 'text-success'}" data-conjunto-alternar="${item.id}">
                            <i class="bi ${ativo ? 'bi-slash-circle' : 'bi-check-circle'}"></i> ${ativo ? 'Desativar' : 'Ativar'}
                        </button></li>
                    </ul>
                </div>
            </td>
        </tr>`;
    }

    function renderRodape(page, pageSize, total, totalPages) {
        const inicio = total === 0 ? 0 : (page - 1) * pageSize + 1;
        const fim = Math.min(page * pageSize, total);
        document.getElementById('pagination-summary-cadastro').textContent = total ? `Resultados: ${inicio} - ${fim} de ${total}` : 'Resultados: 0';

        const item = (pagina, rotulo, extra = '') => `<a href="#" class="ui-paginacao-item ${extra}" data-page="${pagina}">${rotulo}</a>`;
        const partes = [item(page - 1, '<i class="bi bi-chevron-left"></i>', page <= 1 ? 'desabilitada' : '')];
        for (let n = 1; n <= totalPages; n++) {
            if (n === page) partes.push(`<span class="ui-paginacao-item ativa" aria-current="page">${n}</span>`);
            else if (n === 1 || n === totalPages || Math.abs(n - page) <= 2) partes.push(item(n, n));
            else if (Math.abs(n - page) === 3) partes.push('<span class="ui-paginacao-item desabilitada">…</span>');
        }
        partes.push(item(page + 1, '<i class="bi bi-chevron-right"></i>', page >= totalPages ? 'desabilitada' : ''));
        document.getElementById('cadastro-pagination').innerHTML = partes.join('');
    }

    async function carregarTabela() {
        btnLimpar.classList.toggle('d-none', !temFiltro());
        const p = parametrosUrl();
        history.replaceState(null, '', location.pathname + (p.toString() ? `?${p}` : ''));

        const consulta = new URLSearchParams();
        consulta.set('ativo', campoAtivo.value);
        const busca = campoBusca.value.trim();
        if (busca) consulta.set('search', busca);
        consulta.set('page', state.page);
        consulta.set('page_size', state.pageSize);
        consulta.set('sem_meta', '1');

        if (controlador) controlador.abort();
        controlador = new AbortController();
        lista.classList.add('ui-carregando');
        try {
            const resp = await fetch(`${API}?${consulta}`, { signal: controlador.signal, credentials: 'same-origin' });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(data.mensagem || data.error || 'Não foi possível carregar os conjuntos.');
            state.page = data.page;
            const results = data.results || [];
            state.itens = new Map(results.map(i => [String(i.id), i]));
            tbody.innerHTML = results.length ? results.map(linha).join('') :
                `<tr><td colspan="6" class="ui-vazio">Nenhum conjunto encontrado.${
                    temFiltro() ? '<div class="mt-2"><button type="button" class="ui-btn ui-btn-claro" data-conjuntos-limpar>Limpar filtros</button></div>' : ''
                }</td></tr>`;
            renderRodape(data.page, data.page_size, data.total_items, data.total_pages || 1);
        } catch (e) {
            if (e.name === 'AbortError') return;
            UI.toast(e.message, 'erro');
        } finally {
            lista.classList.remove('ui-carregando');
        }
    }

    function recarregar(voltarPrimeira = true) {
        if (voltarPrimeira) state.page = 1;
        return carregarTabela();
    }

    function limparFiltros() {
        campoAtivo.value = 'true';
        campoBusca.value = '';
        recarregar();
    }

    // ---------------- modal ----------------
    function abrirModal(item) {
        form.reset();
        UI.limparErros(form);
        const editando = !!item;
        c.id.value = editando ? item.id : '';
        c.codigo.value = editando ? item.codigo : '';
        c.descricao.value = editando ? (item.descricao || '') : '';
        c.quantidade.value = editando && item.quantidade != null ? item.quantidade : '';
        const labels = editando ? (item.carreta_labels || []) : [];
        blocoCarretas.classList.toggle('d-none', !editando);
        listaCarretas.innerHTML = labels.length
            ? labels.map(l => `<span class="ui-pill ui-pill-azul me-1 mb-1 d-inline-block">${escapeHtml(l)}</span>`).join('')
            : 'Nenhuma carreta vinculada.';
        titulo.textContent = editando ? `Editar conjunto ${item.codigo}` : 'Novo conjunto';
        btnSalvar.textContent = editando ? 'Salvar alterações' : 'Cadastrar conjunto';
        modal.show();
    }

    async function salvar(ev) {
        ev.preventDefault();
        if (Object.keys(UI.validarObrigatorios(form)).length) {
            UI.toast('Preencha os campos destacados.', 'erro');
            return;
        }
        const id = c.id.value;
        const dados = {
            codigo: c.codigo.value.trim(),
            descricao: c.descricao.value.trim(),
            quantidade: c.quantidade.value,
        };
        if (id) dados.id = Number(id);
        try {
            const r = await UI.enviar(API, dados, { metodo: id ? 'PATCH' : 'POST', botao: btnSalvar });
            modal.hide();
            UI.toast(r.mensagem || 'Conjunto salvo.');
            if (!id) {
                // mostra o conjunto recém-criado
                campoBusca.value = dados.codigo;
                campoAtivo.value = 'true';
                recarregar();
            } else {
                recarregar(false);
            }
        } catch (e) {
            if (e.erros && Object.keys(e.erros).length) UI.marcarErros(form, e.erros);
            UI.toast(e.message, 'erro');
        }
    }

    async function alternar(item) {
        const desativar = item.ativo;
        const ok = await UI.confirmar({
            titulo: `${desativar ? 'Desativar' : 'Ativar'} o conjunto ${item.codigo}?`,
            texto: item.descricao || '',
            botao: desativar ? 'Desativar' : 'Ativar',
            perigo: desativar,
        });
        if (!ok) return;
        try {
            const r = await UI.enviar(API, { id: item.id }, { metodo: 'PUT' });
            UI.toast(r.mensagem || 'Conjunto atualizado.');
            recarregar(false);
        } catch (e) {
            UI.toast(e.message, 'erro');
        }
    }

    // ---------------- eventos ----------------
    document.getElementById('btn-novo-conjunto').addEventListener('click', () => abrirModal(null));
    modalEl.addEventListener('shown.bs.modal', () => c.codigo.focus());
    form.addEventListener('submit', salvar);

    campoAtivo.addEventListener('change', () => recarregar());
    campoBusca.addEventListener('input', UI.debounce(() => {
        if (campoBusca.value.trim().length === 1) return; // espera ao menos 2 caracteres (ou vazio para limpar)
        recarregar();
    }, 300));
    campoPorPagina.addEventListener('change', () => { state.pageSize = Number(campoPorPagina.value); recarregar(); });
    btnLimpar.addEventListener('click', limparFiltros);

    lista.addEventListener('click', ev => {
        const pag = ev.target.closest('.ui-paginacao-item[data-page]');
        if (pag) {
            ev.preventDefault();
            if (pag.classList.contains('desabilitada')) return;
            state.page = Number(pag.dataset.page);
            carregarTabela().then(() => lista.scrollIntoView({ block: 'start', behavior: 'smooth' }));
            return;
        }
        if (ev.target.closest('[data-conjuntos-limpar]')) { limparFiltros(); return; }
        const editar = ev.target.closest('[data-conjunto-editar]');
        if (editar) { const item = state.itens.get(editar.dataset.conjuntoEditar); if (item) abrirModal(item); return; }
        const alt = ev.target.closest('[data-conjunto-alternar]');
        if (alt) { const item = state.itens.get(alt.dataset.conjuntoAlternar); if (item) alternar(item); }
    });

    carregarTabela();
});
