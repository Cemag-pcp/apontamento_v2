from django.shortcuts import render
from django.http import JsonResponse
from django.core.paginator import Paginator
from django.db.models import Q, Prefetch
from django.db import transaction
from django.views.decorators.http import require_POST, require_GET
from django.contrib.auth.decorators import login_required

from apontamento_serra.models import (
    MedidasProcessoSerraUsinagem,
    DetalheMedidaSerraUsinagem,
    InfoAdicionaisSerraUsinagem,
)
from apontamento_usinagem.models import PecasOrdem as PecasOrdemUsinagem
from django.db.models import (
    Q,
    Prefetch,
    Max,
    Sum,
    F,
    FloatField,
    ExpressionWrapper,
    Value,
    CharField,
    Count,
    When,
    Case,
)
from django.db.models.functions import (
    Concat,
    Cast,
    TruncMonth,
    ExtractYear,
    ExtractMonth,
    Coalesce,
)
from ..models import (
    Inspecao,
    DadosExecucaoInspecao,
    Reinspecao,
    Causas,
    CausasNaoConformidade,
    ArquivoCausa,
)
from ..aprovacao import (
    DESTINO_APROVACAO,
    aprovacao_da_nc,
    criar_pedido_serra_usinagem,
    pode_aprovar,
    rotulo_destino,
)
from core.models import Profile, Maquina

from collections import defaultdict
import json
from datetime import timedelta, datetime, timezone


def amostras_exigidas(qtd_produzida):
    """Amostras por tipo de processo para finalizar: 3, ou a produção inteira se for menor."""
    return max(min(qtd_produzida or 0, 3), 0)


def qtd_referencia_inspecao(peca_ordem, qtd_informada=None):
    """Quantidade que a inspeção considera: a produzida ou, com a ordem ainda em
    produção (inspeção aberta no início, nada apontado), a informada pelo
    inspetor ou, na falta dela, a planejada."""
    return peca_ordem.qtd_boa or qtd_informada or peca_ordem.qtd_planejada or 0


def ordem_em_producao(peca_ordem):
    """Inspeção aberta no início da ordem: operador ainda produzindo, nada apontado."""
    return not peca_ordem.qtd_boa and peca_ordem.ordem.status_atual != "finalizada"


def maquina_da_inspecao(inspecao, peca_ordem=None):
    """Máquina do processo inspecionado: a guardada na inspeção ou, nas antigas,
    a atual da ordem."""
    if inspecao.maquina_id:
        return inspecao.maquina
    peca_ordem = peca_ordem or inspecao.pecas_ordem_serra or inspecao.pecas_ordem_usinagem
    return peca_ordem.ordem.maquina if peca_ordem else None


def inspecao_em_producao(inspecao, peca_ordem):
    """Ordem em produção e ainda no processo desta inspeção (na usinagem a ordem
    segue para outro processo e a inspeção do anterior deixa de estar em produção)."""
    if not ordem_em_producao(peca_ordem):
        return False
    if inspecao.maquina_id and peca_ordem.ordem.maquina_id != inspecao.maquina_id:
        return False
    return True


def dados_inspecao_operador_serra_usinagem(inspecao):
    """Dados para o operador abrir a inspeção no apontamento (serra/usinagem).

    'pendente' = ainda não finalizada (sem execução ou execução não finalizada).
    """
    pecas_ordem = inspecao.pecas_ordem_serra or inspecao.pecas_ordem_usinagem
    if pecas_ordem is None:
        return None

    ultima_execucao = (
        DadosExecucaoInspecao.objects.filter(inspecao=inspecao)
        .order_by("-num_execucao")
        .first()
    )
    info_adicionais = (
        getattr(ultima_execucao, "info_adicionais", None) if ultima_execucao else None
    )
    ordem = pecas_ordem.ordem

    return {
        "id": inspecao.id,
        "pendente": not (info_adicionais and info_adicionais.inspecao_finalizada),
        "ordem_id": ordem.id,
        "ordem_numero": ordem.ordem,
        "peca": f"{pecas_ordem.peca.codigo} - {pecas_ordem.peca.descricao}",
        "maquina": getattr(maquina_da_inspecao(inspecao, pecas_ordem), "nome", None) or "N/A",
        "qtd": qtd_referencia_inspecao(
            pecas_ordem, info_adicionais.qtd_inspecionar if info_adicionais else None
        ),
        "em_producao": inspecao_em_producao(inspecao, pecas_ordem),
        "tipo_inspecao": tipo_inspecao_operador(inspecao),
    }


def tipo_inspecao_operador(inspecao):
    """Processo da inspeção (badge do card e único tipo marcado, travado, no
    modal): serra -> "serra"; usinagem em furadeira -> "furacao"; demais
    máquinas da usinagem -> "usinagem"."""
    if inspecao.pecas_ordem_serra_id:
        return "serra"
    maquina = maquina_da_inspecao(inspecao) if inspecao.pecas_ordem_usinagem_id else None
    nome_maquina = (maquina.nome if maquina else "") or ""
    if nome_maquina.strip().lower().startswith(("furadeira", "furar")):
        return "furacao"
    return "usinagem"


def inspecoes_pendentes_operador(inspecoes):
    """Inspeções da ordem recém-finalizada que o operador ainda precisa fazer:
    só as não finalizadas (o inspetor pode já ter concluído durante a produção)
    e de lotes com peça boa apontada."""
    pendentes = []
    for inspecao in inspecoes:
        if inspecao is None:
            continue
        pecas_ordem = inspecao.pecas_ordem_serra or inspecao.pecas_ordem_usinagem
        if not pecas_ordem or not (pecas_ordem.qtd_boa or 0) > 0:
            continue
        dados = dados_inspecao_operador_serra_usinagem(inspecao)
        if dados and dados["pendente"]:
            pendentes.append(dados)
    return pendentes


def contexto_inspecao_operador(request, setor):
    """Contexto do modal de inspeção no apontamento (setor: 'serra' ou 'usinagem').

    O inspetor é o próprio usuário logado. O envio procura o inspetor por id do
    Profile (Profile.objects.get(id=...)), então aqui vai o id do Profile.
    """
    profile = (
        Profile.objects.filter(user=request.user).first()
        if request.user.is_authenticated
        else None
    )
    inspetores = []
    if not profile:
        inspetores = [
            {"nome_usuario": p.user.username, "id": p.id}
            for p in Profile.objects.filter(
                tipo_acesso="inspetor",
                permissoes__nome="controle-de-qualidade/serra-usinagem",
            ).select_related("user")
        ]
    return {
        "modo_operador": True,
        "setor_operador": setor,
        "inspetor_logado": (
            {"nome_usuario": request.user.username, "id": profile.id} if profile else None
        ),
        "inspetores": inspetores,
    }


@login_required
@require_GET
def api_inspecao_operador_serra_usinagem(request, inspecao_id):
    """Usada pelo apontamento para reabrir a inspeção obrigatória após recarregar a página."""
    inspecao = (
        Inspecao.objects.select_related(
            "pecas_ordem_serra__ordem__maquina",
            "maquina",
            "pecas_ordem_serra__peca",
            "pecas_ordem_usinagem__ordem__maquina",
            "pecas_ordem_usinagem__peca",
        )
        .filter(id=inspecao_id)
        .first()
    )
    dados = dados_inspecao_operador_serra_usinagem(inspecao) if inspecao else None
    if not dados:
        return JsonResponse({"pendente": False, "motivo": "nao_encontrada"})
    return JsonResponse(dados)


def inspecao_serra_usinagem(request):

    maquinas = Maquina.objects.filter(
        Q(setor__nome="serra") | Q(setor__nome="usinagem"), tipo="maquina"
    )

    motivos = Causas.objects.filter(setor="serra-usinagem")
    inspetores = Profile.objects.filter(
        tipo_acesso="inspetor", permissoes__nome="controle-de-qualidade/serra-usinagem"
    )

    inspetores = [
        {"nome_usuario": inspetor.user.username, "id": inspetor.user.id}
        for inspetor in inspetores
    ]

    maquinas = [
        {"nome": maquina.nome}
        for maquina in maquinas
    ]

    user_profile = Profile.objects.filter(user=request.user).first() if request.user.is_authenticated else None
    if (
        user_profile
        and user_profile.tipo_acesso == "inspetor"
        and user_profile.permissoes.filter(nome="controle-de-qualidade/serra-usinagem").exists()
    ):
        inspetor_logado = {"nome_usuario": request.user.username, "id": request.user.id}
    else:
        inspetor_logado = None

    context = {
        "maquinas": maquinas,
        "motivos": motivos,
        "inspetores": inspetores,
        "inspetor_logado": inspetor_logado,
        "aprovacao_tela": "serra-usinagem",
        "pode_aprovar": pode_aprovar(request.user, "serra-usinagem"),
    }

    return render(request, "inspecao_serra_usinagem.html", context=context)


