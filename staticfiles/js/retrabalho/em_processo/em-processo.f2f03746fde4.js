document.addEventListener("DOMContentLoaded", () => {
    buscarItensEmProcesso(1); // Chama a função quando a página carrega, começando na página 1
});

document.getElementById("btn-filtrar-em-processo").addEventListener("click", (event) => {
    event.preventDefault();
    buscarItensEmProcesso(1); // Chama a função quando o botão de filtro é clicado, começando na página 1
});

document.getElementById("btn-limpar-em-processo").addEventListener("click", (event) => {
    event.preventDefault(); // Evita o recarregamento da página caso esteja dentro de um formulário

    // Seleciona todos os inputs dentro do formulário
    const form = document.getElementById("form-filtrar-em-processo");
    form.querySelectorAll("input").forEach(input => {
        if (input.type === "checkbox") {
            input.checked = false; // Desmarca checkboxes
        } else {
            input.value = ""; // Limpa inputs de texto e data
        }
    });
    buscarItensEmProcesso(1);
});

function buscarItensEmProcesso(pagina) {
    let cardsInspecao = document.getElementById("cards-em-processo");
    let qtdPendenteInspecao = document.getElementById("qtd-pendente-em-processo");
    let qtdFiltradaInspecao = document.getElementById("qtd-filtrada-em-processo");
    let itensInspecionar = document.getElementById("titulo-itens-em-processo");
    let itensFiltradosCor = document.getElementById("itens-filtrados-em-processo-cor");
    let itensFiltradosData = document.getElementById("itens-filtrados-em-processo-data");
    let itensFiltradosInspetor = document.getElementById("itens-filtrados-em-processo-inspetor");
    let itensFiltradosPesquisa = document.getElementById("itens-filtrados-em-processo-pesquisa");
    let paginacao = document.getElementById("paginacao-em-processo-pintura");

    // Limpa os cards antes de buscar novos
    cardsInspecao.innerHTML = `<div class="text-center">
                                    <div class="spinner-border" style="width: 3rem; height: 3rem;" role="status">
                                        <span class="visually-hidden">Loading...</span>
                                    </div>
                                </div>`;
    paginacao.innerHTML = "";

    // Coletar os filtros aplicados
    let coresSelecionadas = [];
    document.querySelectorAll('.form-check-input-em-processo:checked').forEach(checkbox => {
        coresSelecionadas.push(checkbox.nextElementSibling.textContent.trim());
    });

    let inspetorSelecionado = [];
    document.querySelectorAll('.form-check-input-em-processo-inspetores:checked').forEach(checkbox => {
        inspetorSelecionado.push(checkbox.nextElementSibling.textContent.trim());
    });

    let dataSelecionada = document.getElementById('data-filtro-em-processo').value;
    let pesquisarInspecao = document.getElementById('pesquisar-peca-em-processo').value;

    // Monta os parâmetros de busca
    let params = new URLSearchParams();
    if (coresSelecionadas.length > 0) {
        params.append("cores", coresSelecionadas.join(","));
        itensFiltradosCor.style.display = "block";
        itensFiltradosCor.textContent = "Cores: " + coresSelecionadas.join(", ");
    } else {
        itensFiltradosCor.style.display = "none";
    }

    if (dataSelecionada) {
        params.append("data", dataSelecionada);
        itensFiltradosData.style.display = "block";
        itensFiltradosData.textContent = "Data: " + dataSelecionada;
    } else {
        itensFiltradosData.style.display = "none";
    }

    if (pesquisarInspecao) {
        params.append("pesquisar", pesquisarInspecao);
        itensFiltradosPesquisa.style.display = "block";
        itensFiltradosPesquisa.textContent = "Pesquisa: " + pesquisarInspecao;
    } else {
        itensFiltradosPesquisa.style.display = "none";
    }

    if (inspetorSelecionado.length > 0) {
        params.append("inspetores", inspetorSelecionado.join(","));
        itensFiltradosInspetor.style.display = "block";
        itensFiltradosInspetor.textContent = "Inspetores: " + inspetorSelecionado.join(", ");
    } else {
        itensFiltradosInspetor.style.display = "none";
    }

    params.append("pagina", pagina); // Adiciona a página atual aos parâmetros

    fetch(`/pintura/api/itens-em-processo-pintura/?${params.toString()}`, {
        method: 'GET',
        headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]').value
        },
    }).then(response => {
        if (!response.ok) {
            throw new Error(`Erro HTTP! Status: ${response.status}`);
        }
        return response.json();
    }).then(items => {
        cardsInspecao.innerHTML = "";

        const quantidadeInspecoes = items.total;
        const quantidadeFiltradaInspecoes = items.total_filtrado;

        // qtdPendenteInspecao.textContent = `${quantidadeInspecoes} itens pendentes`;

        if (params.size > 1) {
            qtdFiltradaInspecao.style.display = 'block';
        } else {
            qtdFiltradaInspecao.style.display = 'none';
        }

        qtdFiltradaInspecao.textContent = `${quantidadeFiltradaInspecoes} itens filtrados`;

        items.dados.forEach(item => {

            let borderColors = {
                "Laranja": "orange", "Verde": "green",
                "Vermelho": "red", "Azul": "blue",
                "Amarelo": "yellow", "Cinza": "gray"
            };

            let color = borderColors[item.cor];

            const selecionado = loteCorSelecionado && loteCorSelecionado.cor === item.cor;
            const cards = `
            <div class="col-md-4 mb-4">
                <div class="card p-3 border-${color} card-em-processo ${selecionado ? 'card-lote-selecionado' : ''}" data-cor="${item.cor}" style="min-height: 260px; display: flex; flex-direction: column; justify-content: space-between">
                    <div class="d-flex justify-content-between align-items-start">
                        <h5 class="mb-0">${item.peca}</h5>
                        <span class="badge text-bg-dark selo-lote-selecionado" style="${selecionado ? '' : 'display: none;'}">No lote</span>
                    </div>
                    <p>Inspecao #${item.id}</p>
                    <p>
                        <strong>📅 Data da última inspeção:</strong> ${item.data}<br>
                        <strong>📍 Tipo:</strong> ${item.tipo}<br>
                        <strong>🧮 Conformidade:</strong> ${item.conformidade}<br>
                        <strong>🔢 Não conformidade:</strong> ${item.nao_conformidade}<br>
                        <strong>🎨 Cor:</strong> ${item.cor}<br>
                        <strong>🧑🏻‍🏭 Inspetor:</strong> ${item.inspetor}
                    </p>
                </div>
            </div>`;

            cardsInspecao.innerHTML += cards;
        });
        renderizarLotesCor(items.cores_disponiveis || []);

        itensInspecionar.textContent = "Em processo de retrabalho";
        document.getElementById('badge-em-processo').innerText = quantidadeInspecoes;
        document.querySelector('#itens-em-processo .spinner-border').style.display = 'none';

        // Adiciona a paginação
        if (items.total_paginas > 1) {
            let paginacaoHTML = `<nav aria-label="Page navigation">
                <ul class="pagination justify-content-center">`;

            const paginaAtual = items.pagina_atual;
            const totalPaginas = items.total_paginas;

            // Função para adicionar um link de página
            const adicionarLinkPagina = (i) => {
                paginacaoHTML += `
                    <li class="page-item ${i === paginaAtual ? 'active' : ''}">
                        <a class="page-link" href="#" onclick="buscarItensEmProcesso(${i})">${i}</a>
                    </li>`;
            };

            // Mostrar a primeira página
            adicionarLinkPagina(1);

            // Mostrar reticências antes da página atual, se necessário
            if (paginaAtual > 3) {
                paginacaoHTML += `<li class="page-item disabled"><span class="page-link">...</span></li>`;
            }

            // Mostrar páginas ao redor da página atual
            for (let i = Math.max(2, paginaAtual - 1); i <= Math.min(totalPaginas - 1, paginaAtual + 1); i++) {
                adicionarLinkPagina(i);
            }

            // Mostrar reticências após a página atual, se necessário
            if (paginaAtual < totalPaginas - 2) {
                paginacaoHTML += `<li class="page-item disabled"><span class="page-link">...</span></li>`;
            }

            // Mostrar a última página
            if (totalPaginas > 1) {
                adicionarLinkPagina(totalPaginas);
            }

            paginacaoHTML += `</ul></nav>`;
            paginacao.innerHTML = paginacaoHTML;
        }
    }).catch((error) => {
        console.error(error);
    });
}

