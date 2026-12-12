// Cadastro de máquinas — segue docs/padrao-telas.md (usa window.UI de static/js/ui-padrao.js).
const API = '/cadastro/api/maquinas/';

const filtros = document.getElementById('maquinasFiltros');
const campoSetor = document.getElementById('filtroSetor');
const campoTipo = document.getElementById('filtroTipo');
const campoAtivo = document.getElementById('filtroAtivo');
const campoBusca = filtros.querySelector('[name="search"]');
const btnLimpar = filtros.querySelector('[data-maquinas-limpar]');
const campoPorPagina = document.getElementById('rowsPerPage');
const lista = document.getElementById('maquinasLista');
const tbody = document.getElementById('maquinasTableBody');

const modalEl = document.getElementById('maquinaModal');
const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
const form = document.getElementById('formMaquina');
const titulo = document.getElementById('maquinaModalLabel');
const campoId = document.getElementById('maquinaId');
const campoNome = document.getElementById('maquinaNome');
const campoSetorForm = document.getElementById('maquinaSetor');
const campoTipoForm = document.getElementById('maquinaTipo');
const btnSalvar = document.getElementById('btnSalvarMaquina');

const inicial = new URLSearchParams(location.search);
const state = {
    page: Number(inicial.get('page')) || 1,
    pageSize: Number(inicial.get('page_size')) || 20,
    setoresCarregados: false,
};
campoTipo.value = inicial.get('tipo') || '';
campoAtivo.value = inicial.get('ativo') || 'true';
campoBusca.value = inicial.get('search') || '';
campoPorPagina.value = String(state.pageSize);

let controlador = null;