@require_GET
def get_itens_inspecao_serra_usinagem(request):
    try:
        # Parâmetros de paginação
        pagina = int(request.GET.get("pagina", 1))
        itens_por_pagina = int(request.GET.get("itens_por_pagina", 10))

        # Filtros
        maquinas_param = request.GET.get("maquinas", "")
        data_inicio = request.GET.get("data_inicio", "")
        data_fim = request.GET.get("data_fim", "")
        pesquisar_param = request.GET.get("pesquisar", "").strip()
        status_param = request.GET.get("status", "")  # Novo filtro por status

        # Construção da query base
        query = Q(
            Q(pecas_ordem_serra__isnull=False) | Q(pecas_ordem_usinagem__isnull=False)
        )

        query &= (
            Q(dadosexecucaoinspecao__isnull=True) |  # Não iniciadas
            Q(dadosexecucaoinspecao__num_execucao=0)  # Primeira execução (num_execucao = 0)
        )

        # Filtro por status0
        if status_param:
            if status_param == "Não iniciado":
                query &= Q(dadosexecucaoinspecao__isnull=True)
            elif status_param == "Em andamento":
                query &= Q(dadosexecucaoinspecao__isnull=False) & Q(
                    dadosexecucaoinspecao__info_adicionais__inspecao_finalizada=False
                )

            # Removido o caso "finalizado" para não retornar inspeções finalizadas
        else:
            # Filtro padrão: não finalizadas
            query &= Q(dadosexecucaoinspecao__isnull=True) | Q(
                dadosexecucaoinspecao__info_adicionais__inspecao_finalizada=False
            )
        
        total_sem_filtros = Inspecao.objects.filter(query).count()

        # Outros filtros (mantidos da versão anterior)
        if maquinas_param:
            maquinas_list = [m.strip() for m in maquinas_param.split(",") if m.strip()]
            if maquinas_list:
                query_maquinas = Q()
                for maquina in maquinas_list:
                    query_maquinas |= Q(
                        pecas_ordem_serra__ordem__maquina__nome__icontains=maquina
                    )
                    query_maquinas |= Q(
                        pecas_ordem_usinagem__ordem__maquina__nome__icontains=maquina
                    )
                    query_maquinas |= Q(maquina__nome__icontains=maquina)
                query &= query_maquinas

        if not data_fim:
            data_fim = data_inicio

        # Aplica filtro de intervalo na query (usar __date para considerar o dia inteiro)
        if data_inicio and data_fim:
            query &= Q(
                data_inspecao__date__gte=data_inicio, data_inspecao__date__lte=data_fim
            )
        elif data_inicio:
            query &= Q(data_inspecao__date__gte=data_inicio)
        elif data_fim:
            query &= Q(data_inspecao__date__lte=data_fim)

        if pesquisar_param:
            query_pesquisa = Q()
            if pesquisar_param.isdigit():
                query_pesquisa |= Q(id=int(pesquisar_param))
            query_pesquisa |= Q(
                pecas_ordem_serra__peca__codigo__icontains=pesquisar_param
            )
            query_pesquisa |= Q(
                pecas_ordem_serra__peca__descricao__icontains=pesquisar_param
            )
            query_pesquisa |= Q(
                pecas_ordem_usinagem__peca__codigo__icontains=pesquisar_param
            )
            query_pesquisa |= Q(
                pecas_ordem_usinagem__peca__descricao__icontains=pesquisar_param
            )
            query_pesquisa |= Q(
                pecas_ordem_usinagem__operador__nome__icontains=pesquisar_param
            )
            query_pesquisa |= Q(
                pecas_ordem_usinagem__operador__matricula__icontains=pesquisar_param
            )
            query &= query_pesquisa

        # Aplica a query e ordenação
        inspecoes = (
            Inspecao.objects.filter(query)
            .distinct()
            .select_related(
                "pecas_ordem_serra__ordem__maquina",
                "maquina",
                "pecas_ordem_serra__peca",
                "pecas_ordem_serra__ordem__operador_final",
                "pecas_ordem_usinagem__ordem__maquina",
                "pecas_ordem_usinagem__peca",
                "pecas_ordem_usinagem__operador",
            )
            .prefetch_related("dadosexecucaoinspecao_set__info_adicionais")
            .order_by("-data_inspecao")
        )

        # Paginação
        paginator = Paginator(inspecoes, itens_por_pagina)
        page_obj = paginator.get_page(pagina)

        # Amostras já medidas por execução/tipo de processo (uma query para a página toda)
        ultimas_execucoes = {}
        for inspecao in page_obj:
            execucoes = list(inspecao.dadosexecucaoinspecao_set.all())
            if execucoes:
                ultimas_execucoes[inspecao.id] = max(execucoes, key=lambda e: e.num_execucao)

        amostras_por_execucao = defaultdict(dict)
        for row in (
            DetalheMedidaSerraUsinagem.objects.filter(
                medida_processo__execucao__in=list(ultimas_execucoes.values())
            )
            .values("medida_processo__execucao_id", "medida_processo__tipo_processo")
            .annotate(qtd=Count("amostra", distinct=True))
        ):
            amostras_por_execucao[row["medida_processo__execucao_id"]][
                row["medida_processo__tipo_processo"]
            ] = row["qtd"]

        # Construção dos resultados
        result = []
        for inspecao in page_obj:
            ordem_peca = inspecao.pecas_ordem_serra or inspecao.pecas_ordem_usinagem
            if not ordem_peca:
                continue

            maquina_nome = getattr(maquina_da_inspecao(inspecao, ordem_peca), "nome", None) or "N/A"
            peca_info = f"{ordem_peca.peca.codigo} - {ordem_peca.peca.descricao}"

            data_ajustada = inspecao.data_inspecao - timedelta(hours=3)

            matricula_nome_operador = ""
            operador = getattr(ordem_peca, "operador", None) or getattr(
                ordem_peca.ordem, "operador_final", None
            )
            if operador:
                matricula_nome_operador = f"{operador.matricula} - {operador.nome}"

            ultima_execucao = ultimas_execucoes.get(inspecao.id)
            info_adicionais = (
                getattr(ultima_execucao, "info_adicionais", None) if ultima_execucao else None
            )
            qtd_inspecionar = info_adicionais.qtd_inspecionar if info_adicionais else None

            # Determina status
            # "inspecao_completa" = inspeção 100% marcada pelo inspetor (não indica fim da inspeção)
            status_info = {
                "status": "Não iniciado",
                "inspecao_completa": False,
                "inspecao_finalizada": False,
                "amostras_feitas": 0,
                "amostras_exigidas": amostras_exigidas(
                    qtd_referencia_inspecao(ordem_peca, qtd_inspecionar)
                ),
            }

            if ultima_execucao:
                status_info["inspecao_completa"] = (
                    info_adicionais.inspecao_completa if info_adicionais else False
                )
                status_info["inspecao_finalizada"] = (
                    info_adicionais.inspecao_finalizada if info_adicionais else False
                )

                # O tipo de processo com menos amostras é o que segura a finalização
                contagens = amostras_por_execucao.get(ultima_execucao.id, {})
                status_info["amostras_feitas"] = min(contagens.values()) if contagens else 0

                if status_info["inspecao_finalizada"]:
                    status_info["status"] = "Finalizada"
                else:
                    status_info["status"] = "Em andamento"

            result.append(
                {
                    "id": inspecao.id,
                    "data": data_ajustada.strftime("%d/%m/%Y %H:%M:%S"),
                    "peca": peca_info,
                    "maquina": maquina_nome,
                    "qtd_apontada": ordem_peca.qtd_boa,
                    "qtd_planejada": ordem_peca.qtd_planejada,
                    "qtd_inspecionar": qtd_inspecionar,
                    # inspeção aberta no início da ordem: operador ainda produzindo
                    "em_producao": inspecao_em_producao(inspecao, ordem_peca),
                    # usinagem: a ordem já seguiu para outro processo (este não aponta
                    # produção, só passa a quantidade adiante)
                    "processo_anterior": bool(
                        inspecao.pecas_ordem_usinagem_id
                        and inspecao.maquina_id
                        and not ordem_peca.qtd_boa
                        and ordem_peca.ordem.maquina_id != inspecao.maquina_id
                    ),
                    "status_ordem": ordem_peca.ordem.status_atual,
                    "operador": matricula_nome_operador,
                    "tipo_inspecao": tipo_inspecao_operador(inspecao),
                    **status_info,
                }
            )

        return JsonResponse(
            {
                "dados": result,
                "paginacao": {
                    "pagina_atual": page_obj.number,
                    "total_paginas": paginator.num_pages,
                    "total_filtrado": paginator.count,
                    "itens_por_pagina": itens_por_pagina,
                },
                "total_inspecoes_sem_filtros": total_sem_filtros,
            },
            safe=False,
        )

    except Exception as e:
        return JsonResponse({"error": str(e), "error_type": type(e).__name__}, status=500)


