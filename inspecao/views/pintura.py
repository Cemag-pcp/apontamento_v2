from django.shortcuts import render, get_object_or_404
from django.http import HttpResponse, JsonResponse
from django.core.paginator import Paginator
from django.db.models import Q, Max, F
from django.db import transaction
from django.utils import timezone
from django.db import connection

from apontamento_pintura.models import Retrabalho, PecasOrdem
from ..models import (
    RegistroLimpezaPintura,
    RegistroLimpezaPinturaEtapa,
    RegistroLimpezaPinturaMaterial,
    Inspecao,
    DadosExecucaoInspecao,
    Reinspecao,
    Causas,
    CausasNaoConformidade,
    ArquivoCausa,
    ArquivoConformidade,
    AnaliseBanhoEzinger,
)
from .rascunho import (
    anexar_fotos_rascunho,
    encerrar_rascunho,
    ids_com_rascunho,
    responder_rascunho,
)
from core.models import Profile

from datetime import datetime, timedelta
from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import csv
import json

from storages.backends.s3boto3 import S3Boto3Storage


EZINGER_ALVO_AK_L95 = Decimal("6.00")
EZINGER_CAPACIDADE_AK_L95 = Decimal("5950")
EZINGER_FATOR_AK_L95 = Decimal("1.53")
EZINGER_PERCENTUAL_ADITIVO = Decimal("0.15")
EZINGER_ALVO_M_FE_212 = Decimal("1.20")
EZINGER_CAPACIDADE_M_FE_212 = Decimal("3950")
EZINGER_FATOR_M_FE_212 = Decimal("0.23")


def _calcular_adicao_percentual(valor_percentual_atual, alvo_percentual, capacidade):
    diferenca_percentual = abs(
        (valor_percentual_atual / Decimal("100")) - (alvo_percentual / Decimal("100"))
    )
    return _round_decimal(diferenca_percentual * capacidade)


def _round_decimal(value):
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _parse_decimal(value):
    if value is None or value == "":
        raise InvalidOperation
    return Decimal(str(value).replace(",", "."))


def _decimal_to_float(value):
    return float(value) if value is not None else None


def _calcular_analise_banho(amostras_desengraxante, amostras_fosfatizante):
    desengraxante_acumulado = _round_decimal(sum(amostras_desengraxante))
    media_desengraxante = _round_decimal(
        sum(amostras_desengraxante) / Decimal(len(amostras_desengraxante))
    )
    ak_l95_atual = _round_decimal(media_desengraxante * EZINGER_FATOR_AK_L95)

    fosfatizante_acumulado = _round_decimal(sum(amostras_fosfatizante))
    media_fosfatizante = _round_decimal(
        sum(amostras_fosfatizante) / Decimal(len(amostras_fosfatizante))
    )
    m_fe_212_atual = _round_decimal(media_fosfatizante * EZINGER_FATOR_M_FE_212)

    ak_l95_adicionar = None
    aditivo_adicionar = None
    if ak_l95_atual < EZINGER_ALVO_AK_L95:
        ak_l95_adicionar = _calcular_adicao_percentual(
            ak_l95_atual,
            EZINGER_ALVO_AK_L95,
            EZINGER_CAPACIDADE_AK_L95,
        )
        aditivo_adicionar = _round_decimal(
            ak_l95_adicionar * EZINGER_PERCENTUAL_ADITIVO
        )

    m_fe_212_adicionar = None
    if m_fe_212_atual < EZINGER_ALVO_M_FE_212:
        m_fe_212_adicionar = _calcular_adicao_percentual(
            m_fe_212_atual,
            EZINGER_ALVO_M_FE_212,
            EZINGER_CAPACIDADE_M_FE_212,
        )

    return {
        "desengraxante_media": media_desengraxante,
        "desengraxante_acumulado": desengraxante_acumulado,
        "ak_l95_atual": ak_l95_atual,
        "fosfatizante_media": media_fosfatizante,
        "fosfatizante_acumulado": fosfatizante_acumulado,
        "m_fe_212_atual": m_fe_212_atual,
        "ak_l95_adicionar": ak_l95_adicionar,
        "aditivo_adicionar": aditivo_adicionar,
        "m_fe_212_adicionar": m_fe_212_adicionar,
    }


# Checklist da inspeção de pintura: 3 grupos (OK / Ñ OK por unidade); no
# Ñ OK o inspetor escolhe uma ou mais falhas do grupo. Cada falha é
# (nome exibido, nome da causa no cadastro): a causa é achada pelo nome
# (sem diferenciar maiúsculas), porque os ids mudam entre bancos. Só o nome
# exibido muda; o que fica gravado continua sendo a causa do cadastro.
# As demais causas da pintura (antigo item "Outros") saem do formulário, mas
# continuam no cadastro e no histórico.
GRUPOS_CHECKLIST_PINTURA = [
    ("Brilho e Tonalidade", [
        ("Peça fosca", "Brilho"),
        ("Cor errada", "Cor errada"),
        ("Tonalidade divergente", "Tonalidade"),
    ]),
    ("Aplicação, cobertura e aderência de tinta", [
        ("Camada baixa", "Camada Baixa"),
        ("Casca de laranja", "Casca de Laranja"),
        ("Escorrimento", "Escorrimento"),
        ("Olho de peixe", "Olho de Peixe"),
        ("Desplacamento", "Desplacamento"),
    ]),
    ("Acabamento final da peça", [
        ("Contaminação", "Contaminação"),
        ("Marcação na peça", "Marcação de Peça"),
        ("Corrosão na chapa", "Corrosão"),
        ("Empoeiramento", "Empoeiramento"),
        ("Marcação por óleo ou água", "Marcação por Óleo ou Água"),
        ("Amassado", "Amassando"),
        ("Respingo de solda", "Respingo de Solda"),
    ]),
]


def _causas_checklist_pintura(list_causas):
    """{"grupos": [{"nome", "causas": [{"id", "nome"}]}]} com o nome de
    exibição de cada falha. Falha sem causa no cadastro fica de fora."""
    por_nome = {c["nome"].strip().casefold(): c for c in list_causas}
    grupos = []
    for nome_grupo, falhas in GRUPOS_CHECKLIST_PINTURA:
        causas = [
            {"id": por_nome[cadastro.casefold()]["id"], "nome": exibido}
            for exibido, cadastro in falhas
            if cadastro.casefold() in por_nome
        ]
        if causas:
            grupos.append({"nome": nome_grupo, "causas": causas})
    return {"grupos": grupos}


def inspecao_pintura(request):

    users = Profile.objects.filter(
        tipo_acesso="inspetor", permissoes__nome="inspecao/pintura"
    )
    causas = Causas.objects.filter(setor="pintura")

    cores = ["Amarelo", "Azul", "Cinza", "Laranja", "Verde", "Vermelho"]
    tipos_tinta = ["PÓ", "PU"]

    list_causas = [{"id": causa.id, "nome": causa.nome} for causa in causas]

    lista_inspetores = [
        {"nome_usuario": user.user.username, "id": user.user.id} for user in users
    ]

    user_profile = Profile.objects.filter(user=request.user).first() if request.user.is_authenticated else None
    if (
        user_profile
        and user_profile.tipo_acesso == "inspetor"
        and user_profile.permissoes.filter(nome="inspecao/pintura").exists()
    ):
        inspetor_logado = {"nome_usuario": request.user.username, "id": request.user.id}
    else:
        inspetor_logado = None

    return render(
        request,
        "inspecao_pintura.html",
        {
            "inspetor_logado": inspetor_logado,
            "inspetores": lista_inspetores,
            "causas": list_causas,
            # checklist OK / Ñ OK por unidade no modal de inspeção (como na montagem)
            "causas_checklist_json": json.dumps(_causas_checklist_pintura(list_causas), ensure_ascii=False),
            "cores": cores,
            "tipos_tinta": tipos_tinta,
        },
    )


def inspecao_banhos_ezinger(request):
    return render(request, "inspecao_banhos_ezinger.html")


def registro_limpeza_pintura(request):
    users = Profile.objects.filter(
        tipo_acesso="inspetor", permissoes__nome="inspecao/pintura"
    ).select_related("user")
    lista_inspetores = [
        {"nome_usuario": user.user.username, "id": user.id} for user in users
    ]

    # inspetor logado já vem selecionado no modal
    perfil = Profile.objects.filter(user=request.user).first() if request.user.is_authenticated else None
    inspetor_logado = perfil.id if perfil and any(i["id"] == perfil.id for i in lista_inspetores) else None

    return render(
        request,
        "registro_limpeza_pintura.html",
        {
            "inspetores": lista_inspetores,
            "inspetor_logado": inspetor_logado,
            "processos": RegistroLimpezaPintura.PROCESSO_CHOICES,
        },
    )


