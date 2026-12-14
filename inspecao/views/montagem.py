from django.shortcuts import render, get_object_or_404
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required

from core.respostas import resposta_erro, resposta_ok
from django.core.paginator import Paginator
from django.db.models import (
    Q,
    Max
)
from django.db import transaction
from django.utils import timezone
from django.db import connection

from apontamento_montagem.models import ConjuntosInspecionados, PecasOrdem as PecasOrdemMontagem
from cadastro.models import CarretasExplodidas
from apontamento_montagem.regras_inspecao import (
    CELULAS_SEMPRE_INSPECIONADAS,
    _chave_codigo_inspecao,
    _extrair_codigo_peca,
    _extrair_descricao_peca,
    _normalizar_codigo_inspecao,
    celula_sempre_inspecionada,
)
from ..models import (
    Inspecao,
    DadosExecucaoInspecao,
    Reinspecao,
    Causas,
    CausasNaoConformidade,
    ArquivoCausa,
)
from .rascunho import (
    anexar_fotos_rascunho,
    encerrar_rascunho,
    ids_com_rascunho,
    responder_rascunho,
)
from core.models import Profile, Maquina


from datetime import datetime, timedelta
import unicodedata
from collections import defaultdict
import json
import logging

logger = logging.getLogger(__name__)

# Abas "A inspecionar" e "Reinspeção": sem nenhum filtro aplicado a lista
# mostra so os registros dos ultimos DIAS_PADRAO_LISTA dias. Qualquer filtro
# (data, maquina, pesquisa, inspetor) busca em todo o historico.
DIAS_PADRAO_LISTA = 30

# Checklist da inspeção/reinspeção de montagem: 3 grupos OK / Ñ OK, cada um
# com as principais falhas (que são causas do cadastro, setor "montagem").
# A causa é achada pelo nome sem diferenciar maiúsculas, acento e plural
# ("Trincas" = "Trinca"). Causa ativa fora daqui (ex.: "Aspecto visual da
# solda") sai do checklist, mas o histórico dela continua.
# A migração inspecao/0060 cadastra as que não existiam.
GRUPOS_CHECKLIST_MONTAGEM = [
    ("Preparação, Montagem e Dimensional", [
        "Folgas",
        "Desalinhamentos",
        "Falta de peças",
    ]),
    ("Descontinuidades e Defeitos de Fusão", [
        "Falta de fusão",
        "Trincas",
        "Porosidade",
        "Mordedura",
        "Perfuração",
    ]),
    ("Acabamento e Aspecto Visual", [
        "Respingo de solda",
        "Falta de solda",
        "Sobreposição",
        "Cratera aberta",
    ]),
]


def normalizar_nome_causa(nome):
    """"Falta de Peças" -> "falta de peca": sem acento, minúsculo e sem o
    "s" do plural, para casar nomes escritos de jeito um pouco diferente."""
    texto = unicodedata.normalize("NFKD", str(nome or "")).encode("ascii", "ignore").decode()
    palavras = texto.casefold().split()
    return " ".join(p[:-1] if len(p) > 3 and p.endswith("s") else p for p in palavras)


def _causas_checklist_montagem(causas):
    """{"grupos": [{"nome", "causas": [{"id", "nome"}]}]} com o nome de
    exibição de cada falha. Falha sem causa no cadastro fica de fora."""
    por_nome = {}
    for causa in sorted(causas, key=lambda c: c.id):
        por_nome.setdefault(normalizar_nome_causa(causa.nome), causa)
    grupos = []
    for nome_grupo, falhas in GRUPOS_CHECKLIST_MONTAGEM:
        itens = [
            {"id": por_nome[normalizar_nome_causa(falha)].id, "nome": falha}
            for falha in falhas
            if normalizar_nome_causa(falha) in por_nome
        ]
        if itens:
            grupos.append({"nome": nome_grupo, "causas": itens})
    return {"grupos": grupos}


def inspecao_montagem(request):
    users = Profile.objects.filter(
        tipo_acesso="inspetor", permissoes__nome="inspecao/montagem"
    )

    causas = Causas.objects.filter(setor="montagem", excluida=False)

    maquinas = list(
        Maquina.objects.filter(tipo="maquina", setor_id__nome="montagem").values_list(
            "nome", flat=True
        )
    )

    list_causas = [{"id": causa.id, "nome": causa.nome} for causa in causas]

    lista_inspetores = [
        {"nome_usuario": user.user.username, "id": user.user.id} for user in users
    ]

    user_profile = Profile.objects.filter(user=request.user).first() if request.user.is_authenticated else None
    if (
        user_profile
        and user_profile.tipo_acesso == "inspetor"
        and user_profile.permissoes.filter(nome="inspecao/montagem").exists()
    ):
        inspetor_logado = {"nome_usuario": request.user.username, "id": request.user.id}
    else:
        inspetor_logado = None

    return render(
        request,
        "inspecao_montagem.html",
        {
            "inspetor_logado": inspetor_logado,
            "inspetores": lista_inspetores,
            "causas": list_causas,
            # checklist em 3 grupos (inspeção e reinspeção)
            "causas_json": json.dumps(_causas_checklist_montagem(causas), ensure_ascii=False),
            "maquinas": maquinas,
        },
    )


@login_required
def conjuntos_inspecionados_montagem(request):
    """Tela de gestão das peças da montagem que geram (ou não) inspeção.

    Lista os conjuntos do cadastro de Carretas explodidas e cruza com a lista
    de ConjuntosInspecionados e com as células que sempre inspecionam, usando
    a mesma regra da finalização (apontamento_montagem/regras_inspecao.py).
    """
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    return render(
        request,
        "conjuntos_inspecionados.html",
        {
            "celulas_sempre": sorted(c.title() for c in CELULAS_SEMPRE_INSPECIONADAS),
        },
    )


