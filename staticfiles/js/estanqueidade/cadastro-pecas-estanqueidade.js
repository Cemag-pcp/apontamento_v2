// Peças de estanqueidade (tanque, tubo, cilindro) — segue docs/padrao-telas.md (usa window.UI de static/js/ui-padrao.js).
// A lista é pequena: vem inteira do servidor e filtro/paginação são feitos aqui.
// Não há "Excluir": apagar a peça apagaria em cascata as inspeções dela.
document.addEventListener('DOMContentLoaded', () => {
    const app = document.getElementById('estanqueidade-app');
    if (!app) return;

    const API = app.dataset.apiUrl;
    const urlPeca = codigo => `${API}${encodeURIComponent(codigo)}/`;
    const PILL_TIPO = { tanque: 'ui-pill-azul', tubo: 'ui-pill-laranja', cilindro: 'ui-pill-verde' };

    const campoTipo = document.getElementById('filtro-tipo');
    const campoBusca = document.getElementById('filtro-busca');
    const campoPorPagina = document.getElementById('por-pagina');
    const btnLimpar = document.querySelector('#estanqueidadeFiltros [data-estanqueidade-limpar]');
    const lista = document.getElementById('estanqueidadeLista');
    const tbody = document.getElementById('corpo-estanqueidade');

    const modalEl = document.getElementById('modal-form-peca');
    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    const form = document.getElementById('form-peca-estanqueidade');
    const titulo = document.getElementById('modal-form-peca-label');
    const btnSalvar = document.getElementById('salvar-peca');
    const c = {
        original: document.getElementById('codigo-original'),
        codigo: document.getElementById('codigo'),
        tipo: document.getElementById('tipo'),
        descricao: document.getElementById('descricao'),
    };

    const inicial = new URLSearchParams(location.search);
    let pecas = [];
    let pagina = Number(inicial.get('page')) || 1;
    let porPagina = Number(inicial.get('page_size')) || 25;
    campoTipo.value = inicial.get('tipo') || '';
    campoBusca.value = inicial.get('search') || '';
    campoPorPagina.value = String(porPagina);

    const esc = t => String(t ?? '').replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
    const semAcento = t => String(t || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();

    function temFiltro() {
        return !!(campoTipo.value || campoBusca.value.trim());
    }

    function atualizarUrl() {
        const p = new URLSearchParams();
        if (campoTipo.value) p.set('tipo', campoTipo.value);
        const busca = campoBusca.value.trim();
        if (busca) p.set('search', busca);
        if (pagina > 1) p.set('page', pagina);
        if (porPagina !== 25) p.set('page_size', porPagina);
        history.replaceState(null, '', location.pathname + (p.toString() ? `?${p}` : ''));
    }

    function linha(p) {
        return `
        <tr>
            <td class="ui-destaque">${esc(p.codigo)}</td>
            <td>${p.descricao ? esc(p.descricao) : '<span class="ui-cinza">-</span>'}</td>
            <td><span class="ui-pill ${PILL_TIPO[p.tipo] || 'ui-pill-cinza'}">${esc(p.tipo_label)}</span></td>
            <td class="text-end">
                <div class="dropdown">
                    <button type="button" class="ui-acoes" data-bs-toggle="dropdown" data-bs-popper-config='{"strategy":"fixed"}' aria-expanded="false" aria-label="Ações de ${esc(p.codigo)}">
                        <i class="bi bi-three-dots"></i>
                    </button>
                    <ul class="dropdown-menu dropdown-menu-end ui-menu">
                        <li><button type="button" class="dropdown-item" data-peca-editar="${esc(p.codigo)}"><i class="bi bi-pencil"></i> Editar</button></li>
                    </ul>
                </div>
            </td>
        </tr>`;
    }

    function renderizarPaginacao(total) {
        const item = (n, rotulo, extra = '') => `<a href="#" class="ui-paginacao-item ${extra}" data-pagina="${n}">${rotulo}</a>`;
        const partes = [item(pagina - 1, '<i class="bi bi-chevron-left"></i>', pagina <= 1 ? 'desabilitada' : '')];
        let anterior = 0;
        for (let n = 1; n <= total; n++) {
            if (!(n === 1 || n === total || Math.abs(n - pagina) <= 2)) continue;
            if (n - anterior > 1) partes.push('<span class="ui-paginacao-item desabilitada">…</span>');
            partes.push(n === pagina ? `<span class="ui-paginacao-item ativa" aria-current="page">${n}</span>` : item(n, n));
            anterior = n;
        }
        partes.push(item(pagina + 1, '<i class="bi bi-chevron-right"></i>', pagina >= total ? 'desabilitada' : ''));
        document.getElementById('paginacao-estanqueidade').innerHTML = partes.join('');
    }

    function renderizar() {
        btnLimpar.classList.toggle('d-none', !temFiltro());
        const busca = semAcento(campoBusca.value.trim());
        const filtradas = pecas.filter(p =>
            (!campoTipo.value || p.tipo === campoTipo.value) &&
            (!busca || semAcento(p.codigo).includes(busca) || semAcento(p.descricao).includes(busca))
        );
        const total = filtradas.length;
        const totalPaginas = Math.max(1, Math.ceil(total / porPagina));
        pagina = Math.min(Math.max(1, pagina), totalPaginas);
        const pag = filtradas.slice((pagina - 1) * porPagina, pagina * porPagina);
        atualizarUrl();

        tbody.innerHTML = pag.length ? pag.map(linha).join('') :
            `<tr><td colspan="4" class="ui-vazio">Nenhuma peça encontrada.${
                temFiltro() ? '<div class="mt-2"><button type="button" class="ui-btn ui-btn-claro" data-estanqueidade-limpar>Limpar filtros</button></div>' : ''
            }</td></tr>`;
        const inicio = total ? (pagina - 1) * porPagina + 1 : 0;
        document.getElementById('resumo-estanqueidade').textContent = total ? `Resultados: ${inicio} - ${inicio + pag.length - 1} de ${total}` : 'Resultados: 0';
        renderizarPaginacao(totalPaginas);
    }

    async function carregar() {
        lista.classList.add('ui-carregando');
        try {
            const resp = await fetch(API, { credentials: 'same-origin' });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(data.mensagem || data.error || 'Não foi possível carregar as peças.');
            pecas = data.pecas || [];
            renderizar();
        } catch (e) {
            UI.toast(e.message, 'erro');
        } finally {
            lista.classList.remove('ui-carregando');
        }
    }

    function limparFiltros() {
        campoTipo.value = '';
        campoBusca.value = '';
        pagina = 1;
        renderizar();
    }

    // ---------------- modal ----------------
    function abrirModal(p) {
        form.reset();
        UI.limparErros(form);
        const editando = !!p;
        c.original.value = editando ? p.codigo : '';
        c.codigo.value = editando ? p.codigo : '';
        c.tipo.value = editando ? p.tipo : (campoTipo.value || '');
        c.descricao.value = editando ? p.descricao : '';
        titulo.textContent = editando ? `Editar peça ${p.codigo}` : 'Nova peça';
        btnSalvar.textContent = editando ? 'Salvar alterações' : 'Cadastrar peça';
        modal.show();
    }

    async function salvar(ev) {
        ev.preventDefault();
        if (Object.keys(UI.validarObrigatorios(form)).length) {
            UI.toast('Preencha os campos destacados.', 'erro');
            return;
        }
        const original = c.original.value;
        const dados = { codigo: c.codigo.value.trim(), tipo: c.tipo.value, descricao: c.descricao.value.trim() };
        try {
            const r = await UI.enviar(original ? urlPeca(original) : API, dados, { metodo: original ? 'PUT' : 'POST', botao: btnSalvar });
            modal.hide();
            UI.toast(r.mensagem || 'Peça salva.');
            if (!original) {
                // mostra a peça recém-cadastrada
                campoBusca.value = dados.codigo;
                campoTipo.value = '';
                pagina = 1;
            }
            await carregar();
        } catch (e) {
            if (e.erros && Object.keys(e.erros).length) UI.marcarErros(form, e.erros);
            UI.toast(e.message, 'erro');
        }
    }

    // ---------------- eventos ----------------
    document.getElementById('btn-abrir-modal-adicionar').addEventListener('click', () => abrirModal(null));
    modalEl.addEventListener('shown.bs.modal', () => c.codigo.focus());
    form.addEventListener('submit', salvar);

    campoTipo.addEventListener('change', () => { pagina = 1; renderizar(); });
    campoBusca.addEventListener('input', UI.debounce(() => { pagina = 1; renderizar(); }, 200));
    campoPorPagina.addEventListener('change', () => { porPagina = Number(campoPorPagina.value); pagina = 1; renderizar(); });
    btnLimpar.addEventListener('click', limparFiltros);

    lista.addEventListener('click', ev => {
        const pag = ev.target.closest('.ui-paginacao-item[data-pagina]');
        if (pag) {
            ev.preventDefault();
            if (pag.classList.contains('desabilitada')) return;
            pagina = Number(pag.dataset.pagina);
            renderizar();
            return;
        }
        if (ev.target.closest('[data-estanqueidade-limpar]')) { limparFiltros(); return; }
        const editar = ev.target.closest('[data-peca-editar]');
        if (editar) {
            const p = pecas.find(x => x.codigo === editar.dataset.pecaEditar);
            if (p) abrirModal(p);
        }
    });

    carregar();
});