def pecas_registro_limpeza_pintura(request):
    """Peças da pintura (já pintadas ou não) para o campo Material: uma opção
    por peça + ordem da pintura (com a cor e a data de carga da ordem), as
    cargas mais recentes primeiro. Formato do select2: {"results": [{"id", "text", ...}]}."""
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    pecas = PecasOrdem.objects.all()
    termo = request.GET.get("q", "").strip()
    if termo:
        pecas = pecas.filter(peca__icontains=termo)

    pecas = (
        pecas.values("peca", "ordem_id", "ordem__ordem", "ordem__cor", "ordem__data_carga")
        .annotate(ultima=Max("data"))
        .order_by(
            F("ordem__data_carga").desc(nulls_last=True),
            F("ultima").desc(nulls_last=True),
        )[:30]
    )

    resultados = []
    for p in pecas:
        data_carga = p["ordem__data_carga"]
        resultados.append({
            "id": f'{p["ordem_id"]}|{p["peca"]}',
            "text": p["peca"],
            "peca": p["peca"],
            "ordem": p["ordem__ordem"],
            "cor": p["ordem__cor"] or "",
            "data_carga_br": data_carga.strftime("%d/%m/%Y") if data_carga else "",
        })
    return JsonResponse({"results": resultados})


def _registro_limpeza_json(registro):
    """Registro de limpeza com as etapas, para o histórico e para continuar
    um registro salvo parcialmente."""
    def quem(perfil):
        return perfil.user.username if perfil and perfil.user else "-"

    def opcao(material):
        # opção do campo Material (mesmo formato de pecas_registro_limpeza_pintura)
        return {
            "id": f"{material.ordem_id}|{material.peca}",
            "text": material.peca,
            "peca": material.peca,
            "ordem": material.ordem.ordem if material.ordem else None,
            "cor": material.cor or "",
            "data_carga_br": material.data_carga.strftime("%d/%m/%Y") if material.data_carga else "",
        }

    def unicos(valores):
        return list(dict.fromkeys(v for v in valores if v))

    materiais = list(registro.materiais.all())

    return {
        "id": registro.id,
        "data": timezone.localtime(registro.data).strftime("%d/%m/%Y %H:%M"),
        "data_iso": timezone.localtime(registro.data).strftime("%Y-%m-%dT%H:%M"),
        "inspetor": quem(registro.inspetor),
        "inspetor_id": registro.inspetor_id,
        "processo": registro.get_processo_display(),
        "processo_valor": registro.processo,
        # um ou mais materiais: a lista mostra todos
        "materiais": [opcao(m) for m in materiais if m.ordem_id],
        "pecas": [m.peca for m in materiais],
        "peca": "; ".join(m.peca for m in materiais) or registro.peca,
        "ordem": ", ".join(unicos(str(m.ordem.ordem) for m in materiais if m.ordem)) or "-",
        "cor": ", ".join(unicos(m.cor for m in materiais)) or "-",
        "data_carga": ", ".join(unicos(
            m.data_carga.strftime("%d/%m/%Y") for m in materiais if m.data_carga
        )) or "-",
        "quantidade": registro.quantidade,
        "conforme": registro.conforme,
        "finalizado": registro.finalizado,
        "conforme_final": registro.conforme_final,
        "total_reinspecoes": registro.total_reinspecoes,
        "etapas": [
            {
                "numero": etapa.numero,
                "conforme": etapa.conforme,
                "imagem": etapa.imagem.url if etapa.imagem else None,
                "nova_limpeza": etapa.nova_limpeza,
                "inspetor": quem(etapa.inspetor),
                "data": timezone.localtime(etapa.atualizado_em).strftime("%d/%m/%Y %H:%M"),
            }
            for etapa in registro.etapas.all()
        ],
    }


def listar_registros_limpeza_pintura(request):
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    registros = (
        RegistroLimpezaPintura.objects.select_related("inspetor__user", "ordem")
        .prefetch_related("etapas__inspetor__user", "materiais__ordem")
        .order_by("-data", "-id")
    )

    pesquisa = request.GET.get("pesquisar", "").strip()
    processo = request.GET.get("processo", "")
    resultado = request.GET.get("resultado", "")
    final = request.GET.get("final", "")
    situacao = request.GET.get("situacao", "")
    data_inicio = request.GET.get("data_inicio")
    data_fim = request.GET.get("data_fim")

    if pesquisa:
        registros = registros.filter(
            Q(peca__icontains=pesquisa) | Q(materiais__peca__icontains=pesquisa)
        ).distinct()
    if processo:
        registros = registros.filter(processo=processo)
    if resultado in ("conforme", "nao_conforme"):
        registros = registros.filter(conforme=resultado == "conforme")
    if final in ("conforme", "nao_conforme"):
        registros = registros.filter(conforme_final=final == "conforme")
    if situacao in ("andamento", "finalizado"):
        registros = registros.filter(finalizado=situacao == "finalizado")
    if data_inicio:
        registros = registros.filter(data__date__gte=data_inicio)
    if data_fim:
        registros = registros.filter(data__date__lte=data_fim)

    paginador = Paginator(registros, 20)
    pagina_obj = paginador.get_page(request.GET.get("pagina", 1))

    return JsonResponse(
        {
            "dados": [_registro_limpeza_json(registro) for registro in pagina_obj],
            "total_filtrado": paginador.count,
            "pagina_atual": pagina_obj.number,
            "total_paginas": paginador.num_pages,
        },
        status=200,
    )


def detalhe_registro_limpeza_pintura(request, id):
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)
    registro = get_object_or_404(
        RegistroLimpezaPintura.objects.select_related("inspetor__user", "ordem")
        .prefetch_related("etapas__inspetor__user", "materiais__ordem"),
        pk=id,
    )
    return JsonResponse(_registro_limpeza_json(registro))


def salvar_registro_limpeza_pintura(request):
    """Salva o registro de limpeza. "parcial" = 1 grava o que já foi
    respondido (fica "Em andamento"); sem ele o fluxo tem de estar completo.
    "registro_id" continua um registro salvo parcialmente: as fotos já
    salvas valem se a etapa não mandar outra."""
    if request.method != "POST":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    parcial = request.POST.get("parcial") == "1"

    inspetor = Profile.objects.filter(pk=request.POST.get("inspetor") or None).first()
    if not inspetor:
        return JsonResponse({"error": "Selecione o inspetor."}, status=400)

    try:
        data = timezone.make_aware(datetime.fromisoformat(request.POST.get("data", "")))
    except ValueError:
        return JsonResponse({"error": "Informe uma data válida."}, status=400)

    processo = request.POST.get("processo")
    if processo not in dict(RegistroLimpezaPintura.PROCESSO_CHOICES):
        return JsonResponse({"error": "Selecione o processo de pintura."}, status=400)

    # Material: um ou mais, cada um "<id da ordem>|<peça>" (opção do select2)
    materiais = []
    vistos = set()
    for valor in request.POST.getlist("peca"):
        ordem_id, _, peca = valor.partition("|")
        peca = peca.strip()
        if not peca or (ordem_id, peca) in vistos:
            continue
        item = (
            PecasOrdem.objects.select_related("ordem")
            .filter(ordem_id=ordem_id if ordem_id.isdigit() else None, peca=peca)
            .first()
        )
        if not item:
            return JsonResponse({"error": f'Peça "{peca}" não encontrada na pintura.'}, status=400)
        vistos.add((ordem_id, peca))
        materiais.append((item.ordem, peca))
    if not materiais:
        return JsonResponse({"error": "Selecione ao menos uma peça da pintura."}, status=400)
    ordem, peca = materiais[0]

    arquivos_apagar = []
    with transaction.atomic():
        registro = None
        registro_id = request.POST.get("registro_id")
        if registro_id:
            registro = (
                RegistroLimpezaPintura.objects.select_for_update()
                .filter(pk=registro_id if registro_id.isdigit() else None)
                .first()
            )
            if not registro:
                return JsonResponse({"error": "Registro não encontrado."}, status=404)
            if registro.finalizado:
                return JsonResponse({"error": "Este registro já foi finalizado."}, status=400)

        existentes = {etapa.numero: etapa for etapa in registro.etapas.all()} if registro else {}
        etapas, erro = _etapas_registro_limpeza(
            request, parcial, {n for n, etapa in existentes.items() if etapa.imagem}
        )
        if erro:
            return JsonResponse({"error": erro}, status=400)

        if not registro:
            registro = RegistroLimpezaPintura(
                registrado_por=request.user if request.user.is_authenticated else None,
            )
        registro.inspetor = inspetor
        registro.data = data
        registro.processo = processo
        registro.ordem = ordem
        registro.peca = peca
        registro.cor = ordem.cor
        registro.data_carga = ordem.data_carga
        registro.quantidade = len(materiais)  # nº de materiais do registro
        registro.conforme = etapas[0]["conforme"] if etapas else None
        registro.finalizado = not parcial
        registro.conforme_final = etapas[-1]["conforme"] if not parcial else None
        registro.total_reinspecoes = max(len(etapas) - 1, 0)
        registro.save()

        # materiais: substitui pela lista atual (ordem da escolha)
        registro.materiais.all().delete()
        RegistroLimpezaPinturaMaterial.objects.bulk_create([
            RegistroLimpezaPinturaMaterial(
                registro=registro, ordem=ordem_m, peca=peca_m,
                cor=ordem_m.cor, data_carga=ordem_m.data_carga, posicao=posicao,
            )
            for posicao, (ordem_m, peca_m) in enumerate(materiais)
        ])

        # Atualiza as etapas no lugar (guarda quem respondeu e quando);
        # as que sobraram de uma versão anterior do fluxo são apagadas
        for numero, dados in enumerate(etapas):
            etapa = existentes.pop(numero, None)
            if etapa is None:
                etapa = RegistroLimpezaPinturaEtapa(registro=registro, numero=numero, inspetor=inspetor)
            elif (etapa.conforme, etapa.nova_limpeza) != (dados["conforme"], dados["nova_limpeza"]) or dados["imagem"]:
                etapa.inspetor = inspetor
            etapa.conforme = dados["conforme"]
            etapa.nova_limpeza = dados["nova_limpeza"]
            if dados["imagem"] or dados["sem_imagem"]:
                if etapa.imagem:
                    arquivos_apagar.append(etapa.imagem.name)
                etapa.imagem = dados["imagem"]
            etapa.save()
        for sobra in existentes.values():
            if sobra.imagem:
                arquivos_apagar.append(sobra.imagem.name)
            sobra.delete()

        if arquivos_apagar:
            transaction.on_commit(lambda: _apagar_arquivos_limpeza(arquivos_apagar))

    return JsonResponse(
        {"success": True, "id": registro.id, "finalizado": registro.finalizado},
        status=201 if not registro_id else 200,
    )


