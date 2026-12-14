// Itens "aguardando confirmação no ERP": o ERP demorou a responder e o
// apontamento pode ter entrado lá. O item fica bloqueado até alguém conferir
// no ERP e escolher "Confirmar que entrou no ERP" ou "Liberar para reenviar".
// Usado pelas telas de apontamento ERP de corte, estamparia, montagem e usinagem.

function escapar(texto) {
    return String(texto ?? '')
        .replaceAll('&', '&amp;')
        .replaceAll('<', '&lt;')
        .replaceAll('>', '&gt;')
        .replaceAll('"', '&quot;')
        .replaceAll("'", '&#039;');
}

export function estaAguardandoErp(row) {
    return Boolean(row?.aguardando_confirmacao_erp) && !row?.apontado;
}

export function badgeAguardandoErp() {
    return '<span class="badge text-bg-warning" title="O ERP demorou a responder; confira no ERP">'
        + '<i class="fas fa-hourglass-half"></i> Aguardando ERP</span>';
}

export function botaoAguardandoErp(rowJsonAttr) {
    return `
        <button type="button"
                class="btn btn-sm btn-warning btn-erp-aguardando"
                title="Aguardando confirmação no ERP: conferir e resolver"
                aria-label="Aguardando confirmação no ERP"
                data-row='${rowJsonAttr}'>
            <i class="fas fa-hourglass-half"></i>
        </button>
    `;
}

// Resposta de erro da API de apontar: o ERP não respondeu a tempo, ou o item
// já estava aguardando confirmação. Mostra o aviso e devolve true.
export function avisarSeAguardandoErp(payload) {
    if (!payload?.aguardando_confirmacao_erp) return false;
    if (window.Swal) {
        Swal.fire({
            icon: 'warning',
            title: 'Confira no ERP',
            text: payload.message || payload.description,
            confirmButtonText: 'Entendi',
        });
    }
    return true;
}

async function enviarResolucao(url, csrfToken, dados) {
    const response = await fetch(url, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': csrfToken,
            'X-Requested-With': 'XMLHttpRequest',
        },
        body: JSON.stringify(dados),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok || payload.status !== 'success') {
        throw new Error(payload.message || 'Não foi possível concluir.');
    }
    return payload;
}

const TEXTOS_APONTAMENTO = {
    oQue: 'o apontamento',
    entrou: 'o item fica como apontado aqui.',
    naoEntrou: 'o item é liberado para apontar de novo.',
    chaveLabel: 'Chave do apontamento no ERP (opcional, só se entrou)',
    confirmado: 'Marcado como apontado',
    liberado: 'Liberado para apontar de novo',
};

// Textos para a transferência de chapa (corte).
export const TEXTOS_TRANSFERENCIA = {
    oQue: 'a transferência',
    entrou: 'a transferência fica como feita aqui e o item pode ser apontado.',
    naoEntrou: 'a transferência é liberada para enviar de novo.',
    chaveLabel: 'Chave da transferência no ERP (opcional, só se entrou)',
    confirmado: 'Transferência marcada como feita',
    liberado: 'Liberada para transferir de novo',
};

// Abre a janela para resolver um item aguardando confirmação.
// opcoes: { resolverUrlTemplate, csrfToken, descricao, onResolvido, textos }
export async function abrirResolverAguardandoErp(row, opcoes) {
    if (!window.Swal || !opcoes?.resolverUrlTemplate || !row?.id) return;
    const url = opcoes.resolverUrlTemplate.replace('/0/', `/${Number(row.id)}/`);
    const t = { ...TEXTOS_APONTAMENTO, ...(opcoes.textos || {}) };

    const escolha = await Swal.fire({
        icon: 'warning',
        title: 'Aguardando confirmação no ERP',
        html: `
            <p class="mb-2">${escapar(opcoes.descricao || '')}</p>
            <p class="mb-2 text-start">O ERP demorou a responder e ${escapar(t.oQue)} <strong>pode ter sido registrado(a)</strong>.
            Procure no ERP antes de escolher:</p>
            <ul class="text-start small mb-2">
                <li><strong>Entrou no ERP:</strong> ${escapar(t.entrou)}</li>
                <li><strong>Não entrou:</strong> ${escapar(t.naoEntrou)}</li>
            </ul>`,
        input: 'text',
        inputLabel: t.chaveLabel,
        inputPlaceholder: 'Ex.: chave mostrada no ERP',
        showDenyButton: true,
        showCancelButton: true,
        confirmButtonText: 'Confirmar que entrou no ERP',
        denyButtonText: 'Liberar para reenviar',
        cancelButtonText: 'Fechar',
        confirmButtonColor: '#198754',
        denyButtonColor: '#fd7e14',
    });

    try {
        if (escolha.isConfirmed) {
            await enviarResolucao(url, opcoes.csrfToken, {
                acao: 'confirmar',
                chave_apontamento: (escolha.value || '').trim(),
            });
            Swal.fire({ icon: 'success', title: t.confirmado, timer: 1500, showConfirmButton: false });
        } else if (escolha.isDenied) {
            const certeza = await Swal.fire({
                icon: 'question',
                title: 'Liberar para reenviar?',
                text: `Só libere se conferiu que ${t.oQue} NÃO está no ERP. Se estiver, reenviar vai duplicar.`,
                showCancelButton: true,
                confirmButtonText: 'Conferi, não está no ERP',
                cancelButtonText: 'Voltar',
                confirmButtonColor: '#fd7e14',
            });
            if (!certeza.isConfirmed) return;
            await enviarResolucao(url, opcoes.csrfToken, { acao: 'liberar' });
            Swal.fire({ icon: 'success', title: t.liberado, timer: 1500, showConfirmButton: false });
        } else {
            return;
        }
        await opcoes.onResolvido?.();
    } catch (error) {
        Swal.fire({ icon: 'error', title: 'Erro', text: error.message });
    }
}
