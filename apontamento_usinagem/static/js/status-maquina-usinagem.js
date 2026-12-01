import { carregarOrdensIniciadas, carregarOrdensInterrompidas } from './ordem-criada-usinagem.js';

let ordensChartInstance = null;

function renderLoading(container) {
    container.innerHTML = `
        <li class="d-flex justify-content-center py-4">
            ${window.getAppLoaderHtml ? window.getAppLoaderHtml({ size: 64 }) : ''}
        </li>`;
}

function renderMessage(container, message, className = 'text-muted') {
    container.innerHTML = `<li class="${className} text-center py-3">${message}</li>`;
}

function formatarHorario(dataTexto) {
    if (!dataTexto) return '--:--';

    const data = new Date(dataTexto.replace(' ', 'T'));
    if (Number.isNaN(data.getTime())) return '--:--';

    data.setHours(data.getHours() - 3);

    return data.toLocaleTimeString('pt-BR', {
        hour: '2-digit',
        minute: '2-digit',
    });
}

function destruirGraficoOrdens() {
    if (ordensChartInstance) {
        ordensChartInstance.destroy();
        ordensChartInstance = null;
    }
}

function statusChipClass(status) {
    if (status === 'Em produção') return 'success';
    if (status === 'Parada') return 'danger';
    return 'warning';
}

function desenharMensagemGrafico(canvas, message, color = '#64748b') {
    const ctx = canvas.getContext('2d');
    const largura = canvas.clientWidth || canvas.width || 240;
    const altura = canvas.clientHeight || canvas.height || 180;

    canvas.width = largura;
    canvas.height = altura;
    ctx.clearRect(0, 0, largura, altura);
    ctx.font = '14px sans-serif';
    ctx.fillStyle = color;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(message, largura / 2, altura / 2);
}

function linhaVisao(visao) {
    if (!visao) return '';

    const ultima = visao.ultima_leitura_em
        ? new Date(visao.ultima_leitura_em).toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short' })
        : 'nenhuma';
    const naOrdem = visao.ordem ? `OP ${visao.ordem}: ${visao.pecas_na_ordem} pç` : 'sem OP';
    const dica = [
        `Sistema de visão (${visao.centro})`,
        `${visao.pecas_hoje} peça(s) hoje`,
        `${visao.pecas_perdidas_hoje} recuperada(s) em ${visao.pulos_hoje} pulo(s)`,
        `${visao.reinicios_hoje} reinício(s) da contagem`,
        `última leitura: ${ultima}`,
    ].join(' · ');
    // Pulo = mensagens perdidas; as peças foram recuperadas pelo valor acumulado
    const alerta = visao.pulos_hoje > 0 ? ' <i class="fa fa-exclamation-triangle text-warning"></i>' : '';

    return `
        <div class="simple-list-subtitle text-muted" title="${dica}">
            <i class="fa fa-eye"></i> ${naOrdem} · hoje ${visao.pecas_hoje}${alerta}
        </div>`;
}