def _apagar_arquivos_limpeza(nomes):
    storage = RegistroLimpezaPinturaEtapa._meta.get_field("imagem").storage
    for nome in nomes:
        try:
            storage.delete(nome)
        except Exception:
            pass


MAX_REINSPECOES_LIMPEZA = 50


def _etapas_registro_limpeza(request, parcial, etapas_com_foto_salva):
    """Lê as etapas do fluxo de limpeza, em ordem, até a última:
    etapa 0 = inspeção ("limpeza"), 1, 2... = reinspeções ("etapa_<n>_resultado").
    Não conforme pede "etapa_<n>_imagem" (trapos não conformes) e
    "etapa_<n>_nova_limpeza" (sim = segue para a próxima reinspeção);
    reinspeção conforme pede "etapa_<n>_imagem" (trapos conformes) e encerra.
    Foto já salva (etapas_com_foto_salva) conta. No parcial, para onde o
    fluxo ainda não foi respondido, sem acusar o que falta.
    Devolve (etapas, erro)."""
    etapas = []
    numero = 0
    while True:
        rotulo = "a limpeza" if numero == 0 else f"a {numero}ª reinspeção da limpeza"
        resultado = request.POST.get("limpeza" if numero == 0 else f"etapa_{numero}_resultado")
        if resultado not in ("conforme", "nao_conforme"):
            if parcial:
                return etapas, None
            return None, f"Informe se {rotulo} está conforme ou não conforme."
        conforme = resultado == "conforme"
        imagem = request.FILES.get(f"etapa_{numero}_imagem")
        tem_foto = bool(imagem) or numero in etapas_com_foto_salva
        # a inspeção conforme não tem foto: descarta alguma que tenha ficado
        etapa = {"conforme": conforme, "imagem": imagem, "nova_limpeza": None,
                 "sem_imagem": conforme and numero == 0}

        if conforme:
            if numero > 0 and not tem_foto and not parcial:
                return None, f"Anexe a foto dos trapos conformes na {numero}ª reinspeção."
            if numero == 0:
                etapa["imagem"] = None
            etapas.append(etapa)
            return etapas, None

        if not tem_foto and not parcial:
            return None, (
                "Anexe a foto dos trapos não conformes."
                if numero == 0 else f"Anexe a foto dos trapos não conformes na {numero}ª reinspeção."
            )
        nova_limpeza = request.POST.get(f"etapa_{numero}_nova_limpeza")
        if nova_limpeza not in ("sim", "nao"):
            if parcial:
                etapas.append(etapa)
                return etapas, None
            return None, "Informe se direciona para nova limpeza."
        etapa["nova_limpeza"] = nova_limpeza == "sim"
        etapas.append(etapa)
        if not etapa["nova_limpeza"]:
            return etapas, None

        numero += 1
        if numero > MAX_REINSPECOES_LIMPEZA:
            return None, f"Limite de {MAX_REINSPECOES_LIMPEZA} reinspeções atingido."


def listar_analises_banho_ezinger(request):
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    registros = AnaliseBanhoEzinger.objects.select_related(
        "registrado_por__user", "adicao_registrada_por__user"
    ).order_by("-registrado_em")

    dados = [
        {
            "id": registro.id,
            "tipo": registro.tipo,
            "tipo_display": registro.get_tipo_display(),
            "tanque": registro.tanque,
            "tanque_display": registro.get_tanque_display() if registro.tanque else None,
            "pressao_bicos": _decimal_to_float(registro.pressao_bicos),
            "temperatura": _decimal_to_float(registro.temperatura),
            "ph": _decimal_to_float(registro.ph),
            "registrado_em": (registro.registrado_em - timedelta(hours=3)).strftime(
                "%d/%m/%Y %H:%M:%S"
            ),
            "registrado_por": (
                registro.registrado_por.user.username
                if registro.registrado_por and registro.registrado_por.user
                else "-"
            ),
            "adicao_registrada": bool(registro.adicao_registrada_em),
            "adicao_registrada_em": (
                (registro.adicao_registrada_em - timedelta(hours=3)).strftime(
                    "%d/%m/%Y %H:%M:%S"
                )
                if registro.adicao_registrada_em
                else None
            ),
            "adicao_registrada_por": (
                registro.adicao_registrada_por.user.username
                if registro.adicao_registrada_por and registro.adicao_registrada_por.user
                else None
            ),
            "observacao": registro.observacao or "-",
            "desengraxante_amostras": [
                _decimal_to_float(registro.desengraxante_amostra_1),
                _decimal_to_float(registro.desengraxante_amostra_2),
                _decimal_to_float(registro.desengraxante_amostra_3),
            ],
            "desengraxante_media": _decimal_to_float(registro.desengraxante_media),
            "desengraxante_acumulado": _decimal_to_float(
                registro.desengraxante_acumulado
            ),
            "ak_l95_atual": _decimal_to_float(registro.ak_l95_atual),
            "fosfatizante_amostras": [
                _decimal_to_float(registro.fosfatizante_amostra_1),
                _decimal_to_float(registro.fosfatizante_amostra_2),
                _decimal_to_float(registro.fosfatizante_amostra_3),
            ],
            "fosfatizante_media": _decimal_to_float(registro.fosfatizante_media),
            "fosfatizante_acumulado": _decimal_to_float(
                registro.fosfatizante_acumulado
            ),
            "m_fe_212_atual": _decimal_to_float(registro.m_fe_212_atual),
            "ak_l95_adicionar": _decimal_to_float(registro.ak_l95_adicionar),
            "aditivo_adicionar": _decimal_to_float(registro.aditivo_adicionar),
            "m_fe_212_adicionar": _decimal_to_float(registro.m_fe_212_adicionar),
        }
        for registro in registros
    ]

    return JsonResponse({"dados": dados}, status=200)


def exportar_analises_banho_ezinger(request):
    """CSV com todos os registros da tela de banhos EZINGER (análises e medições)."""
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    registros = AnaliseBanhoEzinger.objects.select_related(
        "registrado_por__user", "adicao_registrada_por__user"
    ).order_by("-registrado_em")

    def num(valor):
        return "" if valor is None else f"{Decimal(valor):f}".replace(".", ",")

    def data_hora(valor):
        return (valor - timedelta(hours=3)).strftime("%d/%m/%Y %H:%M:%S") if valor else ""

    def usuario(profile):
        return profile.user.username if profile and profile.user else ""

    resposta = HttpResponse(content_type="text/csv; charset=utf-8")
    resposta["Content-Disposition"] = (
        f'attachment; filename="banhos_ezinger_{timezone.localdate():%Y%m%d}.csv"'
    )
    resposta.write("﻿")
    writer = csv.writer(resposta, delimiter=";")
    writer.writerow([
        "Data", "Tipo", "Tanque", "Pressao bicos (bar/kgf)", "Temp. (C)", "pH", "Registrado por", "Obs.",
        "HCl amostra 1", "HCl amostra 2", "HCl amostra 3", "HCl (ml)", "Acum. Desengraxante", "% AK L95",
        "NaOH amostra 1", "NaOH amostra 2", "NaOH amostra 3", "NaOH (mL)", "Acum. Fosfatizante", "% M FE 212",
        "AK L95 adic.", "Aditivo", "M FE 212 adic.", "Adicao registrada em", "Adicao registrada por",
    ])
    for r in registros:
        medicao = r.tipo == AnaliseBanhoEzinger.TIPO_MEDICAO
        writer.writerow([
            data_hora(r.registrado_em),
            r.get_tipo_display(),
            (r.get_tanque_display() if r.tanque else "") if medicao else "",
            num(r.pressao_bicos) if medicao else "",
            num(r.temperatura) if medicao else "",
            num(r.ph) if medicao else "",
            usuario(r.registrado_por),
            "" if medicao else " ".join((r.observacao or "").split()),
            *([""] * 6 if medicao else [
                num(r.desengraxante_amostra_1), num(r.desengraxante_amostra_2), num(r.desengraxante_amostra_3),
                num(r.desengraxante_media), num(r.desengraxante_acumulado), num(r.ak_l95_atual),
            ]),
            *([""] * 6 if medicao else [
                num(r.fosfatizante_amostra_1), num(r.fosfatizante_amostra_2), num(r.fosfatizante_amostra_3),
                num(r.fosfatizante_media), num(r.fosfatizante_acumulado), num(r.m_fe_212_atual),
            ]),
            *([""] * 3 if medicao else [
                num(r.ak_l95_adicionar), num(r.aditivo_adicionar), num(r.m_fe_212_adicionar),
            ]),
            data_hora(r.adicao_registrada_em),
            usuario(r.adicao_registrada_por),
        ])
    return resposta


