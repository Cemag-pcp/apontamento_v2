// Carretas explodidas — segue docs/padrao-telas.md (usa window.UI de static/js/ui-padrao.js).
document.addEventListener('DOMContentLoaded', () => {
    const app = document.getElementById('carretas-explodidas-app');
    if (!app) return;

    const API = app.dataset.apiUrl;
    const CAMPOS = [
        'grupo1', 'grupo2', 'codigo_peca', 'descricao_peca', 'mp_peca', 'total_peca',
        'conjunto_peca', 'primeiro_processo', 'segundo_processo', 'carreta', 'grupo', 'peso',
    ];

    const campoCarreta = document.getElementById('f-carreta');
    const campoBusca = document.getElementById('f-search');
    const btnLimpar = document.querySelector('#explodidasFiltros [data-explodidas-limpar]');
    const campoPorPagina = document.getElementById('page-size-select');
    const lista = document.getElementById('explodidasLista');
    const tbody = document.getElementById('table-body');
    const datalist = document.getElementById('carretas-datalist');

    const modalEl = document.getElementById('carreta-explodida-modal');
    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    const form = document.getElementById('explodida-form');
    const titulo = document.getElementById('carreta-explodida-modal-label');
    const btnSalvar = document.getElementById('save-modal-btn');
    const campoId = document.getElementById('m-id');
    const campo = nome => document.getElementById(`m-${nome}`);

    const inicial = new URLSearchParams(location.search);
    const state = {
        page: Number(inicial.get('page')) || 1,
        pageSize: Number(inicial.get('page_size')) || 25,
        carretaInicial: inicial.get('carreta') || '',
        carretas: null,
        itens: new Map(),
    };
    campoBusca.value = inicial.get('search') || '';
    campoPorPagina.value = String(state.pageSize);

    let controlador = null;
    const temSelect2 = () => !!(window.jQuery && jQuery.fn.select2);

    const escapeHtml = valor => String(valor ?? '')
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    const traco = '<span class="ui-cinza">-</span>';
    const texto = v => (v ? escapeHtml(v) : traco);

    function carretaAtual() {
        return state.carretas ? campoCarreta.value : state.carretaInicial;
    }

    function temFiltro() {
        return !!(carretaAtual() || campoBusca.value.trim());
    }

    function parametrosUrl() {
        const p = new URLSearchParams();
        if (carretaAtual()) p.set('carreta', carretaAtual());
        const busca = campoBusca.value.trim();
        if (busca) p.set('search', busca);
        if (state.page > 1) p.set('page', state.page);
        if (state.pageSize !== 25) p.set('page_size', state.pageSize);
        return p;
    }

    // ---------------- lista de carretas (filtro e sugestões do modal) ----------------
    function preencherCarretas(carretas) {
        state.carretas = carretas;
        carretas.forEach(c => campoCarreta.add(new Option(c, c)));
        if (state.carretaInicial && !carretas.includes(state.carretaInicial)) {
            campoCarreta.add(new Option(state.carretaInicial, state.carretaInicial));
        }
        campoCarreta.value = state.carretaInicial;
        datalist.innerHTML = carretas.map(c => `<option value="${escapeHtml(c)}"></option>`).join('');
        if (temSelect2()) {
            jQuery(campoCarreta).select2({
                theme: 'bootstrap-5',
                width: '100%',
                language: { noResults: () => 'Nenhuma carreta encontrada' },
            }).on('change', () => recarregar());
        } else {
            campoCarreta.addEventListener('change', () => recarregar());
        }
    }

    function definirCarreta(valor) {
        if (valor && ![...campoCarreta.options].some(o => o.value === valor)) campoCarreta.add(new Option(valor, valor));
        campoCarreta.value = valor;
        if (temSelect2()) jQuery(campoCarreta).trigger('change.select2');
    }

    // ---------------- tabela ----------------
    function linha(item) {
        const nome = `${item.codigo_peca || 'registro'} da carreta ${item.carreta || '-'}`;
        return `
        <tr>
            <td class="ui-destaque">${texto(item.carreta)}</td>
            <td>${texto(item.codigo_peca)}</td>
            <td>${texto(item.descricao_peca)}</td>
            <td class="ui-num">${texto(item.total_peca)}</td>
            <td>${texto(item.grupo1)}</td>
            <td>${texto(item.grupo2)}</td>
            <td>${texto(item.grupo)}</td>
            <td>${texto(item.primeiro_processo)}</td>
            <td>${texto(item.segundo_processo)}</td>
            <td class="text-end">
                <div class="dropdown">
                    <button type="button" class="ui-acoes" data-bs-toggle="dropdown" data-bs-popper-config='{"strategy":"fixed"}' aria-expanded="false" aria-label="Ações de ${escapeHtml(nome)}">
                        <i class="bi bi-three-dots"></i>
                    </button>
                    <ul class="dropdown-menu dropdown-menu-end ui-menu">
                        <li><button type="button" class="dropdown-item" data-explodida-editar="${item.id}"><i class="bi bi-pencil"></i> Editar</button></li>
                        <li><hr class="dropdown-divider"></li>
                        <li><button type="button" class="dropdown-item text-danger" data-explodida-excluir="${item.id}"><i class="bi bi-trash"></i> Excluir</button></li>
                    </ul>
                </div>
            </td>
        </tr>`;
    }

    function renderRodape(page, pageSize, total, totalPages) {
        const inicio = total === 0 ? 0 : (page - 1) * pageSize + 1;
        const fim = Math.min(page * pageSize, total);
        const fmt = n => n.toLocaleString('pt-BR');
        document.getElementById('pagination-summary').textContent = total ? `Resultados: ${fmt(inicio)} - ${fmt(fim)} de ${fmt(total)}` : 'Resultados: 0';

        const item = (pagina, rotulo, extra = '') => `<a href="#" class="ui-paginacao-item ${extra}" data-page="${pagina}">${rotulo}</a>`;
        const partes = [item(page - 1, '<i class="bi bi-chevron-left"></i>', page <= 1 ? 'desabilitada' : '')];
        // com muitas páginas, monta só as próximas da atual (não percorre as ~22 mil)
        const paginas = new Set([1, totalPages]);
        for (let n = Math.max(1, page - 2); n <= Math.min(totalPages, page + 2); n++) paginas.add(n);
        let anterior = 0;
        [...paginas].sort((a, b) => a - b).forEach(n => {
            if (n - anterior > 1) partes.push('<span class="ui-paginacao-item desabilitada">…</span>');
            partes.push(n === page ? `<span class="ui-paginacao-item ativa" aria-current="page">${n}</span>` : item(n, n));
            anterior = n;
        });
        partes.push(item(page + 1, '<i class="bi bi-chevron-right"></i>', page >= totalPages ? 'desabilitada' : ''));
        document.getElementById('carretas-pagination').innerHTML = partes.join('');
    }

    async function carregarTabela() {
        btnLimpar.classList.toggle('d-none', !temFiltro());
        const p = parametrosUrl();
        history.replaceState(null, '', location.pathname + (p.toString() ? `?${p}` : ''));

        const consulta = new URLSearchParams();
        const carreta = carretaAtual();
        if (carreta) { consulta.set('carreta', carreta); consulta.set('carreta_exata', '1'); }
        const busca = campoBusca.value.trim();
        if (busca) consulta.set('search', busca);
        consulta.set('page', state.page);
        consulta.set('page_size', state.pageSize);
        if (state.carretas) consulta.set('sem_meta', '1');

        if (controlador) controlador.abort();
        controlador = new AbortController();
        lista.classList.add('ui-carregando');
        try {
            const resp = await fetch(`${API}?${consulta}`, { signal: controlador.signal, credentials: 'same-origin' });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(data.mensagem || data.error || 'Não foi possível carregar os registros.');
            if (!state.carretas && data.meta) preencherCarretas(data.meta.carretas || []);
            state.page = data.page;
            const results = data.results || [];
            state.itens = new Map(results.map(i => [String(i.id), i]));
            tbody.innerHTML = results.length ? results.map(linha).join('') :
                `<tr><td colspan="10" class="ui-vazio">Nenhum registro encontrado.${
                    temFiltro() ? '<div class="mt-2"><button type="button" class="ui-btn ui-btn-claro" data-explodidas-limpar>Limpar filtros</button></div>' : ''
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
        definirCarreta('');
        campoBusca.value = '';
        recarregar();
    }

    // ---------------- modal ----------------
    function abrirModal(item) {
        form.reset();
        UI.limparErros(form);
        const editando = !!item;
        campoId.value = editando ? item.id : '';
        CAMPOS.forEach(nome => { campo(nome).value = editando ? (item[nome] || '') : ''; });
        if (!editando && carretaAtual()) campo('carreta').value = carretaAtual();
        titulo.textContent = editando ? `Editar peça ${item.codigo_peca || ''} da carreta ${item.carreta || ''}` : 'Nova peça na carreta';
        btnSalvar.textContent = editando ? 'Salvar alterações' : 'Adicionar peça';
        modal.show();
    }

    async function salvar(ev) {
        ev.preventDefault();
        if (Object.keys(UI.validarObrigatorios(form)).length) {
            UI.toast('Preencha os campos destacados.', 'erro');
            return;
        }
        const id = campoId.value;
        const dados = {};
        CAMPOS.forEach(nome => { dados[nome] = campo(nome).value.trim(); });
        if (id) dados.id = Number(id);
        try {
            const r = await UI.enviar(API, dados, { metodo: id ? 'PATCH' : 'POST', botao: btnSalvar });
            modal.hide();
            UI.toast(r.mensagem || 'Registro salvo.');
            if (!id) {
                // mostra a peça recém-adicionada
                if (state.carretas && !state.carretas.includes(dados.carreta)) {
                    state.carretas.push(dados.carreta);
                    datalist.insertAdjacentHTML('beforeend', `<option value="${escapeHtml(dados.carreta)}"></option>`);
                }
                definirCarreta(dados.carreta);
                campoBusca.value = dados.codigo_peca;
                recarregar();
            } else {
                recarregar(false);
            }
        } catch (e) {
            if (e.erros && Object.keys(e.erros).length) UI.marcarErros(form, e.erros);
            UI.toast(e.message, 'erro');
        }
    }

    async function excluir(item) {
        const ok = await UI.confirmar({
            titulo: `Excluir a peça ${item.codigo_peca || ''} da carreta ${item.carreta || ''}?`,
            texto: `${item.descricao_peca || ''}${item.descricao_peca ? ' — ' : ''}Esta ação não pode ser desfeita.`,
            botao: 'Excluir',
            perigo: true,
        });
        if (!ok) return;
        try {
            const r = await UI.enviar(API, { id: item.id }, { metodo: 'DELETE' });
            UI.toast(r.mensagem || 'Registro excluído.');
            recarregar(false);
        } catch (e) {
            UI.toast(e.message, 'erro');
        }
    }

    // ---------------- eventos ----------------
    document.getElementById('btn-novo-registro').addEventListener('click', () => abrirModal(null));
    modalEl.addEventListener('shown.bs.modal', () => (campo('carreta').value ? campo('codigo_peca') : campo('carreta')).focus());
    form.addEventListener('submit', salvar);

    campoBusca.addEventListener('input', UI.debounce(() => {
        if (campoBusca.value.trim().length === 1) return; // espera ao menos 2 caracteres (ou vazio para limpar)
        recarregar();
    }, 400));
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
        if (ev.target.closest('[data-explodidas-limpar]')) { limparFiltros(); return; }
        const editar = ev.target.closest('[data-explodida-editar]');
        if (editar) { const item = state.itens.get(editar.dataset.explodidaEditar); if (item) abrirModal(item); return; }
        const exc = ev.target.closest('[data-explodida-excluir]');
        if (exc) { const item = state.itens.get(exc.dataset.explodidaExcluir); if (item) excluir(item); }
    });

    carregarTabela();
});