export function fetchStatusMaquinas() {
    const listaStatus = document.querySelector('#machine-status-list');
    if (!listaStatus) return;

    renderLoading(listaStatus);

    // Contagem da visão computacional: opcional, a lista funciona sem ela
    const visaoPromise = fetch('/visao/api/contagens-maquinas/?setor=usinagem')
        .then(response => (response.ok ? response.json() : { maquinas: [] }))
        .catch(() => ({ maquinas: [] }));

    Promise.all([
        fetch('/core/api/status_maquinas/?setor=usinagem').then(response => {
            if (!response.ok) {
                throw new Error(`HTTP error! status: ${response.status}`);
            }
            return response.json();
        }),
        visaoPromise,
    ])
        .then(([data, visao]) => {
            const visaoPorMaquina = new Map(visao.maquinas.map(item => [String(item.maquina_id), item]));
            listaStatus.innerHTML = '';

            if (data.status.length > 0) {
                data.status.forEach(maquina => {
                    const statusItem = document.createElement('li');
                    const statusClasse = statusChipClass(maquina.status);
                    const motivoParada = maquina.status === 'Parada'
                        ? `<div class="simple-list-subtitle text-danger">${maquina.motivo_parada || 'Sem motivo especificado'}</div>`
                        : '';
                    const botaoRetorno = maquina.status === 'Parada'
                        ? `
                            <button class="btn btn-sm btn-outline-success retornar-maquina-btn" data-maquina="${maquina.maquina_id}" title="Retomar">
                                <i class="fa fa-play"></i>
                            </button>
                        `
                        : '';

                    statusItem.classList.add('maquina-clicavel');
                    statusItem.dataset.maquinaId = maquina.maquina_id;
                    statusItem.title = 'Ver o que a câmera está contando';
                    statusItem.style.cursor = 'pointer';
                    statusItem.innerHTML = `
                        <div class="priority-line">
                            <div class="simple-list-text">
                                <div class="simple-list-title">${maquina.maquina}</div>
                                ${motivoParada}
                                ${linhaVisao(visaoPorMaquina.get(String(maquina.maquina_id)))}
                            </div>
                            <div class="machine-line">
                                <span class="status-chip ${statusClasse}">${maquina.status}</span>
                                ${botaoRetorno}
                            </div>
                        </div>
                    `;

                    listaStatus.appendChild(statusItem);
                });

                listaStatus.querySelectorAll('.maquina-clicavel').forEach(item => {
                    item.addEventListener('click', (event) => {
                        if (event.target.closest('button')) return; // botão "Retomar"
                        abrirDetalheMaquina(item.dataset.maquinaId);
                    });
                });

                document.querySelectorAll('.retornar-maquina-btn').forEach(button => {
                    button.addEventListener('click', function () {
                        const maquinaId = this.getAttribute('data-maquina');
                        retornarMaquina(maquinaId);
                    });
                });
            } else {
                renderMessage(listaStatus, 'Nenhuma maquina registrada no momento.');
            }
        })
        .catch(error => {
            console.error('Erro ao buscar status das maquinas:', error);
            renderMessage(listaStatus, 'Erro ao carregar os dados.', 'text-danger');
        });
}

export function fetchUltimasPecasProduzidas() {
    const listaPecas = document.querySelector('#ultimas-pecas-list');
    if (!listaPecas) return;

    renderLoading(listaPecas);

    fetch(`/core/api/ultimas_pecas_produzidas/?setor=usinagem`)
        .then(response => {
            if (!response.ok) {
                throw new Error(`HTTP error! status: ${response.status}`);
            }
            return response.json();
        })
        .then(data => {
            listaPecas.innerHTML = '';

            if (data.pecas && data.pecas.length > 0) {
                data.pecas.slice(0, 5).forEach(peca => {
                    const listItem = document.createElement('li');
                    const horario = formatarHorario(peca.data_producao);
                    const destaque = horario !== '--:--' ? horario : `${peca.quantidade || 0}`;

                    listItem.innerHTML = `
                        <div class="simple-list-text">
                            <div class="simple-list-title">${peca.nome}</div>
                            <div class="simple-list-subtitle">Quantidade: ${peca.quantidade || 0}</div>
                        </div>
                        <span class="status-chip success">${destaque}</span>
                    `;

                    listaPecas.appendChild(listItem);
                });
            } else {
                renderMessage(listaPecas, 'Nenhuma peca produzida recentemente.');
            }
        })
        .catch(error => {
            console.error('Erro ao buscar as ultimas pecas produzidas:', error);
            renderMessage(listaPecas, 'Erro ao carregar os dados.', 'text-danger');
        });
}

export function fetchContagemStatusOrdens() {
    const canvas = document.getElementById('ordensChart');
    if (!canvas || typeof Chart === 'undefined') return;

    destruirGraficoOrdens();
    desenharMensagemGrafico(canvas, 'Carregando...');

    fetch('/usinagem/api/indicador-planejado-concluido-hoje/')
        .then(response => {
            if (!response.ok) {
                throw new Error(`HTTP error! status: ${response.status}`);
            }
            return response.json();
        })
        .then(data => {
            const labels = ['Concluida', 'Planejada'];
            const valores = [Number(data.concluida || 0), Number(data.planejada || 0)];
            const cores = ['#10b981', '#3b82f6'];

            if (!valores.some(total => total > 0)) {
                desenharMensagemGrafico(canvas, 'Nenhuma ordem encontrada.');
                return;
            }

            const ctx = canvas.getContext('2d');
            ordensChartInstance = new Chart(ctx, {
                type: 'doughnut',
                data: {
                    labels,
                    datasets: [{
                        data: valores,
                        backgroundColor: cores,
                        borderWidth: 0,
                    }],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    cutout: '72%',
                    plugins: {
                        title: {
                            display: true,
                            text: `Dados de ${data.data_referencia}`,
                            color: '#64748b',
                            font: {
                                size: 11,
                                weight: '600',
                            },
                            padding: {
                                bottom: 10,
                            },
                        },
                        legend: {
                            position: 'right',
                            labels: {
                                boxWidth: 10,
                                boxHeight: 10,
                                padding: 14,
                                color: '#475569',
                                font: {
                                    size: 11,
                                },
                            },
                        },
                    },
                },
            });
        })
        .catch(error => {
            console.error('Erro ao buscar indicador concluida x planejada:', error);
            destruirGraficoOrdens();
            desenharMensagemGrafico(canvas, 'Erro ao carregar os dados.', '#ef4444');
        });
}

