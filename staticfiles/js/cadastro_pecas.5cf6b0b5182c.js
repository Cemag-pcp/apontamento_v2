// Cadastro de peças — segue docs/padrao-telas.md (usa window.UI de static/js/ui-padrao.js).
document.addEventListener('DOMContentLoaded', () => {
    const app = document.getElementById('cadastro-pecas-estamparia-app');
    if (!app) return;

    const API = app.dataset.apiUrl;
    const SETOR_PADRAO = app.dataset.defaultSetorId || '';

    const campoSetor = document.getElementById('f-setor');
    const campoAtivo = document.getElementById('f-ativo');
    const campoBusca = document.getElementById('f-search');
    const btnLimpar = document.querySelector('#pecasFiltros [data-pecas-limpar]');
    const campoPorPagina = document.getElementById('page-size-cadastro');
    const lista = document.getElementById('pecasLista');
    const tbody = document.getElementById('pecas-cadastro-body');

    const modalEl = document.getElementById('cadastro-peca-modal');
    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    const form = document.getElementById('peca-form');
    const titulo = document.getElementById('cadastro-peca-modal-label');
    const btnSalvar = document.getElementById('create-peca-btn');
    const grupoSetores = document.getElementById('c-setores');
    const marcaSetores = document.getElementById('c-setores-obrigatorio');
    const c = {
        id: document.getElementById('c-id'),
        codigo: document.getElementById('c-codigo'),
        descricao: document.getElementById('c-descricao'),
        mp: document.getElementById('c-mp'),
        comprimento: document.getElementById('c-comprimento'),
        apelido: document.getElementById('c-apelido'),
        conjunto: document.getElementById('c-conjunto'),
        processo: document.getElementById('c-processo-1'),
    };

    // ?setor=todos guarda o "Todos os setores" (o padrão da tela é a estamparia)
    const inicial = new URLSearchParams(location.search);
    const setorUrl = inicial.get('setor');
    const state = {
        page: Number(inicial.get('page')) || 1,
        pageSize: Number(inicial.get('page_size')) || 25,
        setorInicial: setorUrl === 'todos' ? '' : (setorUrl || SETOR_PADRAO),
        meta: null,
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

    function setorAtual() {
        return state.meta ? campoSetor.value : state.setorInicial;
    }

    function temFiltro() {
        return !!(setorAtual() !== SETOR_PADRAO || campoAtivo.value !== 'true' || campoBusca.value.trim());
    }

    function parametrosUrl() {
        const p = new URLSearchParams();
        const setor = setorAtual();
        if (setor !== SETOR_PADRAO) p.set('setor', setor || 'todos');
        if (campoAtivo.value !== 'true') p.set('ativo', campoAtivo.value);
        const busca = campoBusca.value.trim();
        if (busca) p.set('search', busca);
        if (state.page > 1) p.set('page', state.page);
        if (state.pageSize !== 25) p.set('page_size', state.pageSize);
        return p;
    }

    // ---------------- opções dos selects (vêm junto com a lista) ----------------
    function preencherOpcoes(meta) {
        state.meta = meta;
        meta.setores.forEach(s => campoSetor.add(new Option(s.label, s.id)));
        campoSetor.value = state.setorInicial;

        c.conjunto.innerHTML = '<option value="">Sem conjunto</option>';
        meta.conjuntos.forEach(o => c.conjunto.add(new Option(o.label, o.id)));
        c.processo.innerHTML = '<option value="">Sem processo</option>';
        meta.maquinas.forEach(o => c.processo.add(new Option(o.label, o.id)));
        grupoSetores.innerHTML = meta.setores.map(s => `
            <div class="form-check">
                <input class="form-check-input" type="checkbox" name="setor_ids" value="${s.id}" id="c-setor-${s.id}">
                <label class="form-check-label" for="c-setor-${s.id}">${escapeHtml(s.label)}</label>
            </div>`).join('');

        if (window.jQuery && jQuery.fn.select2) {
            [c.conjunto, c.processo].forEach(sel => jQuery(sel).select2({
                theme: 'bootstrap-5',
                width: '100%',
                dropdownParent: jQuery(modalEl),
                language: { noResults: () => 'Nada encontrado' },
            }).on('change', () => UI.limparErros(sel.closest('.col-12, [class*="col-md"]') || form)));
        }
    }

    function valorSelect(sel, valor) {
        sel.value = valor == null ? '' : String(valor);
        if (window.jQuery && jQuery(sel).data('select2')) jQuery(sel).trigger('change.select2');
    }

    // ---------------- tabela ----------------
    function linha(item) {
        const ativa = item.ativo;
        return `
        <tr>
            <td class="ui-destaque">${escapeHtml(item.codigo)}</td>
            <td>${item.descricao ? escapeHtml(item.descricao) : traco}</td>
            <td>${item.materia_prima ? escapeHtml(item.materia_prima) : traco}</td>
            <td class="ui-num">${item.comprimento != null ? escapeHtml(String(item.comprimento).replace('.', ',')) : traco}</td>
            <td>${item.apelido ? escapeHtml(item.apelido) : traco}</td>
            <td>${(item.setor_nomes || []).map(n => `<span class="ui-pill ui-pill-azul me-1">${escapeHtml(n)}</span>`).join('') || traco}</td>
            <td>${item.conjunto_display ? escapeHtml(item.conjunto_display) : traco}</td>
            <td>${item.processo_1_nome ? escapeHtml(item.processo_1_nome) : traco}</td>
            <td>${ativa ? '<span class="ui-pill ui-pill-verde">Ativa</span>' : '<span class="ui-pill ui-pill-cinza">Inativa</span>'}</td>
            <td class="text-end">
                <div class="dropdown">
                    <button type="button" class="ui-acoes" data-bs-toggle="dropdown" data-bs-popper-config='{"strategy":"fixed"}' aria-expanded="false" aria-label="Ações de ${escapeHtml(item.codigo)}">
                        <i class="bi bi-three-dots"></i>
                    </button>
                    <ul class="dropdown-menu dropdown-menu-end ui-menu">
                        <li><button type="button" class="dropdown-item" data-peca-editar="${item.id}"><i class="bi bi-pencil"></i> Editar</button></li>
                        <li><hr class="dropdown-divider"></li>
                        <li><button type="button" class="dropdown-item ${ativa ? 'text-danger' : 'text-success'}" data-peca-alternar="${item.id}">
                            <i class="bi ${ativa ? 'bi-slash-circle' : 'bi-check-circle'}"></i> ${ativa ? 'Desativar' : 'Ativar'}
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
        const setor = setorAtual();
        if (setor) consulta.set('setor', setor);
        consulta.set('ativo', campoAtivo.value);
        const busca = campoBusca.value.trim();
        if (busca) consulta.set('search', busca);
        consulta.set('page', state.page);
        consulta.set('page_size', state.pageSize);
        if (state.meta) consulta.set('sem_meta', '1');

        if (controlador) controlador.abort();
        controlador = new AbortController();
        lista.classList.add('ui-carregando');
        try {
            const resp = await fetch(`${API}?${consulta}`, { signal: controlador.signal, credentials: 'same-origin' });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(data.mensagem || data.error || 'Não foi possível carregar as peças.');
            if (!state.meta && data.meta) preencherOpcoes(data.meta);
            state.page = data.page;
            const results = data.results || [];
            state.itens = new Map(results.map(i => [String(i.id), i]));
            tbody.innerHTML = results.length ? results.map(linha).join('') :
                `<tr><td colspan="10" class="ui-vazio">Nenhuma peça encontrada.${
                    temFiltro() ? '<div class="mt-2"><button type="button" class="ui-btn ui-btn-claro" data-pecas-limpar>Limpar filtros</button></div>' : ''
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
        campoSetor.value = '';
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
        c.mp.value = editando ? (item.materia_prima || '') : '';
        c.comprimento.value = editando && item.comprimento != null ? item.comprimento : '';
        c.apelido.value = editando ? (item.apelido || '') : '';
        valorSelect(c.conjunto, editando ? item.conjunto_id : '');
        valorSelect(c.processo, editando ? item.processo_1_id : '');
        const setoresMarcados = new Set((editando ? item.setor_ids : [setorAtual() || SETOR_PADRAO]).map(String));
        grupoSetores.querySelectorAll('input[name="setor_ids"]').forEach(chk => { chk.checked = setoresMarcados.has(chk.value); });
        // setor é obrigatório só no cadastro (na edição, sem setor marcado mantém os atuais)
        if (editando) grupoSetores.removeAttribute('data-ui-obrigatorio');
        else grupoSetores.setAttribute('data-ui-obrigatorio', 'setor_ids');
        marcaSetores.classList.toggle('d-none', editando);
        titulo.textContent = editando ? `Editar peça ${item.codigo}` : 'Nova peça';
        btnSalvar.textContent = editando ? 'Salvar alterações' : 'Cadastrar peça';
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
            materia_prima: c.mp.value.trim(),
            comprimento: c.comprimento.value === '' ? '' : Number(c.comprimento.value),
            apelido: c.apelido.value.trim(),
            conjunto_id: c.conjunto.value,
            processo_1_id: c.processo.value,
            setor_ids: [...grupoSetores.querySelectorAll('input:checked')].map(chk => Number(chk.value)),
        };
        if (id) dados.id = Number(id);
        try {
            const r = await UI.enviar(API, dados, { metodo: id ? 'PATCH' : 'POST', botao: btnSalvar });
            modal.hide();
            UI.toast(r.mensagem || 'Peça salva.');
            if (!id) {
                // mostra a peça recém-criada
                campoBusca.value = dados.codigo;
                campoSetor.value = '';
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
            titulo: `${desativar ? 'Desativar' : 'Ativar'} a peça ${item.codigo}?`,
            texto: item.descricao || '',
            botao: desativar ? 'Desativar' : 'Ativar',
            perigo: desativar,
        });
        if (!ok) return;
        try {
            const r = await UI.enviar(API, { id: item.id }, { metodo: 'PUT' });
            UI.toast(r.mensagem || 'Peça atualizada.');
            recarregar(false);
        } catch (e) {
            UI.toast(e.message, 'erro');
        }
    }

    // ---------------- eventos ----------------
    document.getElementById('btn-nova-peca').addEventListener('click', () => abrirModal(null));
    modalEl.addEventListener('shown.bs.modal', () => c.codigo.focus());
    form.addEventListener('submit', salvar);

    [campoSetor, campoAtivo].forEach(campo => campo.addEventListener('change', () => recarregar()));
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
        if (ev.target.closest('[data-pecas-limpar]')) { limparFiltros(); return; }
        const editar = ev.target.closest('[data-peca-editar]');
        if (editar) { const item = state.itens.get(editar.dataset.pecaEditar); if (item) abrirModal(item); return; }
        const alt = ev.target.closest('[data-peca-alternar]');
        if (alt) { const item = state.itens.get(alt.dataset.pecaAlternar); if (item) alternar(item); }
    });

    carregarTabela();
});
