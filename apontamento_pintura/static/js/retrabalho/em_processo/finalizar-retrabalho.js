// Finalizar retrabalho da pintura por lote de cor, registrando o consumo.
//
// O controle de tinta é feito por lote de cor, não por peça: o usuário
// seleciona todas as peças em processo de uma cor (em-processo.js) e informa o
// consumo uma vez. O modal usa o mesmo formulário do controle de pintura
// (/pintura/controle/), com a cor do lote preenchida e travada. Todas as peças
// do lote são finalizadas junto com o consumo (mesma requisição).

// Fatores de conversão L -> Kg (os mesmos da tela /pintura/controle/)
const CONVERSOES_CONSUMO_RETRABALHO = [
    { litrosId: "controleQuantidadeTinta", kgsId: "controleQuantidadeTintaKg", kgPorLitro: 1.1 },
    { litrosId: "controleCatalizador", kgsId: "controleCatalizadorKg", kgPorLitro: 0.988 },
    { litrosId: "controleDiluente", kgsId: "controleDiluenteKg", kgPorLitro: 1.086 },
];

// {cor, ids} do lote aberto no modal
let loteConsumoRetrabalho = null;
let loteConsumoFinalizado = false;

function valorCampoConsumo(id) {
    return (document.getElementById(id).value || "").trim();
}

function formatarDecimalConsumo(valor) {
    if (!Number.isFinite(valor)) return "";
    return (Math.round(valor * 1000) / 1000).toFixed(3).replace(/\.?0+$/, "");
}

function converterCampoConsumo(origem, destino, fator, paraKg) {
    const valor = parseFloat(String(origem.value).replace(",", "."));
    if (!Number.isFinite(valor)) {
        destino.value = "";
        return;
    }
    destino.value = formatarDecimalConsumo(paraKg ? valor * fator : valor / fator);
}

// Abre o modal de consumo para o lote de uma cor (lote: {cor, ids})
function abrirConsumoRetrabalho(lote) {
    if (!lote || !Array.isArray(lote.ids) || !lote.ids.length) return;
    loteConsumoRetrabalho = { cor: lote.cor, ids: lote.ids.slice() };
    loteConsumoFinalizado = false;

    document.getElementById("controlePinturaForm").reset();

    const n = loteConsumoRetrabalho.ids.length;
    document.getElementById("consumo-retrabalho-peca").textContent =
        `Lote ${lote.cor || "sem cor"}: ${n} ${n === 1 ? "peça" : "peças"}`;

    const hoje = new Date();
    hoje.setMinutes(hoje.getMinutes() - hoje.getTimezoneOffset());
    document.getElementById("controleData").value = hoje.toISOString().slice(0, 10);

    // Cor do lote preenchida e travada
    const selectCor = document.getElementById("controleCor");
    const opcao = Array.from(selectCor.options).find(
        (o) => o.value && lote.cor && o.value.toLowerCase() === String(lote.cor).toLowerCase()
    );
    if (opcao) {
        selectCor.value = opcao.value;
        selectCor.disabled = true;
    }

    const botaoSalvar = document.getElementById("btn-salvar-consumo-retrabalho");
    botaoSalvar.querySelector('[role="status"]').textContent = `Finalizar lote (${n})`;

    bootstrap.Modal.getOrCreateInstance(document.getElementById("modal-consumo-retrabalho-pintura")).show();
}

function payloadConsumoRetrabalho() {
    return {
        data: valorCampoConsumo("controleData"),
        fornecedor: valorCampoConsumo("controleFornecedor"),
        cor: valorCampoConsumo("controleCor"),
        lote: valorCampoConsumo("controleLote"),
        quantidade_tinta: valorCampoConsumo("controleQuantidadeTinta"),
        catalizador: valorCampoConsumo("controleCatalizador"),
        diluente: valorCampoConsumo("controleDiluente"),
        viscosidade: valorCampoConsumo("controleViscosidade"),
        pintor: valorCampoConsumo("controlePintor"),
        pistola: valorCampoConsumo("controlePistola"),
        qnt_demaos: valorCampoConsumo("controleDemaos"),
        pressao_ar_1: valorCampoConsumo("controlePressao1"),
        pressao_ar_2: valorCampoConsumo("controlePressao2"),
        pressao_ar_3: valorCampoConsumo("controlePressao3"),
    };
}

function atualizarListasRetrabalho() {
    if (typeof buscarItensRetrabalho === "function") buscarItensRetrabalho(1);
    if (typeof buscarItensEmProcesso === "function") buscarItensEmProcesso(1);
    if (typeof buscarItensInspecionadosRetrabalho === "function") buscarItensInspecionadosRetrabalho(1);
}

document.addEventListener("DOMContentLoaded", function () {
    const modalEl = document.getElementById("modal-consumo-retrabalho-pintura");
    const botaoSalvar = document.getElementById("btn-salvar-consumo-retrabalho");
    if (!modalEl || !botaoSalvar) return;

    CONVERSOES_CONSUMO_RETRABALHO.forEach((c) => {
        const litros = document.getElementById(c.litrosId);
        const kgs = document.getElementById(c.kgsId);
        litros.addEventListener("input", () => converterCampoConsumo(litros, kgs, c.kgPorLitro, true));
        kgs.addEventListener("input", () => converterCampoConsumo(kgs, litros, c.kgPorLitro, false));
    });

    botaoSalvar.addEventListener("click", function () {
        const lote = loteConsumoRetrabalho;
        if (!lote) return;

        const tinta = parseFloat(valorCampoConsumo("controleQuantidadeTinta").replace(",", "."));
        if (!Number.isFinite(tinta) || tinta <= 0) {
            Swal.fire({ icon: "warning", title: "Informe a quantidade de tinta consumida no lote (L ou Kg)." });
            return;
        }

        botaoSalvar.disabled = true;
        botaoSalvar.querySelector(".spinner-border").style.display = "block";

        fetch("/pintura/api/finalizar-retrabalho-pintura-consumo/", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "X-CSRFToken": document.querySelector("[name=csrfmiddlewaretoken]").value,
            },
            body: JSON.stringify({ ids: lote.ids, consumo: payloadConsumoRetrabalho() }),
        })
            .then((response) => response.json().then((data) => {
                if (!response.ok) throw new Error(data.error || `Erro HTTP ${response.status}`);
                return data;
            }))
            .then((data) => {
                loteConsumoFinalizado = true;
                if (typeof limparLoteCorSelecionado === "function") limparLoteCorSelecionado();
                bootstrap.Modal.getInstance(modalEl).hide();
                const n = data.finalizados || lote.ids.length;
                Swal.fire({
                    icon: "success",
                    title: `Lote ${data.cor || lote.cor} finalizado`,
                    text: `${n} ${n === 1 ? "peça finalizada" : "peças finalizadas"}. Consumo registrado.`,
                    timer: 2500,
                    showConfirmButton: false,
                });
            })
            .catch((error) => {
                Swal.fire({ icon: "error", title: "Erro ao finalizar", text: error.message });
            })
            .finally(() => {
                botaoSalvar.disabled = false;
                botaoSalvar.querySelector(".spinner-border").style.display = "none";
            });
    });

    // Fechou o modal (concluiu ou cancelou): cancelar deixa o lote em processo
    modalEl.addEventListener("hidden.bs.modal", function () {
        if (loteConsumoFinalizado) atualizarListasRetrabalho();
        loteConsumoRetrabalho = null;
        loteConsumoFinalizado = false;
        document.getElementById("controleCor").disabled = false;
        document.getElementById("controlePinturaForm").reset();
    });
});
