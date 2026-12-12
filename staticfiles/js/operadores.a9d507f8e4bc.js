// Cadastro de operadores — segue docs/padrao-telas.md (usa window.UI de static/js/ui-padrao.js).
// A lista inteira vem de uma vez da API; filtro, busca e paginação acontecem aqui, sem recarregar.
const API_LISTA = '/cadastro/api/operadores/';
const API_SETORES = '/cadastro/api/setores/';
const API_NOVO = '/cadastro/add/operador/';
const apiOperador = id => `/cadastro/edit/operador/${id}/`;

const campoSetor = document.getElementById('filtroOperadorSetor');
const campoStatus = document.getElementById('filtroOperadorStatus');
const campoBusca = document.getElementById('filtroOperadorBusca');
const btnLimpar = document.querySelector('#operadoresFiltros [data-operadores-limpar]');
const campoPorPagina = document.getElementById('rowsPerPage');
const lista = document.getElementById('operadoresLista');
const tbody = document.getElementById('operatorsTableBody');

const modalEl = document.getElementById('operadorModal');
const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
const form = document.getElementById('formOperador');
const titulo = document.getElementById('operadorModalLabel');
const campoId = document.getElementById('operadorId');
const campoMatricula = document.getElementById('operadorMatricula');
const campoNome = document.getElementById('operadorNome');
const campoSetorForm = document.getElementById('operadorSetor');
const btnSalvar = document.getElementById('btnSalvarOperador');

const inicial = new URLSearchParams(location.search);
const state = {
    operadores: [],
    page: Number(inicial.get('page')) || 1,
    pageSize: Number(inicial.get('page_size')) || 20,
};
campoStatus.value = inicial.get('status') || '';
campoBusca.value = inicial.get('search') || '';
campoPorPagina.value = String(state.pageSize);