@require_GET
def get_execucao_inspecao_serra_usinagem(request):
    id_inspecao = request.GET.get("id_inspecao")
    if not id_inspecao:
        return JsonResponse({"error": "id_inspecao não informado"}, status=400)

    try:
        execucoes = DadosExecucaoInspecao.objects.filter(
            inspecao_id=id_inspecao
        ).order_by("-num_execucao")
        if not execucoes.exists():
            return JsonResponse({"existe": False, "dados": []})

        ultima_execucao = execucoes.first()
        info_adicionais = getattr(ultima_execucao, "info_adicionais", None)

        medidas = MedidasProcessoSerraUsinagem.objects.filter(execucao=ultima_execucao)

        dados_organizados = {
            "inspecao_completa": (
                info_adicionais.inspecao_completa if info_adicionais else False
            ),
            "tipos_processo": {},
        }

        for medida in medidas:
            tipo = medida.tipo_processo
            detalhes = DetalheMedidaSerraUsinagem.objects.filter(
                medida_processo=medida
            ).order_by("amostra", "id")

            # Organiza por amostra e coleta cabeçalhos mantendo a ordem e repetições
            amostras = {}
            cabecalhos_por_amostra = {}  # Para armazenar cabeçalhos por amostra
            cabecalhos_unicos = set()  # Para armazenar todos os cabeçalhos únicos

            for detalhe in detalhes:
                amostra = detalhe.amostra

                if amostra not in amostras:
                    amostras[amostra] = {"conforme": True, "medidas": []}
                    cabecalhos_por_amostra[amostra] = (
                        []
                    )  # Inicializa lista de cabeçalhos para esta amostra

                # Adiciona o cabeçalho na ordem em que aparece
                cabecalhos_por_amostra[amostra].append(detalhe.cabecalho)
                cabecalhos_unicos.add(detalhe.cabecalho)

                amostras[amostra]["medidas"].append(
                    {
                        "nome": detalhe.cabecalho,
                        "valor": detalhe.valor,
                        "conforme": detalhe.conforme,
                    }
                )

                if not detalhe.conforme:
                    amostras[amostra]["conforme"] = False

            # Verifica se todas as amostras têm a mesma sequência de cabeçalhos
            sequencia_cabecalhos = None
            cabecalhos_consistentes = True

            for amostra, cabecalhos in cabecalhos_por_amostra.items():
                if sequencia_cabecalhos is None:
                    sequencia_cabecalhos = cabecalhos
                elif cabecalhos != sequencia_cabecalhos:
                    cabecalhos_consistentes = False
                    break

            # Se todas as amostras têm a mesma sequência, usa essa sequência
            if cabecalhos_consistentes and sequencia_cabecalhos:
                cabecalhos_finais = sequencia_cabecalhos
            else:
                # Caso contrário, usa os cabeçalhos únicos em ordem alfabética (ou outra lógica)
                cabecalhos_finais = sorted(cabecalhos_unicos)

            dados_organizados["tipos_processo"][tipo] = {
                "cabecalhos": cabecalhos_finais,  # Agora é uma lista ordenada, não um set
                "amostras": amostras,
            }

        return JsonResponse(
            {
                "existe": True,
                "dados": dados_organizados,
                "num_execucao": ultima_execucao.num_execucao,
            }
        )

    except Exception as e:
        return JsonResponse({"error": str(e)}, status=500)


def get_itens_reinspecao_serra_usinagem(request):
    maquinas = request.GET.get("maquinas")  # Ex: "Serra1,Usinagem2"
    data_inicio = request.GET.get("data_inicio")  # Ex: "2025-07-30"
    data_fim = request.GET.get("data_fim")  # Ex: "2025-07-30"
    pesquisar = request.GET.get("pesquisar")  # Ex: "peça 123"
    pagina = request.GET.get("pagina", 1)

    # Buscar reinspeções pendentes (não reinspecionadas) para serra ou usinagem
    reinspecoes = Reinspecao.objects.filter(
        Q(inspecao__pecas_ordem_serra__isnull=False) | Q(inspecao__pecas_ordem_usinagem__isnull=False),
        reinspecionado=False,
        inspecao__dadosexecucaoinspecao__info_adicionais__inspecao_finalizada=True,
    )

    # Filtro por máquinas
    if maquinas:
        maquinas_lista = maquinas.split(",")
        reinspecoes = reinspecoes.filter(
            Q(inspecao__pecas_ordem_serra__ordem__maquina__nome__in=maquinas_lista)
            | Q(inspecao__pecas_ordem_usinagem__ordem__maquina__nome__in=maquinas_lista)
            | Q(inspecao__maquina__nome__in=maquinas_lista)
        )

    # Filtro por data (usa intervalo quando fornecido; considera o dia inteiro com lookup __date)
    if data_inicio and not data_fim:
        data_fim = data_inicio

    if data_inicio and data_fim:
        reinspecoes = reinspecoes.filter(
            data_reinspecao__date__gte=data_inicio, data_reinspecao__date__lte=data_fim
        )
    elif data_inicio:
        reinspecoes = reinspecoes.filter(data_reinspecao__date__gte=data_inicio)
    elif data_fim:
        reinspecoes = reinspecoes.filter(data_reinspecao__date__lte=data_fim)

    # Filtro por pesquisa (nome ou código da peça)
    if pesquisar:
        reinspecoes = reinspecoes.filter(
            Q(inspecao__pecas_ordem_serra__peca__descricao__icontains=pesquisar)
            | Q(inspecao__pecas_ordem_serra__peca__codigo__icontains=pesquisar)
            | Q(inspecao__pecas_ordem_usinagem__peca__descricao__icontains=pesquisar)
            | Q(inspecao__pecas_ordem_usinagem__peca__codigo__icontains=pesquisar)
        )

    # Prefetch relacionamentos necessários
    reinspecoes = (
        reinspecoes.select_related(
            "inspecao__pecas_ordem_serra__peca",
            "inspecao__pecas_ordem_serra__ordem__maquina",
            "inspecao__maquina",
            "inspecao__pecas_ordem_serra__ordem__operador_final",
            "inspecao__pecas_ordem_usinagem__peca",
            "inspecao__pecas_ordem_usinagem__ordem__maquina",
            "inspecao__pecas_ordem_usinagem__ordem__operador_final",
        )
        .prefetch_related(
            Prefetch(
                "inspecao__dadosexecucaoinspecao_set",
                queryset=DadosExecucaoInspecao.objects.select_related("inspetor__user"),
                to_attr="execucoes",
            )
        )
        .order_by("-data_reinspecao")
    )

    # Paginação
    pagina = int(request.GET.get("pagina", 1))
    por_pagina = int(request.GET.get("por_pagina", 10))
    paginador = Paginator(reinspecoes, por_pagina)
    pagina_obj = paginador.get_page(pagina)

    dados = []

    for reinspecao in pagina_obj:
        inspecao = reinspecao.inspecao

        data_ajustada = reinspecao.data_reinspecao - timedelta(hours=3)
        # Prioriza serra ou usinagem
        ordem_peca = inspecao.pecas_ordem_serra or inspecao.pecas_ordem_usinagem
        if not ordem_peca:
            continue

        peca_info = f"{ordem_peca.peca.codigo or ''} - {ordem_peca.peca.descricao or ''}"
        maquina_nome = getattr(maquina_da_inspecao(inspecao, ordem_peca), "nome", None) or "N/A"
        operador_user = (
            ordem_peca.ordem.operador_final if ordem_peca.ordem.operador_final else None
        )
        matricula_nome_operador = (
            f"{operador_user.matricula} - {operador_user.nome}"
            if operador_user
            else "Sem operador"
        )

        # Pega a última execução de inspeção (para mostrar dados da inspeção original)
        ultima_execucao = inspecao.execucoes[-1] if inspecao.execucoes else None

        item = {
            "id": inspecao.id,
            "tipo_inspecao": tipo_inspecao_operador(inspecao),
            "num_execucao": ultima_execucao.num_execucao,
            "id_inspecao": inspecao.id,
            "data": data_ajustada.strftime(
                "%d/%m/%Y %H:%M:%S"
            ),
            "peca": peca_info,
            "maquina": maquina_nome,
            "qtd_apontada": ordem_peca.qtd_boa,
            "operador": matricula_nome_operador,
            "status": "Pendente de reinspeção",
            "motivo_reinspecao": (
                reinspecao.motivo
                if hasattr(reinspecao, "motivo")
                else "Não especificado"
            ),
            "inspetor": (
                ultima_execucao.inspetor.user.username
                if ultima_execucao and ultima_execucao.inspetor
                else "N/A"
            ),
            "data_inspecao": (
                ultima_execucao.data_execucao.strftime("%d/%m/%Y %H:%M:%S")
                if ultima_execucao
                else "N/A"
            ),
            "conformidade": (
                ultima_execucao.conformidade if ultima_execucao else 0
            ),
            "nao_conformidade": (
                ultima_execucao.nao_conformidade if ultima_execucao else 0
            ),
        }
        dados.append(item)

    return JsonResponse(
        {
            "dados": dados,
            "total": paginador.count,
            "total_filtrado": paginador.count,
            "pagina_atual": pagina_obj.number,
            "total_paginas": paginador.num_pages,
        },
        status=200,
    )