async function fetchMaquinasDisponiveis() {
    try {
        const response = await fetch('/core/api/buscar-maquinas-disponiveis/?setor=usinagem');
        if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
        }
        const data = await response.json();

        const selectMaquina = document.getElementById('escolhaMaquinaParada');
        selectMaquina.innerHTML = '';

        if (data.maquinas_disponiveis.length > 0) {
            data.maquinas_disponiveis.forEach(maquina => {
                const option = document.createElement('option');
                option.value = maquina.alias;
                option.textContent = maquina.nome;
                selectMaquina.appendChild(option);
            });
        } else {
            const option = document.createElement('option');
            option.textContent = 'Nenhuma maquina disponivel';
            option.disabled = true;
            selectMaquina.appendChild(option);
        }
    } catch (error) {
        console.error('Erro ao buscar maquinas disponiveis:', error);
    }
}

function getCSRFToken() {
    return document.querySelector('[name=csrfmiddlewaretoken]').value;
}

function retornarMaquina(maquina) {
    Swal.fire({
        title: 'Retornar maquina',
        text: `Deseja retornar a maquina ${maquina} a producao?`,
        showCancelButton: true,
        confirmButtonText: 'Sim',
        cancelButtonText: 'Cancelar',
        showLoaderOnConfirm: true,
        preConfirm: () => {
            return fetch(`/core/api/retornar-maquina/`, {
                method: 'PATCH',
                body: JSON.stringify({ maquina }),
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': getCSRFToken(),
                },
            })
                .then(response => {
                    if (!response.ok) {
                        return response.json().then(errorData => {
                            throw new Error(errorData.error || `Erro na requisicao: ${response.status}`);
                        });
                    }
                    return response.json();
                })
                .then(data => {
                    fetchStatusMaquinas();
                    return data;
                })
                .catch(error => {
                    console.error('Erro:', error);
                    Swal.showValidationMessage(`Erro: ${error.message}`);
                });
        },
    }).then(result => {
        if (result.isConfirmed) {
            Swal.fire({
                icon: 'success',
                title: 'Sucesso',
                text: 'Maquina retornada a producao.',
            });
        }
    });
}

async function mostrarModalPararMaquina() {
    const formPararMaquina = document.getElementById('formPararMaquina');

    Swal.fire(window.getAppLoadingSwalOptions({
        title: 'Carregando...',
        text: 'Buscando informacoes da ordem...',
    }));

    await fetchMaquinasDisponiveis();
    Swal.close();

    formPararMaquina.removeEventListener('submit', handleFormSubmit);
    formPararMaquina.addEventListener('submit', handleFormSubmit, { once: true });
}

async function handleFormSubmit(event) {
    event.preventDefault();

    Swal.fire(window.getAppLoadingSwalOptions({
        title: 'Parando...',
        text: 'Por favor, aguarde enquanto a maquina esta sendo parada.',
    }));

    try {
        const response = await fetch(`/core/api/parar-maquina/?setor=usinagem`, {
            method: 'PATCH',
            body: JSON.stringify({
                maquina: document.getElementById('escolhaMaquinaParada').value,
                motivo: document.getElementById('motivoParadaMaquina').value,
            }),
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': getCSRFToken(),
            },
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.error || `Erro na requisicao: ${response.status}`);
        }

        Swal.fire({
            icon: 'success',
            title: 'Sucesso',
            text: 'Ordem interrompida com sucesso.',
        });

        fetchContagemStatusOrdens();
        fetchStatusMaquinas();

        const containerIniciado = document.querySelector('.containerProcesso');
        carregarOrdensIniciadas(containerIniciado);

        const containerInterrompido = document.querySelector('.containerInterrompido');
        carregarOrdensInterrompidas(containerInterrompido);
    } catch (error) {
        console.error('Erro:', error);
        Swal.fire({
            icon: 'error',
            title: 'Erro',
            text: error.message,
        });
    }
}