def salvar_analise_banho_ezinger(request):
    if request.method != "POST":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    try:
        registro_id = request.POST.get("registro_id")
        registrado_em = request.POST.get("registrado_em")
        if not registrado_em:
            return JsonResponse({"error": "Informe a data do registro."}, status=400)

        amostras_desengraxante = [
            _parse_decimal(request.POST.get("desengraxante_amostra_1")),
            _parse_decimal(request.POST.get("desengraxante_amostra_2")),
            _parse_decimal(request.POST.get("desengraxante_amostra_3")),
        ]
        amostras_fosfatizante = [
            _parse_decimal(request.POST.get("fosfatizante_amostra_1")),
            _parse_decimal(request.POST.get("fosfatizante_amostra_2")),
            _parse_decimal(request.POST.get("fosfatizante_amostra_3")),
        ]
    except InvalidOperation:
        return JsonResponse(
            {"error": "Preencha todas as amostras com valores numéricos válidos."},
            status=400,
        )

    try:
        data_registro = timezone.make_aware(datetime.fromisoformat(registrado_em))
    except ValueError:
        return JsonResponse({"error": "Data do registro inválida."}, status=400)

    calculos = _calcular_analise_banho(
        amostras_desengraxante=amostras_desengraxante,
        amostras_fosfatizante=amostras_fosfatizante,
    )

    perfil = Profile.objects.filter(user=request.user).first() if request.user.is_authenticated else None
    observacao = request.POST.get("observacao", "").strip()
    defaults = {
        "registrado_em": data_registro,
        "registrado_por": perfil,
        "observacao": observacao or None,
        "desengraxante_amostra_1": amostras_desengraxante[0],
        "desengraxante_amostra_2": amostras_desengraxante[1],
        "desengraxante_amostra_3": amostras_desengraxante[2],
        "desengraxante_media": calculos["desengraxante_media"],
        "desengraxante_acumulado": calculos["desengraxante_acumulado"],
        "ak_l95_atual": calculos["ak_l95_atual"],
        "fosfatizante_amostra_1": amostras_fosfatizante[0],
        "fosfatizante_amostra_2": amostras_fosfatizante[1],
        "fosfatizante_amostra_3": amostras_fosfatizante[2],
        "fosfatizante_media": calculos["fosfatizante_media"],
        "fosfatizante_acumulado": calculos["fosfatizante_acumulado"],
        "m_fe_212_atual": calculos["m_fe_212_atual"],
        "ak_l95_adicionar": calculos["ak_l95_adicionar"],
        "aditivo_adicionar": calculos["aditivo_adicionar"],
        "m_fe_212_adicionar": calculos["m_fe_212_adicionar"],
    }

    if registro_id:
        try:
            registro = AnaliseBanhoEzinger.objects.get(pk=registro_id)
        except AnaliseBanhoEzinger.DoesNotExist:
            return JsonResponse({"error": "Registro não encontrado."}, status=404)
        if registro.tipo != AnaliseBanhoEzinger.TIPO_ANALISE:
            return JsonResponse({"error": "Esse registro é uma medição, não uma análise de banho."}, status=400)

        for campo, valor in defaults.items():
            setattr(registro, campo, valor)
        registro.save()
        return JsonResponse({"success": True, "id": registro.id, "updated": True}, status=200)

    registro = AnaliseBanhoEzinger.objects.create(**defaults)
    return JsonResponse({"success": True, "id": registro.id, "created": True}, status=201)


def salvar_medicao_banho_ezinger(request):
    """Nova medição (coleta operacional) de um tanque. Todos os tanques têm a
    pressão dos bicos; a temperatura só é medida no desengraxante e o pH nos
    demais tanques. Fica na mesma tabela das análises, com tipo="medicao" e os
    campos da análise vazios."""
    if request.method != "POST":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    registro_id = request.POST.get("registro_id")
    tanque = (request.POST.get("tanque") or "").strip()
    if tanque not in dict(AnaliseBanhoEzinger.TANQUE_CHOICES):
        return JsonResponse({"error": "Selecione o tanque."}, status=400)

    data_coleta = (request.POST.get("data_coleta") or "").strip()
    horario = (request.POST.get("horario") or "").strip()
    if not data_coleta or not horario:
        return JsonResponse({"error": "Informe a data e o horário da coleta."}, status=400)
    try:
        data_registro = timezone.make_aware(
            datetime.strptime(f"{data_coleta} {horario[:5]}", "%Y-%m-%d %H:%M")
        )
    except ValueError:
        return JsonResponse({"error": "Data ou horário da coleta inválido."}, status=400)

    mede_temperatura = tanque == "desengraxante"
    try:
        pressao_bicos = _parse_decimal(request.POST.get("pressao_bicos"))
    except InvalidOperation:
        return JsonResponse({"error": "Informe a pressão dos bicos com valor numérico."}, status=400)
    if abs(pressao_bicos) >= 10000:
        return JsonResponse({"error": "Pressão fora do intervalo permitido."}, status=400)

    temperatura = ph = None
    if mede_temperatura:
        try:
            temperatura = _parse_decimal(request.POST.get("temperatura"))
        except InvalidOperation:
            return JsonResponse({"error": "Informe a temperatura com valor numérico."}, status=400)
        if abs(temperatura) >= 10000:
            return JsonResponse({"error": "Temperatura fora do intervalo permitido."}, status=400)
    else:
        try:
            ph = _parse_decimal(request.POST.get("ph"))
        except InvalidOperation:
            return JsonResponse({"error": "Informe o pH com valor numérico."}, status=400)
        if ph < 0 or ph > 14:
            return JsonResponse({"error": "O pH deve estar entre 0 e 14."}, status=400)

    perfil = Profile.objects.filter(user=request.user).first() if request.user.is_authenticated else None
    dados = {
        "tipo": AnaliseBanhoEzinger.TIPO_MEDICAO,
        "registrado_em": data_registro,
        "tanque": tanque,
        "pressao_bicos": _round_decimal(pressao_bicos),
        "temperatura": _round_decimal(temperatura) if temperatura is not None else None,
        "ph": _round_decimal(ph) if ph is not None else None,
    }

    if registro_id:
        try:
            registro = AnaliseBanhoEzinger.objects.get(pk=registro_id, tipo=AnaliseBanhoEzinger.TIPO_MEDICAO)
        except AnaliseBanhoEzinger.DoesNotExist:
            return JsonResponse({"error": "Medição não encontrada."}, status=404)
        for campo, valor in dados.items():
            setattr(registro, campo, valor)
        registro.save()
        return JsonResponse({"success": True, "id": registro.id, "updated": True}, status=200)

    # campos da análise ficam vazios (na tabela aparecem como N/A)
    campos_analise = [
        "desengraxante_amostra_1", "desengraxante_amostra_2", "desengraxante_amostra_3",
        "desengraxante_media", "desengraxante_acumulado", "ak_l95_atual",
        "fosfatizante_amostra_1", "fosfatizante_amostra_2", "fosfatizante_amostra_3",
        "fosfatizante_media", "fosfatizante_acumulado", "m_fe_212_atual",
    ]
    registro = AnaliseBanhoEzinger.objects.create(
        registrado_por=perfil,
        **dados,
        **{campo: None for campo in campos_analise},
    )
    return JsonResponse({"success": True, "id": registro.id, "created": True}, status=201)


def registrar_adicao_banho_ezinger(request):
    if request.method != "POST":
        return JsonResponse({"error": "MÃ©todo não permitido"}, status=405)

    registro_id = request.POST.get("registro_id")
    if not registro_id:
        return JsonResponse({"error": "Registro não informado."}, status=400)

    try:
        registro = AnaliseBanhoEzinger.objects.get(pk=registro_id)
    except AnaliseBanhoEzinger.DoesNotExist:
        return JsonResponse({"error": "Registro não encontrado."}, status=404)

    if registro.tipo != AnaliseBanhoEzinger.TIPO_ANALISE:
        return JsonResponse({"error": "Medição de banho não tem adição a registrar."}, status=400)

    if registro.adicao_registrada_em:
        return JsonResponse(
            {"error": "A adiÃ§Ã£o deste registro jÃ¡ foi confirmada."}, status=400
        )

    perfil = Profile.objects.filter(user=request.user).first() if request.user.is_authenticated else None
    registro.adicao_registrada_em = timezone.now()
    registro.adicao_registrada_por = perfil
    registro.save(update_fields=["adicao_registrada_em", "adicao_registrada_por"])

    return JsonResponse({"success": True, "id": registro.id}, status=200)


