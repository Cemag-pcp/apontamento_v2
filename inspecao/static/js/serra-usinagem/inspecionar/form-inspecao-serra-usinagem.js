// Formulário do modal de inspeção da serra/usinagem (#inspectionModal).
// Carregado na tela de inspeção e no apontamento da serra e da usinagem.

const Toast = Swal.mixin({
    toast: true,
    position: "bottom-end",
    showConfirmButton: false,
    timer: 3000,
    timerProgressBar: true,
    didOpen: (toast) => {
        toast.onmouseenter = Swal.stopTimer;
        toast.onmouseleave = Swal.resumeTimer;
    }
});

document.addEventListener("DOMContentLoaded", () => {
    // Adicionar listeners para os radio buttons de conformidade
    const conformityRadios = document.querySelectorAll('.conformity-radio');
    conformityRadios.forEach(radio => {
        radio.addEventListener('change', updateConformityCounts);
    });
    
    // Inicializar contagem de conformidades
    updateConformityCounts();

    // Quantidade a inspecionar editável (ordem em produção): reajusta as linhas das tabelas de medição
    document.getElementById('pecasProduzidas').addEventListener('change', function () {
        // Não deixa ficar abaixo das amostras já salvas (as linhas delas sumiriam da tabela)
        const minimo = parseInt(this.min, 10) || 1;
        const qtd = parseInt(this.value, 10);
        if (!qtd || qtd < minimo) {
            this.value = minimo;
        }
        if (typeof window.syncMeasurementRowsSerraUsinagem === 'function') {
            const linhasAtuais = parseInt(document.getElementById('measurementRowsCount')?.value, 10) || 1;
            window.syncMeasurementRowsSerraUsinagem(Math.max(linhasAtuais, Math.min(parseInt(this.value, 10), 3)), true);
        }
    });
});

// Processo da inspeção (vem do servidor): serra, usinagem ou furacao
const PROCESSOS_INSPECAO_SERRA_USINAGEM = {
    serra: { rotulo: 'Serra', classe: 'bg-secondary' },
    usinagem: { rotulo: 'Usinagem', classe: 'bg-primary' },
    furacao: { rotulo: 'Furação', classe: 'bg-warning text-dark' },
};

function badgeProcessoSerraUsinagem(tipo) {
    const processo = PROCESSOS_INSPECAO_SERRA_USINAGEM[tipo];
    if (!processo) return '';
    return `<span class="badge ${processo.classe}" title="Processo da inspeção">${processo.rotulo}</span>`;
}

// Marca o tipo de inspeção do processo e trava todos os checkboxes: o
// inspetor não escolhe o tipo. Tipo já medido numa execução anterior
// continua marcado (veio do preencherLinhasMedicao).
function travarTipoInspecaoSerraUsinagem(tipo) {
    if (!PROCESSOS_INSPECAO_SERRA_USINAGEM[tipo]) return;
    document.querySelectorAll('#inspectionModal .inspection-checkbox').forEach((checkbox) => {
        const tipoCheckbox = checkbox.id.replace('checkbox-inspecao-', '');
        if (tipoCheckbox === tipo && !checkbox.checked) {
            checkbox.checked = true;
            checkbox.dispatchEvent(new Event('change'));
        }
        checkbox.disabled = true;
    });
}