function escapeHtml(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function tipoLabel(tipo) {
    return tipo === 'maquina' ? 'Máquina' : tipo === 'processo' ? 'Processo' : tipo;
}

function temFiltro() {
    return !!(campoSetor.value || campoTipo.value || campoAtivo.value !== 'true' || campoBusca.value.trim());
}

function parametros() {
    const p = new URLSearchParams();
    if (campoSetor.value) p.set('setor', campoSetor.value);
    if (campoTipo.value) p.set('tipo', campoTipo.value);
    if (campoAtivo.value !== 'true') p.set('ativo', campoAtivo.value);
    const busca = campoBusca.value.trim();
    if (busca) p.set('search', busca);
    if (state.page > 1) p.set('page', state.page);
    if (state.pageSize !== 20) p.set('page_size', state.pageSize);
    return p;
}

function popularSetores(setores) {
    const selecionado = inicial.get('setor') || '';
    setores.forEach(s => {
        campoSetor.add(new Option(s.nome, s.id));
        campoSetorForm.add(new Option(s.nome, s.id));
    });
    campoSetor.value = selecionado;
}

function renderTabela(results) {
    if (!results.length) {
        tbody.innerHTML = `<tr><td colspan="5" class="ui-vazio">Nenhuma máquina encontrada.${
            temFiltro() ? '<div class="mt-2"><button type="button" class="ui-btn ui-btn-claro" data-maquinas-limpar>Limpar filtros</button></div>' : ''
        }</td></tr>`;
        return;
    }
    tbody.innerHTML = results.map(m => {
        const ativa = m.ativo;
        return `
        <tr>
            <td class="ui-destaque">${escapeHtml(m.nome)}</td>
            <td><span class="ui-pill ui-pill-azul">${escapeHtml(m.setor_nome)}</span></td>
            <td><span class="ui-pill ui-pill-cinza">${escapeHtml(tipoLabel(m.tipo))}</span></td>
            <td>${ativa ? '<span class="ui-pill ui-pill-verde">Ativa</span>' : '<span class="ui-pill ui-pill-cinza">Inativa</span>'}</td>
            <td class="text-end">
                <div class="dropdown">
                    <button type="button" class="ui-acoes" data-bs-toggle="dropdown" data-bs-popper-config='{"strategy":"fixed"}' aria-expanded="false" aria-label="Ações de ${escapeHtml(m.nome)}">
                        <i class="bi bi-three-dots"></i>
                    </button>
                    <ul class="dropdown-menu dropdown-menu-end ui-menu">
                        <li>
                            <button type="button" class="dropdown-item" data-maquina-editar
                                data-id="${m.id}" data-nome="${escapeHtml(m.nome)}" data-setor="${m.setor_id}" data-tipo="${escapeHtml(m.tipo)}">
                                <i class="bi bi-pencil"></i> Editar
                            </button>
                        </li>
                        <li><hr class="dropdown-divider"></li>
                        <li>
                            <button type="button" class="dropdown-item ${ativa ? 'text-danger' : 'text-success'}" data-maquina-alternar
                                data-id="${m.id}" data-nome="${escapeHtml(m.nome)}" data-ativo="${ativa ? '1' : '0'}">
                                <i class="bi ${ativa ? 'bi-slash-circle' : 'bi-check-circle'}"></i> ${ativa ? 'Desativar' : 'Ativar'}
                            </button>
                        </li>
                    </ul>
                </div>
            </td>
        </tr>`;
    }).join('');
}

function renderRodape(page, pageSize, total, totalPages) {
    const inicio = total === 0 ? 0 : (page - 1) * pageSize + 1;
    const fim = Math.min(page * pageSize, total);
    document.getElementById('maquinasSummary').textContent = total ? `Resultados: ${inicio} - ${fim} de ${total}` : 'Resultados: 0';

    const item = (pagina, rotulo, extra = '') =>
        `<a href="#" class="ui-paginacao-item ${extra}" data-page="${pagina}">${rotulo}</a>`;
    const partes = [item(page - 1, '<i class="bi bi-chevron-left"></i>', page <= 1 ? 'desabilitada' : '')];
    for (let n = 1; n <= totalPages; n++) {
        if (n === page) partes.push(`<span class="ui-paginacao-item ativa" aria-current="page">${n}</span>`);
        else if (n === 1 || n === totalPages || Math.abs(n - page) <= 2) partes.push(item(n, n));
        else if (Math.abs(n - page) === 3) partes.push('<span class="ui-paginacao-item desabilitada">…</span>');
    }
    partes.push(item(page + 1, '<i class="bi bi-chevron-right"></i>', page >= totalPages ? 'desabilitada' : ''));
    document.getElementById('maquinasPagination').innerHTML = partes.join('');
}

async function carregarTabela() {
    btnLimpar.classList.toggle('d-none', !temFiltro());
    const p = parametros();
    history.replaceState(null, '', location.pathname + (p.toString() ? `?${p}` : ''));

    const consulta = new URLSearchParams(p);
    consulta.set('ativo', campoAtivo.value);
    consulta.set('page', state.page);
    consulta.set('page_size', state.pageSize);

    if (controlador) controlador.abort();
    controlador = new AbortController();
    lista.classList.add('ui-carregando');
    try {
        const resp = await fetch(`${API}?${consulta}`, { signal: controlador.signal, credentials: 'same-origin' });
        if (!resp.ok) throw new Error('Não foi possível carregar as máquinas.');
        const data = await resp.json();
        if (!state.setoresCarregados && data.meta?.setores) {
            state.setoresCarregados = true;
            popularSetores(data.meta.setores);
            // o setor da URL só existe depois de carregar a lista de setores
            if (campoSetor.value) return carregarTabela();
        }
        state.page = data.page;
        renderTabela(data.results || []);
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
    campoTipo.value = '';
    campoAtivo.value = 'true';
    campoBusca.value = '';
    recarregar();
}

// ---------------- modal ----------------
function abrirModal(d) {
    form.reset();
    UI.limparErros(form);
    const editando = !!d;
    campoId.value = editando ? d.id : '';
    campoNome.value = editando ? d.nome : '';
    campoSetorForm.value = editando ? d.setor : '';
    campoTipoForm.value = editando ? d.tipo : '';
    titulo.textContent = editando ? `Editar máquina ${d.nome}` : 'Nova máquina';
    btnSalvar.textContent = editando ? 'Salvar alterações' : 'Cadastrar máquina';
    modal.show();
}

async function salvar(ev) {
    ev.preventDefault();
    if (Object.keys(UI.validarObrigatorios(form)).length) {
        UI.toast('Preencha os campos destacados.', 'erro');
        return;
    }
    const editando = !!campoId.value;
    const dados = { nome: campoNome.value.trim(), setor_id: campoSetorForm.value, tipo: campoTipoForm.value };
    if (editando) dados.id = campoId.value;
    try {
        const r = await UI.enviar(API, dados, { metodo: editando ? 'PATCH' : 'POST', botao: btnSalvar });
        modal.hide();
        UI.toast(r.mensagem || 'Máquina salva.');
        if (!editando) {
            // mostra a máquina recém-criada
            campoBusca.value = dados.nome;
            campoSetor.value = '';
            campoTipo.value = '';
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

async function alternar(d) {
    const desativar = d.ativo === '1';
    const ok = await UI.confirmar({
        titulo: `${desativar ? 'Desativar' : 'Ativar'} a máquina ${d.nome}?`,
        texto: desativar ? 'Ela deixa de aparecer para apontamento.' : 'Ela volta a aparecer para apontamento.',
        botao: desativar ? 'Desativar' : 'Ativar',
        perigo: desativar,
    });
    if (!ok) return;
    try {
        const r = await UI.enviar(API, { id: d.id }, { metodo: 'PUT' });
        UI.toast(r.mensagem || 'Máquina atualizada.');
        recarregar(false);
    } catch (e) {
        UI.toast(e.message, 'erro');
    }
}

// ---------------- eventos ----------------
document.getElementById('btnAddMaquina').addEventListener('click', () => abrirModal(null));
modalEl.addEventListener('shown.bs.modal', () => campoNome.focus());
form.addEventListener('submit', salvar);

[campoSetor, campoTipo, campoAtivo].forEach(c => c.addEventListener('change', () => recarregar()));
campoBusca.addEventListener('input', UI.debounce(() => {
    if (campoBusca.value.trim().length === 1) return; // espera ao menos 2 caracteres (ou vazio para limpar)
    recarregar();
}, 300));
campoPorPagina.addEventListener('change', () => {
    state.pageSize = Number(campoPorPagina.value);
    recarregar();
});

lista.addEventListener('click', ev => {
    const pag = ev.target.closest('.ui-paginacao-item[data-page]');
    if (pag) {
        ev.preventDefault();
        if (pag.classList.contains('desabilitada')) return;
        state.page = Number(pag.dataset.page);
        carregarTabela().then(() => lista.scrollIntoView({ block: 'start', behavior: 'smooth' }));
        return;
    }
    if (ev.target.closest('[data-maquinas-limpar]')) { limparFiltros(); return; }
    const editar = ev.target.closest('[data-maquina-editar]');
    if (editar) { abrirModal(editar.dataset); return; }
    const alt = ev.target.closest('[data-maquina-alternar]');
    if (alt) alternar(alt.dataset);
});
btnLimpar.addEventListener('click', limparFiltros);

carregarTabela();