function escaparHtml(texto) {
    return String(texto ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

// Câmera × operador nas OPs finalizadas: divergências aparecem primeiro
export function fetchConferenciaVisao() {
    const corpo = document.getElementById('conferencia-visao-lista');
    if (!corpo) return;

    const linhaMensagem = (texto, classe = 'text-muted') =>
        `<tr><td colspan="8" class="text-center ${classe} py-3">${texto}</td></tr>`;
    corpo.innerHTML = linhaMensagem('Carregando...');

    fetch('/visao/api/conferencia/?setor=usinagem&dias=7')
        .then(response => {
            if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);
            return response.json();
        })
        .then(data => {
            // Peças que a câmera contou sem OP hoje (inclusive as que o operador não quis incluir)
            const semOp = (data.sem_op_hoje || []).map(item => `
                <tr class="table-warning">
                    <td colspan="7"><i class="fa fa-exclamation-triangle text-warning"></i>
                        <b>${escaparHtml(item.maquina)}</b>: ${item.pecas} peça(s) contadas sem OP hoje
                        (${horaCurta(item.desde).slice(0, 5)} às ${horaCurta(item.ate).slice(0, 5)})</td>
                    <td>${item.pendentes > 0
                        ? `<button class="btn btn-sm btn-warning btn-resolver-sem-op" data-maquina-id="${item.maquina_id}"
                                   data-maquina="${escaparHtml(item.maquina)}">Criar/iniciar OP</button>`
                        : '<span class="small text-muted" title="O operador respondeu Não ao iniciar a OP">não incluídas</span>'}</td>
                </tr>`).join('');
            if (!data.ordens.length) {
                corpo.innerHTML = semOp + linhaMensagem('Nenhuma OP finalizada em máquina com câmera nos últimos 7 dias.');
                return;
            }
            corpo.innerHTML = semOp + data.ordens.map(conf => {
                const finalizada = new Date(conf.finalizada_em).toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
                const dif = conf.diferenca > 0 ? `+${conf.diferenca}` : `${conf.diferenca}`;
                const divergente = conf.situacao === 'divergente';
                const conferida = conf.conferencia;
                const videoIcone = conf.videos || conf.video_demo ? ' <i class="fa fa-video"></i>' : '';
                const chip = divergente && !conferida
                    ? `<button class="btn btn-danger btn-conf" data-ordem-id="${conf.ordem_id}">Conferir${videoIcone}</button>`
                    : divergente
                        ? `<button class="btn btn-secondary btn-conf" data-ordem-id="${conf.ordem_id}" title="${escaparHtml(conferida.resultado_texto)}"><i class="fa fa-check"></i> Conferida</button>`
                        : `<button class="btn btn-success btn-conf" data-ordem-id="${conf.ordem_id}">OK${videoIcone}</button>`;
                const dica = `Boas ${conf.apontado_boas} · mortas ${conf.apontado_mortas} · planejada ${conf.planejada}`;
                return `
                    <tr class="${divergente && !conferida ? 'table-danger' : ''}">
                        <td><b>${escaparHtml(conf.ordem)}</b></td>
                        <td>${escaparHtml(conf.maquina)}</td>
                        <td>${finalizada}</td>
                        <td>${escaparHtml(conf.operador || '-')}</td>
                        <td class="text-end">${conf.pecas}</td>
                        <td class="text-end" title="${dica}">${conf.apontado_total}</td>
                        <td class="text-end ${divergente ? 'fw-bold text-danger' : ''}">${dif}</td>
                        <td>${chip}</td>
                    </tr>`;
            }).join('');
            corpo.querySelectorAll('.btn-conf').forEach(botao => {
                botao.addEventListener('click', () => abrirConferenciaVisao(botao.dataset.ordemId));
            });
        })
        .catch(error => {
            console.error('Erro ao buscar conferência da visão:', error);
            corpo.innerHTML = linhaMensagem('Erro ao carregar os dados.', 'text-danger');
        });
}

// ---------- Modal de conferência: linha do tempo da OP + vídeo de cada peça ----------
let conferenciaAtual = null;

function horaCurta(iso) {
    return new Date(iso).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function tocarVideo(peca, linha) {
    const player = document.getElementById('confVisaoPlayer');
    const vazio = document.getElementById('confVisaoSemVideo');
    document.querySelectorAll('#confVisaoPecas tr.conf-ativa').forEach(tr => tr.classList.remove('conf-ativa'));
    if (linha) linha.classList.add('conf-ativa');
    const titulo = `Peça da contagem ${peca.contagem} · ${horaCurta(peca.momento)}`
        + (peca.peca_id ? ` · Peça ID ${peca.peca_id}` : '');
    const tituloEl = document.getElementById('confVisaoVideoTitulo');
    tituloEl.textContent = titulo;
    if (peca.videos[0]?.demo) {
        tituloEl.insertAdjacentHTML('beforeend',
            ' <span class="badge bg-warning text-dark ms-1" title="Ainda não há vídeo real; clipe de exemplo">Vídeo de demonstração</span>');
    }
    if (!peca.videos.length) {
        player.pause();
        player.removeAttribute('src');
        player.style.display = 'none';
        vazio.style.display = 'flex';
        vazio.querySelector('span').textContent = 'Esta peça não tem vídeo';
        return;
    }
    vazio.style.display = 'none';
    player.style.display = 'block';
    player.src = peca.videos[0].url;
    player.play().catch(() => {});
}

function renderPecasConferencia() {
    const corpo = document.getElementById('confVisaoPecas');
    const soAlertas = document.getElementById('confVisaoSoAlertas').checked;
    const pecas = conferenciaAtual.pecas.filter(p => !soAlertas || p.alertas.length);
    if (!pecas.length) {
        corpo.innerHTML = `<tr><td colspan="5" class="text-center text-muted py-3">${
            soAlertas ? 'Nenhum ponto de atenção nesta OP.' : 'A câmera não registrou peças nesta OP.'}</td></tr>`;
        return;
    }
    corpo.innerHTML = '';
    pecas.forEach(peca => {
        const tr = document.createElement('tr');
        if (peca.alertas.length) tr.classList.add('conf-alerta');
        const botao = peca.videos.length
            ? '<button type="button" class="btn btn-sm btn-outline-primary py-0" title="Assistir"><i class="fa fa-play"></i></button>'
            : '<span class="text-muted small" title="Sem vídeo"><i class="fa fa-video-slash"></i></span>';
        tr.innerHTML = `
            <td>${horaCurta(peca.momento)}</td>
            <td class="text-end">${peca.contagem}</td>
            <td class="text-end">${peca.pecas > 1 ? `<b>+${peca.pecas}</b>` : `+${peca.pecas}`}</td>
            <td>${peca.alertas.map(a => `<span class="conf-tag"><i class="fa fa-exclamation-triangle"></i> ${escaparHtml(a)}</span>`).join('<br>')}</td>
            <td class="text-end">${botao}</td>`;
        tr.style.cursor = 'pointer';
        tr.addEventListener('click', () => tocarVideo(peca, tr));
        corpo.appendChild(tr);
    });
}

function renderResumoConferencia(resumo) {
    const dif = resumo.diferenca === null ? '-' : (resumo.diferenca > 0 ? `+${resumo.diferenca}` : `${resumo.diferenca}`);
    const alerta = resumo.situacao === 'divergente' ? 'alerta' : '';
    document.getElementById('modalConferenciaVisaoLabel').textContent =
        `Conferência OP ${resumo.ordem} · ${resumo.maquina || ''}`;
    document.getElementById('confVisaoResumo').innerHTML = `
        <div class="conf-num"><small>Câmera contou</small><b>${resumo.pecas}</b>
            ${resumo.pecas_perdidas ? `<small>${resumo.pecas_perdidas} sem mensagem própria</small>` : ''}</div>
        <div class="conf-num"><small>Operador apontou</small><b>${resumo.apontado_total}</b>
            <small>${resumo.apontado_boas} boas · ${resumo.apontado_mortas} mortas</small></div>
        <div class="conf-num ${alerta}"><small>Diferença</small><b>${dif}</b></div>
        <div class="conf-num"><small>Vídeos recebidos</small><b>${resumo.videos}</b>
            ${resumo.video_demo ? '<small class="text-warning">modo demonstração ligado</small>' : ''}</div>`;

    const ja = document.getElementById('confVisaoJaConferida');
    const select = document.getElementById('confVisaoResultado');
    const obs = document.getElementById('confVisaoObs');
    if (resumo.conferencia) {
        const c = resumo.conferencia;
        const quando = new Date(c.conferido_em).toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short' });
        ja.innerHTML = `<i class="fa fa-check-circle text-success"></i> Conferida por <b>${escaparHtml(c.conferido_por || '-')}</b> em ${quando}: ${escaparHtml(c.resultado_texto)}`;
        select.value = c.resultado;
        obs.value = c.observacao;
    } else {
        ja.innerHTML = '';
        select.value = '';
        obs.value = '';
    }
}

async function abrirConferenciaVisao(ordemId) {
    const modalEl = document.getElementById('modalConferenciaVisao');
    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    document.getElementById('confVisaoPecas').innerHTML =
        '<tr><td colspan="5" class="text-center text-muted py-3">Carregando...</td></tr>';
    document.getElementById('confVisaoSoAlertas').checked = false;
    const player = document.getElementById('confVisaoPlayer');
    player.pause();
    player.removeAttribute('src');
    player.style.display = 'none';
    const vazio = document.getElementById('confVisaoSemVideo');
    vazio.style.display = 'flex';
    vazio.querySelector('span').textContent = 'Clique numa peça para ver o vídeo';
    document.getElementById('confVisaoVideoTitulo').textContent = 'Vídeo da peça';
    modal.show();

    try {
        const resposta = await fetch(`/visao/api/ordens/${ordemId}/linha-do-tempo/`);
        if (!resposta.ok) throw new Error(`HTTP ${resposta.status}`);
        conferenciaAtual = await resposta.json();
        conferenciaAtual.ordemId = ordemId;
        renderResumoConferencia(conferenciaAtual.resumo);
        renderPecasConferencia();
        // Começa pelo primeiro ponto de atenção que tem vídeo
        const primeira = conferenciaAtual.pecas.find(p => p.alertas.length && p.videos.length);
        if (primeira) {
            const linhas = [...document.querySelectorAll('#confVisaoPecas tr')];
            const indice = conferenciaAtual.pecas.indexOf(primeira);
            linhas[indice]?.scrollIntoView({ block: 'center' });
            tocarVideo(primeira, linhas[indice]);
        }
    } catch (erro) {
        console.error('Erro ao carregar a conferência:', erro);
        document.getElementById('confVisaoPecas').innerHTML =
            '<tr><td colspan="5" class="text-center text-danger py-3">Erro ao carregar os dados.</td></tr>';
    }
}

async function salvarConferenciaVisao(event) {
    event.preventDefault();
    if (!conferenciaAtual) return;
    const resultado = document.getElementById('confVisaoResultado').value;
    const observacao = document.getElementById('confVisaoObs').value;
    try {
        const resposta = await fetch(`/visao/api/ordens/${conferenciaAtual.ordemId}/conferencia/`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCSRFToken() },
            body: JSON.stringify({ resultado, observacao }),
        });
        const dados = await resposta.json();
        if (!resposta.ok) throw new Error(dados.error || `HTTP ${resposta.status}`);
        conferenciaAtual.resumo.conferencia = dados.conferencia;
        renderResumoConferencia(conferenciaAtual.resumo);
        fetchConferenciaVisao();
        Swal.fire({ icon: 'success', title: 'Conferência salva', timer: 1500, showConfirmButton: false });
    } catch (erro) {
        Swal.fire({ icon: 'error', title: 'Erro', text: erro.message });
    }
}

