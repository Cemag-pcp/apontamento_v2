// Cadastro de chapas de corte — segue docs/padrao-telas.md (usa window.UI de static/js/ui-padrao.js).
const app = document.getElementById('chapas-corte-app');
const API = app?.dataset.apiUrl || '/cadastro/api/chapas-corte/';

const campoAtivo = document.getElementById('f-ativo-chapa');
const campoBusca = document.getElementById('f-search-chapa');
const btnLimpar = document.querySelector('#chapasFiltros [data-chapas-limpar]');
const campoPorPagina = document.getElementById('page-size-chapa');
const lista = document.getElementById('chapasLista');
const tbody = document.getElementById('chapas-corte-body');

const modalEl = document.getElementById('chapa-modal');
const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
const form = document.getElementById('chapa-form');
const titulo = document.getElementById('chapa-modal-label');
const btnSalvar = document.getElementById('save-chapa-btn');
const campos = {
    id: document.getElementById('chapa-id'),
    comoAparece: document.getElementById('chapa-como-aparece'),
    espessura: document.getElementById('chapa-espessura'),
    codigo: document.getElementById('chapa-codigo'),
    largura: document.getElementById('chapa-largura'),
    larguraMaxima: document.getElementById('chapa-largura-maxima'),
};

const inicial = new URLSearchParams(location.search);
const state = {
    page: Number(inicial.get('page')) || 1,
    pageSize: Number(inicial.get('page_size')) || 50,
};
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

function temFiltro() {
    return !!(campoAtivo.value !== 'true' || campoBusca.value.trim());
}

function parametrosUrl() {
    const p = new URLSearchParams();
    if (campoAtivo.value !== 'true') p.set('ativo', campoAtivo.value);
    const busca = campoBusca.value.trim();
    if (busca) p.set('search', busca);
    if (state.page > 1) p.set('page', state.page);
    if (state.pageSize !== 50) p.set('page_size', state.pageSize);
    return p;
}

function linha(item) {
    const ativa = item.ativo;
    return `
    <tr>
        <td class="ui-destaque">${escapeHtml(item.como_aparece_planilha)}</td>
        <td class="ui-num">${escapeHtml(item.espessura)}</td>
        <td>${item.codigo ? escapeHtml(item.codigo) : '<span class="ui-cinza">-</span>'}</td>
        <td class="ui-num">${item.largura_intervalo ? escapeHtml(item.largura_intervalo) : '<span class="ui-cinza">-</span>'}</td>
        <td>${(item.tipo_chapa_display || '').split(', ').filter(Boolean).map(t => `<span class="ui-pill ui-pill-azul me-1">${escapeHtml(t)}</span>`).join('') || '<span class="ui-cinza">-</span>'}</td>
        <td>${ativa ? '<span class="ui-pill ui-pill-verde">Ativa</span>' : '<span class="ui-pill ui-pill-cinza">Inativa</span>'}</td>
        <td class="text-end">
            <div class="dropdown">
                <button type="button" class="ui-acoes" data-bs-toggle="dropdown" data-bs-popper-config='{"strategy":"fixed"}' aria-expanded="false" aria-label="Ações de ${escapeHtml(item.como_aparece_planilha)}">
                    <i class="bi bi-three-dots"></i>
                </button>
                <ul class="dropdown-menu dropdown-menu-end ui-menu">
                    <li>
                        <button type="button" class="dropdown-item" data-chapa-editar
                            data-id="${item.id}"
                            data-como-aparece="${escapeHtml(item.como_aparece_planilha)}"
                            data-espessura="${escapeHtml(item.espessura)}"
                            data-codigo="${escapeHtml(item.codigo || '')}"
                            data-largura="${escapeHtml(item.largura || '')}"
                            data-largura-maxima="${escapeHtml(item.largura_maxima || '')}"
                            data-tipos-chapa="${escapeHtml(JSON.stringify(item.tipos_chapa || []))}">
                            <i class="bi bi-pencil"></i> Editar
                        </button>
                    </li>
                    <li><hr class="dropdown-divider"></li>
                    <li>
                        <button type="button" class="dropdown-item ${ativa ? 'text-danger' : 'text-success'}" data-chapa-alternar
                            data-id="${item.id}" data-nome="${escapeHtml(item.como_aparece_planilha)}" data-ativo="${ativa ? '1' : '0'}">
                            <i class="bi ${ativa ? 'bi-slash-circle' : 'bi-check-circle'}"></i> ${ativa ? 'Inativar' : 'Ativar'}
                        </button>
                    </li>
                </ul>
            </div>
        </td>
    </tr>`;
}