function escapeHtml(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function normalizar(valor) {
    return String(valor ?? '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().trim();
}

function temFiltro() {
    return !!(campoSetor.value || campoStatus.value || campoBusca.value.trim());
}

function atualizarUrl() {
    const p = new URLSearchParams();
    if (campoSetor.value) p.set('setor', campoSetor.value);
    if (campoStatus.value) p.set('status', campoStatus.value);
    const busca = campoBusca.value.trim();
    if (busca) p.set('search', busca);
    if (state.page > 1) p.set('page', state.page);
    if (state.pageSize !== 20) p.set('page_size', state.pageSize);
    history.replaceState(null, '', location.pathname + (p.toString() ? `?${p}` : ''));
}

function filtrados() {
    const busca = normalizar(campoBusca.value);
    return state.operadores.filter(o =>
        (!busca || normalizar(o.nome).includes(busca) || normalizar(o.matricula).includes(busca)) &&
        (!campoSetor.value || String(o.setor_id) === campoSetor.value) &&
        (!campoStatus.value || o.status === campoStatus.value));
}

function linha(o) {
    const ativo = o.status === 'ativo';
    return `
    <tr>
        <td class="ui-destaque">${escapeHtml(o.matricula)}</td>
        <td>${escapeHtml(o.nome)}</td>
        <td><span class="ui-pill ui-pill-azul">${escapeHtml(o.setor)}</span></td>
        <td>${ativo ? '<span class="ui-pill ui-pill-verde">Ativo</span>' : '<span class="ui-pill ui-pill-cinza">Inativo</span>'}</td>
        <td class="text-end">
            <div class="dropdown">
                <button type="button" class="ui-acoes" data-bs-toggle="dropdown" data-bs-popper-config='{"strategy":"fixed"}' aria-expanded="false" aria-label="Ações de ${escapeHtml(o.nome)}">
                    <i class="bi bi-three-dots"></i>
                </button>
                <ul class="dropdown-menu dropdown-menu-end ui-menu">
                    <li><button type="button" class="dropdown-item" data-operador-editar="${o.id}"><i class="bi bi-pencil"></i> Editar</button></li>
                    ${ativo ? `<li><hr class="dropdown-divider"></li>
                    <li><button type="button" class="dropdown-item text-danger" data-operador-desativar="${o.id}"><i class="bi bi-slash-circle"></i> Desativar</button></li>` : ''}
                </ul>
            </div>
        </td>
    </tr>`;
}

function renderRodape(total, totalPages) {
    const { page, pageSize } = state;
    const inicio = total === 0 ? 0 : (page - 1) * pageSize + 1;
    const fim = Math.min(page * pageSize, total);
    document.getElementById('operatorsTableSummary').textContent = total ? `Resultados: ${inicio} - ${fim} de ${total}` : 'Resultados: 0';

    const item = (pagina, rotulo, extra = '') => `<a href="#" class="ui-paginacao-item ${extra}" data-page="${pagina}">${rotulo}</a>`;
    const partes = [item(page - 1, '<i class="bi bi-chevron-left"></i>', page <= 1 ? 'desabilitada' : '')];
    for (let n = 1; n <= totalPages; n++) {
        if (n === page) partes.push(`<span class="ui-paginacao-item ativa" aria-current="page">${n}</span>`);
        else if (n === 1 || n === totalPages || Math.abs(n - page) <= 2) partes.push(item(n, n));
        else if (Math.abs(n - page) === 3) partes.push('<span class="ui-paginacao-item desabilitada">…</span>');
    }
    partes.push(item(page + 1, '<i class="bi bi-chevron-right"></i>', page >= totalPages ? 'desabilitada' : ''));
    document.getElementById('operatorsPagination').innerHTML = partes.join('');
}

function render() {
    btnLimpar.classList.toggle('d-none', !temFiltro());
    const itens = filtrados();
    const totalPages = Math.max(1, Math.ceil(itens.length / state.pageSize));
    state.page = Math.min(Math.max(1, state.page), totalPages);
    atualizarUrl();

    const visiveis = itens.slice((state.page - 1) * state.pageSize, state.page * state.pageSize);
    tbody.innerHTML = visiveis.length ? visiveis.map(linha).join('') :
        `<tr><td colspan="5" class="ui-vazio">Nenhum operador encontrado.${
            temFiltro() ? '<div class="mt-2"><button type="button" class="ui-btn ui-btn-claro" data-operadores-limpar>Limpar filtros</button></div>' : ''
        }</td></tr>`;
    renderRodape(itens.length, totalPages);
}

async function carregarOperadores() {
    lista.classList.add('ui-carregando');
    try {
        const resp = await fetch(API_LISTA, { credentials: 'same-origin' });
        if (!resp.ok) throw new Error('Não foi possível carregar os operadores.');
        const data = await resp.json();
        state.operadores = (data.operadores || []).sort((a, b) => a.nome.localeCompare(b.nome, 'pt-BR'));
        render();
    } catch (e) {
        UI.toast(e.message, 'erro');
    } finally {
        lista.classList.remove('ui-carregando');
    }
}

async function carregarSetores() {
    try {
        const resp = await fetch(API_SETORES, { credentials: 'same-origin' });
        const data = await resp.json();
        (data.setores || []).sort((a, b) => a.nome.localeCompare(b.nome, 'pt-BR')).forEach(s => {
            campoSetor.add(new Option(s.nome, s.id));
            campoSetorForm.add(new Option(s.nome, s.id));
        });
        campoSetor.value = inicial.get('setor') || '';
    } catch (e) {
        UI.toast('Não foi possível carregar os setores.', 'erro');
    }
}

function limparFiltros() {
    campoSetor.value = '';
    campoStatus.value = '';
    campoBusca.value = '';
    state.page = 1;
    render();
}

// ---------------- modal ----------------
function abrirModal(operador) {
    form.reset();
    UI.limparErros(form);
    const editando = !!operador;
    campoId.value = editando ? operador.id : '';
    campoMatricula.value = editando ? operador.matricula : '';
    campoNome.value = editando ? operador.nome : '';
    campoSetorForm.value = editando ? String(operador.setor_id) : '';
    titulo.textContent = editando ? `Editar operador ${operador.nome}` : 'Novo operador';
    btnSalvar.textContent = editando ? 'Salvar alterações' : 'Cadastrar operador';
    modal.show();
}

async function salvar(ev) {
    ev.preventDefault();
    if (Object.keys(UI.validarObrigatorios(form)).length) {
        UI.toast('Preencha os campos destacados.', 'erro');
        return;
    }
    const id = campoId.value;
    const dados = { matricula: campoMatricula.value.trim(), nome: campoNome.value.trim(), setor: campoSetorForm.value };
    try {
        const r = await UI.enviar(id ? apiOperador(id) : API_NOVO, dados, { metodo: id ? 'PUT' : 'POST', botao: btnSalvar });
        modal.hide();
        UI.toast(r.mensagem || 'Operador salvo.');
        if (!id) {
            // mostra o operador recém-cadastrado
            campoBusca.value = dados.matricula;
            campoSetor.value = '';
            campoStatus.value = '';
            state.page = 1;
        }
        await carregarOperadores();
    } catch (e) {
        if (e.erros && Object.keys(e.erros).length) UI.marcarErros(form, e.erros);
        UI.toast(e.message, 'erro');
    }
}

async function desativar(operador) {
    const ok = await UI.confirmar({
        titulo: `Desativar o operador ${operador.nome}?`,
        texto: `Matrícula ${operador.matricula} · ${operador.setor}. Pela tela não é possível reativar depois.`,
        botao: 'Desativar',
        perigo: true,
    });
    if (!ok) return;
    try {
        const r = await UI.enviar(apiOperador(operador.id), null, { metodo: 'PATCH' });
        UI.toast(r.mensagem || 'Operador desativado.');
        await carregarOperadores();
    } catch (e) {
        UI.toast(e.message, 'erro');
    }
}

const porId = id => state.operadores.find(o => String(o.id) === String(id));

// ---------------- eventos ----------------
document.getElementById('addOperador').addEventListener('click', () => abrirModal(null));
modalEl.addEventListener('shown.bs.modal', () => campoMatricula.focus());
form.addEventListener('submit', salvar);

[campoSetor, campoStatus].forEach(c => c.addEventListener('change', () => { state.page = 1; render(); }));
campoBusca.addEventListener('input', UI.debounce(() => { state.page = 1; render(); }, 200));
campoPorPagina.addEventListener('change', () => { state.pageSize = Number(campoPorPagina.value); state.page = 1; render(); });
btnLimpar.addEventListener('click', limparFiltros);

lista.addEventListener('click', ev => {
    const pag = ev.target.closest('.ui-paginacao-item[data-page]');
    if (pag) {
        ev.preventDefault();
        if (pag.classList.contains('desabilitada')) return;
        state.page = Number(pag.dataset.page);
        render();
        lista.scrollIntoView({ block: 'start', behavior: 'smooth' });
        return;
    }
    if (ev.target.closest('[data-operadores-limpar]')) { limparFiltros(); return; }
    const editar = ev.target.closest('[data-operador-editar]');
    if (editar) { const o = porId(editar.dataset.operadorEditar); if (o) abrirModal(o); return; }
    const desat = ev.target.closest('[data-operador-desativar]');
    if (desat) { const o = porId(desat.dataset.operadorDesativar); if (o) desativar(o); }
});

(async () => {
    await carregarSetores();
    await carregarOperadores();
})();