def api_pecas_inspecao_montagem(request):
    """Cadastro das peças (conjuntos) da montagem e se cada uma gera inspeção.

    Base: conjuntos do cadastro de Carretas explodidas (conjunto_peca) que têm
    célula de montagem (coluna grupo2) - os sem célula são variantes de pintura
    e afins. Códigos da lista de inspeção fora disso também voltam, marcados
    com no_cadastro=False.
    Uma linha por código (chave normalizada, ver regras_inspecao.py).
    """
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Não autenticado"}, status=401)

    cadastrados = defaultdict(list)
    for conj in ConjuntosInspecionados.objects.all().order_by("id"):
        cadastrados[_chave_codigo_inspecao(conj.codigo)].append(conj)

    pecas = {}
    linhas = (
        CarretasExplodidas.objects.exclude(conjunto_peca__isnull=True)
        .exclude(conjunto_peca="")
        .exclude(grupo2__isnull=True)
        .exclude(grupo2="")
        .exclude(grupo2__iexact="nan")
        .values_list("conjunto_peca", "grupo2")
        .distinct()
    )
    for conjunto_peca, celula in linhas:
        codigo = _extrair_codigo_peca(conjunto_peca)
        chave = _chave_codigo_inspecao(codigo)
        if not chave:
            continue
        item = pecas.setdefault(chave, {
            "codigo": codigo,
            "descricao": _extrair_descricao_peca(conjunto_peca),
            "celulas": set(),
            "no_cadastro": True,
        })
        if not item["descricao"]:
            item["descricao"] = _extrair_descricao_peca(conjunto_peca)
        item["celulas"].add(celula.strip())

    for chave, conjs in cadastrados.items():
        if chave and chave not in pecas:
            pecas[chave] = {
                "codigo": conjs[0].codigo,
                "descricao": conjs[0].descricao,
                "celulas": set(),
                "no_cadastro": False,
            }

    dados = []
    for chave, item in pecas.items():
        na_lista = chave in cadastrados
        celulas = [{"nome": c, "sempre": celula_sempre_inspecionada(c)} for c in sorted(item["celulas"])]
        if na_lista:
            situacao = "lista"
        elif celulas and all(c["sempre"] for c in celulas):
            situacao = "celula"
        elif any(c["sempre"] for c in celulas):
            situacao = "parcial"
        else:
            situacao = "nao"
        dados.append({
            "chave": chave,
            "codigo": item["codigo"],
            "descricao": item["descricao"] or (cadastrados[chave][0].descricao if na_lista else ""),
            "celulas": celulas,
            "no_cadastro": item["no_cadastro"],
            "na_lista": na_lista,
            "situacao": situacao,
        })
    dados.sort(key=lambda d: d["codigo"])

    return JsonResponse({"pecas": dados})


def api_buscar_pecas_inspecao_montagem(request):
    """Busca para o "Adicionar código" da tela de peças inspecionadas.

    Procura (código ou descrição) nos conjuntos do cadastro de Carretas
    explodidas - inclusive os sem célula de montagem - e nas peças já
    apontadas na montagem. Até 30 resultados, um por código.
    """
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Não autenticado"}, status=401)

    termo = (request.GET.get("q") or "").strip()
    if len(termo) < 2:
        return JsonResponse({"resultados": []})

    na_lista = {_chave_codigo_inspecao(c) for c in ConjuntosInspecionados.objects.values_list("codigo", flat=True)}
    resultados = {}

    def adicionar(texto, origem):
        codigo = _extrair_codigo_peca(texto)
        chave = _chave_codigo_inspecao(codigo)
        if not chave:
            return
        item = resultados.setdefault(chave, {
            "codigo": codigo,
            "descricao": _extrair_descricao_peca(texto),
            "origens": [],
            "na_lista": chave in na_lista,
        })
        if not item["descricao"]:
            item["descricao"] = _extrair_descricao_peca(texto)
        if origem not in item["origens"]:
            item["origens"].append(origem)

    for texto in (
        CarretasExplodidas.objects.filter(conjunto_peca__icontains=termo)
        .values_list("conjunto_peca", flat=True).distinct()[:60]
    ):
        adicionar(texto, "Carretas explodidas")
    for texto in (
        PecasOrdemMontagem.objects.filter(peca__icontains=termo)
        .values_list("peca", flat=True).distinct()[:60]
    ):
        adicionar(texto, "Apontada na montagem")

    termo_up = termo.upper()
    dados = sorted(
        resultados.values(),
        key=lambda r: (not r["codigo"].upper().startswith(termo_up), r["codigo"]),
    )[:30]
    return JsonResponse({"resultados": dados})


def api_alterar_pecas_inspecao_montagem(request):
    """Inclui ou retira códigos da lista de peças inspecionadas da montagem.

    Body JSON: {"inspecionar": true|false, "itens": [{"codigo": "...", "descricao": "..."}]}
    Retirar apaga todos os cadastros com a mesma chave normalizada (ex.: 30340
    e 030340), já que a finalização compara pela chave.
    """
    if request.method != "POST":
        return resposta_erro("Método não permitido.", status=405)
    if not request.user.is_authenticated:
        return resposta_erro("Sessão expirada. Entre novamente.", status=401)
    try:
        body = json.loads(request.body or "{}")
    except ValueError:
        return resposta_erro("Dados inválidos.")

    inspecionar = body.get("inspecionar")
    itens = body.get("itens") or []
    if not isinstance(inspecionar, bool) or not isinstance(itens, list) or not itens:
        return resposta_erro("Selecione ao menos uma peça.")

    alvo = {}
    for it in itens:
        codigo = _normalizar_codigo_inspecao((it or {}).get("codigo"))
        chave = _chave_codigo_inspecao(codigo)
        if not chave:
            continue
        if len(codigo) > 55:
            return resposta_erro(f"Código muito longo: {codigo[:20]}...")
        descricao = str((it or {}).get("descricao") or "").strip()[:200] or codigo
        alvo.setdefault(chave, (codigo, descricao))
    if not alvo:
        return resposta_erro("Nenhum código válido.")

    with transaction.atomic():
        existentes = defaultdict(list)
        for conj in ConjuntosInspecionados.objects.select_for_update().all():
            existentes[_chave_codigo_inspecao(conj.codigo)].append(conj.id)

        if inspecionar:
            novos = [
                ConjuntosInspecionados(codigo=codigo, descricao=descricao)
                for chave, (codigo, descricao) in alvo.items()
                if chave not in existentes
            ]
            ConjuntosInspecionados.objects.bulk_create(novos)
            alterados = len(novos)
        else:
            ids = [i for chave in alvo for i in existentes.get(chave, [])]
            ConjuntosInspecionados.objects.filter(id__in=ids).delete()
            alterados = len([chave for chave in alvo if chave in existentes])

    logger.info(
        "pecas inspecao montagem: %s %s codigo(s) por %s: %s",
        "incluiu" if inspecionar else "retirou", alterados, request.user.username,
        ", ".join(c for c, _ in alvo.values())[:500],
    )
    codigos = [c for c, _ in alvo.values()]
    if len(codigos) == 1:
        mensagem = f"{codigos[0]} {'incluído na' if inspecionar else 'retirado da'} inspeção."
    else:
        mensagem = f"{alterados} código(s) {'incluído(s) na' if inspecionar else 'retirado(s) da'} inspeção."
    return resposta_ok(mensagem, alterados=alterados, inspecionar=inspecionar)