// ---------------------------------------------------------------------------
// Finalização por lote de cor: o consumo de tinta é controlado por lote, então
// o usuário seleciona todas as peças em processo de uma cor ("Selecionar todas
// Verde") e finaliza o lote informando a tinta uma vez.
// ---------------------------------------------------------------------------
const CORES_BORDA_LOTE = {
    "Laranja": "orange", "Verde": "green",
    "Vermelho": "red", "Azul": "blue",
    "Amarelo": "#d4a017", "Cinza": "gray"
};

// {cor, ids} da cor selecionada (todas as peças em processo dessa cor)
let loteCorSelecionado = null;
let coresDisponiveisLote = [];

function escaparHtmlLote(texto) {
    return String(texto ?? "").replace(/[&<>"']/g, (c) => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;"
    }[c]));
}

function renderizarLotesCor(cores) {
    const container = document.getElementById("botoes-cor-em-processo");
    if (!container) return;
    coresDisponiveisLote = cores;

    // Mantém a seleção com a lista atual de peças da cor (ou desfaz se acabou)
    if (loteCorSelecionado) {
        const atual = cores.find((c) => c.cor === loteCorSelecionado.cor);
        loteCorSelecionado = atual ? { cor: atual.cor, ids: atual.ids } : null;
    }

    container.innerHTML = cores.map((c, indice) => {
        const cor = CORES_BORDA_LOTE[c.cor] || "#6c757d";
        const ativo = loteCorSelecionado && loteCorSelecionado.cor === c.cor;
        const estilo = ativo
            ? `background-color: ${cor}; border-color: ${cor}; color: #fff;`
            : `border-color: ${cor}; color: ${cor};`;
        return `
            <button type="button" class="btn btn-sm btn-selecionar-lote-cor" data-indice="${indice}" style="${estilo}"
                    title="${ativo ? "Desmarcar" : "Selecionar"} todas as peças ${escaparHtmlLote(c.cor)} em processo">
                <i class="bi ${ativo ? "bi-check2-square" : "bi-square"}"></i>
                Selecionar todas ${escaparHtmlLote(c.cor || "sem cor")} (${c.quantidade})
            </button>`;
    }).join("");

    atualizarBotaoFinalizarLote();
    marcarCardsDoLote();
}