def alerta_itens_pintura(request):

    finalizados_nao_reinspecionados = Retrabalho.objects.filter(
        status="finalizado",
        reinspecao__reinspecionado=False,
        reinspecao__inspecao__pecas_ordem_pintura__isnull=False,
    ).count()

    em_processo_e_retrabalhar = Retrabalho.objects.filter(
        Q(status="a retrabalhar") | Q(status="em processo"),
        reinspecao__inspecao__pecas_ordem_pintura__isnull=False,
    ).count()

    data = {
        "finalizados_nao_reinspecionados": finalizados_nao_reinspecionados,
        "em_processo_e_retrabalhar": em_processo_e_retrabalhar,
        "exibir_alerta": finalizados_nao_reinspecionados > 0
        or em_processo_e_retrabalhar > 0,
    }

    return JsonResponse(data)


def _filtrar_producao_e_carga(queryset, params):
    """Filtros de período das abas de inspeção da pintura: data de produção
    (apontamento da peça na pintura) e data de carga da ordem. Cada um tem o
    seu intervalo e todos podem ser usados ao mesmo tempo (somam)."""
    campos = (
        ("producao_inicio", "pecas_ordem_pintura__data__date__gte"),
        ("producao_fim", "pecas_ordem_pintura__data__date__lte"),
        ("carga_inicio", "pecas_ordem_pintura__ordem__data_carga__gte"),
        ("carga_fim", "pecas_ordem_pintura__ordem__data_carga__lte"),
    )
    for parametro, lookup in campos:
        valor = (params.get(parametro) or "").strip()
        if valor:
            queryset = queryset.filter(**{lookup: valor})
    return queryset