function renderRodape(page, pageSize, total, totalPages) {
    const inicio = total === 0 ? 0 : (page - 1) * pageSize + 1;
    const fim = Math.min(page * pageSize, total);
    document.getElementById('pagination-summary-chapa').textContent = total ? `Resultados: ${inicio} - ${fim} de ${total}` : 'Resultados: 0';

    const item = (pagina, rotulo, extra = '') => `<a href="#" class="ui-paginacao-item ${extra}" data-page="${pagina}">${rotulo}</a>`;
    const partes = [item(page - 1, '<i class="bi bi-chevron-left"></i>', page <= 1 ? 'desabilitada' : '')];
    for (let n = 1; n <= totalPages; n++) {
        if (n === page) partes.push(`<span class="ui-paginacao-item ativa" aria-current="page">${n}</span>`);
        else if (n === 1 || n === totalPages || Math.abs(n - page) <= 2) partes.push(item(n, n));
        else if (Math.abs(n - page) === 3) partes.push('<span class="ui-paginacao-item desabilitada">…</span>');
    }
    partes.push(item(page + 1, '<i class="bi bi-chevron-right"></i>', page >= totalPages ? 'desabilitada' : ''));
    document.getElementById('chapas-corte-pagination').innerHTML = partes.join('');
}

async function carregarTabela() {
    btnLimpar.classList.toggle('d-none', !temFiltro());
    const p = parametrosUrl();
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
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.mensagem || data.error || 'Não foi possível carregar as chapas.');
        state.page = data.page;
        const results = data.results || [];
        tbody.innerHTML = results.length ? results.map(linha).join('') :
            `<tr><td colspan="7" class="ui-vazio">Nenhuma chapa encontrada.${
                temFiltro() ? '<div class="mt-2"><button type="button" class="ui-btn ui-btn-claro" data-chapas-limpar>Limpar filtros</button></div>' : ''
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
function marcarTipos(tipos) {
    form.querySelectorAll('.chapa-tipo-checkbox').forEach(chk => { chk.checked = tipos.includes(chk.value); });
}

function lerTipos(valor) {
    try {
        const t = JSON.parse(valor || '[]');
        return Array.isArray(t) ? t : [];
    } catch (e) {
        return [];
    }
}

function abrirModal(d) {
    form.reset();
    UI.limparErros(form);
    const editando = !!d;
    campos.id.value = editando ? d.id : '';
    campos.comoAparece.value = editando ? d.comoAparece : '';
    campos.espessura.value = editando ? d.espessura : '';
    campos.codigo.value = editando ? d.codigo : '';
    campos.largura.value = editando ? d.largura : '';
    campos.larguraMaxima.value = editando ? d.larguraMaxima : '';
    marcarTipos(editando ? lerTipos(d.tiposChapa) : []);
    titulo.textContent = editando ? `Editar chapa ${d.comoAparece}` : 'Nova chapa de corte';
    btnSalvar.textContent = editando ? 'Salvar alterações' : 'Cadastrar chapa';
    modal.show();
}

// número com uma vírgula (ou ponto) só
function normalizarNumero(input) {
    let valor = input.value.replace(/[^0-9,.]/g, '');
    const i = valor.search(/[,.]/);
    if (i >= 0) valor = valor.slice(0, i + 1) + valor.slice(i + 1).replace(/[,.]/g, '');
    input.value = valor;
}

async function salvar(ev) {
    ev.preventDefault();
    if (Object.keys(UI.validarObrigatorios(form)).length) {
        UI.toast('Preencha os campos destacados.', 'erro');
        return;
    }
    const id = campos.id.value;
    const dados = {
        como_aparece_planilha: campos.comoAparece.value.trim(),
        espessura: campos.espessura.value.trim(),
        codigo: campos.codigo.value.trim(),
        largura: campos.largura.value.trim(),
        largura_maxima: campos.larguraMaxima.value.trim(),
        tipos_chapa: [...form.querySelectorAll('.chapa-tipo-checkbox:checked')].map(c => c.value),
    };
    if (id) dados.id = id;
    try {
        const r = await UI.enviar(API, dados, { metodo: id ? 'PATCH' : 'POST', botao: btnSalvar });
        modal.hide();
        UI.toast(r.mensagem || 'Chapa salva.');
        if (!id) {
            // mostra a chapa recém-criada
            campoBusca.value = dados.como_aparece_planilha;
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
    const inativar = d.ativo === '1';
    const ok = await UI.confirmar({
        titulo: `${inativar ? 'Inativar' : 'Ativar'} a chapa ${d.nome}?`,
        texto: inativar ? 'Ela deixa de ser usada para identificar a espessura na planilha.' : 'Ela volta a ser usada para identificar a espessura na planilha.',
        botao: inativar ? 'Inativar' : 'Ativar',
        perigo: inativar,
    });
    if (!ok) return;
    try {
        const r = await UI.enviar(API, { id: d.id }, { metodo: 'PUT' });
        UI.toast(r.mensagem || 'Chapa atualizada.');
        recarregar(false);
    } catch (e) {
        UI.toast(e.message, 'erro');
    }
}

// ---------------- eventos ----------------
document.getElementById('btn-add-chapa').addEventListener('click', () => abrirModal(null));
modalEl.addEventListener('shown.bs.modal', () => campos.comoAparece.focus());
form.addEventListener('submit', salvar);
[campos.espessura, campos.largura, campos.larguraMaxima].forEach(c => c.addEventListener('input', () => normalizarNumero(c)));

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
    if (ev.target.closest('[data-chapas-limpar]')) { limparFiltros(); return; }
    const editar = ev.target.closest('[data-chapa-editar]');
    if (editar) { abrirModal(editar.dataset); return; }
    const alt = ev.target.closest('[data-chapa-alternar]');
    if (alt) alternar(alt.dataset);
});

carregarTabela();