// Abre o modal de inspeção já preenchido. dados: {id, peca, maquina, qtd, em_producao, tipo_inspecao}
// Usado pelos cards da tela de inspeção e pelo apontamento (inspeção do operador).
function abrirModalInspecaoSerraUsinagem(dados) {
    // Remover itens anteriores e resetar o modal
    removeAllNonConformityItems();
    resetModal();

    ['sectionMedicaoSerra', 'sectionMedicaoUsinagem', 'sectionMedicaoFuracao'].forEach(sectionId => {
        const section = document.getElementById(sectionId);
        if (section) {
            section.style.display = 'none';
        }
    });

    const itemId = dados.id;
    const itemQtd = dados.qtd;
    const itemEmProducao = !!dados.em_producao;

    const modalInspecao = document.getElementById('inspectionModal');

    // Pegar a data atual formatada
    const formattedDate = new Date().toISOString().split('T')[0];

    modalInspecao.querySelector('#dataInspecao').value = formattedDate;
    modalInspecao.querySelector('#conjuntoName').value = dados.peca;
    modalInspecao.querySelector('#maquina').value = dados.maquina;
    modalInspecao.querySelector('#pecasProduzidas').value = itemQtd;
    modalInspecao.querySelector('#id-inspecao').value = itemId;
    if (typeof window.syncMeasurementRowsSerraUsinagem === 'function') {
        const linhasPadrao = Math.min(parseInt(itemQtd, 10) || 1, 3);
        window.syncMeasurementRowsSerraUsinagem(linhasPadrao, false);
    }

    // Desabilitar campos para edição
    // Ordem em produção: o operador pode fazer mais que o planejado,
    // então o inspetor informa quantas peças vai inspecionar
    const inputPecas = modalInspecao.querySelector('#pecasProduzidas');
    inputPecas.min = '1';
    inputPecas.disabled = !itemEmProducao;
    inputPecas.readOnly = !itemEmProducao;
    modalInspecao.querySelector('label[for="pecasProduzidas"]').textContent = itemEmProducao
        ? 'Quantidade a inspecionar'
        : 'Peças Produzidas';
    modalInspecao.querySelector('#maquina').disabled = true;
    modalInspecao.querySelector('#dataInspecao').disabled = true;
    modalInspecao.querySelector('#conjuntoName').disabled = true;

    // Mostrar SweetAlert de carregamento
    Swal.fire({
        title: 'Carregando inspeção',
        html: 'Por favor, aguarde enquanto os dados são carregados...',
        allowOutsideClick: false,
        didOpen: () => {
            Swal.showLoading();
        }
    });

    // Cotas nominais da peça: preenchem e travam os cabeçalhos das medições
    const cotasNominais = window.CotasNominais ? window.CotasNominais.carregar(itemId) : Promise.resolve();

    return Promise.all([
        fetch(`/inspecao/api/get-execucao-inspecao-serra-usinagem/?id_inspecao=${encodeURIComponent(itemId)}`, {
            method: 'GET',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]').value
            },
        }).then(response => response.json()),
        cotasNominais,
    ])
    .then(([data]) => {
        Swal.close();

        if (data.existe && data.dados && Object.keys(data.dados.tipos_processo).length > 0) {
            // Preencher as linhas de medição com os dados retornados
            preencherLinhasMedicao(data.dados);
            const inspecaoTotal = document.getElementById('inspecao_total');
            inspecaoTotal.value = data.dados.inspecao_completa ? "Sim" : "Não";
        }
        travarTipoInspecaoSerraUsinagem(dados.tipo_inspecao);
        if (typeof window.aplicarCotasSerraUsinagem === 'function') {
            window.aplicarCotasSerraUsinagem();
        }
        // Só agora mostrar o modal
        bootstrap.Modal.getOrCreateInstance(modalInspecao).show();
        return true;
    })
    .catch(error => {
        console.error('Erro ao buscar execuções:', error);
        Swal.fire({
            icon: 'error',
            title: 'Erro',
            text: 'Ocorreu um erro ao carregar os dados da inspeção. Por favor, tente novamente.',
            confirmButtonText: 'OK'
        });
        return false;
    });
}