document.addEventListener('DOMContentLoaded', function () {
    const soAlertas = document.getElementById('confVisaoSoAlertas');
    if (soAlertas) soAlertas.addEventListener('change', renderPecasConferencia);
    const form = document.getElementById('confVisaoForm');
    if (form) form.addEventListener('submit', salvarConferenciaVisao);
    const modalEl = document.getElementById('modalConferenciaVisao');
    if (modalEl) modalEl.addEventListener('hidden.bs.modal', () => document.getElementById('confVisaoPlayer').pause());
});

document.addEventListener('DOMContentLoaded', function () {
    fetchStatusMaquinas();
    fetchUltimasPecasProduzidas();
    fetchContagemStatusOrdens();

    const refreshStatus = document.getElementById('refresh-status-maquinas');
    if (refreshStatus) {
        refreshStatus.addEventListener('click', function () {
            fetchStatusMaquinas();
        });
    }

    fetchConferenciaVisao();
    // OP finalizada em outra tela/computador também aparece, sem F5
    if (document.getElementById('conferencia-visao-lista')) {
        setInterval(() => {
            if (!document.hidden) fetchConferenciaVisao();
        }, 60000);
    }
    const refreshConferencia = document.getElementById('refresh-conferencia-visao');
    if (refreshConferencia) {
        refreshConferencia.addEventListener('click', fetchConferenciaVisao);
    }

    const refreshPecas = document.getElementById('refresh-pecas');
    if (refreshPecas) {
        refreshPecas.addEventListener('click', function () {
            fetchUltimasPecasProduzidas();
        });
    }

    const refreshOrdens = document.getElementById('refresh-ordens');
    if (refreshOrdens) {
        refreshOrdens.addEventListener('click', function () {
            fetchContagemStatusOrdens();
        });
    }

    const btnPararMaquina = document.getElementById('btnPararMaquina');
    if (btnPararMaquina) {
        btnPararMaquina.addEventListener('click', () => {
            mostrarModalPararMaquina();
        });
    }
});