def add_remove_conjuntos_inspecionados(request, codigo=None):

    if request.method == "DELETE":

        try:
            conjunto = ConjuntosInspecionados.objects.filter(codigo=codigo)
            conjunto.delete()
            return JsonResponse({"status": "success"})
        except ConjuntosInspecionados.DoesNotExist:
            return JsonResponse(
                {"status": "error", "message": "Conjunto não encontrado"}, status=404
            )

    elif request.method == "POST":
        try:
            data = json.loads(request.body)
            codigo_peca = data.get("codigo")
            descricao = data.get("descricao")

            if not codigo_peca or not descricao:
                return JsonResponse({"error": "Campos obrigatórios"}, status=400)

            # Verificar se já existe o código
            if ConjuntosInspecionados.objects.filter(codigo=codigo_peca).exists():
                return JsonResponse({"error": "Código já existe"}, status=400)

            novo_conjunto = ConjuntosInspecionados.objects.create(
                codigo=codigo_peca, descricao=descricao
            )

            return JsonResponse(
                {
                    "success": "Conjunto adicionado com sucesso",
                    "codigo": novo_conjunto.codigo,
                    "descricao": novo_conjunto.descricao,
                },
                status=201,
            )

        except Exception as e:
            print("Erro ao adicionar conjunto:", e)
            return JsonResponse({"error": "Erro interno do servidor"}, status=500)
    else:
        return JsonResponse({"error": "Método não permitido"}, status=403)


def get_itens_inspecao_montagem(request):
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    # Nao materializa em set()/list(): DadosExecucaoInspecao e uma tabela
    # global (todos os setores), so cresce, e virar uma lista de milhares de
    # ids soltos num "NOT IN" inline deixava essa view cada vez mais lenta.
    # Passando o queryset direto, o Django gera uma subquery no SQL.
    inspecoes_ids = DadosExecucaoInspecao.objects.values_list("inspecao", flat=True)

    # Captura os parâmetros enviados na URL
    maquinas_filtradas = (
        request.GET.get("maquinas", "").split(",")
        if request.GET.get("maquinas")
        else []
    )

    data_inicio = request.GET.get("data_inicio", None)
    data_fim = request.GET.get("data_fim", None)

    pesquisa_filtrada = request.GET.get("pesquisar", None)
    pagina = int(request.GET.get("pagina", 1))  # Página atual, padrão é 1
    itens_por_pagina = 12  # Itens por página

    # Filtra os dados
    datas = Inspecao.objects.filter(pecas_ordem_montagem__isnull=False, pecas_ordem_montagem__qtd_boa__gt=0).exclude(
        id__in=inspecoes_ids
    )

    quantidade_total = datas.count()  # Total de itens sem filtro

    limitado_periodo_padrao = not (maquinas_filtradas or data_inicio or data_fim or pesquisa_filtrada)
    if limitado_periodo_padrao:
        datas = datas.filter(
            data_inspecao__gte=timezone.now() - timedelta(days=DIAS_PADRAO_LISTA)
        )

    if maquinas_filtradas:
        datas = datas.filter(
            pecas_ordem_montagem__ordem__maquina__nome__in=maquinas_filtradas
        )

    if not data_fim:
        data_fim = data_inicio

    # Filtra por dia inteiro usando lookup __date para não perder registros do dia
    if data_inicio and data_fim:
        datas = datas.filter(
            data_inspecao__date__gte=data_inicio, data_inspecao__date__lte=data_fim
        )
    elif data_inicio:
        datas = datas.filter(data_inspecao__date__gte=data_inicio)
    elif data_fim:
        datas = datas.filter(data_inspecao__date__lte=data_fim)

    if pesquisa_filtrada:
        pesquisa_filtrada = pesquisa_filtrada.lower()
        datas = datas.filter(pecas_ordem_montagem__peca__icontains=pesquisa_filtrada)

    datas = datas.select_related(
        "pecas_ordem_montagem",
        "pecas_ordem_montagem__ordem",
        "pecas_ordem_montagem__ordem__maquina",
        "pecas_ordem_montagem__operador",
    ).order_by("-id")

    # Paginação
    paginador = Paginator(datas, itens_por_pagina)
    pagina_obj = paginador.get_page(pagina)

    # Inspeções com "Salvar parcial" no servidor (selo "Parcial" no card)
    com_rascunho = ids_com_rascunho([data.id for data in pagina_obj])

    dados = []
    for data in pagina_obj:
        data_ajustada = data.data_inspecao - timedelta(hours=3)
        matricula_nome_operador = None

        if data.pecas_ordem_montagem.operador:
            matricula_nome_operador = f"{data.pecas_ordem_montagem.operador.matricula} - {data.pecas_ordem_montagem.operador.nome}"

        item = {
            "id": data.id,
            "parcial": data.id in com_rascunho,
            "data": data_ajustada.strftime("%d/%m/%Y %H:%M:%S"),
            "data_carga": (
                data.pecas_ordem_montagem.ordem.data_carga.strftime("%d/%m/%Y")
                if data.pecas_ordem_montagem.ordem.data_carga
                else ""
            ),
            "peca": data.pecas_ordem_montagem.peca,
            "maquina": data.pecas_ordem_montagem.ordem.maquina.nome,
            "qtd_apontada": data.pecas_ordem_montagem.qtd_boa,
            "operador": matricula_nome_operador,
        }

        dados.append(item)

    return JsonResponse(
        {
            "dados": dados,
            "total": quantidade_total,
            "total_filtrado": paginador.count,  # Total de itens após filtro
            "pagina_atual": pagina_obj.number,
            "total_paginas": paginador.num_pages,
            "limitado_dias": DIAS_PADRAO_LISTA if limitado_periodo_padrao else None,
        },
        status=200,
    )