function preencherLinhasMedicao(dados) {
    if (!dados || !dados.tipos_processo) return;

    const totalLinhas = Object.values(dados.tipos_processo).reduce((maiorQuantidade, dadosTipo) => {
        const quantidadeAmostras = Object.keys(dadosTipo.amostras || {}).length;
        return Math.max(maiorQuantidade, quantidadeAmostras);
    }, 1);

    document.getElementById('pecasProduzidas').min = String(totalLinhas);

    if (typeof window.syncMeasurementRowsSerraUsinagem === 'function') {
        window.syncMeasurementRowsSerraUsinagem(totalLinhas, false);
    }

    // Para cada tipo de processo (serra, usinagem, furacao)
    for (const [tipo, dadosTipo] of Object.entries(dados.tipos_processo)) {
        // Ativa o checkbox correspondente
        const checkbox = document.getElementById(`checkbox-inspecao-${tipo}`);
        if (checkbox) {
            checkbox.checked = true;
            checkbox.disabled = true;
            checkbox.dispatchEvent(new Event('change'));
        }

        // Preenche os cabeçalhos (nomes das medidas)
        dadosTipo.cabecalhos.forEach((cabecalho, index) => {
            const inputCabecalho = document.querySelector(
                `.measurement-section[data-type="${tipo}"] input[name="medida-input-${index + 1}"]`
            );
            if (inputCabecalho) {
                inputCabecalho.value = cabecalho;
            }
        });

        // Preenche os valores das amostras
        for (const [amostraNum, amostraData] of Object.entries(dadosTipo.amostras)) {
            // Desabilitar TODOS os inputs desta linha/amostra input[name^="${tipo}_valor${amostraNum}_"], 
            const linhaInputs = document.querySelectorAll(
                `input[name="${tipo}_conformity${amostraNum}"]`
            );
            
            linhaInputs.forEach(input => {
                input.disabled = true;
            });

            // Preencher valores específicos
            amostraData.medidas.forEach((medida, medidaIndex) => {
                const inputValor = document.querySelector(
                    `input[name="${tipo}_valor${amostraNum}_${medidaIndex + 1}"]`
                );
                if (inputValor) {
                    inputValor.value = medida.valor;
                }
            });

            // Marca conformidade da amostra
            const conformeCheckbox = document.querySelector(
                `input[name="${tipo}_conformity${amostraNum}"][value="conforming"]`
            );
            const naoConformeCheckbox = document.querySelector(
                `input[name="${tipo}_conformity${amostraNum}"][value="nonConforming"]`
            );
            
            if (conformeCheckbox && naoConformeCheckbox) {
                if (amostraData.conforme) {
                    conformeCheckbox.checked = true;
                    naoConformeCheckbox.checked = false;
                } else {
                    conformeCheckbox.checked = false;
                    naoConformeCheckbox.checked = true;
                }
            }
        }
    }
}

async function buscarMotivosCausas() {
    try {
        const response = await fetch('/inspecao/api/motivos-causas/serra-usinagem', {
            method: 'GET',
            headers: {
                'Content-Type': 'application/json',
            },
        });
        const data = await response.json();
        return data;
    } catch (error) {
        console.error(error);
    }
}

// Função para resetar o modal
function resetModal() {
    limparCamposFaltando();
    // Limpa os campos de texto
    document.getElementById('inspectionForm').reset();

    // Limpar o texto dos elementos de preview da imagem
    document.querySelectorAll('.imagePreview').forEach(function(element) {
        element.innerHTML = '';  // Limpa a visualização das imagens
    });

    // No apontamento só mexe no modal: a tela tem outros formulários (filtros,
    // finalizar) que não podem ser desmarcados nem reabilitados aqui.
    const modalEl = document.getElementById('inspectionModal');
    const escopo = modalEl?.dataset.modo === 'operador' ? modalEl : document;

    // Limpar os radio buttons e checkboxes
    escopo.querySelectorAll('.form-check-input').forEach(function(input) {
        input.checked = false;  // Desmarca todos os checkboxes e radio buttons
    });

    // Reabilitar campos desabilitados, caso tenha sido desabilitado no fluxo
    escopo.querySelectorAll('input[disabled], select[disabled]').forEach(function(input) {
        input.disabled = false;
    });

    updateConformityCounts();
}

// Verificar se algum checkbox "Outro" está marcado
// function checkOutroCausa() {
//     const outroCheckboxes = document.querySelectorAll('.outro-checkbox');
//     const outroCampo = document.getElementById('outraCausa_serra-usinagem');
    
//     let outroSelecionado = false;
//     outroCheckboxes.forEach(checkbox => {
//         if (checkbox.checked) {
//             outroSelecionado = true;
//         }
//     });
    
//     if (outroSelecionado) {
//         outroCampo.disabled = false;
//         outroCampo.required = true;
//     } else {
//         outroCampo.disabled = true;
//         outroCampo.required = false;
//         outroCampo.value = '';
//     }
// }

