// Tela "Peças inspecionadas · Montagem" (/inspecao/conjuntos-inspecionados/) — segue docs/padrao-telas.md.
// Lista os conjuntos da montagem (cadastro de Carretas explodidas), mostra se geram inspeção
// (lista de conjuntos ou célula que sempre inspeciona) e permite incluir/retirar da lista.
// Filtro, ordenação e paginação são feitos aqui no navegador (a lista vem inteira).

document.addEventListener('DOMContentLoaded', () => {
    const API_LISTA = '/inspecao/api/montagem/pecas-inspecao/';
    const API_ALTERAR = '/inspecao/api/montagem/pecas-inspecao/alterar/';
    const API_BUSCAR = '/inspecao/api/montagem/pecas-inspecao/buscar/';
    const COLUNAS = 6;

    const el = (id) => document.getElementById(id);
    const corpo = el('corpo-tabela');
    const lista = el('pecasInspecaoLista');
    const campoBusca = el('filtro-pesquisa');
    const campoCelula = el('filtro-celula');
    const campoSituacao = el('filtro-situacao');
    const campoPorPagina = el('por-pagina');
    const btnLimpar = document.querySelector('#pecasInspecaoFiltros [data-pecas-limpar]');

    const inicial = new URLSearchParams(location.search);
    let pecas = [];
    let pagina = Number(inicial.get('page')) || 1;
    let porPagina = Number(inicial.get('page_size')) || 50;
    let ordem = { campo: 'codigo', desc: false };
    const celulaInicial = inicial.get('celula') || '';
    const selecionados = new Map(); // chave -> {codigo, descricao}
    campoBusca.value = inicial.get('search') || '';
    campoSituacao.value = inicial.get('situacao') || '';
    campoPorPagina.value = String(porPagina);

    const fmt = (n) => Number(n || 0).toLocaleString('pt-BR');
    const esc = (t) => String(t ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const gera = (p) => p.situacao === 'lista' || p.situacao === 'celula';
    const linhaVazia = (html) => `<tr><td colspan="${COLUNAS}" class="ui-vazio">${html}</td></tr>`;

    // explicação da regra (antes era o subtítulo da página)
    const btnRegra = el('btn-regra-inspecao');
    if (btnRegra && window.bootstrap && bootstrap.Popover) bootstrap.Popover.getOrCreateInstance(btnRegra);

    function temFiltro() {
        return !!(campoBusca.value.trim() || campoCelula.value || campoSituacao.value);
    }

    function atualizarUrl() {
        const p = new URLSearchParams();
        if (campoSituacao.value) p.set('situacao', campoSituacao.value);
        if (campoCelula.value) p.set('celula', campoCelula.value);
        const busca = campoBusca.value.trim();
        if (busca) p.set('search', busca);
        if (pagina > 1) p.set('page', pagina);
        if (porPagina !== 50) p.set('page_size', porPagina);
        history.replaceState(null, '', location.pathname + (p.toString() ? `?${p}` : ''));
    }

    async function carregar() {
        lista.classList.add('ui-carregando');
        try {
            const resp = await fetch(API_LISTA, { credentials: 'same-origin' });
            const json = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(json.mensagem || json.error || 'Não foi possível carregar as peças.');
            pecas = json.pecas || [];
            preencherCelulas();
            renderizar();
        } catch (e) {
            corpo.innerHTML = linhaVazia('Não foi possível carregar as peças.');
            UI.toast(e.message, 'erro');
        } finally {
            lista.classList.remove('ui-carregando');
        }
    }

    function preencherCelulas() {
        const atual = campoCelula.value || celulaInicial;
        const nomes = [...new Set(pecas.flatMap((p) => p.celulas.map((c) => c.nome)))].sort((a, b) => a.localeCompare(b, 'pt-BR'));
        campoCelula.innerHTML = '<option value="">Todas as células</option>' + nomes.map((n) => `<option value="${esc(n)}">${esc(n)}</option>`).join('');
        if (nomes.includes(atual)) campoCelula.value = atual;
    }

    function filtradas() {
        const termo = campoBusca.value.trim().toLowerCase();
        const celula = campoCelula.value;
        const situacao = campoSituacao.value;

        const resultado = pecas.filter((p) => {
            if (termo && !p.codigo.toLowerCase().includes(termo) && !(p.descricao || '').toLowerCase().includes(termo)) return false;
            if (celula && !p.celulas.some((c) => c.nome === celula)) return false;
            if (situacao === 'gera' && !gera(p)) return false;
            if (situacao === 'nao' && p.situacao !== 'nao') return false;
            if (situacao === 'parcial' && p.situacao !== 'parcial') return false;
            if (situacao === 'lista' && !p.na_lista) return false;
            if (situacao === 'fora_lista' && p.na_lista) return false;
            if (situacao === 'fora_cadastro' && (p.no_cadastro || !p.na_lista)) return false;
            return true;
        });

        const { campo, desc } = ordem;
        resultado.sort((a, b) => {
            const r = String(a[campo] ?? '').localeCompare(String(b[campo] ?? ''), 'pt-BR', { numeric: true });
            return desc ? -r : r;
        });
        return resultado;
    }

    function pillSituacao(p) {
        if (p.situacao === 'lista') return '<span class="ui-pill ui-pill-verde">Sim · lista</span>';
        if (p.situacao === 'celula') return '<span class="ui-pill ui-pill-verde" title="A célula inspeciona qualquer peça">Sim · célula</span>';
        if (p.situacao === 'parcial') {
            const nomes = p.celulas.filter((c) => c.sempre).map((c) => c.nome).join(', ');
            return `<span class="ui-pill ui-pill-laranja" title="Só gera inspeção quando montada em: ${esc(nomes)}">Parcial</span>`;
        }
        return '<span class="ui-pill ui-pill-vermelho">Não</span>';
    }

    function celulasHtml(p) {
        if (!p.no_cadastro) return '<span class="ui-cinza" title="Código da lista que não aparece com célula de montagem no cadastro de Carretas explodidas">sem célula no cadastro</span>';
        if (!p.celulas.length) return '<span class="ui-cinza">-</span>';
        return '<div class="d-flex flex-wrap gap-1">' + p.celulas.map((c) => c.sempre
            ? `<span class="ui-pill ui-pill-verde" title="Célula que sempre inspeciona"><i class="bi bi-shield-check me-1"></i>${esc(c.nome)}</span>`
            : `<span class="ui-pill ui-pill-cinza">${esc(c.nome)}</span>`).join('') + '</div>';
    }

    function paginaAtual(resultado) {
        return resultado.slice((pagina - 1) * porPagina, pagina * porPagina);
    }

    function renderizar() {
        btnLimpar.classList.toggle('d-none', !temFiltro());
        const resultado = filtradas();
        const total = resultado.length;
        const totalPaginas = Math.max(1, Math.ceil(total / porPagina));
        pagina = Math.min(Math.max(1, pagina), totalPaginas);
        const pag = paginaAtual(resultado);
        atualizarUrl();

        corpo.innerHTML = pag.length ? pag.map((p) => `
            <tr data-chave="${esc(p.chave)}">
                <td><input class="form-check-input sel-linha" type="checkbox" ${selecionados.has(p.chave) ? 'checked' : ''} aria-label="Selecionar ${esc(p.codigo)}"></td>
                <td class="ui-destaque">${esc(p.codigo)}</td>
                <td>${p.descricao ? esc(p.descricao) : '<span class="ui-cinza">-</span>'}</td>
                <td>${celulasHtml(p)}</td>
                <td>${pillSituacao(p)}</td>
                <td class="text-center">
                    <div class="form-check form-switch d-inline-block m-0">
                        <input class="form-check-input toggle-lista" type="checkbox" role="switch" ${p.na_lista ? 'checked' : ''}
                            aria-label="Na lista de inspeção: ${esc(p.codigo)}">
                    </div>
                </td>
            </tr>`).join('')
            : linhaVazia('Nenhuma peça encontrada.' + (temFiltro() ? '<div class="mt-2"><button type="button" class="ui-btn ui-btn-claro" data-pecas-limpar>Limpar filtros</button></div>' : ''));

        const inicio = total ? (pagina - 1) * porPagina + 1 : 0;
        el('resumo-resultados').textContent = total ? `Resultados: ${fmt(inicio)} - ${fmt(inicio + pag.length - 1)} de ${fmt(total)}` : 'Resultados: 0';

        const marcados = pag.filter((p) => selecionados.has(p.chave)).length;
        el('selecionar-todos').checked = pag.length > 0 && marcados === pag.length;
        el('selecionar-todos').indeterminate = marcados > 0 && marcados < pag.length;
        renderizarPaginacao(totalPaginas);
        renderizarOrdem();
        renderizarBarraSelecao();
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
        el('paginacao').innerHTML = partes.join('');
    }

    function renderizarOrdem() {
        document.querySelectorAll('#tabela-pecas th.ui-ordenavel').forEach((th) => {
            const ativo = th.dataset.ordem === ordem.campo;
            th.querySelector('i').className = 'bi ' + (ativo ? (ordem.desc ? 'bi-chevron-down' : 'bi-chevron-up') : '');
            th.setAttribute('aria-sort', ativo ? (ordem.desc ? 'descending' : 'ascending') : 'none');
        });
    }

    function renderizarBarraSelecao() {
        const n = selecionados.size;
        el('barra-selecao').classList.toggle('d-none', n === 0);
        el('qtd-selecionados').textContent = fmt(n);
    }

    function alterar(itens, inspecionar, botao) {
        return UI.enviar(API_ALTERAR, { inspecionar, itens }, { botao });
    }

    // Atualiza localmente (sem recarregar a tela) a situação das peças alteradas.
    function aplicarLocal(chaves, inspecionar) {
        pecas.forEach((p) => {
            if (!chaves.includes(p.chave)) return;
            p.na_lista = inspecionar;
            const algumaSempre = p.celulas.some((c) => c.sempre);
            const todasSempre = p.celulas.length > 0 && p.celulas.every((c) => c.sempre);
            p.situacao = inspecionar ? 'lista' : (todasSempre ? 'celula' : (algumaSempre ? 'parcial' : 'nao'));
        });
        // código fora do cadastro de carretas que saiu da lista não tem mais por que aparecer
        if (!inspecionar) pecas = pecas.filter((p) => p.no_cadastro || p.na_lista);
        renderizar();
    }

    function confirmarRetirada(qtd, codigo) {
        return UI.confirmar({
            titulo: codigo ? `Retirar ${codigo} da inspeção?` : `Retirar ${fmt(qtd)} códigos da inspeção?`,
            texto: 'As próximas finalizações dessas peças deixam de gerar inspeção (exceto nas células que sempre inspecionam). Inspeções já criadas continuam.',
            botao: 'Retirar',
            perigo: true,
        });
    }

    function limparFiltros() {
        campoBusca.value = '';
        campoCelula.value = '';
        campoSituacao.value = '';
        pagina = 1;
        renderizar();
    }

    // --- Eventos da tabela ---

    corpo.addEventListener('change', async (ev) => {
        const tr = ev.target.closest('tr[data-chave]');
        if (!tr) return;
        const p = pecas.find((x) => x.chave === tr.dataset.chave);
        if (!p) return;

        if (ev.target.classList.contains('sel-linha')) {
            if (ev.target.checked) selecionados.set(p.chave, { codigo: p.codigo, descricao: p.descricao });
            else selecionados.delete(p.chave);
            renderizar();
            return;
        }

        if (ev.target.classList.contains('toggle-lista')) {
            const inspecionar = ev.target.checked;
            if (!inspecionar && !(await confirmarRetirada(1, p.codigo))) { ev.target.checked = true; return; }
            ev.target.disabled = true;
            try {
                const r = await alterar([{ codigo: p.codigo, descricao: p.descricao }], inspecionar);
                aplicarLocal([p.chave], inspecionar);
                UI.toast(r.mensagem);
            } catch (e) {
                ev.target.checked = !inspecionar;
                ev.target.disabled = false;
                UI.toast(e.message, 'erro');
            }
        }
    });

    el('selecionar-todos').addEventListener('change', (ev) => {
        paginaAtual(filtradas()).forEach((p) => (ev.target.checked
            ? selecionados.set(p.chave, { codigo: p.codigo, descricao: p.descricao })
            : selecionados.delete(p.chave)));
        renderizar();
    });

    async function alterarSelecionados(inspecionar, botao) {
        const chaves = [...selecionados.keys()];
        if (!chaves.length) return;
        if (!inspecionar && !(await confirmarRetirada(chaves.length))) return;
        try {
            const r = await alterar([...selecionados.values()], inspecionar, botao);
            selecionados.clear();
            aplicarLocal(chaves, inspecionar);
            UI.toast(r.mensagem);
        } catch (e) {
            UI.toast(e.message, 'erro');
        }
    }
    el('btn-incluir-selecionados').addEventListener('click', (ev) => alterarSelecionados(true, ev.currentTarget));
    el('btn-retirar-selecionados').addEventListener('click', (ev) => alterarSelecionados(false, ev.currentTarget));
    el('btn-limpar-selecao').addEventListener('click', () => { selecionados.clear(); renderizar(); });

    lista.addEventListener('click', (ev) => {
        const a = ev.target.closest('.ui-paginacao-item[data-pagina]');
        if (a) {
            ev.preventDefault();
            if (a.classList.contains('desabilitada')) return;
            pagina = Number(a.dataset.pagina);
            renderizar();
            lista.scrollIntoView({ behavior: 'smooth', block: 'start' });
            return;
        }
        if (ev.target.closest('[data-pecas-limpar]')) limparFiltros();
    });

    document.querySelectorAll('#tabela-pecas th.ui-ordenavel').forEach((th) => th.addEventListener('click', () => {
        const campo = th.dataset.ordem;
        ordem = ordem.campo === campo ? { campo, desc: !ordem.desc } : { campo, desc: false };
        renderizar();
    }));

    campoBusca.addEventListener('input', UI.debounce(() => { pagina = 1; renderizar(); }, 200));
    [campoCelula, campoSituacao].forEach((c) => c.addEventListener('change', () => { pagina = 1; renderizar(); }));
    campoPorPagina.addEventListener('change', () => { porPagina = Number(campoPorPagina.value); pagina = 1; renderizar(); });
    btnLimpar.addEventListener('click', limparFiltros);

    // --- Adicionar peça (busca nos cadastros) ---
    const modalAdicionar = bootstrap.Modal.getOrCreateInstance(el('modal-adicionar-codigo'));
    const resultadosBusca = el('resultados-busca');
    let resultados = [];
    let buscaAtual = 0;

    function renderizarResultados(msg) {
        if (msg) { resultadosBusca.innerHTML = `<tr><td class="ui-vazio">${msg}</td></tr>`; return; }
        resultadosBusca.innerHTML = resultados.map((r, i) => `
            <tr>
                <td>
                    <div><span class="ui-destaque">${esc(r.codigo)}</span> · ${esc(r.descricao) || '<span class="ui-cinza">sem descrição</span>'}</div>
                    <div class="small ui-cinza">${r.origens.map(esc).join(' · ')}</div>
                </td>
                <td class="text-end" style="width: 1%;">
                    ${r.na_lista
                        ? '<span class="ui-pill ui-pill-verde">Já na lista</span>'
                        : `<button type="button" class="ui-btn ui-btn-claro btn-incluir-busca" data-i="${i}"><i class="bi bi-plus-lg"></i> Incluir</button>`}
                </td>
            </tr>`).join('');
    }

    async function buscar() {
        const termo = el('busca-codigo').value.trim();
        if (termo.length < 2) { resultados = []; renderizarResultados('Digite ao menos 2 caracteres.'); return; }
        const id = ++buscaAtual;
        renderizarResultados('Buscando...');
        try {
            const resp = await fetch(`${API_BUSCAR}?q=${encodeURIComponent(termo)}`, { credentials: 'same-origin' });
            const json = await resp.json().catch(() => ({}));
            if (id !== buscaAtual) return; // chegou resposta de uma busca antiga
            if (!resp.ok) throw new Error(json.mensagem || json.error || 'Não foi possível buscar.');
            resultados = json.resultados || [];
            renderizarResultados(resultados.length ? '' : 'Nenhuma peça encontrada nos cadastros.');
        } catch (e) {
            if (id === buscaAtual) { renderizarResultados('Não foi possível buscar.'); UI.toast(e.message, 'erro'); }
        }
    }

    el('busca-codigo').addEventListener('input', UI.debounce(buscar, 300));

    resultadosBusca.addEventListener('click', async (ev) => {
        const btn = ev.target.closest('.btn-incluir-busca');
        if (!btn) return;
        const r = resultados[Number(btn.dataset.i)];
        try {
            const resp = await alterar([{ codigo: r.codigo, descricao: r.descricao }], true, btn);
            r.na_lista = true;
            renderizarResultados();
            UI.toast(resp.mensagem);
            const existente = pecas.find((p) => p.chave === r.codigo.replace(/\s/g, '').toUpperCase().replace(/^0+/, ''));
            if (existente) aplicarLocal([existente.chave], true); else carregar();
        } catch (e) {
            UI.toast(e.message, 'erro');
        }
    });

    el('btn-adicionar-codigo').addEventListener('click', () => {
        el('busca-codigo').value = '';
        resultados = [];
        renderizarResultados('Digite ao menos 2 caracteres.');
        modalAdicionar.show();
    });
    el('modal-adicionar-codigo').addEventListener('shown.bs.modal', () => el('busca-codigo').focus());

    carregar();
});
