// Tela "Peças inspecionadas · Montagem" (/inspecao/conjuntos-inspecionados/).
// Cadastro: lista os conjuntos da montagem (cadastro de Carretas explodidas),
// mostra se geram inspeção (lista de conjuntos ou célula que sempre inspeciona)
// e permite incluir/retirar da lista. Filtro, ordenação e paginação são feitos
// aqui no navegador.

document.addEventListener('DOMContentLoaded', () => {
    const API_LISTA = '/inspecao/api/montagem/pecas-inspecao/';
    const API_ALTERAR = '/inspecao/api/montagem/pecas-inspecao/alterar/';
    const POR_PAGINA = 50;
    const COLUNAS = 6;

    const Toast = Swal.mixin({
        toast: true, position: 'bottom-end', showConfirmButton: false, timer: 3000, timerProgressBar: true,
    });

    const el = (id) => document.getElementById(id);
    const corpo = el('corpo-tabela');

    let pecas = [];
    let pagina = 1;
    let ordem = { campo: 'codigo', desc: false };
    const selecionados = new Map(); // chave -> {codigo, descricao}

    const fmt = (n) => Number(n || 0).toLocaleString('pt-BR');
    const esc = (t) => String(t ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const csrf = () => document.querySelector('[name=csrfmiddlewaretoken]').value;
    const gera = (p) => p.situacao === 'lista' || p.situacao === 'celula';
    const linhaMsg = (html, cls = 'text-muted') => `<tr><td colspan="${COLUNAS}" class="text-center ${cls} py-4">${html}</td></tr>`;

    async function carregar() {
        corpo.innerHTML = linhaMsg('<span class="spinner-border spinner-border-sm me-2"></span>Carregando...');
        try {
            const resp = await fetch(API_LISTA);
            const json = await resp.json();
            if (!resp.ok) throw new Error(json.error || 'Erro ao carregar');
            pecas = json.pecas;
            preencherCelulas();
            renderizar();
        } catch (e) {
            console.error(e);
            corpo.innerHTML = linhaMsg(`Erro ao carregar as peças: ${esc(e.message)}`, 'text-danger');
        }
    }

    function preencherCelulas() {
        const sel = el('filtro-celula');
        const atual = sel.value;
        const nomes = [...new Set(pecas.flatMap((p) => p.celulas.map((c) => c.nome)))].sort((a, b) => a.localeCompare(b, 'pt-BR'));
        sel.innerHTML = '<option value="">Todas</option>' + nomes.map((n) => `<option value="${esc(n)}">${esc(n)}</option>`).join('');
        if (nomes.includes(atual)) sel.value = atual;
    }

    function filtradas() {
        const termo = el('filtro-pesquisa').value.trim().toLowerCase();
        const celula = el('filtro-celula').value;
        const situacao = el('filtro-situacao').value;

        const lista = pecas.filter((p) => {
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
        lista.sort((a, b) => {
            const r = String(a[campo] ?? '').localeCompare(String(b[campo] ?? ''), 'pt-BR', { numeric: true });
            return desc ? -r : r;
        });
        return lista;
    }

    function badgeSituacao(p) {
        if (p.situacao === 'lista') return '<span class="badge bg-success">Sim · lista</span>';
        if (p.situacao === 'celula') return '<span class="badge bg-success" title="A célula inspeciona qualquer peça">Sim · célula</span>';
        if (p.situacao === 'parcial') {
            const nomes = p.celulas.filter((c) => c.sempre).map((c) => c.nome).join(', ');
            return `<span class="badge bg-warning text-dark" title="Só gera inspeção quando montada em: ${esc(nomes)}">Parcial</span>`;
        }
        return '<span class="badge bg-danger">Não</span>';
    }

    function celulasHtml(p) {
        if (!p.no_cadastro) return '<span class="text-muted small" title="Código da lista que não aparece com célula de montagem no cadastro de Carretas explodidas">sem célula no cadastro</span>';
        if (!p.celulas.length) return '<span class="text-muted small">–</span>';
        return p.celulas.map((c) => `<span class="badge badge-celula bg-light text-dark border me-1 mb-1"
            ${c.sempre ? 'style="background-color:#d1e7dd !important; color:#0f5132 !important; border-color:#a3cfbb !important;"' : ''}
            title="${c.sempre ? 'Célula que sempre inspeciona' : ''}">${c.sempre ? '<i class="bi bi-shield-check"></i> ' : ''}${esc(c.nome)}</span>`).join('');
    }

    function renderizar() {
        const lista = filtradas();
        const totalPaginas = Math.max(1, Math.ceil(lista.length / POR_PAGINA));
        pagina = Math.min(pagina, totalPaginas);
        const pag = lista.slice((pagina - 1) * POR_PAGINA, pagina * POR_PAGINA);

        const naLista = pecas.filter((p) => p.na_lista).length;
        const geram = pecas.filter(gera).length;
        el('contador-linhas').textContent =
            `${fmt(lista.length)} de ${fmt(pecas.length)} códigos · ${fmt(geram)} geram inspeção (${fmt(naLista)} na lista)`;

        corpo.innerHTML = pag.length ? pag.map((p) => `
            <tr data-chave="${esc(p.chave)}">
                <td><input class="form-check-input sel-linha" type="checkbox" ${selecionados.has(p.chave) ? 'checked' : ''}></td>
                <td class="fw-bold">${esc(p.codigo)}</td>
                <td>${esc(p.descricao)}</td>
                <td>${celulasHtml(p)}</td>
                <td>${badgeSituacao(p)}</td>
                <td class="text-center">
                    <div class="form-check form-switch d-inline-block m-0">
                        <input class="form-check-input toggle-lista" type="checkbox" role="switch" ${p.na_lista ? 'checked' : ''}
                            aria-label="Na lista de inspeção: ${esc(p.codigo)}">
                    </div>
                </td>
            </tr>`).join('')
            : linhaMsg('Nenhuma peça encontrada.');

        el('selecionar-todos').checked = pag.length > 0 && pag.every((p) => selecionados.has(p.chave));
        renderizarPaginacao(totalPaginas);
        renderizarOrdem();
        renderizarBarraSelecao();
    }

    function renderizarPaginacao(total) {
        const ul = el('paginacao');
        if (total <= 1) { ul.innerHTML = ''; return; }
        const paginas = [];
        for (let i = 1; i <= total; i++) {
            if (i === 1 || i === total || Math.abs(i - pagina) <= 2) paginas.push(i);
            else if (paginas[paginas.length - 1] !== '…') paginas.push('…');
        }
        ul.innerHTML = paginas.map((i) => i === '…'
            ? '<li class="page-item disabled"><span class="page-link">…</span></li>'
            : `<li class="page-item ${i === pagina ? 'active' : ''}"><a class="page-link" href="#" data-pagina="${i}">${i}</a></li>`).join('');
    }

    function renderizarOrdem() {
        document.querySelectorAll('#tabela-pecas th.ordenavel').forEach((th) => {
            th.querySelector('i').className = 'bi ' + (th.dataset.ordem === ordem.campo ? (ordem.desc ? 'bi-sort-down' : 'bi-sort-up') : '');
        });
    }

    function renderizarBarraSelecao() {
        const n = selecionados.size;
        el('barra-selecao').classList.toggle('d-none', n === 0);
        el('qtd-selecionados').textContent = `${n} selecionado${n === 1 ? '' : 's'}`;
    }

    async function alterar(itens, inspecionar) {
        const resp = await fetch(API_ALTERAR, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
            body: JSON.stringify({ inspecionar, itens }),
        });
        const json = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(json.error || 'Erro ao salvar');
        return json;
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

    async function confirmarRetirada(qtd, codigo) {
        const r = await Swal.fire({
            icon: 'warning',
            title: codigo ? `Retirar ${codigo} da inspeção?` : `Retirar ${qtd} códigos da inspeção?`,
            text: 'As próximas finalizações dessas peças deixam de gerar inspeção (exceto nas células que sempre inspecionam). Inspeções já criadas continuam.',
            showCancelButton: true, confirmButtonText: 'Retirar', cancelButtonText: 'Cancelar', confirmButtonColor: '#dc3545',
        });
        return r.isConfirmed;
    }

    // --- Eventos ---

    corpo.addEventListener('change', async (ev) => {
        const tr = ev.target.closest('tr[data-chave]');
        if (!tr) return;
        const p = pecas.find((x) => x.chave === tr.dataset.chave);
        if (!p) return;

        if (ev.target.classList.contains('sel-linha')) {
            if (ev.target.checked) selecionados.set(p.chave, { codigo: p.codigo, descricao: p.descricao });
            else selecionados.delete(p.chave);
            renderizarBarraSelecao();
            return;
        }

        if (ev.target.classList.contains('toggle-lista')) {
            const inspecionar = ev.target.checked;
            if (!inspecionar && !(await confirmarRetirada(1, p.codigo))) { ev.target.checked = true; return; }
            ev.target.disabled = true;
            try {
                await alterar([{ codigo: p.codigo, descricao: p.descricao }], inspecionar);
                aplicarLocal([p.chave], inspecionar);
                Toast.fire({ icon: 'success', title: inspecionar ? `${p.codigo} incluído na inspeção` : `${p.codigo} retirado da inspeção` });
            } catch (e) {
                ev.target.checked = !inspecionar;
                ev.target.disabled = false;
                Toast.fire({ icon: 'error', title: e.message });
            }
        }
    });

    el('selecionar-todos').addEventListener('change', (ev) => {
        const pag = filtradas().slice((pagina - 1) * POR_PAGINA, pagina * POR_PAGINA);
        pag.forEach((p) => (ev.target.checked
            ? selecionados.set(p.chave, { codigo: p.codigo, descricao: p.descricao })
            : selecionados.delete(p.chave)));
        renderizar();
    });

    async function alterarSelecionados(inspecionar) {
        const chaves = [...selecionados.keys()];
        if (!chaves.length) return;
        if (!inspecionar && !(await confirmarRetirada(chaves.length))) return;
        const botoes = [el('btn-incluir-selecionados'), el('btn-retirar-selecionados')];
        botoes.forEach((b) => (b.disabled = true));
        try {
            const r = await alterar([...selecionados.values()], inspecionar);
            selecionados.clear();
            aplicarLocal(chaves, inspecionar);
            Toast.fire({ icon: 'success', title: `${r.alterados} código(s) ${inspecionar ? 'incluído(s)' : 'retirado(s)'}` });
        } catch (e) {
            Toast.fire({ icon: 'error', title: e.message });
        } finally {
            botoes.forEach((b) => (b.disabled = false));
        }
    }
    el('btn-incluir-selecionados').addEventListener('click', () => alterarSelecionados(true));
    el('btn-retirar-selecionados').addEventListener('click', () => alterarSelecionados(false));
    el('btn-limpar-selecao').addEventListener('click', () => { selecionados.clear(); renderizar(); });

    el('paginacao').addEventListener('click', (ev) => {
        const a = ev.target.closest('[data-pagina]');
        if (!a) return;
        ev.preventDefault();
        pagina = Number(a.dataset.pagina);
        renderizar();
        el('tabela-pecas').scrollIntoView({ behavior: 'smooth', block: 'start' });
    });

    document.querySelectorAll('#tabela-pecas th.ordenavel').forEach((th) => th.addEventListener('click', () => {
        const campo = th.dataset.ordem;
        ordem = ordem.campo === campo ? { campo, desc: !ordem.desc } : { campo, desc: false };
        renderizar();
    }));

    let timerPesquisa;
    el('filtro-pesquisa').addEventListener('input', () => {
        clearTimeout(timerPesquisa);
        timerPesquisa = setTimeout(() => { pagina = 1; renderizar(); }, 200);
    });
    ['filtro-celula', 'filtro-situacao'].forEach((id) =>
        el(id).addEventListener('change', () => { pagina = 1; renderizar(); }));

    // --- Adicionar peça (busca nos cadastros) ---
    const API_BUSCAR = '/inspecao/api/montagem/pecas-inspecao/buscar/';
    const modalAdicionar = new bootstrap.Modal(el('modal-adicionar-codigo'));
    const resultadosBusca = el('resultados-busca');
    let resultados = [];
    let timerBusca;
    let buscaAtual = 0;

    function renderizarResultados(msg) {
        if (msg) { resultadosBusca.innerHTML = `<div class="text-muted small py-2">${msg}</div>`; return; }
        resultadosBusca.innerHTML = resultados.map((r, i) => `
            <div class="list-group-item d-flex justify-content-between align-items-center gap-2">
                <div>
                    <div><span class="fw-bold">${esc(r.codigo)}</span> · ${esc(r.descricao) || '<span class="text-muted">sem descrição</span>'}</div>
                    <div class="small text-muted">${r.origens.map(esc).join(' · ')}</div>
                </div>
                ${r.na_lista
                    ? '<span class="badge bg-success">Já na lista</span>'
                    : `<button class="btn btn-sm btn-success btn-incluir-busca" data-i="${i}"><i class="bi bi-plus-lg"></i> Incluir</button>`}
            </div>`).join('');
    }

    async function buscar() {
        const termo = el('busca-codigo').value.trim();
        if (termo.length < 2) { resultados = []; renderizarResultados('Digite ao menos 2 caracteres.'); return; }
        const id = ++buscaAtual;
        renderizarResultados('<span class="spinner-border spinner-border-sm me-2"></span>Buscando...');
        try {
            const resp = await fetch(`${API_BUSCAR}?q=${encodeURIComponent(termo)}`);
            const json = await resp.json();
            if (id !== buscaAtual) return; // chegou resposta de uma busca antiga
            if (!resp.ok) throw new Error(json.error || 'Erro na busca');
            resultados = json.resultados;
            renderizarResultados(resultados.length ? '' : 'Nenhuma peça encontrada nos cadastros.');
        } catch (e) {
            if (id === buscaAtual) renderizarResultados(`<span class="text-danger">${esc(e.message)}</span>`);
        }
    }

    el('busca-codigo').addEventListener('input', () => {
        clearTimeout(timerBusca);
        timerBusca = setTimeout(buscar, 300);
    });

    resultadosBusca.addEventListener('click', async (ev) => {
        const btn = ev.target.closest('.btn-incluir-busca');
        if (!btn) return;
        const r = resultados[Number(btn.dataset.i)];
        btn.disabled = true;
        try {
            await alterar([{ codigo: r.codigo, descricao: r.descricao }], true);
            r.na_lista = true;
            renderizarResultados();
            Toast.fire({ icon: 'success', title: `${r.codigo} incluído na inspeção` });
            const existente = pecas.find((p) => p.chave === r.codigo.replace(/\s/g, '').toUpperCase().replace(/^0+/, ''));
            if (existente) aplicarLocal([existente.chave], true); else carregar();
        } catch (e) {
            btn.disabled = false;
            Toast.fire({ icon: 'error', title: e.message });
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