// Atualizar contagem de conformidades e não conformidades
function updateConformityCounts() {
    // Verifica quais inspeções estão ativas
    const activeInspections = [];
    document.querySelectorAll('.inspection-checkbox:checked').forEach(checkbox => {
        activeInspections.push(checkbox.id.replace('checkbox-inspecao-', ''));
    });

    // Conta apenas os não conformes das inspeções ativas que não estão desabilitados
    let nonConformingCount = 0;
    activeInspections.forEach(type => {
        document.querySelectorAll(`.conformity-check[value="nonConforming"][name*="${type}"]`).forEach(checkbox => {
            // Só conta se o checkbox estiver marcado E não estiver desabilitado
            if (checkbox.checked && !checkbox.disabled) {
                nonConformingCount++;
            }
        });
    });

    const nonConformitySection = document.getElementById('nonConformitySection');
    nonConformitySection.style.display = nonConformingCount > 0 ? 'block' : 'none';
}

function resetConformityForType(inspectionType) {
    // Desmarca todos os checkboxes de não conformidade do tipo
    document.querySelectorAll(`.conformity-check[value="nonConforming"][name*="${inspectionType}"]`).forEach(checkbox => {
        checkbox.checked = false;
    });
    
    // Se não houver mais nenhum não conforme marcado, limpa os itens
    if (document.querySelectorAll('.conformity-check[value="nonConforming"]:checked').length === 0) {
        removeAllNonConformityItems();
    }
}

async function preencherCausasCa(nonConformityCounter) {
    try {
        const response = await fetch('/inspecao/api/motivos-causas/serra-usinagem', {
            method: 'GET',
            headers: {
                'Content-Type': 'application/json',
            },
        });

        const data = await response.json();
        const motivos = data.motivos || [];

        const causasContainer = document.getElementById(`causasContainer${nonConformityCounter}`);
        causasContainer.innerHTML = '';  // Limpa o placeholder de carregamento

        if (motivos.length === 0) {
            causasContainer.innerHTML = '<p>Nenhuma causa encontrada.</p>';
            return;
        }

        motivos.forEach((motivoCausa, index) => {
            const motivoId = `causa${nonConformityCounter}_${index + 1}`;
            const motivoDiv = document.createElement('div');
            motivoDiv.className = 'form-check';

            motivoDiv.innerHTML = `
                <input class="form-check-input causa-checkbox" type="checkbox" id="${motivoId}" name="causas${nonConformityCounter}" value="${motivoCausa.id}">
                <label class="form-check-label" for="${motivoId}">${motivoCausa.nome}</label>
            `;
            
            causasContainer.appendChild(motivoDiv);
        });
    } catch (error) {
        console.error('Erro ao buscar causas:', error);
    }
}

// Função para atualizar o contador de não conformidade
function atualizarNonConformityCounter() {
    const items = document.querySelectorAll('.non-conformity-item');
    nonConformityCounter = items.length;
}

let nonConformityCounter = 1;

// Adicionar novo item de não conformidade
function addNonConformityItem() {

    // Atualiza o contador com a quantidade atual de itens já existentes
    atualizarNonConformityCounter();

    // Incrementa o contador
    nonConformityCounter++;
    
    const container = document.getElementById('containerNonConformityItems');
    const newItem = document.createElement('div');
    newItem.className = 'non-conformity-item';
    newItem.id = `nonConformityItem${nonConformityCounter}`;
    
    newItem.innerHTML = `
        <div class="d-flex justify-content-end">
            <button type="button" class="btn btn-remove-nonconformity" onclick="removeNonConformityItem(${nonConformityCounter})">
                <i class="bi bi-x"></i>
            </button>
        </div>
        <div class="row mb-3">
            <div class="col-md-6">
                <label class="form-label">Causas da não conformidade (selecione todas aplicáveis)</label>
                <div class="causes-container" id="causasContainer${nonConformityCounter}">
                    <div class="spinner-border text-dark" role="status">
                        <span class="sr-only">Loading...</span>
                    </div>
                </div>
            </div>
            <div class="col-md-6">
                <label for="quantidadeAfetada${nonConformityCounter}" class="form-label">Quantidade afetada</label>
                <input type="number" class="form-control" id="quantidadeAfetada${nonConformityCounter}" min="1">

                <!-- Select de Destino abaixo do Input -->
                <label for="destino${nonConformityCounter}" class="form-label mt-2">Destino</label>
                <select id="destino${nonConformityCounter}" class="form-select">
                    <option value="">Selecione</option>
                    <option value="sucata">Sucata</option>
                    <option value="retrabalho">Retrabalho</option>
                    <option value="aprovacao">Aprovação (liberação pelo gestor)</option>
                </select>
            </div>
        </div>
        
        <div class="row">
            <div class="col-md-12">
                <label for="fotoNaoConformidade${nonConformityCounter}" class="form-label">Foto da não conformidade</label>
                <label for="fotoNaoConformidade${nonConformityCounter}" class="custom-file-upload">
                    <i class="bi bi-camera me-2"></i>Clique para adicionar uma foto
                </label>
                <input type="file" id="fotoNaoConformidade${nonConformityCounter}" accept="image/*" style="display: none;" onchange="previewImage(this, 'imagePreview${nonConformityCounter}')" multiple>
                <div id="imagePreview${nonConformityCounter}" class="d-flex mt-2 gap-2"></div>
            </div>
        </div>
    `;
    
    container.appendChild(newItem);

    // Preencher as causas dinamicamente
    preencherCausasCa(nonConformityCounter);
}