def get_itens_reinspecao_montagem(request):
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    # Otimização 1: Consulta mais eficiente para reinspeções
    reinspecao_ids = Reinspecao.objects.filter(reinspecionado=False).values_list(
        "inspecao_id", flat=True
    )

    # Captura os filtros enviados pela URL
    maquinas_filtradas = (
        request.GET.get("maquinas", "").split(",")
        if request.GET.get("maquinas")
        else []
    )
    inspetores_filtrados = (
        request.GET.get("inspetores", "").split(",")
        if request.GET.get("inspetores")
        else []
    )

    data_inicio = request.GET.get("data_inicio", None)
    data_fim = request.GET.get("data_fim", None)

    pesquisa_filtrada = request.GET.get("pesquisar", None)
    pagina = int(request.GET.get("pagina", 1))
    itens_por_pagina = 12

    # Mantém a lógica original: traz tanto montagem quanto tanque
    query = Q(id__in=reinspecao_ids) & (Q(pecas_ordem_montagem__isnull=False) | Q(estanqueidade__isnull=False))

    limitado_periodo_padrao = not (
        maquinas_filtradas or inspetores_filtrados or data_inicio or data_fim or pesquisa_filtrada
    )
    if limitado_periodo_padrao:
        query &= Q(
            dadosexecucaoinspecao__data_execucao__gte=timezone.now() - timedelta(days=DIAS_PADRAO_LISTA)
        )

    if maquinas_filtradas:
        query &= Q(pecas_ordem_montagem__ordem__maquina__nome__in=maquinas_filtradas)

    # if data_filtrada:
    #     query &= Q(data_inspecao__date=data_filtrada)

    if data_inicio and not data_fim:
        data_fim = data_inicio

    try:
        if data_inicio:
            data_inicio = datetime.strptime(data_inicio, "%Y-%m-%d").date()
        if data_fim:
            data_fim = datetime.strptime(data_fim, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        data_inicio = None
        data_fim = None

    if data_inicio and data_fim:
        query &= Q(dadosexecucaoinspecao__data_execucao__date__gte=data_inicio) & Q(
            dadosexecucaoinspecao__data_execucao__date__lte=data_fim
        )
    elif data_inicio:
        query &= Q(dadosexecucaoinspecao__data_execucao__date__gte=data_inicio)
    elif data_fim:
        query &= Q(dadosexecucaoinspecao__data_execucao__date__lte=data_fim)


    if pesquisa_filtrada:
        pesquisa_filtrada = pesquisa_filtrada.lower()
        # Pesquisa tanto em peças de montagem quanto em estanqueidades
        query &= (Q(pecas_ordem_montagem__peca__icontains=pesquisa_filtrada) | 
                 Q(estanqueidade__peca__codigo__icontains=pesquisa_filtrada) |
                 Q(estanqueidade__peca__descricao__icontains=pesquisa_filtrada))

    if inspetores_filtrados:
        query &= Q(
            dadosexecucaoinspecao__inspetor__user__username__in=inspetores_filtrados
        )

    # Otimização: Pré-carregamento de relacionamentos para ambos os casos
    datas = (
        Inspecao.objects.filter(query)
        .select_related(
            "pecas_ordem_montagem",
            "pecas_ordem_montagem__ordem",
            "pecas_ordem_montagem__ordem__maquina",
            "estanqueidade",
            "estanqueidade__peca",  # Adicionado para carregar relacionamento com peça do tanque
        )
        .prefetch_related(
            "dadosexecucaoinspecao_set",
            "dadosexecucaoinspecao_set__inspetor",
            "dadosexecucaoinspecao_set__inspetor__user",
        )
        .order_by("-id")
    ).distinct()

    quantidade_total = Inspecao.objects.filter(
        id__in=reinspecao_ids
    ).filter(
        Q(pecas_ordem_montagem__isnull=False) | Q(estanqueidade__isnull=False)
    ).count()

    # Paginação
    paginador = Paginator(datas, itens_por_pagina)
    pagina_obj = paginador.get_page(pagina)

    # Processamento dos dados
    dados = []
    for data in pagina_obj:
        dados_execucao = data.dadosexecucaoinspecao_set.last()

        if dados_execucao:
            data_ajustada = dados_execucao.data_execucao - timedelta(hours=3)
            
            # Determina se é montagem ou tanque
            if data.pecas_ordem_montagem:
                # Item de montagem
                item = {
                    "id": data.id,
                    "tipo": "Montagem",
                    "data": data_ajustada.strftime("%d/%m/%Y %H:%M:%S"),
                    "data_carga": (
                        data.pecas_ordem_montagem.ordem.data_carga.strftime("%d/%m/%Y")
                        if data.pecas_ordem_montagem.ordem.data_carga
                        else ""
                    ),
                    "peca": data.pecas_ordem_montagem.peca,
                    "maquina": data.pecas_ordem_montagem.ordem.maquina.nome,
                    "conformidade": dados_execucao.conformidade,
                    "nao_conformidade": dados_execucao.nao_conformidade,
                    "inspetor": (
                        dados_execucao.inspetor.user.username
                        if dados_execucao.inspetor
                        else None
                    ),
                }
            else:
                # Item de tanque
                item = {
                    "id": data.id,
                    "tipo": "Tanque",
                    "data": data_ajustada.strftime("%d/%m/%Y %H:%M:%S"),
                    "data_carga": "",
                    "peca": f"{data.estanqueidade.peca.codigo} - {data.estanqueidade.peca.descricao}",
                    "maquina": "Tanque",  # Ou outro identificador apropriado
                    "conformidade": dados_execucao.conformidade,
                    "nao_conformidade": dados_execucao.nao_conformidade,
                    "inspetor": (
                        dados_execucao.inspetor.user.username
                        if dados_execucao.inspetor
                        else None
                    ),
                }
            
            dados.append(item)

    return JsonResponse(
        {
            "dados": dados,
            "total": quantidade_total,
            "total_filtrado": paginador.count,
            "pagina_atual": pagina_obj.number,
            "total_paginas": paginador.num_pages,
            "limitado_dias": DIAS_PADRAO_LISTA if limitado_periodo_padrao else None,
        },
        status=200,
    )


def get_itens_inspecionados_montagem(request):
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    # Ver comentario equivalente em get_itens_inspecao_montagem: passa o
    # queryset direto (sem materializar em set/list) pra virar subquery no SQL.
    # Exclui quem ainda esta pendente de reinspecao, pra nao aparecer nas duas abas ao mesmo tempo.
    reinspecoes_pendentes_ids = Reinspecao.objects.filter(reinspecionado=False).values_list(
        "inspecao", flat=True
    )
    inspecionados_ids = (
        DadosExecucaoInspecao.objects.exclude(inspecao__in=reinspecoes_pendentes_ids)
        .values_list("inspecao", flat=True)
    )

    # Captura os filtros aplicados pela URL
    maquinas_filtradas = (
        request.GET.get("maquinas", "").split(",")
        if request.GET.get("maquinas")
        else []
    )
    inspetores_filtrados = (
        request.GET.get("inspetores", "").split(",")
        if request.GET.get("inspetores")
        else []
    )

    status_conformidade_filtrados = (
        request.GET.get("status-conformidade", "").split(",")
        if request.GET.get("status-conformidade")
        else []
    )
    
    data_inicio = request.GET.get("data_inicio", None)
    data_fim = request.GET.get("data_fim", None)
    
    pesquisa_filtrada = request.GET.get("pesquisar", None)
    pagina = int(request.GET.get("pagina", 1))  # Página atual, padrão é 1
    itens_por_pagina = 12  # Itens por página

    # Filtra os dados
    datas = Inspecao.objects.filter(
        id__in=inspecionados_ids, pecas_ordem_montagem__isnull=False
    )

    quantidade_total = datas.count()  # Total de itens sem filtro

    if maquinas_filtradas:
        datas = datas.filter(
            pecas_ordem_montagem__ordem__maquina__nome__in=maquinas_filtradas
        ).distinct()

    # if data_filtrada:
    #     datas = datas.filter(
    #         dadosexecucaoinspecao__data_execucao__date=data_filtrada
    #     ).distinct()

    datas = datas.annotate(
        ultima_data_execucao=Max("dadosexecucaoinspecao__data_execucao")
    )

    if data_inicio and data_fim:
        datas = datas.filter(
            ultima_data_execucao__date__gte=data_inicio,
            ultima_data_execucao__date__lte=data_fim,
        ).order_by("-ultima_data_execucao")
    elif data_inicio:
        datas = datas.filter(
            ultima_data_execucao__date__gte=data_inicio
        ).order_by("-ultima_data_execucao")
    elif data_fim:
        datas = datas.filter(
            ultima_data_execucao__date__lte=data_fim
        ).order_by("-ultima_data_execucao")


    if pesquisa_filtrada:
        datas = datas.filter(
            pecas_ordem_montagem__peca__icontains=pesquisa_filtrada
        ).distinct()

    if inspetores_filtrados:
        datas = datas.filter(
            dadosexecucaoinspecao__inspetor__user__username__in=inspetores_filtrados
        ).distinct()

    # Filtro de status de conformidade
    if status_conformidade_filtrados:
        # Verifica os casos possíveis de combinação de filtros
        if set(status_conformidade_filtrados) == {"conforme", "nao_conforme"}:
            pass
        elif "conforme" in status_conformidade_filtrados:
            # Apenas itens conformes (nao_conformidades = 0) E num_execucao=0
            datas = datas.filter(
                dadosexecucaoinspecao__nao_conformidade=0,
                dadosexecucaoinspecao__num_execucao=0,
            )
        elif "nao_conforme" in status_conformidade_filtrados:
            # Apenas itens não conformes (nao_conformidades > 0) E num_execucao=0
            datas = datas.filter(
                dadosexecucaoinspecao__nao_conformidade__gt=0,
                dadosexecucaoinspecao__num_execucao=0,
            )

    # Filtro "Reinspecionadas": so as que passaram pela reinspecao de fato -
    # concluida e com execucao de reinspecao (num_execucao > 0). Fica de fora a
    # reinspecao fechada automaticamente quando a peca vai pra sucata.
    if request.GET.get("reinspecionadas") == "1":
        datas = datas.filter(
            id__in=Reinspecao.objects.filter(reinspecionado=True).values("inspecao")
        ).filter(
            id__in=DadosExecucaoInspecao.objects.filter(num_execucao__gt=0).values("inspecao")
        )

    datas = datas.select_related(
        "pecas_ordem_montagem",
        "pecas_ordem_montagem__ordem",
        "pecas_ordem_montagem__ordem__maquina",
        "pecas_ordem_montagem__operador",
    ).order_by("-ultima_data_execucao")

    # Paginação
    paginador = Paginator(datas, itens_por_pagina)
    pagina_obj = paginador.get_page(pagina)

    dados_execucao = DadosExecucaoInspecao.objects.filter(
        inspecao__in=pagina_obj
    ).select_related(
        "inspecao", "inspetor__user", "inspecao__pecas_ordem_montagem__ordem__maquina"
    ).order_by("data_execucao")

    # Cria um dicionário para mapear inspecao_id para seus dados de execução.
    # Itera em ordem crescente de data_execucao e vai sobrescrevendo, entao
    # a ultima escrita por inspecao_id e sempre a execucao mais recente (ex:
    # a reinspecao, quando existir, prevalece sobre a inspecao original).
    dados_execucao_dict = {de.inspecao_id: de for de in dados_execucao}

    dados = []
    for data in pagina_obj:
        de = dados_execucao_dict.get(data.id)

        if de:
            data_ajustada = de.data_execucao - timedelta(hours=3)
            possui_nao_conformidade = de.nao_conformidade > 0 or de.num_execucao > 0

            item = {
                "id": data.id,
                "id_dados_execucao": de.id,
                "data": data_ajustada.strftime("%d/%m/%Y %H:%M:%S"),
                "data_carga": (
                    data.pecas_ordem_montagem.ordem.data_carga.strftime("%d/%m/%Y")
                    if data.pecas_ordem_montagem.ordem.data_carga
                    else ""
                ),
                "peca": data.pecas_ordem_montagem.peca,
                "qtd_produzida": data.pecas_ordem_montagem.qtd_boa,
                "qtd_inspecionada": de.nao_conformidade + de.conformidade,
                "maquina": data.pecas_ordem_montagem.ordem.maquina.nome,
                "inspetor": de.inspetor.user.username if de.inspetor else None,
                "possui_nao_conformidade": possui_nao_conformidade,
                "conformidade": de.conformidade,
                "nao_conformidade": de.nao_conformidade,
            }

            dados.append(item)

    return JsonResponse(
        {
            "dados": dados,
            "total": quantidade_total,
            "total_filtrado": paginador.count,  # Total de itens após filtro
            "pagina_atual": pagina_obj.number,
            "total_paginas": paginador.num_pages,
        },
        status=200,
    )


def get_historico_montagem(request, id):
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    # Otimiza a consulta usando select_related para trazer dados relacionados
    dados = (
        DadosExecucaoInspecao.objects.filter(inspecao__id=id)
        .select_related("inspetor__user")
        .order_by("-id")
    )

    # Usa list comprehension para construir a lista de histórico
    list_history = [
        {
            "id": dado.id,
            "id_inspecao": id,
            "data_execucao": (dado.data_execucao - timedelta(hours=3)).strftime(
                "%d/%m/%Y %H:%M:%S"
            ),
            "num_execucao": dado.num_execucao,
            "conformidade": dado.conformidade,
            "nao_conformidade": dado.nao_conformidade,
            "inspetor": dado.inspetor.user.username,  # Já está otimizado com select_related
        }
        for dado in dados
    ]

    return JsonResponse({"history": list_history}, status=200)


def get_historico_causas_montagem(request, id):
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    causas_nao_conformidade = CausasNaoConformidade.objects.filter(
        dados_execucao__id=id
    ).prefetch_related("causa", "arquivos")

    causas_dict = defaultdict(
        lambda: {
            "id_cnc": None,
            "nomes": [],
            "setor": None,
            "quantidade": None,
            "imagens": [],
        }
    )

    for cnc in causas_nao_conformidade:
        for causa in cnc.causa.all():
            if causas_dict[cnc.id]["id_cnc"] is None:
                causas_dict[cnc.id]["id_cnc"] = cnc.id
                causas_dict[cnc.id]["setor"] = causa.setor
                causas_dict[cnc.id]["quantidade"] = cnc.quantidade
                causas_dict[cnc.id]["imagens"] = [
                    {"id": arquivo.id, "url": arquivo.arquivo.url}
                    for arquivo in cnc.arquivos.all()
                ]
            causas_dict[cnc.id]["nomes"].append(causa.nome)

    causas_list = list(causas_dict.values())

    print(causas_list)

    return JsonResponse({"causas": causas_list}, status=200)


def _erro_foto_obrigatoria_montagem(request, prefixo_causas, prefixo_quantidade, prefixo_imagens, prefixo_fotos_rascunho=None):
    """Toda nao conformidade da montagem exige foto: cada causa enviada
    precisa de ao menos uma imagem por unidade que falhou (a tela agrega as
    unidades por causa). Fotos ja salvas no "Salvar parcial"
    (prefixo_fotos_rascunho) contam. Devolve a mensagem de erro ou None."""
    try:
        total = int(request.POST.get("quantidade-total-causas") or 0)
    except ValueError:
        total = 0

    sem_foto = []
    for i in range(1, total + 1):
        try:
            quantidade = int(request.POST.get(f"{prefixo_quantidade}{i}") or 0)
        except ValueError:
            quantidade = 0
        fotos = len(request.FILES.getlist(f"{prefixo_imagens}{i}"))
        if prefixo_fotos_rascunho:
            fotos += len(request.POST.getlist(f"{prefixo_fotos_rascunho}{i}"))
        if fotos < max(quantidade, 1):
            nomes = Causas.objects.filter(
                id__in=request.POST.getlist(f"{prefixo_causas}{i}")
            ).values_list("nome", flat=True)
            sem_foto.append(", ".join(nomes) or f"causa {i}")

    if sem_foto:
        return "Foto obrigatória em toda não conformidade. Faltando em: " + "; ".join(sem_foto) + "."
    return None


def envio_inspecao_montagem(request):
    if request.method != "POST":
        return JsonResponse({"error": "Método não permitido!"}, status=405)

    id_inspecao = request.POST.get("id-inspecao-montagem")

    if DadosExecucaoInspecao.objects.filter(inspecao__pk=id_inspecao).exists():
        return JsonResponse({"error": "Item já inspecionado."}, status=400)

    # fotos_rascunho_N = fotos ja salvas no "Salvar parcial"
    erro_foto = _erro_foto_obrigatoria_montagem(request, "causas_", "quantidade_", "imagens_", "fotos_rascunho_")
    if erro_foto:
        return JsonResponse({"error": erro_foto}, status=400)

    try:
        with transaction.atomic():
            data_inspecao = request.POST.get("data-inspecao-montagem")
            conformidade = request.POST.get("conformidade-inspecao-montagem")
            inspetor_id = request.POST.get("inspetor-inspecao-montagem")
            nao_conformidade = request.POST.get("nao-conformidade-inspecao-montagem")
            observacao = request.POST.get("observacao-inspecao-montagem")
            quantidade_total_causas = int(
                request.POST.get("quantidade-total-causas", 0)
            )

            # Convertendo a string para um objeto datetime
            data_ajustada = timezone.make_aware(datetime.fromisoformat(data_inspecao))
            if data_ajustada > timezone.now():
                return JsonResponse({"error": "A data da inspeção não pode ser maior que hoje."}, status=400)

            # Obtém a inspeção e o inspetor
            inspecao = Inspecao.objects.get(id=id_inspecao)
            inspetor = Profile.objects.get(user__pk=inspetor_id)

            # Cria uma instância de DadosExecucaoInspecao
            dados_execucao = DadosExecucaoInspecao(
                inspecao=inspecao,
                inspetor=inspetor,
                data_execucao=data_ajustada,
                conformidade=int(conformidade),
                nao_conformidade=int(nao_conformidade),
                observacao=observacao,
            )
            dados_execucao.save()

            # Verifica se há não conformidade
            if int(nao_conformidade) > 0:
                # Cria uma instância de Reinspecao
                reinspecao = Reinspecao(inspecao=inspecao, reinspecionado=False)
                reinspecao.save()

                # Itera sobre todas as causas (causas_1, causas_2, etc.)
                for i in range(1, quantidade_total_causas + 1):
                    causas = request.POST.getlist(f"causas_{i}")  # Lista de causas
                    quantidade = request.POST.get(f"quantidade_{i}")
                    imagens = request.FILES.getlist(f"imagens_{i}")  # Lista de arquivos

                    # Obtém todas as causas de uma vez
                    causas_objs = Causas.objects.filter(id__in=causas)
                    causa_nao_conformidade = CausasNaoConformidade.objects.create(
                        dados_execucao=dados_execucao, quantidade=int(quantidade)
                    )
                    causa_nao_conformidade.causa.add(*causas_objs)

                    # Itera sobre cada imagem
                    for imagem in imagens:
                        ArquivoCausa.objects.create(
                            causa_nao_conformidade=causa_nao_conformidade,
                            arquivo=imagem,
                        )

                    # Fotos ja salvas no "Salvar parcial": reaproveita o arquivo
                    anexar_fotos_rascunho(
                        inspecao, causa_nao_conformidade, request.POST.getlist(f"fotos_rascunho_{i}")
                    )

            encerrar_rascunho(inspecao, dados_execucao)

        return JsonResponse({"success": True})

    except Exception as e:
        return JsonResponse({"error": "Erro"}, status=400)


def rascunho_inspecao_montagem(request, id):
    """"Salvar parcial" da inspeção de montagem, guardado no servidor pra
    continuar de qualquer aparelho."""
    inspecao = get_object_or_404(Inspecao, pk=id, pecas_ordem_montagem__isnull=False)
    return responder_rascunho(request, inspecao)


def envio_reinspecao_montagem(request):
    if request.method != "POST":
        return JsonResponse({"error": "Método não permitido!"}, status=405)

    erro_foto = _erro_foto_obrigatoria_montagem(
        request, "causas_reinspecao_", "quantidade_reinspecao_", "imagens_reinspecao_"
    )
    if erro_foto:
        return JsonResponse({"error": erro_foto}, status=400)

    try:
        with transaction.atomic():
            id_inspecao = request.POST.get("id-reinspecao-montagem")
            data_inspecao = request.POST.get("data-reinspecao-montagem")
            conformidade = request.POST.get("conformidade-reinspecao-montagem")
            inspetor = request.POST.get("inspetor-reinspecao-montagem")
            nao_conformidade = request.POST.get("nao-conformidade-reinspecao-montagem")
            quantidade_total_causas = request.POST.get("quantidade-total-causas")
            observacao = request.POST.get("observacao-reinspecao-montagem")

            data_ajustada = timezone.make_aware(datetime.fromisoformat(data_inspecao))
            if data_ajustada > timezone.now():
                return JsonResponse({"error": "A data da inspeção não pode ser maior que hoje."}, status=400)

            inspecao = Inspecao.objects.get(id=id_inspecao)
            inspetor = Profile.objects.get(user__pk=inspetor)

            dados_execucao = DadosExecucaoInspecao(
                inspecao=inspecao,
                inspetor=inspetor,
                data_execucao=data_ajustada,
                conformidade=int(conformidade),
                nao_conformidade=int(nao_conformidade),
                observacao=observacao,
            )
            dados_execucao.save()

            if int(nao_conformidade) > 0:

                for i in range(1, int(quantidade_total_causas) + 1):
                    causas = request.POST.getlist(
                        f"causas_reinspecao_{i}"
                    )  # Lista de causas
                    quantidade = request.POST.get(f"quantidade_reinspecao_{i}")
                    imagens = request.FILES.getlist(
                        f"imagens_reinspecao_{i}"
                    )  # Lista de arquivos

                    # Obtém todas as causas de uma vez
                    causas_objs = Causas.objects.filter(id__in=causas)
                    causa_nao_conformidade = CausasNaoConformidade.objects.create(
                        dados_execucao=dados_execucao, quantidade=int(quantidade)
                    )
                    causa_nao_conformidade.causa.add(*causas_objs)

                    # Itera sobre cada imagem
                    for imagem in imagens:
                        ArquivoCausa.objects.create(
                            causa_nao_conformidade=causa_nao_conformidade,
                            arquivo=imagem,
                        )

            # A reinspecao e a ultima etapa: encerra a fila mesmo se ainda
            # houver nao conformidade residual, nao devolve pra reinspecionar de novo.
            reinspecao = Reinspecao.objects.filter(inspecao=inspecao).first()
            if reinspecao:
                reinspecao.reinspecionado = True
                reinspecao.save()

        return JsonResponse({"success": True})

    except Exception as e:
        return JsonResponse({"error": e}, status=400)


### dashboard montagem ###


def dashboard_montagem(request):

    return render(request, "dashboard/montagem.html")


def indicador_montagem_analise_temporal(request):
    data_inicio = request.GET.get("data_inicio")
    data_fim = request.GET.get("data_fim")

    try:
        if data_inicio:
            data_inicio = datetime.strptime(data_inicio, "%Y-%m-%d")
        if data_fim:
            # +1 dia porque "data" e um timestamp com hora real: BETWEEN com
            # data_fim na meia-noite virava um intervalo de largura zero
            # quando data_inicio == data_fim (so casaria com um registro
            # gravado exatamente as 00:00:00), zerando os contadores pra
            # filtro de 1 dia so. Com o dia seguinte de limite superior
            # (exclusivo), o dia escolhido inteiro fica coberto.
            data_fim = datetime.strptime(data_fim, "%Y-%m-%d") + timedelta(days=1)
    except ValueError:
        return JsonResponse(
            {"erro": "Formato de data inválido. Use YYYY-MM-DD."}, status=400
        )

    sql = """
    WITH producao_total AS (
        SELECT
            EXTRACT(YEAR FROM data) AS ano,
            EXTRACT(MONTH FROM data) AS mes,
            SUM(qtd_boa) AS total_produzido
        FROM apontamento_v2.apontamento_montagem_pecasordem
        WHERE qtd_boa IS NOT NULL
            AND data >= %(data_inicio)s AND data < %(data_fim)s
        GROUP BY EXTRACT(YEAR FROM data), EXTRACT(MONTH FROM data)
    ),
    inspecoes_total AS (
        SELECT
            EXTRACT(YEAR FROM amp.data) AS ano,
            EXTRACT(MONTH FROM amp.data) AS mes,
            SUM(dei.conformidade) AS total_conforme,
            SUM(dei.nao_conformidade) AS total_nao_conforme
        FROM apontamento_v2.apontamento_montagem_pecasordem amp
        INNER JOIN apontamento_v2.inspecao_inspecao i ON i.pecas_ordem_montagem_id = amp.id
        INNER JOIN apontamento_v2.inspecao_dadosexecucaoinspecao dei ON dei.inspecao_id = i.id
        WHERE amp.data >= %(data_inicio)s AND amp.data < %(data_fim)s
        GROUP BY EXTRACT(YEAR FROM amp.data), EXTRACT(MONTH FROM amp.data)
    )
    SELECT 
        concat(p.ano, '-', p.mes) as mes,
        p.total_produzido,
        (COALESCE(i.total_conforme, 0) - COALESCE(i.total_nao_conforme, 0)) AS total_conforme,
        COALESCE(i.total_nao_conforme, 0) AS total_nao_conforme
    FROM producao_total p
    LEFT JOIN inspecoes_total i ON p.ano = i.ano AND p.mes = i.mes
    ORDER BY p.ano, p.mes;
    """

    with connection.cursor() as cursor:
        cursor.execute(
            sql,
            {
                "data_inicio": data_inicio,
                "data_fim": data_fim,
            },
        )
        rows = cursor.fetchall()

    resultado = []
    for row in rows:
        mes, qtd_produzida, soma_conformidade, soma_nao_conformidade = row
        qtd_inspecionada = soma_conformidade + soma_nao_conformidade
        taxa_nc = (
            (soma_nao_conformidade / soma_conformidade) if soma_conformidade else 0
        )

        resultado.append(
            {
                "mes": mes,
                "qtd_peca_produzida": qtd_produzida or 0,
                "qtd_peca_inspecionada": qtd_inspecionada or 0,
                "taxa_nao_conformidade": round(taxa_nc, 4),
            }
        )

    return JsonResponse(resultado, safe=False)


def indicador_montagem_resumo_analise_temporal(request):
    data_inicio = request.GET.get("data_inicio")
    data_fim = request.GET.get("data_fim")

    try:
        if data_inicio:
            data_inicio = datetime.strptime(data_inicio, "%Y-%m-%d")
        if data_fim:
            # Ver comentario equivalente em indicador_montagem_analise_temporal:
            # +1 dia (limite superior exclusivo) pra cobrir o dia inteiro em
            # vez de so o instante da meia-noite.
            data_fim = datetime.strptime(data_fim, "%Y-%m-%d") + timedelta(days=1)
    except ValueError:
        return JsonResponse(
            {"erro": "Formato de data inválido. Use YYYY-MM-DD."}, status=400
        )

    sql = """
    WITH producao_total AS (
    SELECT
        EXTRACT(YEAR FROM data) AS ano,
        EXTRACT(MONTH FROM data) AS mes,
        SUM(qtd_boa) AS total_produzido
    FROM apontamento_v2.apontamento_montagem_pecasordem
    WHERE qtd_boa IS NOT NULL
        AND data >= %(data_inicio)s AND data < %(data_fim)s
    GROUP BY EXTRACT(YEAR FROM data), EXTRACT(MONTH FROM data)
    ),
    inspecoes_total AS (
        SELECT
            EXTRACT(YEAR FROM app.data) AS ano,
            EXTRACT(MONTH FROM app.data) AS mes,
            SUM(dei.conformidade) AS total_conforme,
            SUM(dei.nao_conformidade) AS total_nao_conforme
        FROM apontamento_v2.apontamento_montagem_pecasordem app
        INNER JOIN apontamento_v2.inspecao_inspecao i ON i.pecas_ordem_montagem_id = app.id
        INNER JOIN apontamento_v2.inspecao_dadosexecucaoinspecao dei ON dei.inspecao_id = i.id
        WHERE app.data >= %(data_inicio)s AND app.data < %(data_fim)s
        GROUP BY EXTRACT(YEAR FROM app.data), EXTRACT(MONTH FROM app.data)
    ),
    -- peças que geraram inspeção ao finalizar (código na lista de conjuntos
    -- inspecionados ou célula que sempre inspeciona): base do percentual
    -- "proporcional" do quadro do topo da tela de inspeção
    elegiveis_total AS (
        SELECT
            EXTRACT(YEAR FROM app.data) AS ano,
            EXTRACT(MONTH FROM app.data) AS mes,
            SUM(app.qtd_boa) AS total_elegivel
        FROM apontamento_v2.apontamento_montagem_pecasordem app
        WHERE app.qtd_boa IS NOT NULL
            AND app.data >= %(data_inicio)s AND app.data < %(data_fim)s
            AND EXISTS (
                SELECT 1 FROM apontamento_v2.inspecao_inspecao i
                WHERE i.pecas_ordem_montagem_id = app.id
            )
        GROUP BY EXTRACT(YEAR FROM app.data), EXTRACT(MONTH FROM app.data)
    )
    SELECT 
        p.ano,
        p.mes,
        p.total_produzido,
        COALESCE(e.total_elegivel, 0) AS total_elegivel,
        (COALESCE(i.total_conforme, 0) - COALESCE(i.total_nao_conforme, 0)) AS total_conforme,
        COALESCE(i.total_nao_conforme, 0) AS total_nao_conforme
    FROM producao_total p
    LEFT JOIN inspecoes_total i ON p.ano = i.ano AND p.mes = i.mes
    LEFT JOIN elegiveis_total e ON p.ano = e.ano AND p.mes = e.mes
    ORDER BY p.ano, p.mes;
    """

    with connection.cursor() as cursor:
        cursor.execute(
            sql,
            {
                "data_inicio": data_inicio,
                "data_fim": data_fim,
            },
        )
        rows = cursor.fetchall()

    resultado = []
    for row in rows:
        ano, mes_num, total_prod, total_elegivel, total_conf, total_nc = row
        total_insp = total_nc + total_conf
        perc_insp = (total_insp / total_prod) * 100 if total_prod else 0

        resultado.append(
            {
                "Data": f"{int(ano)}-{int(mes_num):02}",
                "N° de peças produzidas": int(total_prod or 0),
                "N° de peças que geram inspeção": int(total_elegivel or 0),
                "N° de inspeções": int(total_insp or 0),
                "N° de não conformidades": int(total_nc or 0),
                "% de inspeção": f"{perc_insp:.2f} %",
            }
        )

    return JsonResponse(resultado, safe=False)


def causas_nao_conformidade_mensal_montagem(request):
    # Obtém parâmetros de data da requisição
    data_inicio = request.GET.get("data_inicio")
    data_fim = request.GET.get("data_fim")

    try:
        if data_inicio:
            data_inicio = datetime.strptime(data_inicio, "%Y-%m-%d")
        if data_fim:
            data_fim = datetime.strptime(data_fim, "%Y-%m-%d")
    except ValueError:
        return JsonResponse(
            {"erro": "Formato de data inválido. Use YYYY-MM-DD."}, status=400
        )

    # Filtra os dados para o setor de montagem
    queryset = (
        CausasNaoConformidade.objects.filter(
            dados_execucao__inspecao__pecas_ordem_montagem__isnull=False,
            causa__setor="montagem",  # Filtra apenas causas do setor de montagem
        )
        .select_related(
            "dados_execucao",
            "dados_execucao__inspecao",
            "dados_execucao__inspecao__pecas_ordem_montagem",
        )
        .prefetch_related("causa")
        .distinct()
    )

    # Aplica filtros de data se fornecidos
    if data_inicio:
        queryset = queryset.filter(
            dados_execucao__inspecao__data_inspecao__date__gte=data_inicio.date()
        )
    if data_fim:
        queryset = queryset.filter(
            dados_execucao__inspecao__data_inspecao__date__lte=data_fim.date()
        )

    resultados = queryset.order_by("dados_execucao__inspecao__data_inspecao", "id")

    # Formata os resultados para JSON
    dados_formatados = []
    for item in resultados:
        causas = [c.nome for c in item.causa.all()]
        dados_formatados.append(
            {
                "data": item.dados_execucao.inspecao.data_inspecao.strftime("%Y-%m"),
                "peca": item.dados_execucao.inspecao.pecas_ordem_montagem.peca,
                "causa": ", ".join(causas),
                "causas": causas,
                "quantidade": item.quantidade,
                "setor": "montagem",
            }
        )

    return JsonResponse(dados_formatados, safe=False)


def imagens_nao_conformidade_montagem(request):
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
        dados_execucao__data_execucao__isnull=False,
        dados_execucao__inspecao__pecas_ordem_montagem__isnull=False,  # filtro para montagem
    ).prefetch_related("causa", "arquivos")

    if data_inicio:
        queryset = queryset.filter(dados_execucao__data_execucao__gte=data_inicio)
    if data_fim:
        queryset = queryset.filter(dados_execucao__data_execucao__lte=data_fim)

    resultado = []
    for item in queryset:
        date = item.dados_execucao.data_execucao - timedelta(hours=3)
        data_execucao = date.strftime("%Y-%m-%d %H:%M:%S")
        causas = [c.nome for c in item.causa.all()]
        arquivos = [
            arquivo.arquivo.url for arquivo in item.arquivos.all() if arquivo.arquivo
        ]

        for url in arquivos:
            resultado.append(
                {
                    "data_execucao": data_execucao,
                    "causas": causas,
                    "quantidade": item.quantidade,
                    "arquivo_url": url,
                }
            )

    return JsonResponse(resultado, safe=False)
