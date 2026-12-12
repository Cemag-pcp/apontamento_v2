// Notificação WhatsApp — segue docs/padrao-telas.md (usa window.UI de static/js/ui-padrao.js).
// Tela principal: tabela com os tipos de notificação. Clicar num tipo abre a janela com os
// destinatários dele; cadastrar/editar troca o painel dentro da mesma janela.
// A lista de destinatários é pequena: vem inteira do servidor e os filtros são aplicados aqui.
document.addEventListener('DOMContentLoaded', () => {
    const app = document.getElementById('notificacoes-app');
    if (!app) return;

    const API = app.dataset.apiUrl;
    const URL_ADD = app.dataset.addUrl;
    const urlEditar = id => `/cadastro/edit/destinatario-notificacao/${id}/`;
    const urlExcluir = id => `/cadastro/delete/destinatario-notificacao/${id}/`;

    const tabelaTipos = document.getElementById('tabelaTiposNotificacao');
    const listaPrincipal = document.getElementById('notificacoesLista');

    const modalEl = document.getElementById('modalDestinatariosNotificacao');
    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    const titulo = document.getElementById('modalDestinatariosNotificacaoLabel');
    const painelLista = modalEl.querySelector('[data-painel="lista"]');
    const painelForm = modalEl.querySelector('[data-painel="form"]');
    const campoStatus = document.getElementById('f-status');
    const campoBusca = document.getElementById('f-search');
    const tbody = document.getElementById('tabelaDestinatariosNotificacao');
    const resumo = document.getElementById('notificacoes-resumo');

    const form = document.getElementById('formDestinatarioNotificacao');
    const btnSalvar = document.getElementById('btnSalvarDestinatario');
    const c = {
        id: document.getElementById('destinatarioNotificacaoId'),
        tipo: document.getElementById('destinatarioNotificacaoTipo'),
        nome: document.getElementById('destinatarioNotificacaoNome'),
        telefone: document.getElementById('destinatarioNotificacaoTelefone'),
        ativo: document.getElementById('destinatarioNotificacaoAtivo'),
    };

    let todos = [];
    const porId = new Map();
    const tipo = { valor: '', rotulo: '' };

    const escapeHtml = valor => String(valor ?? '')
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    const semAcento = t => String(t || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();

    // 5585999012483 -> +55 (85) 99901-2483
    function telefoneFormatado(tel) {
        const m = String(tel || '').match(/^(\d{2})(\d{2})(\d{4,5})(\d{4})$/);
        return m ? `+${m[1]} (${m[2]}) ${m[3]}-${m[4]}` : tel;
    }

    // guarda na URL a notificação aberta (vazio = só a tabela principal)
    function atualizarUrl(valor) {
        history.replaceState(null, '', location.pathname + (valor ? `?tipo=${encodeURIComponent(valor)}` : ''));
    }

    // ---------------- dados ----------------
    async function carregar() {
        listaPrincipal.classList.add('ui-carregando');
        tbody.closest('.ui-card').classList.add('ui-carregando');
        try {
            const resp = await fetch(API, { credentials: 'same-origin' });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(data.mensagem || data.error || 'Não foi possível carregar os destinatários.');
            todos = data.destinatarios || [];
            porId.clear();
            todos.forEach(d => porId.set(String(d.id), d));
            renderizarTipos();
            renderizarDestinatarios();
        } catch (e) {
            UI.toast(e.message, 'erro');
        } finally {
            listaPrincipal.classList.remove('ui-carregando');
            tbody.closest('.ui-card').classList.remove('ui-carregando');
        }
    }

    // ---------------- tabela principal (tipos) ----------------
    function renderizarTipos() {
        tabelaTipos.querySelectorAll('tr[data-tipo]').forEach(tr => {
            const doTipo = todos.filter(d => d.tipo_notificacao === tr.dataset.tipo);
            const ativos = doTipo.filter(d => d.ativo).length;
            const inativos = doTipo.length - ativos;
            tr.querySelector('[data-contagem-ativos]').innerHTML = ativos ? ativos : '<span class="ui-cinza">0</span>';
            tr.querySelector('[data-contagem-inativos]').innerHTML = inativos ? inativos : '<span class="ui-cinza">0</span>';
        });
    }

    function abrirTipo(valor, rotulo) {
        tipo.valor = valor;
        tipo.rotulo = rotulo;
        titulo.textContent = `Destinatários — ${rotulo}`;
        campoStatus.value = '';
        campoBusca.value = '';
        mostrarPainel('lista');
        renderizarDestinatarios();
        atualizarUrl(valor);
        modal.show();
    }

    // ---------------- destinatários do tipo aberto ----------------
    function linha(d) {
        return `
        <tr>
            <td class="ui-destaque">${escapeHtml(d.nome)}</td>
            <td>${escapeHtml(telefoneFormatado(d.telefone))}</td>
            <td>${d.ativo ? '<span class="ui-pill ui-pill-verde">Ativo</span>' : '<span class="ui-pill ui-pill-cinza">Inativo</span>'}</td>
            <td class="text-end">
                <div class="dropdown">
                    <button type="button" class="ui-acoes" data-bs-toggle="dropdown" data-bs-popper-config='{"strategy":"fixed"}' aria-expanded="false" aria-label="Ações de ${escapeHtml(d.nome)}">
                        <i class="bi bi-three-dots"></i>
                    </button>
                    <ul class="dropdown-menu dropdown-menu-end ui-menu">
                        <li><button type="button" class="dropdown-item" data-destinatario-editar="${d.id}"><i class="bi bi-pencil"></i> Editar</button></li>
                        <li><button type="button" class="dropdown-item ${d.ativo ? '' : 'text-success'}" data-destinatario-alternar="${d.id}">
                            <i class="bi ${d.ativo ? 'bi-slash-circle' : 'bi-check-circle'}"></i> ${d.ativo ? 'Desativar' : 'Ativar'}
                        </button></li>
                        <li><hr class="dropdown-divider"></li>
                        <li><button type="button" class="dropdown-item text-danger" data-destinatario-excluir="${d.id}"><i class="bi bi-trash"></i> Excluir</button></li>
                    </ul>
                </div>
            </td>
        </tr>`;
    }

    function renderizarDestinatarios() {
        if (!tipo.valor) return;
        const doTipo = todos.filter(d => d.tipo_notificacao === tipo.valor);
        const busca = semAcento(campoBusca.value.trim());
        const buscaDigitos = campoBusca.value.replace(/\D/g, '');
        const temFiltro = !!(campoStatus.value || busca);
        const filtrados = doTipo.filter(d =>
            (!campoStatus.value || (campoStatus.value === 'ativos') === d.ativo) &&
            (!busca || semAcento(d.nome).includes(busca) || (buscaDigitos && d.telefone.includes(buscaDigitos)))
        );
        let vazio = 'Nenhum destinatário cadastrado para esta notificação.';
        if (temFiltro) vazio = 'Nenhum destinatário encontrado.<div class="mt-2"><button type="button" class="ui-btn ui-btn-claro" data-notificacoes-limpar>Limpar filtros</button></div>';
        tbody.innerHTML = filtrados.length ? filtrados.map(linha).join('') : `<tr><td colspan="4" class="ui-vazio">${vazio}</td></tr>`;
        resumo.textContent = filtrados.length ? `Resultados: ${filtrados.length} de ${doTipo.length}` : 'Resultados: 0';
    }

    // ---------------- painéis da janela ----------------
    function mostrarPainel(qual) {
        painelLista.classList.toggle('d-none', qual !== 'lista');
        painelForm.classList.toggle('d-none', qual !== 'form');
        if (qual === 'lista') titulo.textContent = `Destinatários — ${tipo.rotulo}`;
    }

    function abrirForm(d) {
        form.reset();
        UI.limparErros(form);
        const editando = !!d;
        c.id.value = editando ? d.id : '';
        c.tipo.value = editando ? d.tipo_notificacao : tipo.valor;
        c.nome.value = editando ? d.nome : '';
        c.telefone.value = editando ? d.telefone : '';
        c.ativo.checked = editando ? d.ativo : true;
        titulo.textContent = editando ? `Editar destinatário ${d.nome}` : `Novo destinatário — ${tipo.rotulo}`;
        btnSalvar.textContent = editando ? 'Salvar alterações' : 'Cadastrar destinatário';
        mostrarPainel('form');
        c.nome.focus();
    }

    async function salvar(ev) {
        ev.preventDefault();
        if (Object.keys(UI.validarObrigatorios(form)).length) {
            UI.toast('Preencha os campos destacados.', 'erro');
            return;
        }
        const id = c.id.value;
        const dados = {
            tipo_notificacao: c.tipo.value,
            nome: c.nome.value.trim(),
            telefone: c.telefone.value.trim(),
            ativo: c.ativo.checked,
        };
        try {
            const r = await UI.enviar(id ? urlEditar(id) : URL_ADD, dados, { metodo: id ? 'PUT' : 'POST', botao: btnSalvar });
            UI.toast(r.mensagem || 'Destinatário salvo.');
            mostrarPainel('lista');
            await carregar();
        } catch (e) {
            if (e.erros && Object.keys(e.erros).length) UI.marcarErros(form, e.erros);
            UI.toast(e.message, 'erro');
        }
    }

    async function alternar(d) {
        const desativar = d.ativo;
        const ok = await UI.confirmar({
            titulo: `${desativar ? 'Desativar' : 'Ativar'} o destinatário ${d.nome}?`,
            texto: desativar ? `Ele deixa de receber a notificação "${d.tipo_rotulo}".` : `Ele volta a receber a notificação "${d.tipo_rotulo}".`,
            botao: desativar ? 'Desativar' : 'Ativar',
            perigo: desativar,
        });
        if (!ok) return;
        try {
            const r = await UI.enviar(urlEditar(d.id), { ativo: !d.ativo }, { metodo: 'PUT' });
            UI.toast(r.mensagem);
            carregar();
        } catch (e) {
            UI.toast(e.message, 'erro');
        }
    }

    async function excluir(d) {
        const ok = await UI.confirmar({
            titulo: `Excluir o destinatário ${d.nome}?`,
            texto: 'Esta ação não pode ser desfeita. Para só parar de enviar, use Desativar.',
            botao: 'Excluir',
            perigo: true,
        });
        if (!ok) return;
        try {
            const r = await UI.enviar(urlExcluir(d.id), null, { metodo: 'DELETE' });
            UI.toast(r.mensagem);
            carregar();
        } catch (e) {
            UI.toast(e.message, 'erro');
        }
    }

    // ---------------- eventos ----------------
    tabelaTipos.addEventListener('click', ev => {
        const tr = ev.target.closest('tr[data-tipo]');
        if (tr) abrirTipo(tr.dataset.tipo, tr.dataset.rotulo);
    });
    tabelaTipos.addEventListener('keydown', ev => {
        const tr = ev.target.closest('tr[data-tipo]');
        if (tr && (ev.key === 'Enter' || ev.key === ' ')) { ev.preventDefault(); abrirTipo(tr.dataset.tipo, tr.dataset.rotulo); }
    });

    modalEl.addEventListener('hidden.bs.modal', () => { mostrarPainel('lista'); atualizarUrl(''); });

    document.getElementById('btn-novo-destinatario').addEventListener('click', () => abrirForm(null));
    painelForm.querySelector('[data-voltar-lista]').addEventListener('click', () => mostrarPainel('lista'));
    form.addEventListener('submit', salvar);

    campoStatus.addEventListener('change', renderizarDestinatarios);
    campoBusca.addEventListener('input', UI.debounce(renderizarDestinatarios, 200));

    painelLista.addEventListener('click', ev => {
        if (ev.target.closest('[data-notificacoes-limpar]')) {
            campoStatus.value = '';
            campoBusca.value = '';
            renderizarDestinatarios();
            return;
        }
        const pegar = (sel, chave) => { const b = ev.target.closest(sel); return b ? porId.get(b.dataset[chave]) : null; };
        const editar = pegar('[data-destinatario-editar]', 'destinatarioEditar');
        if (editar) { abrirForm(editar); return; }
        const alt = pegar('[data-destinatario-alternar]', 'destinatarioAlternar');
        if (alt) { alternar(alt); return; }
        const exc = pegar('[data-destinatario-excluir]', 'destinatarioExcluir');
        if (exc) excluir(exc);
    });

    // ?tipo=... reabre a notificação que estava aberta
    carregar().then(() => {
        const tipoUrl = new URLSearchParams(location.search).get('tipo');
        const tr = tipoUrl && tabelaTipos.querySelector(`tr[data-tipo="${CSS.escape(tipoUrl)}"]`);
        if (tr) abrirTipo(tr.dataset.tipo, tr.dataset.rotulo);
    });
});