// Remover item de não conformidade
function removeNonConformityItem(id) {
    const item = document.getElementById(`nonConformityItem${id}`);
    if (item) {
        item.remove();
    }
    
    // Se não houver mais itens, adicionar um novo
    const container = document.getElementById('containerNonConformityItems');
    if (container.children.length === 0) {
        nonConformityCounter = 0;
        addNonConformityItem();
    }
    
    // Verificar se ainda há algum checkbox "Outro" marcado
    // checkOutroCausa();
}

function removeAllNonConformityItems() {
    // Seleciona todos os elementos que começam com "nonConformityItem"
    const items = document.querySelectorAll('[id^="nonConformityItem"]');
    
    if (items){
        // Remove cada item encontrado
        items.forEach(item => {
            item.remove();
        });
        
        // Resetar o contador (se necessário)
        nonConformityCounter = 1;  // Se você precisar reiniciar o contador
        
        // Adicionar um novo item de não conformidade se necessário
        addNonConformityItem();  // Caso você queira garantir que ao remover tudo, um novo item seja adicionado.
        
        // Verificar se ainda há algum checkbox "Outro" marcado
        // checkOutroCausa();

        const nonConformitySection = document.getElementById('nonConformitySection');
        nonConformitySection.style.display = 'none';
    }
}

// Pré-visualizar imagem carregada
function previewImage(input, previewId) {
    const preview = document.getElementById(previewId);
    preview.innerHTML = ''; // Limpa previews anteriores
    preview.style.flexWrap = 'wrap';

    if (input.files && input.files.length > 0) {
        for (let i = 0; i < input.files.length; i++) {
            const file = input.files[i];

            const reader = new FileReader();
            const div = document.createElement('div');

            reader.onload = function(e) {
                const img = document.createElement('img');
                img.src = e.target.result;
                img.className = 'file-preview'; // Você pode estilizar isso com CSS
                img.style.maxWidth = '150px'; // Ajuste o tamanho conforme necessário
                div.appendChild(img);

                const fileName = document.createElement('p');
                fileName.className = 'mt-1 mb-3 text-muted small';
                fileName.textContent = file.name;
                fileName.style.whiteSpace = 'nowrap';
                fileName.style.overflow = 'hidden';
                fileName.style.textOverflow = 'ellipsis';
                fileName.style.maxWidth = '150px'; // Ajuste o tamanho conforme necessário
                div.appendChild(fileName);
                preview.appendChild(div);
            }

            reader.readAsDataURL(file);
        }
    }
}

// Coletar dados de causas selecionadas
function getSelectedCauses(itemId) {
    const causasContainer = document.getElementById(`causasContainer${itemId}`);
    const checkboxes = causasContainer.querySelectorAll('input[type="checkbox"]:checked');
    
    const selectedCauses = [];
    checkboxes.forEach(checkbox => {
        selectedCauses.push(checkbox.value);
    });
    
    return selectedCauses;
}