def get_itens_inspecionados_serra_usinagem(request):
    maquinas = request.GET.get("maquinas")  # Ex: "Serra1,Usinagem2"
    data_inicio = request.GET.get("data_inicio")  # Ex: "2025-07-30"
    data_fim = request.GET.get("data_fim")  # Ex: "2025-07-30"
    pesquisar = request.GET.get("pesquisar")  # Ex: "peça 123"
    pagina = request.GET.get("pagina", 1)

    # Exclui quem ainda esta pendente de reinspecao, pra nao aparecer nas duas abas ao mesmo tempo.
    reinspecoes_pendentes_ids = Reinspecao.objects.filter(reinspecionado=False).values_list(
        "inspecao", flat=True
    )

    # Buscar apenas inspeções que possuem execução com num_execucao=0
    inspecoes = Inspecao.objects.filter(
        Q(pecas_ordem_serra__isnull=False) | Q(pecas_ordem_usinagem__isnull=False),
        dadosexecucaoinspecao__isnull=False,  # Filtra apenas inspeções com execução
        dadosexecucaoinspecao__num_execucao=0  # Filtra apenas a primeira execução
    ).exclude(id__in=reinspecoes_pendentes_ids).distinct()

    status_conformidade_filtrados = (
        request.GET.get("status-conformidade", "").split(",")
        if request.GET.get("status-conformidade")
        else []
    )

    if maquinas:
        maquinas_lista = maquinas.split(",")
        inspecoes = inspecoes.filter(
            Q(pecas_ordem_serra__ordem__maquina__nome__in=maquinas_lista)
            | Q(pecas_ordem_usinagem__ordem__maquina__nome__in=maquinas_lista)
            | Q(maquina__nome__in=maquinas_lista)
        )
    
        # Filtro de status de conformidade
    if status_conformidade_filtrados:
        # Verifica os casos possíveis de combinação de filtros
        if set(status_conformidade_filtrados) == {"conforme", "nao_conforme"}:
            pass
        elif "conforme" in status_conformidade_filtrados:
            # Apenas itens conformes (nao_conformidades = 0) E num_execucao=0
            inspecoes = inspecoes.filter(
                dadosexecucaoinspecao__nao_conformidade=0,
                dadosexecucaoinspecao__num_execucao=0,
            )
        elif "nao_conforme" in status_conformidade_filtrados:
            # Apenas itens não conformes (nao_conformidades > 0) E num_execucao=0
            inspecoes = inspecoes.filter(
                dadosexecucaoinspecao__nao_conformidade__gt=0,
                dadosexecucaoinspecao__num_execucao=0,
            )

    # Filtro "Reinspecionadas": so as que passaram pela reinspecao de fato -
    # concluida e com execucao de reinspecao (num_execucao > 0). Fica de fora a
    # reinspecao fechada automaticamente quando a peca vai pra sucata.
    if request.GET.get("reinspecionadas") == "1":
        inspecoes = inspecoes.filter(
            id__in=Reinspecao.objects.filter(reinspecionado=True).values("inspecao")
        ).filter(
            id__in=DadosExecucaoInspecao.objects.filter(num_execucao__gt=0).values("inspecao")
        )

    if data_inicio and not data_fim:
        data_fim = data_inicio

    # Usa o queryset correto e filtra pelo dia inteiro com __date
    inspecoes = inspecoes.annotate(
        ultima_data_execucao=Max("dadosexecucaoinspecao__data_execucao")
    )

    if data_inicio and data_fim:
        inspecoes = inspecoes.filter(
            ultima_data_execucao__date__gte=data_inicio,
            ultima_data_execucao__date__lte=data_fim,
        ).order_by("-ultima_data_execucao")
    elif data_inicio:
        inspecoes = inspecoes.filter(
            ultima_data_execucao__date__gte=data_inicio
        ).order_by("-ultima_data_execucao")
    elif data_fim:
        inspecoes = inspecoes.filter(
            ultima_data_execucao__date__lte=data_fim
        ).order_by("-ultima_data_execucao")

    # Filtro por pesquisa (nome ou código da peça)
    if pesquisar:
        inspecoes = inspecoes.filter(
            Q(pecas_ordem_serra__peca__descricao__icontains=pesquisar)
            | Q(pecas_ordem_serra__peca__codigo__icontains=pesquisar)
            | Q(pecas_ordem_usinagem__peca__descricao__icontains=pesquisar)
            | Q(pecas_ordem_usinagem__peca__codigo__icontains=pesquisar)
        )

    # Prefetch para buscar apenas execuções com num_execucao=0
    inspecoes = inspecoes.prefetch_related(
        Prefetch(
            "dadosexecucaoinspecao_set",
            queryset=DadosExecucaoInspecao.objects.filter(num_execucao=0).select_related(
                "inspetor__user",
                "info_adicionais",
            ),
            to_attr="execucoes",
        ),
        "pecas_ordem_serra__peca",
        "pecas_ordem_serra__ordem__maquina",
        "maquina",
        "pecas_ordem_serra__ordem__operador_final",
        "pecas_ordem_usinagem__peca",
        "pecas_ordem_usinagem__ordem__maquina",
        "pecas_ordem_usinagem__ordem__operador_final",
    ).order_by("-id")

    # Paginação
    pagina = int(request.GET.get("pagina", 1))
    por_pagina = int(request.GET.get("por_pagina", 10))
    paginador = Paginator(inspecoes, por_pagina)
    pagina_obj = paginador.get_page(pagina)

    dados = []

    for inspecao in pagina_obj:
        # Prioriza serra ou usinagem
        ordem_peca = inspecao.pecas_ordem_serra or inspecao.pecas_ordem_usinagem
        if not ordem_peca:
            continue

        peca_info = f"{ordem_peca.peca.codigo or ''} - {ordem_peca.peca.descricao or ''}"
        maquina_nome = getattr(maquina_da_inspecao(inspecao, ordem_peca), "nome", None) or "N/A"
        operador_user = (
            ordem_peca.ordem.operador_final if ordem_peca.ordem.operador_final else None
        )
        matricula_nome_operador = (
            f"{operador_user.matricula} - {operador_user.nome}"
            if operador_user
            else "Sem operador"
        )


        # Agora só temos inspeções com execução num_execucao=0
        for execucao in inspecao.execucoes:
            data_ajustada = execucao.data_execucao - timedelta(hours=3)
            info_adicionais = getattr(execucao, "info_adicionais", None)
            possui_nao_conformidade = execucao.nao_conformidade > 0 or execucao.num_execucao > 0

            item = {
                "id": inspecao.id,
                "tipo_inspecao": tipo_inspecao_operador(inspecao),
                "data": data_ajustada.strftime("%d/%m/%Y %H:%M:%S"),
                "peca": peca_info,
                "maquina": maquina_nome,
                "qtd_apontada": ordem_peca.qtd_boa,
                "qtd_inspecionada": execucao.conformidade + execucao.nao_conformidade,
                "operador": matricula_nome_operador,
                "status": "Concluído",
                "inspetor": (
                    f"{execucao.inspetor.user.username}" if execucao.inspetor else "N/A"
                ),
                "conformidade": execucao.conformidade,
                "nao_conformidade": execucao.nao_conformidade,
                "observacao": execucao.observacao or "",
                "inspecao_completa": (
                    info_adicionais.inspecao_completa if info_adicionais else False
                ),
                "tem_ficha": bool(info_adicionais.ficha) if info_adicionais else False,
                "num_execucao": execucao.num_execucao,  # Adicionando num_execucao na resposta
                "possui_nao_conformidade": possui_nao_conformidade,
            }
            dados.append(item)

    return JsonResponse(
        {
            "dados": dados,
            "total": paginador.count,
            "total_filtrado": paginador.count,
            "pagina_atual": pagina_obj.number,
            "total_paginas": paginador.num_pages,
        },
        status=200,
    )


