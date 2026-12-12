// Gerenciar acessos (usuários, setores e permissões) — segue docs/padrao-telas.md (usa window.UI de static/js/ui-padrao.js).
// A lista é pequena: vem inteira do servidor e filtro/paginação são feitos aqui.
document.addEventListener('DOMContentLoaded', () => {
    const app = document.getElementById('acessos-app');
    if (!app) return;

    const API = {
        usuarios: '/core/api/usuarios/',
        criar: '/core/api/criar-usuario/',
        editar: id => `/core/api/usuarios/${id}/editar/`,
        ativo: id => `/core/api/usuarios/${id}/ativo/`,
        permissoes: id => `/core/api/listar-acessos/${id}/`,
        salvarPermissoes: id => `/core/api/atualizar-acessos/${id}/update`,
    };
    const PILL_TIPO = {
        admin: 'ui-pill-vermelho', pcp: 'ui-pill-verde', supervisor: 'ui-pill-azul',
        inspetor: 'ui-pill-laranja', almoxarifado: 'ui-pill-azul', compras: 'ui-pill-laranja', operador: 'ui-pill-cinza',
    };

    const campoAtivo = document.getElementById('filtro-ativo');
    const campoTipo = document.getElementById('filtro-tipo');
    const campoSetor = document.getElementById('filtro-setor');
    const campoBusca = document.getElementById('filtro-busca');
    const campoPorPagina = document.getElementById('por-pagina');
    const btnLimpar = document.querySelector('#acessosFiltros [data-acessos-limpar]');
    const lista = document.getElementById('acessosLista');
    const tbody = document.getElementById('corpo-acessos');

    const inicial = new URLSearchParams(location.search);
    let usuarios = [];
    let pagina = Number(inicial.get('page')) || 1;
    let porPagina = Number(inicial.get('page_size')) || 25;
    campoAtivo.value = inicial.get('ativo') || 'true';
    if (campoAtivo.selectedIndex < 0) campoAtivo.value = 'true';
    campoTipo.value = inicial.get('tipo') || '';
    campoSetor.value = inicial.get('setor') || '';
    if (campoSetor.selectedIndex < 0) campoSetor.value = '';
    campoBusca.value = inicial.get('search') || '';
    campoPorPagina.value = String(porPagina);

    const esc = t => String(t ?? '').replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
    const semAcento = t => String(t || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
    const pillTipo = u => `<span class="ui-pill ${PILL_TIPO[u.tipo_acesso] || 'ui-pill-cinza'}">${esc(u.tipo_rotulo || u.tipo_acesso)}</span>`;

    function temFiltro() {
        return !!(campoAtivo.value !== 'true' || campoTipo.value || campoSetor.value || campoBusca.value.trim());
    }

    function atualizarUrl() {
        const p = new URLSearchParams();
        if (campoAtivo.value !== 'true') p.set('ativo', campoAtivo.value);
        if (campoTipo.value) p.set('tipo', campoTipo.value);
        if (campoSetor.value) p.set('setor', campoSetor.value);
        const busca = campoBusca.value.trim();
        if (busca) p.set('search', busca);
        if (pagina > 1) p.set('page', pagina);
        if (porPagina !== 25) p.set('page_size', porPagina);
        history.replaceState(null, '', location.pathname + (p.toString() ? `?${p}` : ''));
    }

    function linha(u) {
        const setores = (u.setores || []).map(s => esc(s.nome)).join(', ');
        return `
        <tr>
            <td class="ui-destaque">${esc(u.username)}</td>
            <td>${pillTipo(u)}</td>
            <td>${setores || '<span class="ui-cinza">Sem setor</span>'}</td>
            <td class="text-end ui-num">${u.total_permissoes ?? 0}</td>
            <td>${u.ativo ? '<span class="ui-pill ui-pill-verde">Ativo</span>' : '<span class="ui-pill ui-pill-cinza">Inativo</span>'}</td>
            <td class="text-end">
                <div class="dropdown">
                    <button type="button" class="ui-acoes" data-bs-toggle="dropdown" data-bs-popper-config='{"strategy":"fixed"}' aria-expanded="false" aria-label="Ações de ${esc(u.username)}">
                        <i class="bi bi-three-dots"></i>
                    </button>
                    <ul class="dropdown-menu dropdown-menu-end ui-menu">
                        <li><button type="button" class="dropdown-item" data-usuario-editar="${u.id}"><i class="bi bi-pencil"></i> Editar</button></li>
                        <li><button type="button" class="dropdown-item" data-usuario-permissoes="${u.id}"><i class="bi bi-shield-lock"></i> Permissões</button></li>
                        <li><hr class="dropdown-divider"></li>
                        <li><button type="button" class="dropdown-item ${u.ativo ? '' : 'text-success'}" data-usuario-alternar="${u.id}">
                            <i class="bi ${u.ativo ? 'bi-slash-circle' : 'bi-check-circle'}"></i> ${u.ativo ? 'Desativar' : 'Ativar'}
                        </button></li>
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
        document.getElementById('paginacao-acessos').innerHTML = partes.join('');
    }

    function renderizar() {
        btnLimpar.classList.toggle('d-none', !temFiltro());
        const busca = semAcento(campoBusca.value.trim());
        const setor = campoSetor.value;
        const filtrados = usuarios.filter(u =>
            (campoAtivo.value === 'all' || String(u.ativo) === campoAtivo.value) &&
            (!campoTipo.value || u.tipo_acesso === campoTipo.value) &&
            (!setor || (setor === 'sem' ? !(u.setores || []).length : (u.setores || []).some(s => String(s.id) === setor))) &&
            (!busca || semAcento(u.username).includes(busca))
        );
        const total = filtrados.length;
        const totalPaginas = Math.max(1, Math.ceil(total / porPagina));
        pagina = Math.min(Math.max(1, pagina), totalPaginas);
        const pag = filtrados.slice((pagina - 1) * porPagina, pagina * porPagina);
        atualizarUrl();

        tbody.innerHTML = pag.length ? pag.map(linha).join('') :
            `<tr><td colspan="6" class="ui-vazio">Nenhum usuário encontrado.${
                temFiltro() ? '<div class="mt-2"><button type="button" class="ui-btn ui-btn-claro" data-acessos-limpar>Limpar filtros</button></div>' : ''
            }</td></tr>`;
        const inicio = total ? (pagina - 1) * porPagina + 1 : 0;
        document.getElementById('resumo-acessos').textContent = total ? `Resultados: ${inicio} - ${inicio + pag.length - 1} de ${total}` : 'Resultados: 0';
        renderizarPaginacao(totalPaginas);
    }

    async function carregar() {
        lista.classList.add('ui-carregando');
        try {
            const resp = await fetch(API.usuarios, { credentials: 'same-origin' });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(data.mensagem || data.error || 'Não foi possível carregar os usuários.');
            usuarios = Array.isArray(data) ? data : [];
            renderizar();
        } catch (e) {
            UI.toast(e.message, 'erro');
        } finally {
            lista.classList.remove('ui-carregando');
        }
    }

    function limparFiltros() {
        campoAtivo.value = 'true';
        campoTipo.value = '';
        campoSetor.value = '';
        campoBusca.value = '';
        pagina = 1;
        renderizar();
    }

    // ---------------- modal novo / editar usuário ----------------
    const modalUsuarioEl = document.getElementById('modal-usuario');
    const modalUsuario = bootstrap.Modal.getOrCreateInstance(modalUsuarioEl);
    const form = document.getElementById('form-usuario');
    const btnSalvarUsuario = document.getElementById('btn-salvar-usuario');
    const u = {
        id: document.getElementById('usuario-id'),
        username: document.getElementById('usuario-username'),
        password: document.getElementById('usuario-password'),
        tipo: document.getElementById('usuario-tipo'),
    };

    function abrirUsuario(usuario) {
        form.reset();
        UI.limparErros(form);
        const editando = !!usuario;
        u.id.value = editando ? usuario.id : '';
        u.username.value = editando ? usuario.username : '';
        u.password.type = 'password';
        // senha: obrigatória só no cadastro; tipo: só se escolhe no cadastro
        u.password.required = !editando;
        u.tipo.value = editando ? usuario.tipo_acesso : (campoTipo.value || '');
        u.tipo.disabled = editando;
        u.tipo.required = !editando;
        document.getElementById('rotulo-senha').textContent = editando ? 'Nova senha' : 'Senha';
        document.getElementById('senha-obrigatoria').classList.toggle('d-none', editando);
        document.getElementById('dica-senha').classList.toggle('d-none', !editando);
        document.getElementById('dica-tipo').classList.toggle('d-none', !editando);
        const marcados = new Set((editando ? usuario.setores : []).map(s => String(s.id)));
        form.querySelectorAll('input[name="setor_ids"]').forEach(cb => { cb.checked = marcados.has(cb.value); });
        document.getElementById('modal-usuario-label').textContent = editando ? `Editar usuário ${usuario.username}` : 'Novo usuário';
        btnSalvarUsuario.textContent = editando ? 'Salvar alterações' : 'Cadastrar usuário';
        modalUsuario.show();
    }

    async function salvarUsuario(ev) {
        ev.preventDefault();
        if (Object.keys(UI.validarObrigatorios(form)).length) {
            UI.toast('Preencha os campos destacados.', 'erro');
            return;
        }
        const id = u.id.value;
        const dados = {
            username: u.username.value.trim(),
            password: u.password.value.trim(),
            setor_ids: [...form.querySelectorAll('input[name="setor_ids"]:checked')].map(cb => Number(cb.value)),
        };
        if (!id) dados.tipo_acesso = u.tipo.value;
        try {
            const r = await UI.enviar(id ? API.editar(id) : API.criar, dados, { metodo: 'POST', botao: btnSalvarUsuario });
            modalUsuario.hide();
            UI.toast(r.mensagem || 'Usuário salvo.');
            if (!id) {
                // mostra o usuário recém-cadastrado
                campoBusca.value = dados.username;
                campoAtivo.value = 'true';
                campoTipo.value = '';
                campoSetor.value = '';
                pagina = 1;
            }
            await carregar();
        } catch (e) {
            if (e.erros && Object.keys(e.erros).length) UI.marcarErros(form, e.erros);
            UI.toast(e.message, 'erro');
        }
    }

    document.getElementById('btn-ver-senha').addEventListener('click', ev => {
        const mostrar = u.password.type === 'password';
        u.password.type = mostrar ? 'text' : 'password';
        ev.currentTarget.querySelector('i').className = mostrar ? 'bi bi-eye-slash' : 'bi bi-eye';
    });
    modalUsuarioEl.addEventListener('shown.bs.modal', () => u.username.focus());
    form.addEventListener('submit', salvarUsuario);

    // ---------------- modal permissões ----------------
    const modalPermEl = document.getElementById('modal-permissoes');
    const modalPerm = bootstrap.Modal.getOrCreateInstance(modalPermEl);
    const permLista = document.getElementById('perm-lista');
    const permBusca = document.getElementById('perm-busca');
    const btnSalvarPerm = document.getElementById('btn-salvar-permissoes');
    let permUsuario = null;

    // Sub-acessos (nome "<tela>#<acao>", ver core/permissoes.py) vão logo
    // abaixo da tela a que pertencem; sem a tela no grupo, ficam no fim.
    function ordenarComSubacessos(rotas) {
        const subPorTela = {};
        rotas.filter(r => r.nome.includes('#')).forEach(r => {
            const tela = r.nome.split('#')[0];
            (subPorTela[tela] = subPorTela[tela] || []).push(r);
        });
        const ordenadas = [];
        rotas.filter(r => !r.nome.includes('#')).forEach(r => {
            ordenadas.push(r, ...(subPorTela[r.nome] || []));
            delete subPorTela[r.nome];
        });
        Object.values(subPorTela).forEach(subs => ordenadas.push(...subs));
        return ordenadas;
    }

    function atualizarContadores() {
        const todos = permLista.querySelectorAll('input[type="checkbox"]');
        const marcados = permLista.querySelectorAll('input[type="checkbox"]:checked');
        document.getElementById('perm-contador').textContent = todos.length ? `${marcados.length} de ${todos.length} permissões` : '';
        permLista.querySelectorAll('.perm-grupo').forEach(g => {
            const total = g.querySelectorAll('input[type="checkbox"]').length;
            const ativos = g.querySelectorAll('input[type="checkbox"]:checked').length;
            const pill = g.querySelector('[data-perm-contador]');
            pill.textContent = `${ativos}/${total}`;
            pill.className = `ui-pill ${ativos === total ? 'ui-pill-verde' : ativos ? 'ui-pill-azul' : 'ui-pill-cinza'}`;
        });
    }

    function renderizarPermissoes(rotas) {
        const porApp = {};
        rotas.forEach(r => { (porApp[r.app] = porApp[r.app] || []).push(r); });
        permLista.innerHTML = Object.entries(porApp).map(([app, itens], i) => `
            <div class="perm-grupo">
                <div class="perm-grupo-cabecalho" role="button" aria-controls="perm-grupo-${i}" aria-expanded="true">
                    <div class="d-flex align-items-center gap-2">
                        <i class="bi bi-chevron-down small"></i>
                        <span class="fw-semibold">${esc(app)}</span>
                        <span data-perm-contador></span>
                    </div>
                    <div class="d-flex gap-1">
                        <button type="button" class="ui-btn ui-btn-claro" data-perm-grupo="1">Marcar</button>
                        <button type="button" class="ui-btn ui-btn-claro" data-perm-grupo="0">Desmarcar</button>
                    </div>
                </div>
                <div class="collapse show" id="perm-grupo-${i}">
                    ${ordenarComSubacessos(itens).map(r => `
                        <div class="perm-item ${r.nome.includes('#') ? 'perm-subitem' : ''}">
                            <label class="small" for="perm-${r.id}">${r.nome.includes('#') ? '<i class="bi bi-arrow-return-right ui-cinza me-1"></i>' : ''}${esc(r.descricao)}</label>
                            <div class="form-check form-switch mb-0 ms-2">
                                <input class="form-check-input" type="checkbox" role="switch" id="perm-${r.id}" value="${r.id}" ${r.ativo ? 'checked' : ''}>
                            </div>
                        </div>`).join('')}
                </div>
            </div>`).join('') || '<div class="ui-vazio">Nenhuma permissão cadastrada.</div>';
        atualizarContadores();
    }

    function filtrarPermissoes() {
        const q = semAcento(permBusca.value.trim());
        permLista.querySelectorAll('.perm-grupo').forEach(g => {
            let visiveis = 0;
            g.querySelectorAll('.perm-item').forEach(item => {
                const ok = !q || semAcento(item.textContent).includes(q);
                item.classList.toggle('d-none', !ok);
                if (ok) visiveis++;
            });
            g.classList.toggle('d-none', !visiveis);
            // com busca ativa, abre os grupos para mostrar o que achou
            if (q && visiveis) bootstrap.Collapse.getOrCreateInstance(g.querySelector('.collapse'), { toggle: false }).show();
        });
    }

    async function abrirPermissoes(usuario) {
        permUsuario = usuario;
        permBusca.value = '';
        document.getElementById('modal-permissoes-label').textContent = `Permissões de ${usuario.username}`;
        document.getElementById('perm-tipo').innerHTML = pillTipo(usuario);
        document.getElementById('perm-contador').textContent = '';
        permLista.innerHTML = '<div class="ui-vazio">Carregando permissões...</div>';
        btnSalvarPerm.disabled = true;
        modalPerm.show();
        try {
            const resp = await fetch(API.permissoes(usuario.id), { credentials: 'same-origin' });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(data.mensagem || data.error || 'Não foi possível carregar as permissões.');
            renderizarPermissoes(Array.isArray(data) ? data : []);
            btnSalvarPerm.disabled = false;
        } catch (e) {
            permLista.innerHTML = `<div class="ui-vazio">${esc(e.message)}</div>`;
            UI.toast(e.message, 'erro');
        }
    }

    async function salvarPermissoes() {
        if (!permUsuario) return;
        const ids = [...permLista.querySelectorAll('input[type="checkbox"]:checked')].map(cb => Number(cb.value));
        try {
            const r = await UI.enviar(API.salvarPermissoes(permUsuario.id), { permissoes: ids }, { metodo: 'POST', botao: btnSalvarPerm });
            modalPerm.hide();
            UI.toast(r.mensagem || 'Permissões atualizadas.');
            await carregar();
        } catch (e) {
            UI.toast(e.message, 'erro');
        }
    }

    permLista.addEventListener('change', ev => { if (ev.target.matches('input[type="checkbox"]')) atualizarContadores(); });
    permLista.addEventListener('click', ev => {
        const btn = ev.target.closest('[data-perm-grupo]');
        if (btn) {
            const marcar = btn.dataset.permGrupo === '1';
            btn.closest('.perm-grupo').querySelectorAll('.perm-item:not(.d-none) input[type="checkbox"]').forEach(cb => { cb.checked = marcar; });
            atualizarContadores();
            return;
        }
        const cabecalho = ev.target.closest('.perm-grupo-cabecalho');
        if (cabecalho) bootstrap.Collapse.getOrCreateInstance(cabecalho.nextElementSibling, { toggle: false }).toggle();
    });
    permLista.addEventListener('show.bs.collapse', ev => {
        ev.target.previousElementSibling.classList.remove('collapsed');
        ev.target.previousElementSibling.setAttribute('aria-expanded', 'true');
    });
    permLista.addEventListener('hide.bs.collapse', ev => {
        ev.target.previousElementSibling.classList.add('collapsed');
        ev.target.previousElementSibling.setAttribute('aria-expanded', 'false');
    });
    modalPermEl.querySelectorAll('[data-perm-todos]').forEach(btn => btn.addEventListener('click', () => {
        const marcar = btn.dataset.permTodos === '1';
        // com busca ativa, vale só para as permissões visíveis
        permLista.querySelectorAll('.perm-grupo:not(.d-none) .perm-item:not(.d-none) input[type="checkbox"]').forEach(cb => { cb.checked = marcar; });
        atualizarContadores();
    }));
    permBusca.addEventListener('input', UI.debounce(filtrarPermissoes, 150));
    btnSalvarPerm.addEventListener('click', salvarPermissoes);

    // ---------------- ativar / desativar ----------------
    async function alternar(usuario) {
        const desativar = usuario.ativo;
        const ok = await UI.confirmar({
            titulo: `${desativar ? 'Desativar' : 'Ativar'} o usuário ${usuario.username}?`,
            texto: desativar
                ? 'Ele não vai mais conseguir entrar no sistema nem no app, e quem estiver logado com ele sai. Dá para ativar de novo depois.'
                : 'Ele volta a entrar no sistema com a mesma senha e as mesmas permissões.',
            botao: desativar ? 'Desativar' : 'Ativar',
            perigo: desativar,
        });
        if (!ok) return;
        try {
            const r = await UI.enviar(API.ativo(usuario.id), { ativo: !desativar }, { metodo: 'POST' });
            UI.toast(r.mensagem || 'Usuário atualizado.');
            await carregar();
        } catch (e) {
            UI.toast(e.message, 'erro');
        }
    }

    // ---------------- eventos da tela ----------------
    document.getElementById('btn-novo-usuario').addEventListener('click', () => abrirUsuario(null));
    campoAtivo.addEventListener('change', () => { pagina = 1; renderizar(); });
    campoTipo.addEventListener('change', () => { pagina = 1; renderizar(); });
    campoSetor.addEventListener('change', () => { pagina = 1; renderizar(); });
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
        if (ev.target.closest('[data-acessos-limpar]')) { limparFiltros(); return; }
        const editar = ev.target.closest('[data-usuario-editar]');
        if (editar) {
            const usuario = usuarios.find(x => String(x.id) === editar.dataset.usuarioEditar);
            if (usuario) abrirUsuario(usuario);
            return;
        }
        const alt = ev.target.closest('[data-usuario-alternar]');
        if (alt) {
            const usuario = usuarios.find(x => String(x.id) === alt.dataset.usuarioAlternar);
            if (usuario) alternar(usuario);
            return;
        }
        const perm = ev.target.closest('[data-usuario-permissoes]');
        if (perm) {
            const usuario = usuarios.find(x => String(x.id) === perm.dataset.usuarioPermissoes);
            if (usuario) abrirPermissoes(usuario);
        }
    });

    carregar();
});