// ---------------------------------------------------------------------------
// Campos que faltam: piscam em vermelho até o operador mexer neles
// ---------------------------------------------------------------------------
(function injetarEstiloCampoFaltando() {
    if (document.getElementById("estilo-campo-faltando")) return;
    const estilo = document.createElement("style");
    estilo.id = "estilo-campo-faltando";
    estilo.textContent = `
        @keyframes piscaCampoFaltando {
            0%, 100% { box-shadow: 0 0 0 .22rem rgba(220, 53, 69, .9); background-color: #f8d7da; }
            50% { box-shadow: 0 0 0 .22rem rgba(220, 53, 69, 0); background-color: transparent; }
        }
        .campo-faltando {
            animation: piscaCampoFaltando 1s ease-in-out infinite;
            border-color: #dc3545 !important;
            border-radius: .375rem;
        }
        @media (prefers-reduced-motion: reduce) {
            .campo-faltando { animation: none; box-shadow: 0 0 0 .22rem rgba(220, 53, 69, .9); background-color: #f8d7da; }
        }
    `;
    document.head.appendChild(estilo);
})();

function limparCamposFaltando() {
    document.querySelectorAll("#inspectionModal .campo-faltando").forEach((el) => el.classList.remove("campo-faltando"));
}

// Um grupo pisca junto e para junto: ao digitar/marcar em qualquer um deles.
function marcarGrupoFaltando(elementos) {
    const lista = (Array.isArray(elementos) ? elementos : [elementos]).filter(Boolean);
    const parar = () => lista.forEach((el) => {
        el.classList.remove("campo-faltando");
        el.removeEventListener("input", parar);
        el.removeEventListener("change", parar);
    });
    lista.forEach((el) => {
        el.classList.add("campo-faltando");
        el.addEventListener("input", parar);
        el.addEventListener("change", parar);
    });
    return lista;
}

function rolarAteCampo(el) {
    if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
}

function destacarCamposFaltando(elementos) {
    rolarAteCampo(marcarGrupoFaltando(elementos)[0]);
}

function falhaValidacao(mensagem, alvos) {
    if (alvos && alvos.length) rolarAteCampo(alvos[0]);
    Toast.fire({ icon: "error", title: mensagem });
    return false;
}

function validarFormulario({ parcial = false } = {}) {
    limparCamposFaltando();

    // 1. Validação de inspetor
    const campoInspetor = document.getElementById('inspetor');
    if (campoInspetor.value === '') {
        destacarCamposFaltando(campoInspetor);
        return falhaValidacao("Por favor, informe o nome do inspetor.");
    }

    const checkboxSerra = document.getElementById('checkbox-inspecao-serra');
    const checkboxUsinagem = document.getElementById('checkbox-inspecao-usinagem');
    const checkboxFuracao = document.getElementById('checkbox-inspecao-furacao');

    if (!checkboxSerra.checked && !checkboxUsinagem.checked && !checkboxFuracao.checked) {
        destacarCamposFaltando(checkboxSerra.closest('.flex-column'));
        return falhaValidacao("Selecione pelo menos um tipo de inspeção (Serra, Usinagem ou Furação).");
    }

    // 2. Validação das seções de medição (apenas para as seções marcadas)
    const sections = [
        { prefix: 'serra', sectionId: 'sectionMedicaoSerra', checkboxId: 'checkbox-inspecao-serra' },
        { prefix: 'usinagem', sectionId: 'sectionMedicaoUsinagem', checkboxId: 'checkbox-inspecao-usinagem' },
        { prefix: 'furacao', sectionId: 'sectionMedicaoFuracao', checkboxId: 'checkbox-inspecao-furacao' }
    ];

    for (const section of sections) {
        const checkbox = document.getElementById(section.checkboxId);
        if (checkbox?.checked) {
            const result = validarSectionMedicao(section.prefix, section.sectionId, { parcial });
            if (!result.valid) {
                return falhaValidacao(result.message, result.alvos);
            }
        }
    }

    // 3. Validação inspeção 100% (pode ficar para depois no salvamento parcial)
    const campoInspecaoTotal = document.getElementById("inspecao_total");
    if (campoInspecaoTotal.value === '' && !parcial) {
        destacarCamposFaltando(campoInspecaoTotal);
        return falhaValidacao("Por favor, informe se será necessário inspeção 100%.");
    }

    // 4. Validação das não conformidades
    const totalNaoConformes = contarNaoConformidades();
    if (totalNaoConformes > 0) {
        const result = validarNaoConformidades(totalNaoConformes);
        if (!result.valid) {
            return falhaValidacao(result.message, result.alvos);
        }
    }

    return true;
}

