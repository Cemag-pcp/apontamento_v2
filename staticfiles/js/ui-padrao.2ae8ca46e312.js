/*
 * Padrão de telas (docs/padrao-telas.md) — funções comuns.
 * Carregado no templates/base.html, depois do Bootstrap e do SweetAlert2.
 * Tudo fica em window.UI:
 *
 *   UI.toast('Produto salvo.')                       // sucesso
 *   UI.toast('Não foi possível salvar.', 'erro')     // 'sucesso' | 'erro' | 'aviso' | 'info'
 *   const r = await UI.enviar(url, formData, { botao })   // POST com CSRF; erro vira exceção com .erros
 *   UI.marcarErros(form, { codigo: 'Informe o código.' }) / UI.limparErros(form)
 *   const erros = UI.validarObrigatorios(form)       // {} se estiver tudo preenchido (já marca os campos)
 *   if (await UI.confirmar({ titulo, texto, botao: 'Excluir', perigo: true })) { ... }
 *   const filtrar = UI.debounce(fn, 300)
 *   await UI.carregarParcial(elemento, url)          // troca só o conteúdo do elemento (filtro/paginação)
 */
(function () {
    'use strict';

    // ---------- CSRF ----------
    function lerCookie(nome) {
        const m = document.cookie.match('(?:^|; )' + nome + '=([^;]*)');
        return m ? decodeURIComponent(m[1]) : '';
    }
    function csrf() {
        const campo = document.querySelector('input[name="csrfmiddlewaretoken"]');
        return (campo && campo.value) || lerCookie('csrftoken');
    }

    // ---------- toasts ----------
    const TIPOS = {
        sucesso: { icon: 'success', timer: 3000 },
        erro: { icon: 'error', timer: 6000, showCloseButton: true },
        aviso: { icon: 'warning', timer: 5000, showCloseButton: true },
        info: { icon: 'info', timer: 3000 },
    };
    let ultimoToast = { texto: '', quando: 0 };

    function toast(texto, tipo) {
        tipo = TIPOS[tipo] ? tipo : 'sucesso';
        // não empilha o mesmo aviso disparado duas vezes seguidas
        const agora = Date.now();
        if (ultimoToast.texto === texto && agora - ultimoToast.quando < 1000) return;
        ultimoToast = { texto, quando: agora };

        if (window.Swal) {
            const cfg = TIPOS[tipo];
            Swal.fire({
                toast: true, position: 'top-end', showConfirmButton: false, timerProgressBar: true,
                icon: cfg.icon, title: texto, timer: cfg.timer, showCloseButton: !!cfg.showCloseButton,
                didOpen: (el) => {
                    el.addEventListener('mouseenter', Swal.stopTimer);
                    el.addEventListener('mouseleave', Swal.resumeTimer);
                },
            });
        } else {
            console[tipo === 'erro' ? 'error' : 'log']('[UI]', texto);
        }
    }

    // ---------- requisições ----------
    const MSG_FALHA = 'Não foi possível concluir. Tente de novo.';

    function ligarSpinner(botao, ligado) {
        if (!botao) return;
        if (ligado) {
            botao.disabled = true;
            botao.setAttribute('aria-busy', 'true');
            if (!botao.querySelector('.ui-spinner')) {
                const s = document.createElement('span');
                s.className = 'spinner-border spinner-border-sm ui-spinner';
                s.setAttribute('aria-hidden', 'true');
                botao.prepend(s);
            }
        } else {
            botao.disabled = false;
            botao.removeAttribute('aria-busy');
            botao.querySelectorAll('.ui-spinner').forEach((s) => s.remove());
        }
    }

    /**
     * POST (ou outro método) com CSRF e resposta JSON.
     * Resolve com o JSON quando o status é 2xx. Caso contrário lança Error com
     * .mensagem, .erros ({campo: msg}) e .status.
     */
    async function enviar(url, dados, opcoes) {
        opcoes = opcoes || {};
        const headers = Object.assign({ 'X-CSRFToken': csrf(), 'X-Requested-With': 'fetch', 'Accept': 'application/json' }, opcoes.headers);
        let body = dados;
        if (dados && !(dados instanceof FormData) && !(dados instanceof URLSearchParams) && typeof dados === 'object') {
            body = JSON.stringify(dados);
            headers['Content-Type'] = 'application/json';
        }
        ligarSpinner(opcoes.botao, true);
        try {
            let resp;
            try {
                resp = await fetch(url, { method: opcoes.metodo || 'POST', headers, body, signal: opcoes.signal, credentials: 'same-origin' });
            } catch (e) {
                if (e.name === 'AbortError') throw e;
                throw Object.assign(new Error('Sem conexão com o servidor. Verifique a rede e tente de novo.'), { erros: {}, status: 0 });
            }
            const json = await resp.json().catch(() => ({}));
            if (!resp.ok || json.ok === false) {
                const msg = json.mensagem || json.erro || json.error || (resp.status === 403 ? 'Sem permissão para esta ação.' : MSG_FALHA);
                throw Object.assign(new Error(msg), { erros: json.erros || {}, status: resp.status, dados: json });
            }
            return json;
        } finally {
            ligarSpinner(opcoes.botao, false);
        }
    }

    // ---------- recarga parcial (filtro, busca, paginação) ----------
    const controladores = new WeakMap();

    /**
     * Busca `url` (que devolve HTML parcial) e troca o conteúdo de `alvo`.
     * Cancela a busca anterior do mesmo alvo. Dispara 'ui:atualizado' no alvo.
     */
    async function carregarParcial(alvo, url, opcoes) {
        opcoes = opcoes || {};
        const anterior = controladores.get(alvo);
        if (anterior) anterior.abort();
        const ctrl = new AbortController();
        controladores.set(alvo, ctrl);
        alvo.classList.add('ui-carregando');
        try {
            const resp = await fetch(url, { headers: { 'X-Requested-With': 'fetch' }, signal: ctrl.signal, credentials: 'same-origin' });
            if (!resp.ok) throw new Error(resp.status === 403 ? 'Sem permissão.' : 'Não foi possível carregar a lista.');
            alvo.innerHTML = await resp.text();
            if (opcoes.atualizarUrl !== false) {
                const u = new URL(url, location.href);
                u.searchParams.delete('parcial');
                history.replaceState(null, '', u.pathname + u.search);
            }
            alvo.dispatchEvent(new CustomEvent('ui:atualizado', { bubbles: true }));
            return true;
        } catch (e) {
            if (e.name !== 'AbortError') toast(e.message || MSG_FALHA, 'erro');
            return false;
        } finally {
            if (controladores.get(alvo) === ctrl) {
                controladores.delete(alvo);
                alvo.classList.remove('ui-carregando');
            }
        }
    }

    // ---------- validação de campos ----------
    function elementoVisivel(campo) {
        // Select2 / Choices: a borda vai no componente visível
        if (campo.classList.contains('select2-hidden-accessible')) {
            return campo.nextElementSibling || campo;
        }
        const choices = campo.closest('.choices');
        if (choices) return choices;
        return campo;
    }

    function campoDoNome(form, nome) {
        const lista = form.querySelectorAll(`[name="${CSS.escape(nome)}"]`);
        if (!lista.length) return null;
        if (lista.length > 1 || lista[0].type === 'checkbox' || lista[0].type === 'radio') {
            // grupo de opções: marca o contêiner .ui-grupo (ou o pai comum)
            return lista[0].closest('.ui-grupo') || lista[0].closest('fieldset') || lista[0].parentElement;
        }
        return lista[0];
    }

    function feedbackPara(alvo) {
        const ancora = alvo.closest('.input-group') || alvo;
        let fb = ancora.nextElementSibling;
        if (!fb || !fb.classList.contains('invalid-feedback')) {
            fb = document.createElement('div');
            fb.className = 'invalid-feedback';
            fb.dataset.uiGerado = '1';
            ancora.after(fb);
        }
        return fb;
    }

    function limparCampo(alvo) {
        alvo.classList.remove('is-invalid');
        const choices = alvo.closest && alvo.closest('.choices');
        if (choices) choices.classList.remove('is-invalid');
    }

    function limparErros(form) {
        form.querySelectorAll('.is-invalid').forEach(limparCampo);
        form.querySelectorAll('.invalid-feedback[data-ui-gerado]').forEach((fb) => fb.remove());
    }

    /** erros = { nomeDoCampo: 'mensagem' }. Retorna o primeiro campo marcado. */
    function marcarErros(form, erros) {
        limparErros(form);
        let primeiro = null;
        Object.entries(erros || {}).forEach(([nome, msg]) => {
            const alvo = campoDoNome(form, nome);
            if (!alvo) return;
            alvo.classList.add('is-invalid');
            const visivel = elementoVisivel(alvo);
            if (visivel !== alvo) visivel.classList.add('is-invalid');
            feedbackPara(alvo.classList.contains('select2-hidden-accessible') ? (alvo.nextElementSibling || alvo) : alvo).textContent = msg;
            primeiro = primeiro || alvo;
        });
        if (primeiro) {
            const foco = primeiro.matches('input, select, textarea') ? primeiro : primeiro.querySelector('input, select, textarea');
            if (foco) foco.focus({ preventScroll: true });
            primeiro.scrollIntoView({ block: 'center', behavior: 'smooth' });
        }
        return primeiro;
    }

    /** Confere [required] e grupos [data-ui-obrigatorio] (ex.: ao menos um checkbox). Marca e devolve os erros. */
    function validarObrigatorios(form) {
        const erros = {};
        form.querySelectorAll('[required]').forEach((c) => {
            if (c.disabled || !c.name) return;
            const vazio = (c.type === 'checkbox' || c.type === 'radio')
                ? !form.querySelector(`[name="${CSS.escape(c.name)}"]:checked`)
                : !String(c.value || '').trim();
            if (vazio) erros[c.name] = c.dataset.uiMensagem || 'Campo obrigatório.';
        });
        form.querySelectorAll('[data-ui-obrigatorio]').forEach((grupo) => {
            const nome = grupo.dataset.uiObrigatorio;
            if (!grupo.querySelector(`[name="${CSS.escape(nome)}"]:checked`)) {
                erros[nome] = grupo.dataset.uiMensagem || 'Selecione ao menos uma opção.';
            }
        });
        if (Object.keys(erros).length) marcarErros(form, erros);
        else limparErros(form);
        return erros;
    }

    // o destaque some quando o usuário corrige o campo
    function aoCorrigir(ev) {
        const c = ev.target;
        if (!c.closest || !c.closest('form')) return;
        const alvo = (c.type === 'checkbox' || c.type === 'radio') ? (c.closest('.ui-grupo') || c) : c;
        if (!alvo.classList.contains('is-invalid')) return;
        limparCampo(alvo);
        const fb = (alvo.closest('.input-group') || alvo).nextElementSibling;
        if (fb && fb.dataset.uiGerado) fb.remove();
    }
    document.addEventListener('input', aoCorrigir, true);
    document.addEventListener('change', aoCorrigir, true);

    // ---------- confirmação ----------
    async function confirmar(opcoes) {
        opcoes = opcoes || {};
        if (!window.Swal) return window.confirm(opcoes.texto || opcoes.titulo || 'Confirmar?');
        const r = await Swal.fire({
            title: opcoes.titulo || 'Confirmar?',
            text: opcoes.texto || '',
            html: opcoes.html,
            icon: opcoes.icone || (opcoes.perigo ? 'warning' : 'question'),
            showCancelButton: true,
            confirmButtonText: opcoes.botao || 'Confirmar',
            cancelButtonText: opcoes.cancelar || 'Cancelar',
            confirmButtonColor: opcoes.perigo ? '#d92d20' : '#1570ef',
            cancelButtonColor: '#667085',
            reverseButtons: true,
            focusCancel: !!opcoes.perigo,
        });
        return r.isConfirmed;
    }

    // ---------- utilidades ----------
    function debounce(fn, ms) {
        let t;
        return function () {
            const args = arguments, ctx = this;
            clearTimeout(t);
            t = setTimeout(() => fn.apply(ctx, args), ms == null ? 300 : ms);
        };
    }

    window.UI = { toast, enviar, carregarParcial, marcarErros, limparErros, validarObrigatorios, confirmar, debounce, csrf };
})();
