// Cotas nominais na inspeção (serra/usinagem e estamparia).
// As cotas cadastradas para a peça preenchem e travam os cabeçalhos da tabela
// de medições, na ordem do cadastro. O valor medido fora da faixa
// (nominal - tolerância até nominal + tolerância) fica em vermelho.
// Sem cotas cadastradas, a tabela continua livre, como antes.
(function () {
    const EPSILON = 1e-9;
    let cotasPorProcesso = {};
    let inspecaoCarregada = null;
    let pedidoAtual = 0; // só a resposta do último pedido vale

    const estilo = document.createElement('style');
    estilo.textContent = `
        input.cota-nominal { background-color: #eff8ff !important; color: #175cd3 !important; font-weight: 600; cursor: default; }
        input.cota-fora { background-color: #fef3f2 !important; color: #b42318 !important; font-weight: 600; box-shadow: inset 0 0 0 1px #fda29b !important; }
        input.cota-ok { color: #067647 !important; }
        input.cota-nominal { display: none !important; }
        .cota-rotulo { background: #eff8ff; color: #175cd3; border: 1px solid #b2ddff; border-radius: 6px;
            padding: 2px 4px; line-height: 1.15; text-align: center; white-space: normal; word-break: break-word; cursor: help; }
        .cota-rotulo .cota-rotulo-nome { display: block; font-weight: 600; font-size: .78rem; }
        .cota-rotulo .cota-rotulo-nominal { display: block; font-weight: 700; font-size: .85rem; }
    `;
    document.head.appendChild(estilo);

    function limpar() {
        cotasPorProcesso = {};
        inspecaoCarregada = null;
    }

    // Busca as cotas da peça da inspeção. Nunca rejeita: sem resposta, a
    // inspeção segue como antes (cabeçalhos livres).
    async function carregar(idInspecao) {
        limpar();
        const pedido = ++pedidoAtual;
        if (!idInspecao) return cotasPorProcesso;
        try {
            const resposta = await fetch(`/inspecao/api/cotas-nominais/inspecao/${encodeURIComponent(idInspecao)}/`, {
                headers: { 'Accept': 'application/json' },
            });
            const dados = await resposta.json();
            if (pedido !== pedidoAtual) return cotasPorProcesso; // outra inspeção foi aberta depois
            if (resposta.ok && dados.processos) {
                cotasPorProcesso = dados.processos;
                inspecaoCarregada = String(idInspecao);
            }
        } catch (erro) {
            console.error('Não foi possível carregar as cotas nominais:', erro);
        }
        return cotasPorProcesso;
    }

    function cotas(processo) {
        return cotasPorProcesso[processo] || [];
    }

    // coluna começa em 1
    function cotaDaColuna(processo, coluna) {
        return cotas(processo).find(c => c.coluna === coluna) || null;
    }

    function textoFaixa(cota) {
        return `Nominal ${cota.cabecalho.split(' · ').pop()} · aceita de ${cota.faixa}`;
    }

    function nominalTexto(cota) {
        return cota.cabecalho.split(' · ').pop();
    }

    // O input do cabeçalho continua no formulário (é ele que é gravado), mas
    // fica escondido; no lugar aparece um rótulo em 2 linhas que não corta:
    // nome e nominal (a faixa fica no title).
    function rotuloDe(input) {
        const proximo = input.nextElementSibling;
        return proximo && proximo.classList.contains('cota-rotulo') ? proximo : null;
    }

    // inputs: cabeçalhos da tabela, na ordem das colunas
    function aplicarCabecalhos(inputs, processo) {
        Array.from(inputs).forEach((input, indice) => {
            const cota = cotaDaColuna(processo, indice + 1);
            if (cota) {
                input.value = cota.cabecalho;
                input.readOnly = true;
                input.classList.add('cota-nominal');
                input.title = textoFaixa(cota);
                let rotulo = rotuloDe(input);
                if (!rotulo) {
                    rotulo = document.createElement('div');
                    rotulo.className = 'cota-rotulo';
                    rotulo.innerHTML = '<span class="cota-rotulo-nome"></span><span class="cota-rotulo-nominal"></span>';
                    input.after(rotulo);
                }
                rotulo.title = textoFaixa(cota);
                rotulo.querySelector('.cota-rotulo-nome').textContent = cota.nome;
                rotulo.querySelector('.cota-rotulo-nominal').textContent = nominalTexto(cota);
            } else if (input.classList.contains('cota-nominal')) {
                // a peça anterior tinha cota nesta coluna: volta a ficar livre
                input.value = '';
                input.readOnly = false;
                input.classList.remove('cota-nominal');
                input.removeAttribute('title');
                const rotulo = rotuloDe(input);
                if (rotulo) rotulo.remove();
            }
        });
        mostrarSoColunasComCota(inputs, processo);
    }

    // Peça com cotas no processo: a tabela mostra só as colunas com cota.
    // Sem cotas, todas as colunas aparecem (preenchimento manual, como antes).
    // Coluna sem cota que já tenha valor (rascunho/execução anterior) continua visível.
    function mostrarSoColunasComCota(inputs, processo) {
        const temCotas = cotas(processo).length > 0;
        Array.from(inputs).forEach((input, indice) => {
            const th = input.closest('th');
            const tabela = th && th.closest('table');
            if (!tabela) return;
            const posicao = th.cellIndex;
            const celulas = Array.from(tabela.querySelectorAll('tbody tr'))
                .map(tr => tr.cells[posicao])
                .filter(Boolean);
            const temValor = String(input.value || '').trim() !== '' ||
                celulas.some(td => Array.from(td.querySelectorAll('input')).some(i => String(i.value || '').trim() !== ''));
            const esconder = temCotas && !cotaDaColuna(processo, indice + 1) && !temValor;
            th.classList.toggle('d-none', esconder);
            celulas.forEach(td => td.classList.toggle('d-none', esconder));
        });
    }

    // Marca o valor medido. Retorna null (sem cota ou vazio), true (na faixa) ou false (fora).
    function avaliar(input, cota) {
        input.classList.remove('cota-fora', 'cota-ok');
        if (!cota) {
            if (input.dataset.cotaPlaceholder) {
                input.placeholder = input.dataset.cotaPlaceholder;
                delete input.dataset.cotaPlaceholder;
                input.removeAttribute('title');
            }
            return null;
        }
        if (!input.dataset.cotaPlaceholder) input.dataset.cotaPlaceholder = input.placeholder || 'Valor';
        input.placeholder = nominalTexto(cota);
        input.title = textoFaixa(cota);

        const texto = String(input.value || '').trim();
        if (texto === '') return null;
        const valor = Number(texto.replace(',', '.'));
        if (!isFinite(valor)) return null;
        const dentro = valor >= cota.minimo - EPSILON && valor <= cota.maximo + EPSILON;
        input.classList.add(dentro ? 'cota-ok' : 'cota-fora');
        return dentro;
    }

    // Avalia as células de uma linha e devolve a sugestão para a linha:
    // 'nonConforming' se alguma medida com cota está fora, 'conforming' se
    // todas as medidas com cota foram preenchidas dentro da faixa, ou null.
    function sugestaoDaLinha(celulas) {
        let comCota = 0, preenchidas = 0, fora = false;
        celulas.forEach(({ input, cota }) => {
            const resultado = avaliar(input, cota);
            if (!cota) return;
            comCota += 1;
            if (resultado === null) return;
            preenchidas += 1;
            if (resultado === false) fora = true;
        });
        if (fora) return 'nonConforming';
        if (comCota > 0 && preenchidas === comCota) return 'conforming';
        return null;
    }

    // Medida fora da faixa: a linha não pode ser marcada como Conforme.
    // Só destrava o que esta função travou (não mexe em outros bloqueios da tela).
    function travarConforme(inputConforme, travar) {
        if (!inputConforme) return;
        if (travar) {
            if (!inputConforme.disabled) {
                inputConforme.disabled = true;
                inputConforme.dataset.travadoPorCota = '1';
            }
            inputConforme.checked = false;
            inputConforme.title = 'Medida fora da tolerância: a peça não pode ser conforme.';
        } else if (inputConforme.dataset.travadoPorCota) {
            inputConforme.disabled = false;
            delete inputConforme.dataset.travadoPorCota;
            inputConforme.removeAttribute('title');
        }
    }

    window.CotasNominais = {
        carregar, limpar, cotas, cotaDaColuna, aplicarCabecalhos, avaliar, sugestaoDaLinha, travarConforme,
        get inspecao() { return inspecaoCarregada; },
    };
})();