// Valida uma tabela de medição. Os campos com problema já ficam piscando;
// devolve {valid, message, alvos}.
function validarSectionMedicao(prefix, sectionId, { parcial = false } = {}) {
    const section = document.getElementById(sectionId);
    const medidaInputs = section.querySelectorAll(`input[name^="medida-input-"]`);
    const sectionName = section.querySelector('.fw-bold').textContent;
    const rows = Array.from(section.querySelectorAll('tbody tr'));
    const valorDa = (row, col) => rows[row].querySelector(`input[name="${prefix}_valor${row + 1}_${col}"]`);
    const celulasConformidade = (row) => Array.from(
        rows[row].querySelectorAll(`input[name="${prefix}_conformity${row + 1}"]`)
    ).map((cb) => cb.closest('td'));

    // 1. Cabeçalhos x valores (coluna a coluna)
    for (let col = 0; col < medidaInputs.length; col++) {
        const medidaInput = medidaInputs[col];
        const medidaValue = medidaInput.value.trim();
        const colNumber = col + 1;

        let hasValuesInColumn = false;
        for (let row = 0; row < rows.length; row++) {
            const valueInput = valorDa(row, colNumber);
            if (valueInput && valueInput.value.trim() !== '') {
                hasValuesInColumn = true;
                break;
            }
        }

        if (medidaValue !== '' && !hasValuesInColumn) {
            const alvos = marcarGrupoFaltando(
                rows.map((_, row) => valorDa(row, colNumber)).filter((el) => el && !el.disabled)
            );
            return {
                valid: false,
                alvos,
                message: `Para a medida "${medidaValue}" em ${sectionName}, preencha pelo menos um valor na tabela.`
            };
        }

        if (hasValuesInColumn && medidaValue === '') {
            return {
                valid: false,
                alvos: marcarGrupoFaltando(medidaInput),
                message: `Preencha o cabeçalho da coluna ${colNumber} em ${sectionName} para os valores inseridos.`
            };
        }
    }

    // 2. Linhas: valor x conformidade. Ao salvar (não parcial) toda linha
    // ainda aberta precisa de valor e de Conforme/Não conforme, como na
    // estamparia. Linhas de amostras já salvas vêm travadas e ficam de fora.
    const alvos = [];
    let primeiraLinha = null;
    let mensagem = '';
    for (let row = 0; row < rows.length; row++) {
        const rowInputs = Array.from(rows[row].querySelectorAll(`input[name^="${prefix}_valor"]`));
        const conformidade = Array.from(rows[row].querySelectorAll(`input[name="${prefix}_conformity${row + 1}"]`));
        const travada = conformidade.length > 0 && conformidade.every((cb) => cb.disabled);
        if (travada) continue;

        const rowHasValue = rowInputs.some((input) => input.value.trim() !== '');
        const hasConformity = conformidade.some((cb) => cb.checked);
        if (rowHasValue === hasConformity && (rowHasValue || parcial)) continue;

        const faltaValor = !rowHasValue;
        const faltaConformidade = !hasConformity;
        if (faltaValor) {
            // valores só nas colunas com cabeçalho (ou todas, se nenhuma tiver)
            const colunas = Array.from(medidaInputs)
                .map((input, i) => (input.value.trim() !== '' ? i + 1 : null))
                .filter(Boolean);
            const cols = colunas.length ? colunas : Array.from(medidaInputs, (_, i) => i + 1);
            alvos.push(...marcarGrupoFaltando(cols.map((col) => valorDa(row, col)).filter(Boolean)));
        }
        if (faltaConformidade) {
            alvos.push(...marcarGrupoFaltando(celulasConformidade(row)));
        }
        if (primeiraLinha === null) {
            primeiraLinha = row + 1;
            mensagem = faltaValor && faltaConformidade
                ? `Em ${sectionName}, preencha os valores e marque "Conforme" ou "Não Conforme" nas linhas em vermelho.`
                : faltaConformidade
                ? `Na linha ${row + 1} da seção ${sectionName}, marque "Conforme" ou "Não Conforme".`
                : `Na linha ${row + 1} da seção ${sectionName}, preencha pelo menos um valor para marcar a conformidade.`;
        }
    }
    if (primeiraLinha !== null) {
        // sem nenhum cabeçalho, pede também o nome da medida
        if (!Array.from(medidaInputs).some((input) => input.value.trim() !== '')) {
            alvos.unshift(...marcarGrupoFaltando(medidaInputs[0]));
        }
        return { valid: false, alvos, message: mensagem };
    }

    return { valid: true };
}