function marcarCardsDoLote() {
    document.querySelectorAll("#cards-em-processo .card-em-processo").forEach((card) => {
        const noLote = !!loteCorSelecionado && card.dataset.cor === loteCorSelecionado.cor;
        card.classList.toggle("card-lote-selecionado", noLote);
        const selo = card.querySelector(".selo-lote-selecionado");
        if (selo) selo.style.display = noLote ? "" : "none";
    });
}

function atualizarBotaoFinalizarLote() {
    const botaoLote = document.getElementById("btn-finalizar-retrabalho-lote");
    if (!botaoLote) return;
    if (!loteCorSelecionado || !loteCorSelecionado.ids.length) {
        botaoLote.style.display = "none";
        return;
    }
    const n = loteCorSelecionado.ids.length;
    botaoLote.style.display = "";
    botaoLote.textContent = `Finalizar ${n} ${n === 1 ? "peça" : "peças"} ${loteCorSelecionado.cor}`;
}

document.addEventListener("click", function (event) {
    const botaoCor = event.target.closest(".btn-selecionar-lote-cor");
    if (!botaoCor) return;
    const escolhida = coresDisponiveisLote[Number(botaoCor.dataset.indice)];
    // Só uma cor por vez: clicar na selecionada desmarca; em outra, troca
    loteCorSelecionado = (!escolhida || (loteCorSelecionado && loteCorSelecionado.cor === escolhida.cor))
        ? null
        : { cor: escolhida.cor, ids: escolhida.ids };
    renderizarLotesCor(coresDisponiveisLote);
});

const botaoFinalizarLote = document.getElementById("btn-finalizar-retrabalho-lote");
if (botaoFinalizarLote) {
    botaoFinalizarLote.addEventListener("click", () => {
        if (!loteCorSelecionado || !loteCorSelecionado.ids.length) return;
        abrirConsumoRetrabalho({ cor: loteCorSelecionado.cor, ids: loteCorSelecionado.ids.slice() });
    });
}

// Depois de finalizar o lote (finalizar-retrabalho.js) a seleção é desfeita
function limparLoteCorSelecionado() {
    loteCorSelecionado = null;
}