@require_POST
@transaction.atomic
def envio_inspecao_serra_usinagem(request):
    try:
        # Dados básicos
        data = request.POST
        inspecao_id = data.get("inspecao_id")
        inspetor_id = data.get("inspetor")
        observacao = data.get("observacao", "")
        inspecao_completa = data.get("inspecao_total")
        inspecao_completa = True if inspecao_completa == "Sim" else False
        # Salvar parcialmente: grava o que foi medido sem finalizar, mesmo com amostras suficientes
        salvar_parcial = data.get("salvar_parcial") == "true"

        ficha = request.FILES.get("ficha")

        # Dados estruturados
        inspecoes_ativas = json.loads(data.get("inspecoes_ativas", "[]"))
        medidas_serra = json.loads(data.get("medidas_serra", "[]"))
        medidas_usinagem = json.loads(data.get("medidas_usinagem", "[]"))
        medidas_furacao = json.loads(data.get("medidas_furacao", "[]"))
        nao_conformidades = json.loads(data.get("naoConformidades", "[]"))

        print(medidas_serra)
        print(medidas_usinagem)
        print(medidas_furacao)
        print(inspecao_completa)

        with transaction.atomic():
            # Obter instância da inspeção
            inspecao = Inspecao.objects.get(id=inspecao_id)
            inspetor = Profile.objects.get(id=inspetor_id) if inspetor_id else None

            # Verificar se já existe execução para esta inspeção
            dados_execucao_existente = (
                DadosExecucaoInspecao.objects.filter(inspecao=inspecao)
                .order_by("-num_execucao")
                .first()
            )

            if dados_execucao_existente:
                # Usar a execução existente
                dados_execucao = dados_execucao_existente
                # Atualizar campos se necessário
                dados_execucao.conformidade = 0
                dados_execucao.nao_conformidade = 0
                dados_execucao.inspetor = inspetor
                dados_execucao.observacao = observacao
                dados_execucao.save()

                # Obter ou criar info_adicionais existente
                info_adicionais, created = (
                    InfoAdicionaisSerraUsinagem.objects.get_or_create(
                        dados_exec_inspecao=dados_execucao,
                        defaults={
                            "inspecao_completa": inspecao_completa,
                            "ficha": ficha,
                            "observacoes_gerais": observacao,
                        },
                    )
                )

                if not created:
                    # Atualizar info_adicionais existente
                    info_adicionais.inspecao_completa = inspecao_completa
                    if ficha:
                        info_adicionais.ficha = ficha
                    info_adicionais.observacoes_gerais = observacao
                    info_adicionais.save()
            else:
                # Criar nova execução
                dados_execucao = DadosExecucaoInspecao(
                    inspecao=inspecao,
                    inspetor=inspetor,
                    conformidade=0,
                    nao_conformidade=0,
                    observacao=observacao,
                )
                dados_execucao.save()

                # Criar novas info_adicionais
                info_adicionais = InfoAdicionaisSerraUsinagem(
                    dados_exec_inspecao=dados_execucao,
                    inspecao_completa=inspecao_completa,
                    ficha=ficha,
                    observacoes_gerais=observacao,
                    inspecao_finalizada=False,
                )
                info_adicionais.save()

            # Agrupar todas as medidas
            todas_medidas = {
                "serra": medidas_serra,
                "usinagem": medidas_usinagem,
                "furacao": medidas_furacao
            }

            # Determinar o número máximo de amostras entre todos os processos
            max_amostras = max(
                len(medidas_serra),
                len(medidas_usinagem),
                len(medidas_furacao)
            )

            # Processar cada amostra (posição 0 = 1ª amostra, posição 1 = 2ª amostra, etc.)
            for amostra_idx in range(max_amostras):
                amostra_conforme = True
                
                # Verificar cada tipo de processo para esta amostra
                for tipo_processo, medidas in todas_medidas.items():
                    if tipo_processo not in inspecoes_ativas:
                        continue
                        
                    # Verificar se existe medida para esta amostra no processo atual
                    if amostra_idx < len(medidas):
                        medida_amostra = medidas[amostra_idx]
                        if not medida_amostra.get('conforme', True):
                            amostra_conforme = False
                
                # Atualizar contagem conforme/nao conforme
                if amostra_conforme:
                    dados_execucao.conformidade += 1
                else:
                    dados_execucao.nao_conformidade += 1

            # Salvar as medidas no banco de dados
            def salvar_medidas(tipo_processo, medidas_data):
                if tipo_processo not in inspecoes_ativas:
                    return

                # Verificar se já existe medida para este tipo
                medida_existente = MedidasProcessoSerraUsinagem.objects.filter(
                    execucao=dados_execucao, tipo_processo=tipo_processo
                ).first()

                if medida_existente:
                    # Limpar detalhes existentes para reprocessar
                    medida_existente.detalhes.all().delete()
                    medida_processo = medida_existente
                else:
                    # Criar nova medida
                    medida_processo = MedidasProcessoSerraUsinagem(
                        execucao=dados_execucao,
                        info_adicionais=info_adicionais,
                        tipo_processo=tipo_processo,
                    )
                    medida_processo.save()

                # Processar cada amostra
                for amostra_idx, amostra_data in enumerate(medidas_data, 1):
                    # Salvar os detalhes das medidas no banco de dados
                    for medida_key, medida_valor in amostra_data.items():
                        print(amostra_data)
                        if medida_key != 'conforme' and isinstance(medida_valor, dict):
                            DetalheMedidaSerraUsinagem.objects.create(
                                medida_processo=medida_processo,
                                cabecalho=medida_valor['nome'],
                                valor=medida_valor['valor'],
                                conforme=amostra_data.get('conforme', True),
                                amostra=amostra_idx,
                            )

            # Salvar as medidas para cada tipo de processo
            for tipo_processo, medidas in todas_medidas.items():
                salvar_medidas(tipo_processo, medidas)

            if "naoConformidades" in request.POST:
                # Processar não conformidades (limpar existentes primeiro)
                CausasNaoConformidade.objects.filter(dados_execucao=dados_execucao).delete()

                nao_conformidades = json.loads(request.POST.get("naoConformidades", "[]"))
                destinos = {
                    (nc_data.get("destino") or "").lower() for nc_data in nao_conformidades
                }

                if destinos - {DESTINO_APROVACAO}:
                    # Verificar se pelo menos um destino é "sucata"
                    bool_destino = "sucata" in destinos
                    reinspecao, _ = Reinspecao.objects.get_or_create(
                        inspecao=inspecao,
                        reinspecionado=bool_destino,
                    )
                else:
                    # Só saída não conforme ("aprovacao"): espera o gestor na aba
                    # Aprovação, não vai pra reinspeção. Desfaz a reinspeção aberta
                    # por um "salvar parcial" anterior que tinha retrabalho.
                    Reinspecao.objects.filter(inspecao=inspecao, reinspecionado=False).delete()
                nao_conformidades = json.loads(request.POST.get("naoConformidades", "[]"))
                for nc_data in nao_conformidades:
                    if nc_data.get("causas"):
                        causa_nc = CausasNaoConformidade.objects.create(
                            dados_execucao=dados_execucao,
                            quantidade=int(nc_data.get("quantidadeAfetada", 1)),
                            destino=nc_data.get("destino"),
                        )
                        criar_pedido_serra_usinagem(inspecao, causa_nc, inspetor)

                        # Adiciona causas
                        for causa_id in nc_data.get("causas", []):
                            try:
                                causa = Causas.objects.get(id=causa_id)
                                causa_nc.causa.add(causa)
                            except Causas.DoesNotExist:
                                continue
                        
                        # Processar arquivos - verifique se o nome do campo está correto
                        nc_id = nc_data.get("id")
                        for arquivo in request.FILES.getlist(f'nc_files_{nc_id}'):
                            print(request.FILES)
                            print(request.FILES.keys())
                            print(f"Adicionando arquivo: {arquivo} para causa {causa_nc.id}")
                            obj = ArquivoCausa.objects.create(
                                causa_nao_conformidade=causa_nc, 
                                arquivo=arquivo
                            )
                            print("URL do arquivo:", obj.arquivo.url)


            # Verificar finalização: cada tipo ativo precisa do mínimo de amostras
            pecas_ordem = inspecao.pecas_ordem_serra or inspecao.pecas_ordem_usinagem

            # Ordem em produção: o operador pode produzir mais que o planejado,
            # então vale a quantidade a inspecionar informada pelo inspetor
            if pecas_ordem and inspecao_em_producao(inspecao, pecas_ordem):
                try:
                    qtd_informada = int(data.get("pecasProduzidas") or 0)
                except ValueError:
                    qtd_informada = 0
                if qtd_informada > 0:
                    info_adicionais.qtd_inspecionar = qtd_informada

            exigidas = (
                amostras_exigidas(
                    qtd_referencia_inspecao(pecas_ordem, info_adicionais.qtd_inspecionar)
                )
                if pecas_ordem
                else 0
            )

            contagens = [
                DetalheMedidaSerraUsinagem.objects.filter(
                    medida_processo__execucao=dados_execucao,
                    medida_processo__tipo_processo=tipo,
                )
                .values("amostra")
                .distinct()
                .count()
                for tipo in inspecoes_ativas
            ]
            amostras_feitas = min(contagens) if contagens else 0

            info_adicionais.inspecao_finalizada = (
                not salvar_parcial
                and pecas_ordem is not None  # Sem peça relacionada não pode finalizar
                and all(qtd >= exigidas for qtd in contagens)
            )
            info_adicionais.save()
            dados_execucao.save()

            return JsonResponse(
                {
                    "status": "success",
                    "message": "Inspeção registrada com sucesso",
                    "inspecao_finalizada": info_adicionais.inspecao_finalizada,
                    "amostras_feitas": amostras_feitas,
                    "amostras_exigidas": exigidas,
                    "execucao_id": dados_execucao.id,
                    "nova_execucao": not bool(dados_execucao_existente),
                }
            )

    except Exception as e:
        return JsonResponse({"status": "error", "message": str(e)}, status=500)


def envio_reinspecao_serra_usinagem(request):
    if request.method != "POST":
        return JsonResponse({"error": "Método não permitido!"}, status=405)

    try:
        with transaction.atomic():
            print(request.POST)
            print(request.FILES)
            id_inspecao = request.POST.get("idInspecao")
            id_execucao = request.POST.get("execucaoId")
            data_inspecao = request.POST.get("dataReinspecao")
            maquina = request.POST.get("maquinaReinspecao")
            pecas = request.POST.get("pecasProduzidasReinspecao")
            inspetor_id = request.POST.get("inspetorReinspecao")
            conformidade = request.POST.get("qtdConformidadeReinspecao")
            nao_conformidade = request.POST.get("qtdNaoConformidadeReinspecao")
            ficha_reinspecao = request.FILES.get("ficha_reinspecao")

            inspecao = Inspecao.objects.get(id=id_inspecao)
            inspetor = Profile.objects.get(id=inspetor_id)

            # Criação do registro de execução
            dados_execucao = DadosExecucaoInspecao.objects.create(
                inspecao=inspecao,
                inspetor=inspetor,
                conformidade=int(conformidade),
                nao_conformidade=int(nao_conformidade),
            )

            info_adicionais = InfoAdicionaisSerraUsinagem.objects.create(
                dados_exec_inspecao=dados_execucao,
                inspecao_completa=True,
                ficha=ficha_reinspecao,
            )

            if int(nao_conformidade) > 0:
                quantidade_total_causas = int(
                    request.POST.get("quantidade_total_causas", 0)
                )

                for i in range(1, quantidade_total_causas + 1):
                    causas_ids = request.POST.getlist(f"causas_reinspecao_{i}")
                    quantidade_afetada = request.POST.get(f"quantidade_reinspecao_{i}")
                    imagens = request.FILES.getlist(f"imagens_reinspecao_{i}")

                    # Criar o objeto principal da não conformidade
                    dados_nao_conformidade = CausasNaoConformidade.objects.create(
                        dados_execucao=dados_execucao,
                        quantidade=int(quantidade_afetada),
                        destino='retrabalho',  # Aqui você pode ajustar o destino conforme o seu fluxo
                    )

                    # Relacionar as causas
                    if causas_ids:
                        dados_nao_conformidade.causa.set(causas_ids)

                    # Salvar as imagens relacionadas
                    for imagem in imagens:
                        ArquivoCausa.objects.create(
                            causa_nao_conformidade=dados_nao_conformidade,
                            arquivo=imagem,
                        )
            else:
                reinspecao = Reinspecao.objects.filter(inspecao=inspecao).first()
                if reinspecao:
                    reinspecao.reinspecionado = True
                    reinspecao.save()

        return JsonResponse({"success": True})

    except Exception as e:
        return JsonResponse({"error": str(e)}, status=400)