def get_itens_inspecao_pintura(request):
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    # Nao materializa em set()/list(): DadosExecucaoInspecao e uma tabela
    # global (todos os setores), so cresce, e virar uma lista de milhares de
    # ids soltos num "NOT IN" inline deixava essa view cada vez mais lenta.
    # Passando o queryset direto, o Django gera uma subquery no SQL.
    inspecoes_ids = DadosExecucaoInspecao.objects.values_list("inspecao", flat=True)

    # Captura os parâmetros enviados na URL
    cores_filtradas = (
        request.GET.get("cores", "").split(",") if request.GET.get("cores") else []
    )
    tipos_tinta_filtradas = (
        request.GET.get("tipos_tinta", "").split(",") if request.GET.get("tipos_tinta") else []
    )
    
    data_inicio = request.GET.get("data_inicio", None)
    data_fim = request.GET.get("data_fim", None)
    
    pesquisa_filtrada = request.GET.get("pesquisar", None)
    pagina = int(request.GET.get("pagina", 1))  # Página atual, padrão é 1
    itens_por_pagina = 12  # Itens por página

    # Filtra os dados
    datas = Inspecao.objects.filter(pecas_ordem_pintura__isnull=False, pecas_ordem_pintura__qtd_boa__gt=0).exclude(
        id__in=inspecoes_ids
    )

    quantidade_total = datas.count()  # Total de itens sem filtro

    if cores_filtradas:
        datas = datas.filter(pecas_ordem_pintura__ordem__cor__in=cores_filtradas)

    if tipos_tinta_filtradas:
        datas = datas.filter(pecas_ordem_pintura__tipo__in=tipos_tinta_filtradas)

    datas = _filtrar_producao_e_carga(datas, request.GET)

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
        datas = datas.filter(pecas_ordem_pintura__peca__icontains=pesquisa_filtrada)

    datas = datas.select_related(
        "pecas_ordem_pintura",
        "pecas_ordem_pintura__ordem",
        "pecas_ordem_pintura__operador_fim",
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

        if data.pecas_ordem_pintura.operador_fim:
            matricula_nome_operador = f"{data.pecas_ordem_pintura.operador_fim.matricula} - {data.pecas_ordem_pintura.operador_fim.nome}"

        item = {
            "id": data.id,
            "data": data_ajustada.strftime("%d/%m/%Y %H:%M:%S"),
            "data_carga": (
                data.pecas_ordem_pintura.ordem.data_carga.strftime("%d/%m/%Y")
                if data.pecas_ordem_pintura.ordem.data_carga
                else ""
            ),
            "peca": data.pecas_ordem_pintura.peca,
            "cor": data.pecas_ordem_pintura.ordem.cor,
            "qtd_apontada": data.pecas_ordem_pintura.qtd_boa,
            "tipo": data.pecas_ordem_pintura.tipo,
            "operador": matricula_nome_operador,
            "parcial": data.id in com_rascunho,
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


def get_itens_reinspecao_pintura(request):
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    # 1. Pré-filtrar reinspeções não realizadas
    reinspecao_ids = Reinspecao.objects.filter(reinspecionado=False).values_list(
        "inspecao", flat=True
    )

    # 2. Capturar parâmetros de filtro uma vez
    params = {
        "cores": (
            request.GET.get("cores", "").split(",") if request.GET.get("cores") else []
        ),
        "tipos_tinta": (
            request.GET.get("tipos_tinta", "").split(",") if request.GET.get("tipos_tinta") else []
        ),
        "inspetores": (
            request.GET.get("inspetores", "").split(",")
            if request.GET.get("inspetores")
            else []
        ),
        "data_inicio": request.GET.get("data_inicio"),
        "data_fim": request.GET.get("data_fim"),
        "pesquisa": request.GET.get("pesquisar"),
        "pagina": int(request.GET.get("pagina", 1)),
        "itens_por_pagina": 12,
    }

    # 3. Construir a consulta base com select_related e prefetch_related
    queryset = (
        Inspecao.objects.filter(
            id__in=reinspecao_ids, pecas_ordem_pintura__isnull=False
        )
        .select_related(
            "pecas_ordem_pintura__ordem", "pecas_ordem_pintura__operador_fim"
        )
        .prefetch_related("dadosexecucaoinspecao_set", "reinspecao_set__retrabalho_set")
        .order_by("-id")
    )

    # 4. Aplicar filtros de forma otimizada
    if params["cores"]:
        queryset = queryset.filter(
            pecas_ordem_pintura__ordem__cor__in=params["cores"]
        ).distinct()

    if params["tipos_tinta"]:
        queryset = queryset.filter(
            pecas_ordem_pintura__tipo__in=params["tipos_tinta"]
        ).distinct()

    # if params["data"]:
    #     queryset = queryset.filter(data_inspecao__date=params["data"]).distinct()

    data_inicio = params.get("data_inicio")
    data_fim = params.get("data_fim")

    queryset = _filtrar_producao_e_carga(queryset, request.GET)

    if data_inicio and not data_fim:
        data_fim = data_inicio

    if data_inicio and data_fim:
        queryset = queryset.filter(
            dadosexecucaoinspecao__data_execucao__date__gte=data_inicio,
            dadosexecucaoinspecao__data_execucao__date__lte=data_fim,
        ).distinct()
    elif data_inicio:
        queryset = queryset.filter(
            dadosexecucaoinspecao__data_execucao__date__gte=data_inicio
        ).distinct()
    elif data_fim:
        queryset = queryset.filter(
            dadosexecucaoinspecao__data_execucao__date__lte=data_fim
        ).distinct()

    if params["pesquisa"]:
        pesquisa = params["pesquisa"].lower()
        queryset = queryset.filter(
            pecas_ordem_pintura__peca__icontains=pesquisa
        ).distinct()

    if params["inspetores"]:
        queryset = queryset.filter(
            dadosexecucaoinspecao__inspetor__user__username__in=params["inspetores"]
        ).distinct()

    # 5. Contagem total antes da paginação
    quantidade_total = queryset.count()

    # 6. Paginação mais eficiente
    paginador = Paginator(queryset, params["itens_por_pagina"])
    pagina_obj = paginador.get_page(params["pagina"])

    # 7. Pré-carregar dados relacionados para evitar N+1 queries
    dados_execucao = {
        item.inspecao_id: item
        for item in DadosExecucaoInspecao.objects.filter(
            inspecao_id__in=[i.id for i in pagina_obj]
        ).select_related("inspetor__user")
    }

    status_reinspecoes = {
        item.reinspecao.inspecao_id: item.status
        for item in Retrabalho.objects.filter(
            reinspecao__inspecao_id__in=[i.id for i in pagina_obj]
        )
    }

    # 8. Construir resposta de forma otimizada
    dados = []
    for data in pagina_obj:
        dados_exec = dados_execucao.get(data.id)
        data_ajustada = (
            (dados_exec.data_execucao - timedelta(hours=3)) if dados_exec else None
        )

        item = {
            "id": data.id,
            "data": (
                data_ajustada.strftime("%d/%m/%Y %H:%M:%S") if data_ajustada else None
            ),
            "data_carga": (
                data.pecas_ordem_pintura.ordem.data_carga.strftime("%d/%m/%Y")
                if data.pecas_ordem_pintura.ordem.data_carga
                else ""
            ),
            "peca": data.pecas_ordem_pintura.peca,
            "cor": data.pecas_ordem_pintura.ordem.cor,
            "tipo": data.pecas_ordem_pintura.tipo,
            "conformidade": dados_exec.conformidade if dados_exec else None,
            "nao_conformidade": dados_exec.nao_conformidade if dados_exec else None,
            "inspetor": (
                dados_exec.inspetor.user.username
                if dados_exec and dados_exec.inspetor
                else None
            ),
            "status_reinspecao": status_reinspecoes.get(data.id),
        }
        dados.append(item)

    return JsonResponse(
        {
            "dados": dados,
            "total": quantidade_total,
            "total_filtrado": paginador.count,
            "pagina_atual": pagina_obj.number,
            "total_paginas": paginador.num_pages,
        },
        status=200,
    )


def get_itens_inspecionados_pintura(request):
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    # Ver comentario equivalente em get_itens_inspecao_pintura: passa o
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
    cores_filtradas = (
        request.GET.get("cores", "").split(",") if request.GET.get("cores") else []
    )
    tipos_tinta_filtradas = (
        request.GET.get("tipos_tinta", "").split(",") if request.GET.get("tipos_tinta") else []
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
    itens_por_pagina = 6  # Itens por página

    # Filtra os dados
    datas = Inspecao.objects.filter(
        id__in=inspecionados_ids, pecas_ordem_pintura__isnull=False
    )

    quantidade_total = datas.count()  # Total de itens sem filtro

    if cores_filtradas:
        datas = datas.filter(
            pecas_ordem_pintura__ordem__cor__in=cores_filtradas
        ).distinct()

    if tipos_tinta_filtradas:
        datas = datas.filter(
            pecas_ordem_pintura__tipo__in=tipos_tinta_filtradas
        ).distinct()

    # if data_filtrada:
    #     datas = datas.filter(
    #         dadosexecucaoinspecao__data_execucao__date=data_filtrada
    #     ).distinct()
    
    datas = datas.annotate(
        ultima_data_execucao=Max("dadosexecucaoinspecao__data_execucao")
    )

    datas = _filtrar_producao_e_carga(datas, request.GET)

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
            pecas_ordem_pintura__peca__icontains=pesquisa_filtrada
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
        "pecas_ordem_pintura",
        "pecas_ordem_pintura__ordem",
        "pecas_ordem_pintura__operador_fim",
    ).order_by("-ultima_data_execucao")

    # Paginação
    paginador = Paginator(datas, itens_por_pagina)
    pagina_obj = paginador.get_page(pagina)

    dados_execucao = DadosExecucaoInspecao.objects.filter(
        inspecao__in=pagina_obj
    ).select_related("inspetor__user").order_by("data_execucao")

    # Cria um dicionário para mapear inspecao_id para seus dados de execução.
    # Itera em ordem crescente de data_execucao e vai sobrescrevendo, entao
    # a ultima escrita por inspecao_id e sempre a execucao mais recente (ex:
    # a reinspecao, quando existir, prevalece sobre a inspecao original).
    dados_execucao_dict = {de.inspecao_id: de for de in dados_execucao}

    dados = []
    for data in pagina_obj:
        de = dados_execucao_dict.get(data.id)
        if not de:
            continue

        data_ajustada = de.data_execucao - timedelta(hours=3)
        possui_nao_conformidade = de.nao_conformidade > 0

        item = {
            "id": data.id,
            "id_dados_execucao": de.id,
            "data": data_ajustada.strftime("%d/%m/%Y %H:%M:%S"),
            "data_carga": (
                data.pecas_ordem_pintura.ordem.data_carga.strftime("%d/%m/%Y")
                if data.pecas_ordem_pintura.ordem.data_carga
                else ""
            ),
            "peca": data.pecas_ordem_pintura.peca,
            "cor": data.pecas_ordem_pintura.ordem.cor,
            "tipo": data.pecas_ordem_pintura.tipo,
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


def get_historico_pintura(request, id):
    if request.method != "GET":
        return JsonResponse({"error": "Método não permitido"}, status=405)

    inspecao = (
        Inspecao.objects
        .select_related(
            "pecas_ordem_pintura",
            "pecas_ordem_pintura__ordem",
            "pecas_ordem_pintura__operador_fim",
        )
        .filter(pk=id)
        .first()
    )
    if inspecao is None:
        return JsonResponse({"error": "Inspeção não encontrada"}, status=404)

    peca_info = None
    peca_ordem = inspecao.pecas_ordem_pintura
    if peca_ordem is not None:
        ordem = peca_ordem.ordem
        peca_info = {
            "peca": peca_ordem.peca,
            "ordem": ordem.ordem if ordem else None,
            "cor": ordem.cor if ordem else None,
            "maquina": ordem.maquina if ordem else None,
            "tipo": peca_ordem.tipo,
            "qtd_planejada": peca_ordem.qtd_planejada,
            "qtd_boa": peca_ordem.qtd_boa,
            "qtd_morta": peca_ordem.qtd_morta,
            "operador_fim": (
                f"{peca_ordem.operador_fim.matricula} - {peca_ordem.operador_fim.nome}"
                if peca_ordem.operador_fim
                else None
            ),
            "data_carga": (
                (ordem.data_carga - timedelta(hours=3)).strftime("%d/%m/%Y")
                if ordem and ordem.data_carga
                else None
            ),
        }

    # Otimiza a consulta usando select_related/prefetch_related para trazer
    # tudo de uma vez (causas, imagens de nao conformidade e de conformidade)
    # ao inves de exigir uma requisicao extra por execucao pra montar a tela.
    dados = (
        DadosExecucaoInspecao.objects.filter(inspecao__id=id)
        .select_related("inspetor__user")
        .prefetch_related(
            "causasnaoconformidade_set__causa",
            "causasnaoconformidade_set__arquivos",
        )
        .order_by("-id")
    )

    ids_execucao = [dado.id for dado in dados]
    imagens_conformidade_por_execucao = defaultdict(list)
    for arquivo in ArquivoConformidade.objects.filter(dados_execucao_id__in=ids_execucao):
        if arquivo.arquivo:
            imagens_conformidade_por_execucao[arquivo.dados_execucao_id].append(
                {"url": arquivo.arquivo.url}
            )

    list_history = []
    for dado in dados:
        causas = []
        for cnc in dado.causasnaoconformidade_set.all():
            imagens = [
                {"url": arquivo.arquivo.url}
                for arquivo in cnc.arquivos.all()
                if arquivo.arquivo
            ]
            causas_relacionadas = list(cnc.causa.all())
            causas.append(
                {
                    "nomes": [causa.nome for causa in causas_relacionadas],
                    "setor": causas_relacionadas[0].setor if causas_relacionadas else None,
                    "quantidade": cnc.quantidade,
                    "imagens": imagens,
                }
            )

        list_history.append(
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
                "causas": causas,
                "imagens_conformidade": imagens_conformidade_por_execucao.get(dado.id, []),
            }
        )

    return JsonResponse({"history": list_history, "peca_info": peca_info}, status=200)


def get_historico_causas_pintura(request, id):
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

def get_imagens_causas_conformidades_pintura(request, id, num_execucao):

    if not DadosExecucaoInspecao.objects.filter(pk=id).exists():
        return JsonResponse({'error': 'Execução de Inspeção não encontrada'}, status=404)
    

    arquivos_qs = ArquivoConformidade.objects.filter(dados_execucao_id=id, dados_execucao__num_execucao=num_execucao).only('arquivo')

    print(arquivos_qs)

    storage = S3Boto3Storage()

    imagens = [
        {'url': storage.url(arquivo.arquivo.name)}
        for arquivo in arquivos_qs if arquivo.arquivo
    ]

    return JsonResponse({'imagens': imagens})

def _erro_foto_obrigatoria_pintura(request, campo_nao_conformidade, nome_causas, nome_imagens, nome_fotos_rascunho=None):
    """Toda nao conformidade da pintura exige foto: cada bloco de causa
    precisa de ao menos uma imagem. nome_causas/nome_imagens recebem o
    indice do bloco (ex: "causas_{}" / "imagens_{}"). nome_fotos_rascunho:
    ids de fotos ja salvas no "Salvar parcial", que tambem contam. Devolve a
    mensagem de erro ou None."""
    try:
        if int(request.POST.get(campo_nao_conformidade) or 0) <= 0:
            return None
        total = int(request.POST.get("quantidade-total-causas") or 0)
    except ValueError:
        return None

    sem_foto = []
    for i in range(1, total + 1):
        fotos_rascunho = request.POST.getlist(nome_fotos_rascunho.format(i)) if nome_fotos_rascunho else []
        if not request.FILES.getlist(nome_imagens.format(i)) and not fotos_rascunho:
            nomes = Causas.objects.filter(
                id__in=request.POST.getlist(nome_causas.format(i))
            ).values_list("nome", flat=True)
            sem_foto.append(f"{i}ª causa ({', '.join(nomes)})" if nomes else f"{i}ª causa")

    if sem_foto:
        return "Foto obrigatória em toda não conformidade. Faltando em: " + "; ".join(sem_foto) + "."
    return None


def envio_inspecao_pintura(request):
    if request.method != "POST":
        return JsonResponse({"error": "Método não permitido!"}, status=405)

    id_inspecao = request.POST.get("id-inspecao-pintura")
    # Verifica se já existe uma inspeção com o mesmo ID
    if DadosExecucaoInspecao.objects.filter(inspecao__pk=id_inspecao).exists():
        return JsonResponse({"error": "Item já inspecionado."}, status=400)

    # o campo de arquivo do formulario (imagens_N) e o que o backend grava;
    # fotos_rascunho_N = fotos ja salvas no "Salvar parcial"
    erro_foto = _erro_foto_obrigatoria_pintura(
        request, "nao-conformidade-inspecao-pintura", "causas_{}", "imagens_{}", "fotos_rascunho_{}"
    )
    if erro_foto:
        return JsonResponse({"error": erro_foto}, status=400)

    try:
        with transaction.atomic():
            # Dados básicos
            data_inspecao = request.POST.get("data-inspecao-pintura")
            conformidade = request.POST.get("conformidade-inspecao-pintura")
            inspetor_id = request.POST.get("inspetor")
            nao_conformidade = request.POST.get("nao-conformidade-inspecao-pintura")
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
            )
            dados_execucao.save()

            # Verifica se há não conformidade
            if int(nao_conformidade) > 0:
                # Cria uma instância de Reinspecao
                reinspecao = Reinspecao(inspecao=inspecao, reinspecionado=False)
                reinspecao.save()

                retrabalho = Retrabalho(reinspecao=reinspecao, status="a retrabalhar")
                retrabalho.save()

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
                    # (mesmo storage/pasta), sem novo upload
                    anexar_fotos_rascunho(
                        inspecao, causa_nao_conformidade, request.POST.getlist(f"fotos_rascunho_{i}")
                    )

            encerrar_rascunho(inspecao, dados_execucao)

        return JsonResponse({"success": True})

    except Exception as e:
        return JsonResponse({"error": e}, status=400)


def rascunho_inspecao_pintura(request, id):
    """"Salvar parcial" da inspeção de pintura (lote que chega em partes),
    guardado no servidor pra continuar de qualquer aparelho."""
    inspecao = get_object_or_404(Inspecao, pk=id, pecas_ordem_pintura__isnull=False)
    return responder_rascunho(request, inspecao)


def envio_reinspecao_pintura(request):
    if request.method != "POST":
        return JsonResponse({"error": "Método não permitido!"}, status=405)

    erro_foto = _erro_foto_obrigatoria_pintura(
        request, "nao-conformidade-reinspecao-pintura", "causas_reinspecao_{}[]", "imagens_reinspecao_{}[]"
    )
    if erro_foto:
        return JsonResponse({"error": erro_foto}, status=400)

    try:
        with transaction.atomic():
            id_inspecao = request.POST.get("id-reinspecao-pintura")
            data_inspecao = request.POST.get("data-reinspecao-pintura")
            conformidade = request.POST.get("conformidade-reinspecao-pintura")
            inspetor_id = request.POST.get("inspetor-reinspecao-pintura")
            nao_conformidade = request.POST.get("nao-conformidade-reinspecao-pintura")
            quantidade_total_causas = request.POST.get("quantidade-total-causas", 0) # Default para 0

            # Validações básicas de entrada
            if not all([id_inspecao, data_inspecao, conformidade, inspetor_id, nao_conformidade]):
                return JsonResponse({"error": "Dados essenciais estão faltando."}, status=400)

            data_ajustada = timezone.make_aware(datetime.fromisoformat(data_inspecao))
            if data_ajustada > timezone.now():
                return JsonResponse({"error": "A data da inspeção não pode ser maior que hoje."}, status=400)

            inspecao = Inspecao.objects.get(id=id_inspecao)
            inspetor = Profile.objects.get(user__pk=inspetor_id)

            # Este objeto é criado em ambos os casos (conforme ou não conforme)
            dados_execucao = DadosExecucaoInspecao.objects.create(
                inspecao=inspecao,
                inspetor=inspetor,
                data_execucao=data_ajustada,
                conformidade=int(conformidade),
                nao_conformidade=int(nao_conformidade),
            )

            # Cenário 1: Existem não conformidades
            if int(nao_conformidade) > 0:
                for i in range(1, int(quantidade_total_causas) + 1):
                    # O nome da lista de causas no frontend estava errado, corrigido aqui
                    causas_ids = request.POST.getlist(f"causas_reinspecao_{i}[]") 
                    quantidade = request.POST.get(f"quantidade_reinspecao_{i}")
                    # O nome da lista de imagens no frontend estava errado, corrigido aqui
                    imagens = request.FILES.getlist(f"imagens_reinspecao_{i}[]") 

                    if not causas_ids or not quantidade:
                        raise ValueError(f"Causa ou quantidade faltando para o item {i}.")

                    causas_objs = Causas.objects.filter(id__in=causas_ids)
                    causa_nao_conformidade = CausasNaoConformidade.objects.create(
                        dados_execucao=dados_execucao, quantidade=int(quantidade)
                    )
                    causa_nao_conformidade.causa.add(*causas_objs)

                    for imagem in imagens:
                        ArquivoCausa.objects.create(
                            causa_nao_conformidade=causa_nao_conformidade,
                            arquivo=imagem,
                        )
            
            # Cenário 2: Tudo está conforme
            else:
                # Busca as imagens do campo de conformidade
                imagens_conformidade = request.FILES.getlist('imagens_conformidade')

                if imagens_conformidade:
                    ArquivoConformidade.objects.create(
                        dados_execucao=dados_execucao,
                        arquivo=imagens_conformidade[0]
                    )

            # Em ambos os cenários, marcamos a reinspeção como concluída
            reinspecao = Reinspecao.objects.filter(inspecao=inspecao).first()
            if reinspecao:
                reinspecao.reinspecionado = True
                reinspecao.save()

        return JsonResponse({"success": True})

    except Inspecao.DoesNotExist:
        return JsonResponse({"error": "Inspeção não encontrada."}, status=404)
    except Profile.DoesNotExist:
        return JsonResponse({"error": "Inspetor não encontrado."}, status=404)
    except Exception as e:
        # Retorna um erro mais descritivo para depuração
        return JsonResponse({"error": f"Ocorreu um erro interno: {str(e)}"}, status=500)


def dashboard_pintura(request):

    return render(request, "dashboard/pintura.html")


### dashboard pintura ###


def indicador_pintura_analise_temporal(request):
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

    sql = """
    WITH producao_total AS (
        SELECT 
            EXTRACT(YEAR FROM data) AS ano,
            EXTRACT(MONTH FROM data) AS mes,
            SUM(qtd_boa) AS total_produzido
        FROM apontamento_v2.apontamento_pintura_pecasordem
        WHERE qtd_boa IS NOT NULL
            AND data >= %(data_inicio)s
            AND data < %(data_fim)s
        GROUP BY EXTRACT(YEAR FROM data), EXTRACT(MONTH FROM data)
    ),
    inspecoes_total AS (
        SELECT
            EXTRACT(YEAR FROM app.data) AS ano,
            EXTRACT(MONTH FROM app.data) AS mes,
            SUM(dei.conformidade) AS total_conforme,
            SUM(dei.nao_conformidade) AS total_nao_conforme
        FROM apontamento_v2.apontamento_pintura_pecasordem app
        INNER JOIN apontamento_v2.inspecao_inspecao i ON i.pecas_ordem_pintura_id = app.id
        INNER JOIN apontamento_v2.inspecao_dadosexecucaoinspecao dei ON dei.inspecao_id = i.id
        WHERE app.data >= %(data_inicio)s
          AND app.data < %(data_fim)s
        GROUP BY EXTRACT(YEAR FROM app.data), EXTRACT(MONTH FROM app.data)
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


def indicador_pintura_resumo_analise_temporal(request):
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

    sql = """
    WITH producao_total AS (
    SELECT 
        EXTRACT(YEAR FROM data) AS ano,
        EXTRACT(MONTH FROM data) AS mes,
        SUM(qtd_boa) AS total_produzido
    FROM apontamento_v2.apontamento_pintura_pecasordem
    WHERE qtd_boa IS NOT NULL
        AND data >= %(data_inicio)s
        AND data < %(data_fim)s
    GROUP BY EXTRACT(YEAR FROM data), EXTRACT(MONTH FROM data)
    ),
    inspecoes_total AS (
        SELECT
            EXTRACT(YEAR FROM app.data) AS ano,
            EXTRACT(MONTH FROM app.data) AS mes,
            SUM(dei.conformidade) AS total_conforme,
            SUM(dei.nao_conformidade) AS total_nao_conforme
        FROM apontamento_v2.apontamento_pintura_pecasordem app
        INNER JOIN apontamento_v2.inspecao_inspecao i ON i.pecas_ordem_pintura_id = app.id
        INNER JOIN apontamento_v2.inspecao_dadosexecucaoinspecao dei ON dei.inspecao_id = i.id
        WHERE app.data >= %(data_inicio)s
          AND app.data < %(data_fim)s
        GROUP BY EXTRACT(YEAR FROM app.data), EXTRACT(MONTH FROM app.data)
    ),
    nc_ordens AS (
        SELECT
            EXTRACT(YEAR FROM app.data) AS ano,
            EXTRACT(MONTH FROM app.data) AS mes,
            COUNT(DISTINCT app.ordem_id) AS total_ordens_nc
        FROM apontamento_v2.inspecao_causasnaoconformidade cnc
        JOIN apontamento_v2.inspecao_dadosexecucaoinspecao dei ON cnc.dados_execucao_id = dei.id
        JOIN apontamento_v2.inspecao_inspecao i ON dei.inspecao_id = i.id
        JOIN apontamento_v2.inspecao_causasnaoconformidade_causa cnc_c ON cnc.id = cnc_c.causasnaoconformidade_id
        JOIN apontamento_v2.apontamento_pintura_pecasordem app ON app.id = i.pecas_ordem_pintura_id
        WHERE i.pecas_ordem_pintura_id IS NOT NULL
            AND app.data >= %(data_inicio)s
            AND app.data < %(data_fim)s
        GROUP BY EXTRACT(YEAR FROM app.data), EXTRACT(MONTH FROM app.data)
    )
    SELECT 
        p.ano,
        p.mes,
        p.total_produzido,
        (COALESCE(i.total_conforme, 0) - COALESCE(i.total_nao_conforme, 0)) AS total_conforme,
        COALESCE(i.total_nao_conforme, 0) AS total_nao_conforme,
        COALESCE(n.total_ordens_nc, 0) AS total_ordens_nc
    FROM producao_total p
    LEFT JOIN inspecoes_total i ON p.ano = i.ano AND p.mes = i.mes
    LEFT JOIN nc_ordens n ON p.ano = n.ano AND p.mes = n.mes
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
        ano, mes_num, total_prod, total_conf, total_nc, total_ordens_nc = row
        total_insp = total_nc + total_conf
        perc_insp = (total_insp / total_prod) * 100 if total_prod else 0

        resultado.append(
            {
                "Data": f"{int(ano)}-{int(mes_num):02}",
                "N° de peças produzidas": int(total_prod or 0),
                "N° de inspeções": int(total_insp or 0),
                "N° de peças não conforme": int(total_nc or 0),
                "Lotes não conforme": int(total_ordens_nc or 0),
                "% de inspeção": f"{perc_insp:.2f} %",
            }
        )

    return JsonResponse(resultado, safe=False)


def causas_nao_conformidade_mensal(request):
    # Obtém parâmetros de data da requisição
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

    sql = """
        WITH causas_por_registro AS (
            SELECT
                app.data::date AS data_inspecao,
                app.peca AS peca,
                app.ordem_id AS ordem_id,
                cnc.quantidade AS quantidade,
                STRING_AGG(DISTINCT c.nome, ', ' ORDER BY c.nome) AS causa
            FROM apontamento_v2.inspecao_causasnaoconformidade cnc
            JOIN apontamento_v2.inspecao_dadosexecucaoinspecao de ON cnc.dados_execucao_id = de.id
            JOIN apontamento_v2.inspecao_inspecao i ON de.inspecao_id = i.id
            JOIN apontamento_v2.inspecao_causasnaoconformidade_causa cnc_c ON cnc.id = cnc_c.causasnaoconformidade_id
            JOIN apontamento_v2.inspecao_causas c ON c.id = cnc_c.causas_id
            JOIN apontamento_v2.apontamento_pintura_pecasordem app ON app.id = i.pecas_ordem_pintura_id
            WHERE i.pecas_ordem_pintura_id IS NOT NULL
              AND app.data >= %(data_inicio)s
              AND app.data < %(data_fim)s
            GROUP BY app.data::date, app.peca, app.ordem_id, cnc.id, cnc.quantidade
        )
        SELECT
            TO_CHAR(data_inspecao, 'YYYY-MM-DD') AS data_execucao,
            causa,
            SUM(quantidade) AS total_nao_conformidades,
            peca,
            ordem_id
        FROM causas_por_registro
        GROUP BY data_inspecao, peca, ordem_id, causa
        ORDER BY data_inspecao ASC, ordem_id ASC, peca ASC, causa ASC;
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

    resultado = [
        {
            "data_execucao": row[0],
            "nome_causa": row[1],
            "quantidade": row[2],
            "peca": row[3],
            "ordem_id": row[4],
        }
        for row in rows
    ]

    return JsonResponse(resultado, safe=False)


def imagens_nao_conformidade_pintura(request):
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

    sql = """
        SELECT
            (i.data_inspecao - INTERVAL '3 hour') AS data_execucao,
            cnc.quantidade,
            a.arquivo AS arquivo_url,
            ARRAY_AGG(c.nome) AS causas
        FROM apontamento_v2.inspecao_causasnaoconformidade cnc
        JOIN apontamento_v2.inspecao_dadosexecucaoinspecao de ON cnc.dados_execucao_id = de.id
        JOIN apontamento_v2.inspecao_inspecao i ON de.inspecao_id = i.id
        LEFT JOIN apontamento_v2.inspecao_arquivocausa a ON a.causa_nao_conformidade_id = cnc.id
        LEFT JOIN apontamento_v2.inspecao_causasnaoconformidade_causa cnc_c ON cnc.id = cnc_c.causasnaoconformidade_id
        LEFT JOIN apontamento_v2.inspecao_causas c ON cnc_c.causas_id  = c.id
        WHERE de.data_execucao IS NOT NULL
        AND i.pecas_ordem_pintura_id IS NOT NULL
        AND de.data_execucao >= %(data_inicio)s
        AND de.data_execucao <= %(data_fim)s
        AND a.arquivo IS NOT NULL
        GROUP BY cnc.id, i.data_inspecao, a.arquivo, cnc.quantidade
        ORDER BY i.data_inspecao DESC;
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
    for data_execucao, quantidade, arquivo_url, causas in rows:
        resultado.append(
            {
                "data_execucao": data_execucao.strftime("%Y-%m-%d %H:%M:%S"),
                "quantidade": quantidade,
                "arquivo_url": arquivo_url,
                "causas": causas,
            }
        )

    return JsonResponse(resultado, safe=False)


def causas_nao_conformidade_por_tipo(request):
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

    sql = """
    SELECT
        TO_CHAR(pop.data, 'YYYY-MM') AS data_inspecao,
        STRING_AGG(DISTINCT c.nome, ', ' ORDER BY c.nome) AS Causa,
        UPPER(pop.tipo) AS Tipo,
        pop.peca AS Peça,
        MAX(cnc.quantidade) AS Quantidade
    FROM apontamento_v2.inspecao_causasnaoconformidade cnc
    JOIN apontamento_v2.inspecao_dadosexecucaoinspecao de ON cnc.dados_execucao_id = de.id
    JOIN apontamento_v2.inspecao_inspecao i ON de.inspecao_id = i.id
    JOIN apontamento_v2.apontamento_pintura_pecasordem pop ON i.pecas_ordem_pintura_id = pop.id
    JOIN apontamento_v2.inspecao_causasnaoconformidade_causa link ON cnc.id = link.causasnaoconformidade_id
    JOIN apontamento_v2.inspecao_causas c ON link.causas_id = c.id
    WHERE i.pecas_ordem_pintura_id IS NOT NULL
      AND pop.data >= %(data_inicio)s
      AND pop.data < %(data_fim)s
    GROUP BY TO_CHAR(pop.data, 'YYYY-MM'), UPPER(pop.tipo), pop.peca, cnc.id
    ORDER BY data_inspecao, Tipo, Peça, Causa;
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
    for data, causa, tipo, peca, quantidade in rows:
        resultado.append(
            {
                "Data": data,
                "Causa": causa,
                "Tipo": tipo,
                "Peça": peca,
                "Quantidade": quantidade,
            }
        )

    return JsonResponse(resultado, safe=False)

def causas_nao_conformidade_diaria(request):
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

    sql = """
        SELECT
            TO_CHAR(app.data::date, 'YYYY-MM-DD') AS dia,
            app.peca AS peca,
            o.cor AS cor,

            -- concatena causas sem duplicar
            STRING_AGG(DISTINCT c.nome, ', ') AS causas,

            -- soma correta das NC
            SUM(cnc.quantidade) AS total_nao_conformidades,

            -- produção (uma vez por ordem)
            SUM(DISTINCT app.qtd_boa) AS total_produzidas
        FROM apontamento_v2.apontamento_pintura_pecasordem app
        JOIN apontamento_v2.core_ordem o
            ON o.id = app.ordem_id
        JOIN apontamento_v2.inspecao_inspecao i
            ON app.id = i.pecas_ordem_pintura_id
        JOIN apontamento_v2.inspecao_dadosexecucaoinspecao de
            ON de.inspecao_id = i.id
        JOIN apontamento_v2.inspecao_causasnaoconformidade cnc
            ON cnc.dados_execucao_id = de.id
        JOIN apontamento_v2.inspecao_causasnaoconformidade_causa cnc_c
            ON cnc.id = cnc_c.causasnaoconformidade_id
        JOIN apontamento_v2.inspecao_causas c
            ON c.id = cnc_c.causas_id
        WHERE app.data >= %(data_inicio)s
          AND app.data < %(data_fim)s
        GROUP BY dia, app.peca, o.cor
        ORDER BY dia ASC, app.peca ASC;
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

    resultado = [
        {
            "data_execucao": row[0],
            "peca": row[1],
            "cor": row[2],
            "causas": row[3],  # ex: "Escorrimento, Mancha, Falta de tinta"
            "quantidade_nao_conforme": row[4],
            "quantidade_produzida": row[5],
        }
        for row in rows
    ]

    return JsonResponse(resultado, safe=False)
