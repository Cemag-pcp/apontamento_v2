// Solicitar ao almoxarifado (requisição / transferência) — segue docs/padrao-telas.md (usa window.UI de static/js/ui-padrao.js).
// Tela pública (sem login), usada no chão de fábrica: precisa funcionar bem no celular.
document.addEventListener('DOMContentLoaded', () => {
    const app = document.getElementById('solicitacao-app');
    if (!app) return;

    const URL_SALVAR = app.dataset.urlSalvar;
    const URL_CC = app.dataset.urlCc;
    const URL_UNIDADE = app.dataset.urlUnidade;
    const URL_CLASSES = app.dataset.urlClasses;

    const forms = {
        requisicao: document.getElementById('formRequisicao'),
        transferencia: document.getElementById('formTransferencia'),
    };
    const DESCRICAO = {
        requisicao: 'Material para consumo interno.',
        transferencia: 'Material para uso nas máquinas.',
    };
    const btnEnviar = document.getElementById('btn-enviar');
    let tipoAtual = 'requisicao';

    const $ = window.jQuery;

    // ---------------- Select2 ----------------
    function select2(el, dropdownParent) {
        $(el).select2({
            theme: 'bootstrap-5',
            width: '100%',
            placeholder: 'Selecione...',
            allowClear: false,
            dropdownParent: dropdownParent ? $(dropdownParent) : undefined,
            language: { noResults: () => 'Nada encontrado' },
        });
        // o destaque de erro some quando escolhe uma opção
        $(el).on('select2:select', () => {
            el.classList.remove('is-invalid');
            const fb = el.nextElementSibling && el.nextElementSibling.nextElementSibling;
            if (fb && fb.classList.contains('invalid-feedback') && fb.dataset.uiGerado) fb.remove();
        });
    }
    Object.values(forms).forEach(f => f.querySelectorAll('select').forEach(s => select2(s)));
    document.querySelectorAll('#modal-nova-matricula select').forEach(s => select2(s, '#modal-nova-matricula'));
    document.querySelectorAll('#modal-novo-item select').forEach(s => select2(s, '#modal-novo-item'));

    function trocarOpcoes(select, opcoes, vazio) {
        select.innerHTML = '';
        const ph = new Option(opcoes.length ? 'Selecione...' : vazio, '');
        select.add(ph);
        opcoes.forEach(o => select.add(new Option(o.nome, o.id)));
        // uma opção só: já escolhe
        if (opcoes.length === 1) select.value = String(opcoes[0].id);
        $(select).trigger('change.select2');
    }

    async function buscarJson(url) {
        const resp = await fetch(url, { credentials: 'same-origin' });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.mensagem || data.error || 'Não foi possível carregar.');
        return data;
    }

    // matrícula -> centros de custo
    async function carregarCc(funcionarioId, selectCc) {
        trocarOpcoes(selectCc, [], funcionarioId ? 'Carregando...' : 'Selecione a matrícula primeiro');
        if (!funcionarioId) return;
        try {
            const data = await buscarJson(`${URL_CC}?matricula=${encodeURIComponent(funcionarioId)}`);
            trocarOpcoes(selectCc, data.cc || [], 'Matrícula sem centro de custo');
        } catch (e) {
            trocarOpcoes(selectCc, [], 'Erro ao carregar');
            UI.toast(e.message, 'erro');
        }
    }

    // item -> unidade e classes de requisição
    const selClasse = document.getElementById('id_requisicao-classe_requisicao');
    const spanUnidade = document.getElementById('unidade-requisicao');
    async function carregarItemRequisicao(itemId) {
        spanUnidade.classList.add('d-none');
        spanUnidade.textContent = '';
        trocarOpcoes(selClasse, [], itemId ? 'Carregando...' : 'Selecione o item primeiro');
        if (!itemId) return;
        try {
            const [classes, unidade] = await Promise.all([
                buscarJson(`${URL_CLASSES}?item_id=${encodeURIComponent(itemId)}`),
                buscarJson(`${URL_UNIDADE}?item_id=${encodeURIComponent(itemId)}`).catch(() => ({})),
            ]);
            trocarOpcoes(selClasse, classes.classes || [], 'Item sem classe cadastrada');
            if (unidade.unidade) {
                spanUnidade.textContent = unidade.unidade;
                spanUnidade.classList.remove('d-none');
            }
        } catch (e) {
            trocarOpcoes(selClasse, [], 'Erro ao carregar');
            UI.toast(e.message, 'erro');
        }
    }

    $('#id_requisicao-funcionario').on('change', function () { carregarCc(this.value, document.getElementById('id_requisicao-cc')); });
    $('#id_requisicao-item').on('change', function () { carregarItemRequisicao(this.value); });
    $('#id-funcionario-cadastro-item').on('change', function () { carregarCc(this.value, document.getElementById('id_requisicao-cc-novo-item')); });

    // ---------------- requisição / transferência ----------------
    function mostrarTipo(tipo) {
        tipoAtual = tipo === 'transferencia' ? 'transferencia' : 'requisicao';
        document.getElementById(`tipo-${tipoAtual}`).checked = true;
        Object.entries(forms).forEach(([t, f]) => f.classList.toggle('d-none', t !== tipoAtual));
        document.getElementById('descricao-tipo').textContent = DESCRICAO[tipoAtual];
        btnEnviar.setAttribute('form', forms[tipoAtual].id);
        btnEnviar.querySelector('span').textContent = tipoAtual === 'requisicao' ? 'Enviar requisição' : 'Enviar transferência';
        const p = new URLSearchParams(location.search);
        if (tipoAtual === 'transferencia') p.set('tipo', 'transferencia'); else p.delete('tipo');
        history.replaceState(null, '', location.pathname + (p.toString() ? `?${p}` : ''));
    }
    document.querySelectorAll('input[name="tipo-solicitacao"]').forEach(r => r.addEventListener('change', () => mostrarTipo(r.value)));
    mostrarTipo(new URLSearchParams(location.search).get('tipo'));

    // depois de enviar, mantém matrícula / centro de custo / depósito / prioridade
    // (quem pede costuma pedir mais de um item) e limpa o resto
    function limparAposEnviar(form) {
        UI.limparErros(form);
        form.querySelectorAll('input[type="number"], textarea').forEach(c => { c.value = ''; });
        // o 'change' também limpa a unidade e as classes do item (requisição)
        $(form.querySelector('[name$="-item"]')).val('').trigger('change');
    }

    async function enviarSolicitacao(ev) {
        ev.preventDefault();
        const form = ev.currentTarget;
        if (Object.keys(UI.validarObrigatorios(form)).length) {
            UI.toast('Preencha os campos destacados.', 'erro');
            return;
        }
        try {
            const r = await UI.enviar(URL_SALVAR, new FormData(form), { botao: btnEnviar });
            UI.toast(r.mensagem || 'Solicitação enviada.', r.aviso ? 'aviso' : 'sucesso');
            limparAposEnviar(form);
        } catch (e) {
            if (e.erros && Object.keys(e.erros).length) UI.marcarErros(form, e.erros);
            UI.toast(e.message, 'erro');
        }
    }
    Object.values(forms).forEach(f => f.addEventListener('submit', enviarSolicitacao));

    // a rodinha do mouse não muda a quantidade sem querer
    document.addEventListener('wheel', () => {
        if (document.activeElement && document.activeElement.matches('input[type="number"]')) document.activeElement.blur();
    }, { passive: true });

    // ---------------- modais de pedido de cadastro ----------------
    function prepararModal(modalId, formId, aoAbrir) {
        const modalEl = document.getElementById(modalId);
        const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
        const form = document.getElementById(formId);
        const botao = modalEl.querySelector('button[type="submit"]');

        function abrir() {
            form.reset();
            form.querySelectorAll('select').forEach(s => $(s).val(s.querySelector('option') ? s.options[0].value : '').trigger('change.select2'));
            UI.limparErros(form);
            if (aoAbrir) aoAbrir(form);
            modal.show();
        }

        form.addEventListener('submit', async ev => {
            ev.preventDefault();
            const erros = UI.validarObrigatorios(form);
            if (form.extraValidar) Object.assign(erros, form.extraValidar());
            if (Object.keys(erros).length) {
                UI.marcarErros(form, erros);
                UI.toast('Preencha os campos destacados.', 'erro');
                return;
            }
            try {
                const r = await UI.enviar(form.dataset.url, new FormData(form), { botao });
                modal.hide();
                UI.toast(r.mensagem || 'Pedido enviado.');
            } catch (e) {
                if (e.erros && Object.keys(e.erros).length) UI.marcarErros(form, e.erros);
                UI.toast(e.message, 'erro');
            }
        });
        // (não abre o Select2 sozinho: no celular isso puxa o teclado)
        modalEl.addEventListener('shown.bs.modal', () => {
            const primeiro = form.querySelector('input:not([type="hidden"]), select');
            if (primeiro && primeiro.tagName === 'INPUT') primeiro.focus();
        });
        return abrir;
    }

    const abrirMatricula = prepararModal('modal-nova-matricula', 'form-nova-matricula');
    const abrirItem = prepararModal('modal-novo-item', 'form-novo-item', form => {
        const transferencia = tipoAtual === 'transferencia';
        document.getElementById('novo-item-tipo').value = tipoAtual;
        form.querySelector('[data-so-requisicao]').classList.toggle('d-none', transferencia);
        form.querySelector('[data-so-transferencia]').classList.toggle('d-none', !transferencia);
        // obrigatório só o campo que aparece
        document.getElementById('id_requisicao-cc-novo-item').required = !transferencia;
        document.getElementById('id-cadastrar-deposito').required = transferencia;
        trocarOpcoes(document.getElementById('id_requisicao-cc-novo-item'), [], 'Selecione a matrícula primeiro');
        document.getElementById('modal-novo-item-label').textContent = transferencia ? 'Pedir cadastro de item (transferência)' : 'Pedir cadastro de item (requisição)';
    });
    // código OU descrição
    document.getElementById('form-novo-item').extraValidar = () => {
        const codigo = document.getElementById('id-codigo-item').value.trim();
        const descricao = document.getElementById('id-descricao-item').value.trim();
        return codigo || descricao ? {} : { 'id-codigo-item': 'Informe o código ou a descrição.', 'id-descricao-item': 'Informe o código ou a descrição.' };
    };

    document.getElementById('btn-nova-matricula').addEventListener('click', abrirMatricula);
    document.getElementById('btn-novo-item').addEventListener('click', abrirItem);
});