function contarNaoConformidades() {
    let count = 0;
    document.querySelectorAll('input[value="nonConforming"]:checked:not(:disabled)').forEach(checkbox => {
        count++;
    });
    return count;
}

function validarNaoConformidades(totalNaoConformes) {
    const nonConformityItems = document.querySelectorAll('.non-conformity-item');
    let hasValidItem = false;
    let totalQuantidadeAfetada = 0;

    for (let i = 0; i < nonConformityItems.length; i++) {
        const item = nonConformityItems[i];
        const id = i + 1;
        
        // Verifica se o item está preenchido
        const causas = item.querySelectorAll(`input[name="causas${id}"]:checked`).length;
        const quantidade = parseInt(item.querySelector(`#quantidadeAfetada${id}`).value) || 0;
        const destino = item.querySelector(`#destino${id}`).value;
        
        if (causas > 0 || quantidade > 0 || destino !== '') {
            // Validação dos campos obrigatórios
            if (causas === 0) {
                return {
                    valid: false,
                    alvos: marcarGrupoFaltando(item.querySelector(`input[name="causas${id}"]`)?.closest('.causes-container, [id^="causasContainer"]') || item),
                    message: `Selecione pelo menos uma causa para o item de não conformidade ${id}`
                };
            }
            
            if (quantidade <= 0) {
                return {
                    valid: false,
                    alvos: marcarGrupoFaltando(item.querySelector(`#quantidadeAfetada${id}`)),
                    message: `Informe a quantidade afetada (maior que zero) para o item de não conformidade ${id}`
                };
            }
            
            if (destino === '') {
                return {
                    valid: false,
                    alvos: marcarGrupoFaltando(item.querySelector(`#destino${id}`)),
                    message: `Selecione o destino para o item de não conformidade ${id}`
                };
            }
            
            totalQuantidadeAfetada += quantidade;
            hasValidItem = true;
        }
    }

    if (!hasValidItem && totalNaoConformes > 0) {
        const primeiro = nonConformityItems[0];
        return {
            valid: false,
            alvos: primeiro
                ? marcarGrupoFaltando([primeiro.querySelector('#quantidadeAfetada1'), primeiro.querySelector('#destino1')])
                : [],
            message: 'Para as não conformidades identificadas, preencha pelo menos um item completo (causa, quantidade e destino)'
        };
    }

    if (hasValidItem && totalQuantidadeAfetada !== totalNaoConformes) {
        return {
            valid: false,
            alvos: marcarGrupoFaltando(Array.from(document.querySelectorAll('.non-conformity-item input[id^="quantidadeAfetada"]'))),
            message: `A soma das quantidades afetadas (${totalQuantidadeAfetada}) deve ser igual ao total de não conformidades identificadas (${totalNaoConformes})`
        };
    }

    return { valid: true };
}

document.getElementById('inspectionModal').addEventListener('hide.bs.modal', function (event) {
    // Remover o foco do elemento ativo
    if (document.activeElement) {
        document.activeElement.blur();
    }
});

// faz a validacao
document.getElementById('inspectionForm').addEventListener('submit', function(e) {
    e.preventDefault();
    
    // Coletar dados de todas as não conformidades
    const nonConformityData = [];
    const items = document.querySelectorAll('[id^="nonConformityItem"]');
    
    items.forEach(item => {
        const itemId = item.id.replace('nonConformityItem', '');
        const causes = getSelectedCauses(itemId);
        const quantity = document.getElementById(`quantidadeAfetada${itemId}`).value;
        const description = document.getElementById(`descricaoNaoConformidade${itemId}`).value;
        
        nonConformityData.push({
            causes: causes,
            quantity: quantity,
            description: description
        });
    });

});