// ---------- Detalhe da máquina: o que a câmera está contando agora ----------
function duracao(segundos) {
    const total = Math.max(Math.round(segundos / 60), 0);
    const horas = Math.floor(total / 60);
    const minutos = total % 60;
    return horas ? `${horas}h ${String(minutos).padStart(2, '0')}min` : `${minutos} min`;
}

function horaMin(iso) {
    return iso ? new Date(iso).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' }) : '-';
}

const NOME_TIPO = {
    primeira: 'primeira', sequencial: 'normal', pulo: 'pulo', reinicio: 'reinício', fora_de_ordem: 'fora de ordem',
};

function htmlDetalheMaquina(d) {
    let situacao;
    if (d.parada) {
        situacao = `<span class="badge bg-danger">Parada: ${escaparHtml(d.parada.motivo)} desde ${horaMin(d.parada.desde)}</span>`;
    } else if (d.ordem) {
        situacao = `<span class="badge bg-success">Produzindo OP ${escaparHtml(d.ordem.ordem)}</span>`;
    } else {
        situacao = '<span class="badge bg-secondary">Livre (sem OP)</span>';
    }

    if (!d.tem_camera) {
        return `<div class="text-start">${situacao}
            <p class="mt-3 text-muted">Esta máquina não tem câmera do sistema de visão.</p></div>`;
    }

    const semPeca = d.minutos_sem_peca;
    const alertaSemPeca = semPeca !== null && semPeca >= 15 && (d.ordem || !d.parada)
        ? `<div class="alert alert-warning py-2 small mb-2"><i class="fa fa-exclamation-triangle"></i>
               ${duracao(semPeca * 60)} sem peça na câmera${d.parada ? '' : ' e nenhuma parada registrada'}.</div>`
        : '';

    let blocoOrdem = '';
    if (d.ordem) {
        const o = d.ordem;
        const perc = o.planejada ? Math.min(Math.round(o.pecas_camera * 100 / o.planejada), 100) : 0;
        const ritmo = o.pecas_por_hora
            ? `${o.pecas_por_hora.toLocaleString('pt-BR')} pç/h · 1 peça a cada ${o.minutos_por_peca.toLocaleString('pt-BR')} min`
            : 'ainda sem peças';
        const recuperadas = o.pulos || o.reinicios
            ? `<div class="small text-muted">${o.pecas_perdidas} peça(s) recuperada(s) em ${o.pulos} pulo(s) · ${o.reinicios} reinício(s) da contagem</div>`
            : '';
        blocoOrdem = `
            <div class="border rounded p-2 mb-2">
                <div class="fw-bold">OP ${escaparHtml(o.ordem)} · ${escaparHtml(o.peca)}</div>
                <div class="small">Rodando há <b>${duracao(o.segundos_produzindo)}</b>
                    (iniciada às ${horaMin(o.iniciada_em)}${o.interrupcoes ? `, ${o.interrupcoes} interrupção(ões)` : ''})</div>
                <div class="d-flex justify-content-between align-items-end mt-2">
                    <div><span class="fs-3 fw-bold">${o.pecas_camera}</span> <span class="text-muted">de ${o.planejada} planejadas</span></div>
                    <div class="small text-muted">${perc}%</div>
                </div>
                <div class="progress mb-2" style="height: 8px;"><div class="progress-bar bg-success" style="width: ${perc}%"></div></div>
                <div class="small">Ritmo: <b>${ritmo}</b></div>
                <div class="small">Última peça: <b>${d.ultima_leitura_em ? `${horaMin(d.ultima_leitura_em)} (há ${duracao(semPeca * 60)})` : '-'}</b></div>
                ${recuperadas}
            </div>`;
    } else if (d.sem_op && d.sem_op.pecas > 0) {
        blocoOrdem = `
            <div class="alert alert-warning py-2 d-flex align-items-center gap-2 mb-2">
                <div>A câmera contou <b>${d.sem_op.pecas} peça(s) sem OP</b> desde ${horaMin(d.sem_op.desde)}.</div>
                <button class="btn btn-sm btn-warning ms-auto btn-resolver-sem-op" data-maquina-id="${d.maquina_id}"
                        data-maquina="${escaparHtml(d.maquina)}">Criar/iniciar OP</button>
            </div>`;
    }

    const linhas = d.ultimas_leituras.map(l => `
        <tr class="${l.tipo === 'pulo' || l.tipo === 'reinicio' ? 'table-warning' : ''}">
            <td>${horaCurta(l.momento)}</td>
            <td class="text-end">${l.contagem}</td>
            <td>${NOME_TIPO[l.tipo] || l.tipo}${l.pecas > 1 ? ` (+${l.pecas})` : ''}</td>
            <td>${l.peca_id ?? '-'}</td>
            <td>${l.ordem ?? '<span class="text-warning">sem OP</span>'}</td>
        </tr>`).join('');

    return `
        <div class="text-start">
            <div class="d-flex justify-content-between align-items-center mb-2">
                ${situacao}<span class="small text-muted">câmera ${escaparHtml(d.centro)}</span>
            </div>
            ${alertaSemPeca}
            ${blocoOrdem}
            <div class="small mb-2">Hoje: <b>${d.hoje.pecas}</b> peça(s) contada(s) pela câmera</div>
            <div class="small fw-bold">Últimas leituras</div>
            <div style="max-height: 220px; overflow-y: auto;">
                <table class="table table-sm small mb-0">
                    <thead><tr><th>Hora</th><th class="text-end">Contagem</th><th>Tipo</th><th>ID peça</th><th>OP</th></tr></thead>
                    <tbody>${linhas || '<tr><td colspan="5" class="text-muted text-center">Nenhuma leitura ainda.</td></tr>'}</tbody>
                </table>
            </div>
            <div class="small text-muted mt-2">Atualiza sozinho a cada 15 s.</div>
        </div>`;
}

export async function abrirDetalheMaquina(maquinaId) {
    const buscar = async () => {
        const resposta = await fetch(`/visao/api/maquinas/${maquinaId}/detalhe/`);
        if (!resposta.ok) throw new Error(`HTTP ${resposta.status}`);
        return resposta.json();
    };

    let dados;
    try {
        dados = await buscar();
    } catch (error) {
        Swal.fire({ icon: 'error', title: 'Erro', text: 'Não foi possível carregar a máquina.' });
        return;
    }

    let timer = null;
    Swal.fire({
        title: escaparHtml(dados.maquina),
        html: htmlDetalheMaquina(dados),
        width: 680,
        showCloseButton: true,
        confirmButtonText: 'Fechar',
        didOpen: () => {
            timer = setInterval(async () => {
                try {
                    const novo = await buscar();
                    const alvo = Swal.getHtmlContainer();
                    if (alvo) alvo.innerHTML = htmlDetalheMaquina(novo);
                } catch { /* mantém o que está na tela */ }
            }, 15000);
        },
        willClose: () => clearInterval(timer),
    });
}