def get_historico_serra_usinagem(request, id):
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    dados = (
        DadosExecucaoInspecao.objects.filter(inspecao__id=id)
        .select_related("inspetor__user")
        .prefetch_related(
            "info_adicionais",
            "medidas_processo",
            "medidas_processo__detalhes",
        )
        .order_by("-id")
    )

    list_history = []
    for dado in dados:
        info_adicionais = dado.info_adicionais if hasattr(dado, 'info_adicionais') else None
        medidas_processo = dado.medidas_processo.all()
        
        # Organizar medidas por tipo de processo
        medidas_por_processo = {}
        for processo in medidas_processo:
            detalhes = [
                {
                    "cabecalho": d.cabecalho,
                    "valor": d.valor,
                    "conforme": d.conforme,
                    "amostra": d.amostra,
                }
                for d in processo.detalhes.all()
            ]
            
            if processo.tipo_processo not in medidas_por_processo:
                medidas_por_processo[processo.tipo_processo] = []
                
            medidas_por_processo[processo.tipo_processo].extend(detalhes)

        history_item = {
            "id": dado.id,
            "id_inspecao": id,
            "data_execucao": (dado.data_execucao - timedelta(hours=3)).strftime(
                "%d/%m/%Y %H:%M:%S"
            ),
            "num_execucao": dado.num_execucao,
            "conformidade": dado.conformidade,
            "nao_conformidade": dado.nao_conformidade,
            "inspetor": dado.inspetor.user.username if dado.inspetor else None,
            "info_adicionais": {
                "id": info_adicionais.id if info_adicionais else None,
                "inspecao_completa": info_adicionais.inspecao_completa if info_adicionais else False,
                "inspecao_finalizada": info_adicionais.inspecao_finalizada if info_adicionais else False,
                "ficha_url": info_adicionais.ficha.url if info_adicionais and info_adicionais.ficha else None,
                "observacoes_gerais": info_adicionais.observacoes_gerais if info_adicionais else None,
            },
            "medidas_por_processo": medidas_por_processo,
            "total_medidas": dado.conformidade + dado.nao_conformidade,
        }
        list_history.append(history_item)

    return JsonResponse({"history": list_history}, status=200)

def get_historico_causas_serra_usinagem(request, id):
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    try:
        dados_nao_conformidades = CausasNaoConformidade.objects.filter(
            dados_execucao__id=id
        ).select_related("aprovacao").prefetch_related("causa", "arquivos")

        causas_dict = defaultdict(
            lambda: {
                "id_nc": None,
                "nomes": [],
                "destino": None,
                "quantidade": None,
                "imagens": [],
            }
        )

        for dados in dados_nao_conformidades:
            if causas_dict[dados.id]["id_nc"] is None:
                causas_dict[dados.id]["id_nc"] = dados.id
                causas_dict[dados.id]["destino"] = rotulo_destino(
                    dados.destino, aprovacao_da_nc(dados)
                )
                causas_dict[dados.id]["quantidade"] = dados.quantidade
                causas_dict[dados.id]["imagens"] = [
                    {"id": arquivo.id, "url": arquivo.arquivo.url}
                    for arquivo in dados.arquivos.all()
                ]
            causas_dict[dados.id]["nomes"].extend(
                [causa.nome for causa in dados.causa.all()]
            )

        causas_list = list(causas_dict.values())

        return JsonResponse({"causas": causas_list}, status=200)

    except Exception as e:
        return JsonResponse({"error": str(e)}, status=400)
    
### dashboard serra_usinagem ###

# Dashboard específico para serra
def dashboard_serra(request):
    return render(request, "dashboard/serra.html")

# Dashboard específico para usinagem
def dashboard_usinagem(request):
    return render(request, "dashboard/usinagem.html")

def indicador_serra_analise_temporal(request):
    data_inicio = request.GET.get("data_inicio")
    data_fim = request.GET.get("data_fim")

    try:
        if data_inicio:
            data_inicio = datetime.strptime(data_inicio, "%Y-%m-%d")
        if data_fim:
            data_fim = datetime.strptime(data_fim, "%Y-%m-%d") + timedelta(days=1)
    except ValueError:
        return JsonResponse(
            {"erro": "Formato de data inválido. Use YYYY-MM-DD."}, status=400
        )

    # Filtra apenas inspeções de serra
    queryset = Inspecao.objects.filter(pecas_ordem_serra__isnull=False)

    if data_inicio:
        queryset = queryset.filter(data_inspecao__gte=data_inicio)
    if data_fim:
        queryset = queryset.filter(data_inspecao__lte=data_fim)

    queryset = (
        queryset.annotate(
            mes=Cast(TruncMonth("data_inspecao"), output_field=CharField()),
            qtd_boa=F("pecas_ordem_serra__qtd_boa"),
            conformidade=F("dadosexecucaoinspecao__conformidade"),
            nao_conformidade=F("dadosexecucaoinspecao__nao_conformidade"),
        )
        .values("mes")
        .annotate(
            qtd_peca_produzida=Sum("qtd_boa"),
            soma_conformidade=Sum("conformidade"),
            soma_nao_conformidade=Sum("nao_conformidade"),
        )
        .order_by("mes")
    )

    resultado = []
    for item in queryset:
        conformidade = item["soma_conformidade"] or 0
        nao_conformidade = item["soma_nao_conformidade"] or 0
        taxa_nc = (nao_conformidade / conformidade) if conformidade else 0

        resultado.append({
            "mes": item["mes"][:7],
            "setor": "serra",
            "qtd_peca_produzida": item["qtd_peca_produzida"] or 0,
            "qtd_peca_inspecionada": conformidade + nao_conformidade,
            "taxa_nao_conformidade": round(taxa_nc, 4),
        })

    return JsonResponse(resultado, safe=False)

def indicador_serra_resumo_analise_temporal(request):
    data_inicio = request.GET.get("data_inicio")
    data_fim = request.GET.get("data_fim")

    try:
        if data_inicio:
            data_inicio = datetime.strptime(data_inicio, "%Y-%m-%d")
        if data_fim:
            data_fim = datetime.strptime(data_fim, "%Y-%m-%d") + timedelta(days=1)
    except ValueError:
        return JsonResponse(
            {"erro": "Formato de data inválido. Use YYYY-MM-DD."}, status=400
        )

    queryset = Inspecao.objects.filter(pecas_ordem_serra__isnull=False)

    if data_inicio:
        queryset = queryset.filter(data_inspecao__gte=data_inicio)
    if data_fim:
        queryset = queryset.filter(data_inspecao__lte=data_fim)

    queryset = (
        queryset.annotate(
            ano=ExtractYear("data_inspecao"),
            mes_num=ExtractMonth("data_inspecao"),
            qtd_boa=F("pecas_ordem_serra__qtd_boa"),
            conformidade=F("dadosexecucaoinspecao__conformidade"),
            nao_conformidade=F("dadosexecucaoinspecao__nao_conformidade"),
        )
        .values("ano", "mes_num")
        .annotate(
            total_produzida=Sum("qtd_boa"),
            total_inspecionada=Sum(F("dadosexecucaoinspecao__conformidade") + F("dadosexecucaoinspecao__nao_conformidade")),
            total_nao_conforme=Sum("dadosexecucaoinspecao__nao_conformidade"),
        )
        .order_by("ano", "mes_num")
    )

    resultado = []
    for item in queryset:
        mes_formatado = f"{item['ano']}-{str(item['mes_num']).zfill(2)}"

        total_prod = item["total_produzida"] or 0
        total_insp = item["total_inspecionada"] or 0
        total_nc = item["total_nao_conforme"] or 0

        perc_insp = (total_insp / total_prod) * 100 if total_prod else 0

        resultado.append({
            "Data": mes_formatado,
            "Setor": "serra",
            "N° de peças produzidas": int(total_prod),
            "N° de inspeções": int(total_insp),
            "N° de não conformidades": int(total_nc),
            "% de inspeção": f"{perc_insp:.2f} %",
        })

    return JsonResponse(resultado, safe=False)

def causas_nao_conformidade_mensal_serra(request):
    data_inicio = request.GET.get("data_inicio")
    data_fim = request.GET.get("data_fim")

    try:
        if data_inicio:
            data_inicio = datetime.strptime(data_inicio, "%Y-%m-%d")
        if data_fim:
            data_fim = datetime.strptime(data_fim, "%Y-%m-%d") + timedelta(days=1)
    except ValueError:
        return JsonResponse(
            {"erro": "Formato de data inválido. Use YYYY-MM-DD."}, status=400
        )

    queryset = CausasNaoConformidade.objects.filter(
        dados_execucao__inspecao__pecas_ordem_serra__isnull=False,
        causa__isnull=False
    )

    if data_inicio:
        queryset = queryset.filter(dados_execucao__data_execucao__gte=data_inicio)
    if data_fim:
        queryset = queryset.filter(dados_execucao__data_execucao__lte=data_fim)

    resultados = (
        queryset.annotate(
            mes_formatado=Concat(
                ExtractYear("dados_execucao__data_execucao"),
                Value("-"),
                ExtractMonth("dados_execucao__data_execucao"),
                output_field=CharField(),
            ),
            peca_info=Concat(
                F("dados_execucao__inspecao__pecas_ordem_serra__peca__codigo"),
                Value(" - "),
                F("dados_execucao__inspecao__pecas_ordem_serra__peca__descricao"),
                output_field=CharField()
            )
        )
        .values(
            "mes_formatado",
            "causa__nome",
            "destino",
            "peca_info"
        )
        .annotate(total_nao_conformidades=Sum("quantidade"))
        .order_by("mes_formatado", "causa__nome")
    )

    resultado = [
        {
            "Data": item["mes_formatado"],
            "Setor": "serra",
            "Causa": item["causa__nome"],
            "Destino": item["destino"],
            "Peça": item["peca_info"],
            "Soma do N° Total de não conformidades": item["total_nao_conformidades"],
        }
        for item in resultados
    ]

    return JsonResponse(resultado, safe=False)

def imagens_nao_conformidade_serra(request):
    data_inicio = request.GET.get("data_inicio")
    data_fim = request.GET.get("data_fim")

    try:
        if data_inicio:
            data_inicio = datetime.strptime(data_inicio, "%Y-%m-%d")
        if data_fim:
            data_fim = datetime.strptime(data_fim, "%Y-%m-%d") + timedelta(days=1)
    except ValueError:
        return JsonResponse(
            {"erro": "Formato de data inválido. Use YYYY-MM-DD."}, status=400
        )

    queryset = CausasNaoConformidade.objects.filter(
        dados_execucao__inspecao__pecas_ordem_serra__isnull=False,
        arquivos__isnull=False
    ).select_related(
        'dados_execucao',
        'dados_execucao__inspecao',
    ).prefetch_related(
        'causa',
        Prefetch('arquivos', queryset=ArquivoCausa.objects.all())
    ).distinct()

    if data_inicio:
        queryset = queryset.filter(dados_execucao__data_execucao__gte=data_inicio)
    if data_fim:
        queryset = queryset.filter(dados_execucao__data_execucao__lte=data_fim)

    queryset = queryset.annotate(
        peca_info=Concat(
            F('dados_execucao__inspecao__pecas_ordem_serra__peca__codigo'),
            Value(' - '),
            F('dados_execucao__inspecao__pecas_ordem_serra__peca__descricao'),
            output_field=CharField()
        )
    )

    causas_completas = list(queryset)

    resultado = []
    for causa in causas_completas:
        data_execucao = causa.dados_execucao.data_execucao.strftime("%Y-%m-%d %H:%M:%S")
        causas = [c.nome for c in causa.causa.all()]
        
        for arquivo in causa.arquivos.all():
            if hasattr(arquivo, 'arquivo') and arquivo.arquivo:
                resultado.append({
                    "data_execucao": data_execucao,
                    "setor": "serra",
                    "causas": causas,
                    "quantidade": causa.quantidade,
                    "destino": causa.get_destino_display() if causa.destino else "Não especificado",
                    "imagem_url": request.build_absolute_uri(arquivo.arquivo.url),
                    "peça": causa.peca_info,
                    "observacoes": causa.dados_execucao.observacao or ""
                })

    return JsonResponse(resultado, safe=False)

def ficha_inspecao_serra(request):
    data_inicio = request.GET.get("data_inicio")
    data_fim = request.GET.get("data_fim")

    try:
        if data_inicio:
            data_inicio = datetime.strptime(data_inicio, "%Y-%m-%d")
        if data_fim:
            data_fim = datetime.strptime(data_fim, "%Y-%m-%d") + timedelta(days=1)
    except ValueError:
        return JsonResponse(
            {"erro": "Formato de data inválido. Use YYYY-MM-DD."}, status=400
        )

    queryset = InfoAdicionaisSerraUsinagem.objects.filter(
        dados_exec_inspecao__inspecao__pecas_ordem_serra__isnull=False,
        ficha__isnull=False
    ).select_related("dados_exec_inspecao")

    if data_inicio:
        queryset = queryset.filter(dados_exec_inspecao__data_execucao__gte=data_inicio)
    if data_fim:
        queryset = queryset.filter(dados_exec_inspecao__data_execucao__lt=data_fim)

    resultados = []
    for item in queryset:
        if item.ficha:
            resultados.append({
                "data_execucao": item.dados_exec_inspecao.data_execucao.strftime("%Y-%m-%d %H:%M:%S"),
                "setor": "serra",
                "inspecao_completa": item.inspecao_completa,
                "ficha_url": request.build_absolute_uri(item.ficha.url),
            })

    return JsonResponse(resultados, safe=False)

def indicador_usinagem_analise_temporal(request):
    data_inicio = request.GET.get("data_inicio")
    data_fim = request.GET.get("data_fim")

    try:
        if data_inicio:
            data_inicio = datetime.strptime(data_inicio, "%Y-%m-%d")
        if data_fim:
            data_fim = datetime.strptime(data_fim, "%Y-%m-%d") + timedelta(days=1)
    except ValueError:
        return JsonResponse(
            {"erro": "Formato de data inválido. Use YYYY-MM-DD."}, status=400
        )

    # Filtra apenas inspeções de usinagem
    queryset = Inspecao.objects.filter(pecas_ordem_usinagem__isnull=False)

    if data_inicio:
        queryset = queryset.filter(data_inspecao__gte=data_inicio)
    if data_fim:
        queryset = queryset.filter(data_inspecao__lte=data_fim)

    queryset = (
        queryset.annotate(
            mes=Cast(TruncMonth("data_inspecao"), output_field=CharField()),
            qtd_boa=F("pecas_ordem_usinagem__qtd_boa"),
            conformidade=F("dadosexecucaoinspecao__conformidade"),
            nao_conformidade=F("dadosexecucaoinspecao__nao_conformidade"),
        )
        .values("mes")
        .annotate(
            qtd_peca_produzida=Count("id"),
            qtd_peca_inspecionada=Count("dadosexecucaoinspecao__id"),
            soma_conformidade=Sum("conformidade"),
            soma_nao_conformidade=Sum("nao_conformidade"),
        )
        .order_by("mes")
    )

    resultado = []
    for item in queryset:
        conformidade = item["soma_conformidade"] or 0
        nao_conformidade = item["soma_nao_conformidade"] or 0
        taxa_nc = (nao_conformidade / conformidade) if conformidade else 0

        resultado.append({
            "mes": item["mes"][:7],
            "setor": "usinagem",
            "qtd_peca_produzida": item["qtd_peca_produzida"] or 0,
            "qtd_peca_inspecionada": item["qtd_peca_inspecionada"] or 0,
            "taxa_nao_conformidade": round(taxa_nc, 4),
        })

    return JsonResponse(resultado, safe=False)

def indicador_usinagem_resumo_analise_temporal(request):
    data_inicio = request.GET.get("data_inicio")
    data_fim = request.GET.get("data_fim")

    try:
        if data_inicio:
            data_inicio = datetime.strptime(data_inicio, "%Y-%m-%d")
        if data_fim:
            data_fim = datetime.strptime(data_fim, "%Y-%m-%d") + timedelta(days=1)
    except ValueError:
        return JsonResponse(
            {"erro": "Formato de data inválido. Use YYYY-MM-DD."}, status=400
        )

    queryset = Inspecao.objects.filter(pecas_ordem_usinagem__isnull=False)

    if data_inicio:
        queryset = queryset.filter(data_inspecao__gte=data_inicio)
    if data_fim:
        queryset = queryset.filter(data_inspecao__lte=data_fim)

    # 0) Conta NC distintas por (ano, mes) usando data_execucao — mesma fonte da tabela de causas
    nc_qs = CausasNaoConformidade.objects.filter(
        dados_execucao__inspecao__pecas_ordem_usinagem__isnull=False,
    )
    if data_inicio:
        nc_qs = nc_qs.filter(dados_execucao__data_execucao__gte=data_inicio)
    if data_fim:
        nc_qs = nc_qs.filter(dados_execucao__data_execucao__lte=data_fim)

    nc_inspecoes_por_mes = defaultdict(set)
    nc_qtd_por_mes = defaultdict(int)
    for row in nc_qs.values("dados_execucao__data_execucao", "dados_execucao__inspecao_id", "quantidade"):
        exec_dt = row["dados_execucao__data_execucao"]
        chave_mes = (exec_dt.year, exec_dt.month)
        nc_inspecoes_por_mes[chave_mes].add(row["dados_execucao__inspecao_id"])
        nc_qtd_por_mes[chave_mes] += row["quantidade"] or 0
    nc_count_dict = {k: len(v) for k, v in nc_inspecoes_por_mes.items()}

    # Peças produzidas: soma qtd_boa só dos apontamentos feitos no período, pelo mês
    # do próprio apontamento (antes somava a ordem inteira em todo mês que tivesse inspeção)
    pecas_periodo = PecasOrdemUsinagem.objects.filter(qtd_boa__gt=0, data__isnull=False)
    if data_inicio:
        pecas_periodo = pecas_periodo.filter(data__gte=data_inicio)
    if data_fim:
        pecas_periodo = pecas_periodo.filter(data__lt=data_fim)
    qtd_boa_dict = {
        (row["ano"], row["mes_num"]): row["total_qtd_boa"] or 0
        for row in pecas_periodo
        .annotate(ano=ExtractYear("data"), mes_num=ExtractMonth("data"))
        .values("ano", "mes_num")
        .annotate(total_qtd_boa=Sum("qtd_boa"))
    }

    queryset = (
        queryset.annotate(
            ano=ExtractYear("data_inspecao"),
            mes_num=ExtractMonth("data_inspecao"),
            conformidade=F("dadosexecucaoinspecao__conformidade"),
            nao_conformidade=F("dadosexecucaoinspecao__nao_conformidade"),
            qtd_inspecionada=ExpressionWrapper(
                F("dadosexecucaoinspecao__conformidade")
                + F("dadosexecucaoinspecao__nao_conformidade"),
                output_field=FloatField(),
            ),
        )
        .values("ano", "mes_num")
        .annotate(
            total_produzida=Count("id"),
            total_inspecionada=Count("dadosexecucaoinspecao__id"),
            total_qtd_inspecionada=Sum("qtd_inspecionada"),
        )
        .order_by("ano", "mes_num")
    )

    resultado = []
    for item in queryset:
        mes_formatado = f"{item['ano']}-{str(item['mes_num']).zfill(2)}"

        total_prod = item["total_produzida"] or 0
        total_qtd_boa = qtd_boa_dict.get((item["ano"], item["mes_num"]), 0)
        total_insp = item["total_inspecionada"] or 0
        total_qtd_insp = item["total_qtd_inspecionada"] or 0
        total_nc = nc_qtd_por_mes.get((item["ano"], item["mes_num"]), 0)
        total_insp_nc = nc_count_dict.get((item["ano"], item["mes_num"]), 0)

        perc_insp = (total_insp / total_prod) * 100 if total_prod else 0
        perc_insp_total = (total_qtd_insp / total_qtd_boa) * 100 if total_qtd_boa else 0

        resultado.append({
            "Data": mes_formatado,
            "Setor": "usinagem",
            "N° de peças produzidas": int(total_prod),
            "Quantidade de pç produzidas": int(total_qtd_boa),
            "N° de inspeções": int(total_insp),
            "Quantidade pç inspecionada": int(total_qtd_insp),
            "Quantidade pç não conforme": int(total_nc),
            "N° de não conformidades": int(total_insp_nc),
            "% de inspeção": f"{perc_insp:.2f} %",
            "% de inspeção por total de peça": f"{perc_insp_total:.2f} %",
        })

    return JsonResponse(resultado, safe=False)

def causas_nao_conformidade_mensal_usinagem(request):
    data_inicio = request.GET.get("data_inicio")
    data_fim = request.GET.get("data_fim")

    try:
        if data_inicio:
            data_inicio = datetime.strptime(data_inicio, "%Y-%m-%d")
        if data_fim:
            data_fim = datetime.strptime(data_fim, "%Y-%m-%d") + timedelta(days=1)
    except ValueError:
        return JsonResponse(
            {"erro": "Formato de data inválido. Use YYYY-MM-DD."}, status=400
        )

    queryset = CausasNaoConformidade.objects.filter(
        dados_execucao__inspecao__pecas_ordem_usinagem__isnull=False,
    ).select_related(
        "dados_execucao__inspecao__pecas_ordem_usinagem__peca"
    ).prefetch_related("causa")

    if data_inicio:
        queryset = queryset.filter(dados_execucao__data_execucao__gte=data_inicio)
    if data_fim:
        queryset = queryset.filter(dados_execucao__data_execucao__lte=data_fim)

    # Agrupa em Python: chave = (mes, inspecao_id, peca_info)
    # Uma linha por inspeção NC → total de linhas = "N° de não conformidades"
    grupos = defaultdict(lambda: {"causas": set(), "destinos": set(), "total": 0})

    for nc in queryset:
        exec_dt = nc.dados_execucao.data_execucao
        mes = f"{exec_dt.year}-{exec_dt.month}"
        peca = nc.dados_execucao.inspecao.pecas_ordem_usinagem
        peca_info = f"{peca.peca.codigo} - {peca.peca.descricao}" if peca and peca.peca else ""
        inspecao_id = nc.dados_execucao.inspecao_id
        chave = (mes, inspecao_id, peca_info)

        for causa in nc.causa.all():
            grupos[chave]["causas"].add(causa.nome)
        if nc.destino:
            grupos[chave]["destinos"].add(nc.destino)
        grupos[chave]["total"] += nc.quantidade or 0

    resultado = sorted(
        [
            {
                "Data": chave[0],
                "Setor": "usinagem",
                "ID Inspeção": chave[1],
                "Causa": ", ".join(sorted(dados["causas"])) if dados["causas"] else None,
                "Destino": ", ".join(sorted(dados["destinos"])) if dados["destinos"] else "",
                "Peça": chave[2],
                "Soma do N° Total de não conformidades": dados["total"],
            }
            for chave, dados in grupos.items()
        ],
        key=lambda x: x["Data"],
    )

    return JsonResponse(resultado, safe=False)

def imagens_nao_conformidade_usinagem(request):
    data_inicio = request.GET.get("data_inicio")
    data_fim = request.GET.get("data_fim")

    try:
        if data_inicio:
            data_inicio = datetime.strptime(data_inicio, "%Y-%m-%d")
        if data_fim:
            data_fim = datetime.strptime(data_fim, "%Y-%m-%d") + timedelta(days=1)
    except ValueError:
        return JsonResponse(
            {"erro": "Formato de data inválido. Use YYYY-MM-DD."}, status=400
        )

    queryset = CausasNaoConformidade.objects.filter(
        dados_execucao__inspecao__pecas_ordem_usinagem__isnull=False,
        arquivos__isnull=False
    ).select_related(
        'dados_execucao',
        'dados_execucao__inspecao',
    ).prefetch_related(
        'causa',
        Prefetch('arquivos', queryset=ArquivoCausa.objects.all())
    ).distinct()

    if data_inicio:
        queryset = queryset.filter(dados_execucao__data_execucao__gte=data_inicio)
    if data_fim:
        queryset = queryset.filter(dados_execucao__data_execucao__lte=data_fim)

    queryset = queryset.annotate(
        peca_info=Concat(
            F('dados_execucao__inspecao__pecas_ordem_usinagem__peca__codigo'),
            Value(' - '),
            F('dados_execucao__inspecao__pecas_ordem_usinagem__peca__descricao'),
            output_field=CharField()
        )
    )

    causas_completas = list(queryset)

    resultado = []
    for causa in causas_completas:
        data_execucao = causa.dados_execucao.data_execucao.strftime("%Y-%m-%d %H:%M:%S")
        causas = [c.nome for c in causa.causa.all()]
        
        for arquivo in causa.arquivos.all():
            if hasattr(arquivo, 'arquivo') and arquivo.arquivo:
                resultado.append({
                    "data_execucao": data_execucao,
                    "setor": "usinagem",
                    "causas": causas,
                    "quantidade": causa.quantidade,
                    "destino": causa.get_destino_display() if causa.destino else "Não especificado",
                    "imagem_url": request.build_absolute_uri(arquivo.arquivo.url),
                    "peça": causa.peca_info,
                    "observacoes": causa.dados_execucao.observacao or ""
                })

    return JsonResponse(resultado, safe=False)

def ficha_inspecao_usinagem(request):
    data_inicio = request.GET.get("data_inicio")
    data_fim = request.GET.get("data_fim")

    try:
        if data_inicio:
            data_inicio = datetime.strptime(data_inicio, "%Y-%m-%d")
        if data_fim:
            data_fim = datetime.strptime(data_fim, "%Y-%m-%d") + timedelta(days=1)
    except ValueError:
        return JsonResponse(
            {"erro": "Formato de data inválido. Use YYYY-MM-DD."}, status=400
        )

    queryset = InfoAdicionaisSerraUsinagem.objects.filter(
        dados_exec_inspecao__inspecao__pecas_ordem_usinagem__isnull=False,
        ficha__isnull=False
    ).select_related("dados_exec_inspecao")

    if data_inicio:
        queryset = queryset.filter(dados_exec_inspecao__data_execucao__gte=data_inicio)
    if data_fim:
        queryset = queryset.filter(dados_exec_inspecao__data_execucao__lt=data_fim)

    resultados = []
    for item in queryset:
        if item.ficha:
            resultados.append({
                "data_execucao": item.dados_exec_inspecao.data_execucao.strftime("%Y-%m-%d %H:%M:%S"),
                "setor": "usinagem",
                "inspecao_completa": item.inspecao_completa,
                "ficha_url": request.build_absolute_uri(item.ficha.url),
            })

    return JsonResponse(resultados, safe=False)
