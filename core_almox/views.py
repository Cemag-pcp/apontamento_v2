from django.conf import settings
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse, HttpResponse, HttpResponseForbidden
from django.db import transaction
from django.db.models import Count, ProtectedError, Q
from django.utils.timezone import localtime, now
from django.core.paginator import Paginator


from solicitacao_almox.models import SolicitacaoRequisicao, SolicitacaoTransferencia
from solicitacao_almox import innovaro_requisicao
from solicitacao_almox.forms import SolicitacaoRequisicaoForm, SolicitacaoTransferenciaForm
from cadastro_almox.forms import FuncionarioAlmoxForm, RegraSlaAlmoxForm
from cadastro_almox.models import (
    Cc,
    ClasseRequisicao,
    OperadorAlmox,
    Funcionario,
    ItensSolicitacao,
    ItensTransferencia,
    RegraSlaAlmox,
)
from core.models import Profile
from core_almox.models import RegistroAcaoSolicitacaoAlmox
from core.utils import notificar_acao_almox
from core.respostas import requisicao_fetch, resposta_erro, resposta_ok

from datetime import datetime, timedelta
from urllib.parse import urlencode
from automacoes.conexao_plan import busca_saldo_recurso_central
from time import time
import environ
from zoneinfo import ZoneInfo
import os
import requests


env=environ.Env()


TIPOS_ACESSO_GERIR_CADASTRO_ALMOX = {"almoxarifado", "supervisor", "admin", "pcp"}


def _usuario_pode_gerir_cadastro_almox(request):
    if not request.user.is_authenticated:
        return False

    profile = Profile.objects.filter(user=request.user).first()
    return profile is not None and profile.tipo_acesso in TIPOS_ACESSO_GERIR_CADASTRO_ALMOX


def _cor_texto_contraste(cor_hex):
    if not cor_hex or len(cor_hex) != 7 or not cor_hex.startswith("#"):
        return "#ffffff"

    try:
        r = int(cor_hex[1:3], 16)
        g = int(cor_hex[3:5], 16)
        b = int(cor_hex[5:7], 16)
    except ValueError:
        return "#ffffff"

    luminancia = (0.299 * r) + (0.587 * g) + (0.114 * b)
    return "#000000" if luminancia > 186 else "#ffffff"


def _gerar_payload_solicitacao(solicitacao, tipo_solicitacao):
    payload = {
        'id': solicitacao.id,
        'tipo_solicitacao': tipo_solicitacao,
        'funcionario': str(solicitacao.funcionario),
        'item': str(solicitacao.item),
        'quantidade': str(solicitacao.quantidade),
        'obs': solicitacao.obs or '',
    }

    if tipo_solicitacao == 'requisicao':
        payload['classe_requisicao'] = str(solicitacao.classe_requisicao)
        payload['cc'] = str(solicitacao.cc)
    else:
        payload['deposito_destino'] = str(solicitacao.deposito_destino)

    return payload


def _registrar_acao_solicitacao(request, solicitacao, tipo_solicitacao, acao, motivo):
    RegistroAcaoSolicitacaoAlmox.objects.create(
        tipo_solicitacao=tipo_solicitacao,
        acao=acao,
        solicitacao_id_original=solicitacao.id,
        motivo=motivo.strip(),
        payload=_gerar_payload_solicitacao(solicitacao, tipo_solicitacao),
        usuario=request.user if request.user.is_authenticated else None,
    )

def _quantidade_entrega(solicitacao):
    """Quantidade que sai do almox: a conferida na entrega (app) ou, sem ela, a solicitada."""
    if solicitacao.quantidade_entregue is not None:
        return solicitacao.quantidade_entregue
    return solicitacao.quantidade
# Marcador em chave_innovaro da solicitacao que ficou sem resposta do
# Innovaro (read timeout): a requisicao saiu, entao a transferencia PODE ter
# sido registrada. Fica fora da lista normal (o claim exige chave nula) ate
# alguem conferir no Innovaro e escolher confirmar ou reenviar.
CHAVE_VERIFICAR = 'VERIFICAR'
CHAVE_CONFIRMADA_MANUAL = 'CONFIRMADA-MANUAL'
MSG_VERIFICAR = (
    'O Innovaro não respondeu a tempo, mas a transferência pode ter sido registrada. '
    'Ela foi para a fila de verificação manual: confira no Innovaro antes de transferir de novo.'
)


def _marcar_verificacao_manual(solicitacao, detalhe, entregue_por=None, data_entrega=None,
                               prefixo="[VERIFICAR NO INNOVARO]"):
    quando = localtime(now()).strftime('%d/%m/%Y %H:%M')
    quem = f" | operador {entregue_por.matricula} - {entregue_por.nome}" if entregue_por else ""
    data = f" | entrega {data_entrega}" if data_entrega else ""
    solicitacao.chave_innovaro = CHAVE_VERIFICAR
    solicitacao.rpa = f"{prefixo} {quando}{quem}{data} | {detalhe}"
    # quantidade_entregue vai junto: é a que foi enviada ao Innovaro
    solicitacao.save(update_fields=["rpa", "chave_innovaro", "quantidade_entregue"])


def _transferir_e_registrar(solicitacao, entregue_por, data_entrega):
    """Envia uma transferencia ja "claimada" (chave_innovaro=PROCESSANDO) e
    registra o resultado. Retorna (situacao, mensagem):
    'ok' | 'erro' (liberada pra tentar de novo) | 'verificar' (fila manual)."""
    chave, erro, incerto = _chamar_innovaro_transferir(solicitacao)
    if incerto:
        _marcar_verificacao_manual(solicitacao, erro, entregue_por, data_entrega)
        return 'verificar', MSG_VERIFICAR
    if erro:
        solicitacao.rpa = erro
        solicitacao.chave_innovaro = None  # libera o claim
        solicitacao.save(update_fields=["rpa", "chave_innovaro"])
        return 'erro', erro

    solicitacao.entregue_por = entregue_por
    solicitacao.data_entrega = data_entrega
    solicitacao.chave_innovaro = str(chave) if chave else None
    solicitacao.rpa = None
    solicitacao.save()
    notificar_acao_almox("entregar", "transferencia", solicitacao.id)
    return 'ok', ''


# --- Requisição lançada direto no Innovaro (API criaBaixada) ---
# Só vale com a API configurada (innovaro_requisicao.habilitada()); sem ela a
# entrega só marca a requisição e o robô (automacao_adm/requisicao) lança.
# O robô pega toda requisição com data_entrega preenchida e rpa diferente de
# 'OK' ou 'VERIFICAR...': por isso o sucesso grava rpa='OK', a fila de
# verificação usa o prefixo 'VERIFICAR' e só se grava data_entrega no fim.
MSG_VERIFICAR_REQUISICAO = (
    'O Innovaro não respondeu a tempo, mas a requisição pode ter sido lançada. '
    'Ela foi para a fila de verificação manual: confira no Innovaro antes de lançar de novo.'
)
PREFIXO_VERIFICAR_REQUISICAO = 'VERIFICAR NO INNOVARO:'
PREFIXO_ENVIANDO = 'ENVIANDO AO INNOVARO desde '
# O envio leva no máximo ~30 s; reserva mais velha que isso é um envio que
# morreu no meio (worker derrubado, deploy): vai para a fila de verificação.
LIMITE_ENVIO_REQUISICAO = timedelta(minutes=2)


def _reservar_requisicao(solicitacao_id, da_fila=False):
    """Claim atômico: só uma pessoa envia cada requisição. Parte da chave nula
    (entrega normal) ou de VERIFICAR (fila de verificação)."""
    filtro = Q(chave_innovaro=CHAVE_VERIFICAR) if da_fila else Q(chave_innovaro__isnull=True)
    with transaction.atomic():
        return SolicitacaoRequisicao.objects.filter(
            filtro, id=solicitacao_id, entregue_por__isnull=True
        ).update(chave_innovaro='PROCESSANDO', rpa=PREFIXO_ENVIANDO + now().isoformat())


def _motivo_requisicao_nao_reservada(solicitacao):
    solicitacao.refresh_from_db()
    chave_atual = solicitacao.chave_innovaro or ''
    if solicitacao.entregue_por_id:
        return f'A requisição #{solicitacao.id} já foi entregue.'
    if chave_atual == 'PROCESSANDO':
        return 'Requisição em processamento por outro usuário. Aguarde.'
    if chave_atual == CHAVE_VERIFICAR:
        return MSG_VERIFICAR_REQUISICAO
    return f'A requisição #{solicitacao.id} já foi lançada no Innovaro (chave: {chave_atual}).'


def _lancar_requisicao(solicitacao, entregue_por, data_entrega):
    """Lança uma requisição já reservada (PROCESSANDO) e registra o resultado.
    Retorna (situacao, mensagem): 'ok' | 'erro' (liberada para tentar de novo)
    | 'verificar' (fila manual)."""
    try:
        chave = innovaro_requisicao.lancar(solicitacao)
    except innovaro_requisicao.RequisicaoRecusada as exc:
        solicitacao.rpa = f"ERRO: {exc}"
        solicitacao.chave_innovaro = None  # libera o claim
        solicitacao.save(update_fields=["rpa", "chave_innovaro"])
        return 'erro', f'O Innovaro não lançou a requisição: {exc}'
    except Exception as exc:  # ResultadoIncerto ou falha inesperada: pode ter gravado
        print(f"[Innovaro requisicao #{solicitacao.id}] incerto: {exc!r}")
        _marcar_verificacao_manual(
            solicitacao, str(exc), entregue_por, data_entrega, prefixo=PREFIXO_VERIFICAR_REQUISICAO
        )
        return 'verificar', MSG_VERIFICAR_REQUISICAO

    solicitacao.entregue_por = entregue_por
    solicitacao.data_entrega = data_entrega
    solicitacao.chave_innovaro = str(chave)
    solicitacao.rpa = 'OK'  # impede o robô de lançar de novo
    solicitacao.save()
    notificar_acao_almox("entregar", "requisicao", solicitacao.id)
    return 'ok', ''


def _requisicoes_com_envio_travado():
    """Manda para a fila de verificação as reservas que passaram do limite."""
    limite = now() - LIMITE_ENVIO_REQUISICAO
    travadas = SolicitacaoRequisicao.objects.filter(
        chave_innovaro='PROCESSANDO', entregue_por__isnull=True, rpa__startswith=PREFIXO_ENVIANDO,
    ).only("id", "rpa")
    for sol in travadas:
        try:
            desde = datetime.fromisoformat(sol.rpa[len(PREFIXO_ENVIANDO):])
        except ValueError:
            continue
        if desde >= limite:
            continue
        quando = localtime(desde).strftime('%d/%m/%Y %H:%M')
        # condicional: se o envio terminar agora, o resultado dele vale
        SolicitacaoRequisicao.objects.filter(
            id=sol.id, chave_innovaro='PROCESSANDO', rpa=sol.rpa
        ).update(
            chave_innovaro=CHAVE_VERIFICAR,
            rpa=(f"{PREFIXO_VERIFICAR_REQUISICAO} {quando} | O envio ao Innovaro começou e não "
                 "terminou (sem resposta ou o servidor caiu no meio)."),
        )


def _chamar_innovaro_transferir(solicitacao):
    """Retorna (chave | None, erro | None, incerto). incerto=True quando a
    requisicao saiu mas o Innovaro nao respondeu (read timeout): nao da pra
    saber se a transferencia foi registrada."""
    payload = {
        "id": f"almox-transferencia-{solicitacao.id}",
        "pessoa": '4395',
        "recurso": solicitacao.item.codigo,
        "quantidade": _quantidade_entrega(solicitacao),
        "depositoOrigem": "Almox central",
        "depositoDestino": solicitacao.deposito_destino.nome,
    }

    if os.getenv("DJANGO_ENV") == "dev":
        url = "https://hcemag.innovaro.com.br/api/integracao/v1/producao/transferir"
    else:
        url = "https://cemag.innovaro.com.br/api/integracao/v1/producao/transferir"

    print(f"[Innovaro] payload enviado: {payload}")
    print(f"[Innovaro] URL: {url}")

    try:
        response = requests.post(url, json=payload, auth=(settings.ERP_USER, settings.ERP_PASSWORD), timeout=(5, 20))
    except requests.exceptions.ReadTimeout as exc:
        print(f"[Innovaro] sem resposta (read timeout): {exc}")
        return None, f"Innovaro sem resposta (read timeout): {exc}", True
    except requests.RequestException as exc:
        print(f"[Innovaro] erro de conexão: {exc}")
        return None, f"Erro de conexão com o Innovaro: {exc}", False

    print(f"[Innovaro] status: {response.status_code}")
    print(f"[Innovaro] resposta: {response.text}")

    try:
        resp_json = response.json()
    except ValueError:
        resp_json = {}

    if not response.ok or resp_json.get("status") == "Error":
        detail = resp_json.get("description") or response.text
        return None, f"Innovaro retornou erro: {detail}", False

    chave = resp_json.get("chaveTransferencia")
    print(f"[Innovaro] chave extraída: {chave}")
    return chave, None, False


def _chamar_innovaro_transferir_lote(solicitacoes):
    """Envia lista de transferências ao Innovaro. Retorna lista de
    (solicitacao, chave, erro, incerto) - incerto=True vai pra fila de
    verificacao manual (sem resposta ou item ausente na resposta)."""
    payload = [
        {
            "id": f"almox-transferencia-{s.id}",
            "pessoa": '4395',
            "recurso": s.item.codigo,
            "quantidade": _quantidade_entrega(s),
            "depositoOrigem": "Almox central",
            "depositoDestino": s.deposito_destino.nome,
        }
        for s in solicitacoes
    ]

    if os.getenv("DJANGO_ENV") == "dev":
        url = "https://hcemag.innovaro.com.br/api/integracao/v1/producao/transferir"
    else:
        url = "https://cemag.innovaro.com.br/api/integracao/v1/producao/transferir"

    print(f"[Innovaro Lote] payload: {payload}")
    print(f"[Innovaro Lote] URL: {url}")

    try:
        response = requests.post(url, json=payload, auth=(settings.ERP_USER, settings.ERP_PASSWORD), timeout=(5, 20))
    except requests.exceptions.ReadTimeout as exc:
        print(f"[Innovaro Lote] sem resposta (read timeout): {exc}")
        return [(s, None, f"Innovaro sem resposta (read timeout): {exc}", True) for s in solicitacoes]
    except requests.RequestException as exc:
        print(f"[Innovaro Lote] erro de conexão: {exc}")
        return [(s, None, f"Erro de conexão: {exc}", False) for s in solicitacoes]

    print(f"[Innovaro Lote] status: {response.status_code}")
    print(f"[Innovaro Lote] resposta: {response.text}")

    try:
        resp_list = response.json()
        if not isinstance(resp_list, list):
            resp_list = [resp_list]
    except ValueError:
        err = f"Resposta inválida do Innovaro: {response.text}"
        # HTTP OK com corpo ilegivel: nao da pra saber o que foi registrado
        return [(s, None, err, response.ok) for s in solicitacoes]

    result_map = {item.get("id"): item for item in resp_list if isinstance(item, dict)}

    results = []
    for s in solicitacoes:
        item_resp = result_map.get(f"almox-transferencia-{s.id}")
        if item_resp is None:
            results.append((s, None, "Innovaro não devolveu o resultado deste item.", True))
        elif item_resp.get("status") == "Error":
            results.append((s, None, item_resp.get("description") or "Erro desconhecido", False))
        else:
            results.append((s, item_resp.get("chaveTransferencia"), None, False))

    return results


def entregar_solicitacao(solicitacao, tipo_solicitacao, entregue_por, data_entrega, quantidade_entregue=None):
    """Marca a solicitação como entregue (transferência passa pelo Innovaro antes).

    Retorna (status_http, mensagem_erro). Usada pela tela web e pelo app.
    """
    if quantidade_entregue is not None:
        solicitacao.quantidade_entregue = quantidade_entregue

    if tipo_solicitacao == "transferencia":
        # Claim atômico: só avança se chave_innovaro ainda for nula
        with transaction.atomic():
            claimed = SolicitacaoTransferencia.objects.filter(
                id=solicitacao.id, chave_innovaro__isnull=True
            ).update(chave_innovaro='PROCESSANDO')

        if not claimed:
            solicitacao.refresh_from_db()
            chave_atual = solicitacao.chave_innovaro or ''
            if chave_atual == 'PROCESSANDO':
                msg = 'Solicitação em processamento por outro usuário. Aguarde.'
            elif chave_atual == CHAVE_VERIFICAR:
                msg = MSG_VERIFICAR
            else:
                msg = f'Solicitação #{solicitacao.id} já foi processada no Innovaro (chave: {chave_atual}).'
            return 409, msg

        situacao, mensagem = _transferir_e_registrar(solicitacao, entregue_por, data_entrega)
        if situacao != 'ok':
            return 502, mensagem
        return 200, None

    if innovaro_requisicao.habilitada():
        # Requisição lançada direto no Innovaro (API criaBaixada)
        if not _reservar_requisicao(solicitacao.id):
            return 409, _motivo_requisicao_nao_reservada(solicitacao)
        quantidade = solicitacao.quantidade_entregue
        solicitacao.refresh_from_db()
        solicitacao.quantidade_entregue = quantidade
        situacao, mensagem = _lancar_requisicao(solicitacao, entregue_por, data_entrega)
        if situacao != 'ok':
            return 502, mensagem
        return 200, None

    solicitacao.entregue_por = entregue_por
    solicitacao.data_entrega = data_entrega
    solicitacao.save()

    notificar_acao_almox("entregar", tipo_solicitacao, solicitacao.id)
    return 200, None


@login_required
def lista_solicitacoes(request):
    tipo_sol = request.POST.get("type_sol")
    requisicoes = SolicitacaoRequisicao.objects.filter(entregue_por=None).select_related(
        "funcionario", "item", "classe_requisicao", "status"
    )
    transferencias = SolicitacaoTransferencia.objects.filter(entregue_por=None).select_related(
        "funcionario", "item", "status", "deposito_destino"
    )
    operadores_entrega = OperadorAlmox.objects.filter(status=True)

    draw = int(request.POST.get('draw', 1))
    start = int(request.POST.get('start', 0))  # Índice da primeira linha da página atual
    length = int(request.POST.get('length', 10))  # Quantidade de registros por página
    # search = request.GET.get('search[value]', '')  # Texto de pesquisa, se houver

    if request.method == "POST":
        if "type_sol" in request.POST:
            pass
        elif "entregar_lote" in request.POST:
            ids_raw = request.POST.getlist("solicitacao_ids[]")
            matricula = request.POST.get("matricula")
            data_entrega = request.POST.get("data_entrega")

            entregue_por = get_object_or_404(OperadorAlmox, matricula=matricula)
            solicitacoes = list(
                SolicitacaoTransferencia.objects.filter(id__in=ids_raw)
                .select_related("funcionario", "item", "deposito_destino")
            )

            # Claim atômico: marca como PROCESSANDO apenas as que ainda não têm chave
            with transaction.atomic():
                claimed_count = SolicitacaoTransferencia.objects.filter(
                    id__in=[s.id for s in solicitacoes], chave_innovaro__isnull=True
                ).update(chave_innovaro='PROCESSANDO')

            # Recarrega do banco para saber quais foram claimadas
            solicitacoes_db = list(
                SolicitacaoTransferencia.objects.filter(id__in=[s.id for s in solicitacoes])
                .select_related("funcionario", "item", "deposito_destino")
            )

            erros = []
            for s in solicitacoes_db:
                if s.chave_innovaro != 'PROCESSANDO':
                    msg = (MSG_VERIFICAR if s.chave_innovaro == CHAVE_VERIFICAR
                           else f'Solicitação #{s.id} já foi processada no Innovaro (chave: {s.chave_innovaro}).')
                    erros.append({"id": s.id, "erro": msg})

            solicitacoes = [s for s in solicitacoes_db if s.chave_innovaro == 'PROCESSANDO']

            if not solicitacoes:
                return JsonResponse({'status': 'Erro', 'mensagem': 'Todas as solicitações selecionadas já foram processadas ou estão em processamento.', 'erros': erros}, status=409)

            resultados = _chamar_innovaro_transferir_lote(solicitacoes)

            sucesso = []
            verificar = []
            for sol, chave, erro, incerto in resultados:
                if incerto:
                    _marcar_verificacao_manual(sol, erro, entregue_por, data_entrega)
                    verificar.append(sol.id)
                    erros.append({"id": sol.id, "erro": MSG_VERIFICAR})
                elif erro:
                    sol.rpa = erro
                    sol.chave_innovaro = None  # libera o claim
                    sol.save(update_fields=["rpa", "chave_innovaro"])
                    erros.append({"id": sol.id, "erro": erro})
                else:
                    sol.entregue_por = entregue_por
                    sol.data_entrega = data_entrega
                    sol.chave_innovaro = str(chave) if chave else None
                    sol.rpa = None
                    sol.save()
                    notificar_acao_almox("entregar", "transferencia", sol.id)
                    sucesso.append(sol.id)

            return JsonResponse({
                'status': 'Parcial' if erros else 'Sucesso',
                'tipo': 'transferencia',
                'sucesso': sucesso,
                'verificar': verificar,
                'erros': erros,
            })

        elif ("verificacao_confirmar" in request.POST or "verificacao_reenviar" in request.POST) \
                and request.POST.get("tipo_solicitacao") == "requisicao":
            # Fila de verificacao manual das requisicoes (API criaBaixada).
            solicitacao = get_object_or_404(
                SolicitacaoRequisicao.objects.select_related("item", "funcionario", "cc", "classe_requisicao"),
                id=request.POST.get("solicitacao_id"),
            )
            entregue_por = get_object_or_404(OperadorAlmox, matricula=request.POST.get("matricula"))
            data_entrega = request.POST.get("data_entrega")
            reenviar = "verificacao_reenviar" in request.POST

            if not _reservar_requisicao(solicitacao.id, da_fila=True):
                return JsonResponse({
                    'status': 'Erro',
                    'mensagem': 'Esta requisição não está mais na fila de verificação (já foi resolvida por outro usuário).',
                }, status=409)
            solicitacao.refresh_from_db()

            if reenviar:
                # seguro: antes de enviar, procura a marca [CMGPROD#id] no Innovaro
                situacao, mensagem = _lancar_requisicao(solicitacao, entregue_por, data_entrega)
                if situacao == 'ok':
                    return JsonResponse({'status': 'Sucesso', 'tipo': 'requisicao', 'chave': solicitacao.chave_innovaro})
                return JsonResponse({'status': 'Erro', 'mensagem': mensagem}, status=502)

            # Ja estava no Innovaro: marca como entregue sem chamar a API de novo
            chave = (request.POST.get("chave_innovaro") or "").strip()
            solicitacao.entregue_por = entregue_por
            solicitacao.data_entrega = data_entrega
            solicitacao.chave_innovaro = chave or CHAVE_CONFIRMADA_MANUAL
            solicitacao.rpa = 'OK'  # impede o robô de lançar
            solicitacao.save()
            notificar_acao_almox("entregar", "requisicao", solicitacao.id)
            return JsonResponse({'status': 'Sucesso', 'tipo': 'requisicao'})

        elif "verificacao_confirmar" in request.POST or "verificacao_reenviar" in request.POST:
            # Fila de verificacao manual (transferencias sem resposta do Innovaro).
            solicitacao = get_object_or_404(
                SolicitacaoTransferencia.objects.select_related("item", "deposito_destino"),
                id=request.POST.get("solicitacao_id"),
            )
            entregue_por = get_object_or_404(OperadorAlmox, matricula=request.POST.get("matricula"))
            data_entrega = request.POST.get("data_entrega")
            reenviar = "verificacao_reenviar" in request.POST

            # Claim atomico a partir de VERIFICAR: so uma pessoa resolve cada item
            with transaction.atomic():
                claimed = SolicitacaoTransferencia.objects.filter(
                    id=solicitacao.id, chave_innovaro=CHAVE_VERIFICAR, entregue_por__isnull=True
                ).update(chave_innovaro='PROCESSANDO')
            if not claimed:
                return JsonResponse({
                    'status': 'Erro',
                    'mensagem': 'Esta transferência não está mais na fila de verificação (já foi resolvida por outro usuário).',
                }, status=409)
            solicitacao.refresh_from_db()

            if reenviar:
                situacao, mensagem = _transferir_e_registrar(solicitacao, entregue_por, data_entrega)
                if situacao == 'ok':
                    return JsonResponse({'status': 'Sucesso', 'tipo': 'transferencia'})
                return JsonResponse({'status': 'Erro', 'mensagem': mensagem}, status=502)

            # Ja estava no Innovaro: marca como entregue sem chamar a API de novo
            chave = (request.POST.get("chave_innovaro") or "").strip()
            usuario = request.user.get_full_name() or request.user.username
            solicitacao.entregue_por = entregue_por
            solicitacao.data_entrega = data_entrega
            solicitacao.chave_innovaro = chave or CHAVE_CONFIRMADA_MANUAL
            solicitacao.rpa = (
                f"{solicitacao.rpa or ''}\n[CONFIRMADA MANUALMENTE] "
                f"{localtime(now()).strftime('%d/%m/%Y %H:%M')} por {usuario}"
            ).strip()
            solicitacao.save()
            notificar_acao_almox("entregar", "transferencia", solicitacao.id)
            return JsonResponse({'status': 'Sucesso', 'tipo': 'transferencia'})

        elif "entregar" in request.POST:
            solicitacao_id = request.POST.get("solicitacao_id")
            tipo_solicitacao = request.POST.get("tipo_solicitacao")
            if tipo_solicitacao == "requisicao":
                solicitacao = get_object_or_404(
                    SolicitacaoRequisicao.objects.select_related("item", "funcionario", "cc", "classe_requisicao"),
                    id=solicitacao_id,
                )
            else:
                solicitacao = get_object_or_404(SolicitacaoTransferencia, id=solicitacao_id)

            matricula = request.POST.get("matricula")
            data_entrega = request.POST.get("data_entrega")

            entregue_por = get_object_or_404(OperadorAlmox, matricula=matricula)

            status_http, mensagem = entregar_solicitacao(solicitacao, tipo_solicitacao, entregue_por, data_entrega)
            if status_http != 200:
                return JsonResponse({
                    'status': 'Erro', 'mensagem': mensagem,
                    'verificar': solicitacao.chave_innovaro == CHAVE_VERIFICAR,
                }, status=status_http)

            return JsonResponse({
                'status': 'Sucesso',
                'tipo': tipo_solicitacao,
                'chave': solicitacao.chave_innovaro if tipo_solicitacao == "requisicao" else None,
            })

        elif "apagar" in request.POST:
            motivo = (request.POST.get("motivo_exclusao") or "").strip()
            if not motivo:
                return JsonResponse({'status': 'Erro', 'mensagem': 'Informe o motivo da exclusao.'}, status=400)

            solicitacao_id = request.POST.get("solicitacao_id")
            tipo_solicitacao = request.POST.get("tipo_solicitacao")
            if tipo_solicitacao == "requisicao":
                solicitacao = get_object_or_404(SolicitacaoRequisicao, id=solicitacao_id)
            else:
                solicitacao = get_object_or_404(SolicitacaoTransferencia, id=solicitacao_id)

            _registrar_acao_solicitacao(request, solicitacao, tipo_solicitacao, 'exclusao', motivo)
            solicitacao_pk = solicitacao.id
            solicitacao.delete()
            notificar_acao_almox("apagar", tipo_solicitacao, solicitacao_pk)

            # return redirect("sol_page")
            return JsonResponse({
                'status': 'Sucesso',
                'tipo': tipo_solicitacao
            })

        elif "editar" in request.POST:
            
            solicitacao_id = request.POST.get("solicitacao_id")
            tipo_solicitacao = request.POST.get("tipo_solicitacao")
            funcionario = request.POST.get("funcionario")
            item = request.POST.get("item")
            quantidade = request.POST.get("quantidade")
            

            if tipo_solicitacao == "requisicao":
                solicitacao = get_object_or_404(SolicitacaoRequisicao, id=solicitacao_id)
            else:
                solicitacao = get_object_or_404(SolicitacaoTransferencia, id=solicitacao_id)

            solicitacao.funcionario = funcionario
            solicitacao.item = item
            solicitacao.quantidade = quantidade
            solicitacao.save()

            # return redirect("sol_page")

            return JsonResponse({
                'status': 'Sucesso',
                'tipo': tipo_solicitacao
            })
        
    order_column = int(request.POST.get('order[0][column]', 0))  # Indica qual coluna foi ordenada
    order_dir = request.POST.get('order[0][dir]', 'asc')  # Direção de ordenação: 'asc' ou 'desc'
 
    # credentials_google = {
    #     "type": env("type"),
    #     "project_id": env("project_id"),
    #     "private_key_id": env('private_key_id'),
    #     "private_key": env('private_key'),
    #     "client_email": env('client_email'),
    #     "client_id": env('client_id'),
    #     "auth_uri": env('auth_uri'),
    #     "token_uri": env('token_uri'),
    #     "auth_provider_x509_cert_url": env('auth_provider_x509_cert_url'),
    #     "client_x509_cert_url": env('client_x509_cert_url'),
    #     "universe_domain": env('universe_domain')
    # }

    # Uso do set que evita codigos repetidos
    if tipo_sol == "requisicao":
        # Fila de verificacao manual fora da tabela normal, como nas transferencias
        _requisicoes_com_envio_travado()
        verificacao_manual = [
            {
                "id": req.id,
                "funcionario": f"{req.funcionario.matricula} - {req.funcionario.nome}",
                "item": f"{req.item.codigo} - {req.item.nome}",
                "quantidade": req.quantidade,
                "detalhe": str(req.cc) if req.cc else "",
                "data_solicitacao": req.data_solicitacao.isoformat(),
                "ocorrencia": req.rpa or "",
            }
            for req in requisicoes.filter(chave_innovaro=CHAVE_VERIFICAR).select_related("cc").order_by('id')
        ]
        requisicoes = requisicoes.exclude(chave_innovaro=CHAVE_VERIFICAR)

        if order_column == 1:  # coluna 0 é a caixa de seleção
            requisicoes = requisicoes.order_by('id' if order_dir == 'asc' else '-id')
        total = requisicoes.count()
        requisicoes_paginadas = list(requisicoes[start:start + length])
        codigos_produtos = set(req.item.codigo for req in requisicoes_paginadas)
        saldos, data = busca_saldo_recurso_central(codigos_produtos)

        requisicoes_data = [
            {
                "id": req.id,
                "funcionario": f"{req.funcionario.matricula} - {req.funcionario.nome}",
                "item": f"{req.item.codigo} - {req.item.nome}",
                "quantidade": req.quantidade,
                "prioridade": req.status.prioridade if req.status else "",
                "prioridade_cor": req.status.cor if req.status else "#6c757d",
                "prioridade_cor_texto": _cor_texto_contraste(req.status.cor) if req.status else "#ffffff",
                "classe_requisicao": req.classe_requisicao.nome,
                "cc": str(req.cc) if req.cc else "",
                "saldo": saldos.get(req.item.codigo, '0'),
                "data_solicitacao": req.data_solicitacao.isoformat(),
                # recusa do Innovaro na última tentativa (a requisição continua pendente)
                "rpa": req.rpa if (req.rpa or "").startswith("ERRO") else "",
                "acoes": 'acoes'
            }
            for req in requisicoes_paginadas
        ]

        return JsonResponse({
            "operadores": list(operadores_entrega.values()),
            "requisicoes": requisicoes_data,
            "verificacao_manual": verificacao_manual,
            "data_ultimo_saldo": data,
            "draw": draw,
            "recordsTotal": total,
            "recordsFiltered": total,
        })

    else:
        # Fila de verificacao manual fica fora da tabela normal (nao pode ser
        # entregue/selecionada em lote ate alguem conferir no Innovaro)
        verificacao_manual = [
            {
                "id": trans.id,
                "funcionario": f"{trans.funcionario.matricula} - {trans.funcionario.nome}",
                "item": f"{trans.item.codigo} - {trans.item.nome}",
                "quantidade": trans.quantidade,
                "deposito_destino": str(trans.deposito_destino) if trans.deposito_destino else "",
                "detalhe": str(trans.deposito_destino) if trans.deposito_destino else "",
                "data_solicitacao": trans.data_solicitacao.isoformat(),
                "ocorrencia": trans.rpa or "",
            }
            for trans in transferencias.filter(chave_innovaro=CHAVE_VERIFICAR).order_by('id')
        ]
        transferencias = transferencias.exclude(chave_innovaro=CHAVE_VERIFICAR)

        if order_column == 0:
            transferencias = transferencias.order_by('id' if order_dir == 'asc' else '-id')
        total = transferencias.count()
        transferencias_paginadas = list(transferencias[start:start + length])
        codigos_produtos = set(transfer.item.codigo for transfer in transferencias_paginadas)
        saldos, data = busca_saldo_recurso_central(codigos_produtos)

        transferencias_data = [
            {
                "id": trans.id,
                "funcionario": f"{trans.funcionario.matricula} - {trans.funcionario.nome}",
                "item": f"{trans.item.codigo} - {trans.item.nome}",
                "quantidade": trans.quantidade,
                "prioridade": trans.status.prioridade if trans.status else "",
                "prioridade_cor": trans.status.cor if trans.status else "#6c757d",
                "prioridade_cor_texto": _cor_texto_contraste(trans.status.cor) if trans.status else "#ffffff",
                "deposito_destino": str(trans.deposito_destino) if trans.deposito_destino else "",
                "saldo": saldos.get(trans.item.codigo, '0'),
                "data_solicitacao": trans.data_solicitacao.isoformat(),
                "rpa": trans.rpa or "",
                "acoes": 'acoes'
            }
            for trans in transferencias_paginadas
        ]

        return JsonResponse({
            "operadores": list(operadores_entrega.values()),
            "transferencias": transferencias_data,
            "verificacao_manual": verificacao_manual,
            "data_ultimo_saldo": data,
            "recordsTotal": total,
            "recordsFiltered": total,
        })

@login_required
def dashboard(request):
    requisicoes = SolicitacaoRequisicao.objects.filter(entregue_por=None).order_by('-data_solicitacao')
    transferencias = SolicitacaoTransferencia.objects.filter(entregue_por=None).order_by('-data_solicitacao')

    print(requisicoes)

    # data_requisicao_list = [req.pk,req.data_solicitacao for req in requisicoes]
    # data_transferencia_list = [tra.data_solicitacao for tra in transferencias]
    data_requisicao_list = [{"id": req.id, "data_solicitacao": req.data_solicitacao.isoformat() } for req in requisicoes]
    data_transferencia_list = [{"id": tra.id, "data_solicitacao": tra.data_solicitacao.isoformat() } for tra in transferencias]
    # data_requisicao_list = serialize('json', requisicoes)
    # data_transferencia_list = serialize('json', transferencias)

    context = {
        "requisicoes": requisicoes,
        "transferencias": transferencias,
        "requisicoes_datas": data_requisicao_list,
        "transferencias_datas": data_transferencia_list
    }

    return render(request, "dashboard/dashboard.html", context)

@login_required
def atualizar_dados(request):
    requisicoes = SolicitacaoRequisicao.objects.filter(entregue_por=None).order_by('-data_solicitacao')
    transferencias = SolicitacaoTransferencia.objects.filter(entregue_por=None).order_by('-data_solicitacao')

    # Crie uma lista personalizada para requisições
    requisicoes_data = [

        {
            "funcionario": f"{req.funcionario.matricula} - {req.funcionario.nome}",
            "item": f"{req.item.codigo} - {req.item.nome}",  # Supondo que 'nome' é o campo que contém o nome do item
            "quantidade": req.quantidade,
            "id": req.id,
            "data_solicitacao": req.data_solicitacao.astimezone(ZoneInfo("America/Sao_Paulo")).strftime('%d/%m/%Y %H:%M:%S'),
        }
        for req in requisicoes
    ]

    # Crie uma lista personalizada para transferências
    transferencias_data = [
        {
            "funcionario": f"{trans.funcionario.matricula} - {trans.funcionario.nome}",
            "item": f"{trans.item.codigo} - {trans.item.nome}",  # Supondo que 'nome' é o campo que contém o nome do item
            "quantidade": trans.quantidade,
            "id": trans.id,
            "data_solicitacao": trans.data_solicitacao.astimezone(ZoneInfo("America/Sao_Paulo")).strftime('%d/%m/%Y %H:%M:%S'),
        }
        for trans in transferencias
    ]

    return JsonResponse({
        "requisicoes": requisicoes_data,
        "transferencias": transferencias_data,
    })

def processar_edicao(request):
    if request.method == "POST":
        solicitacao_id = request.POST.get("solicitacao_id")
        tipo_solicitacao = request.POST.get("tipo_solicitacao")
        funcionario_str = request.POST.get("funcionario")
        item_str = request.POST.get("item")
        quantidade = request.POST.get("quantidade")

        # Extraia a matrícula do funcionário da string recebida
        matricula = funcionario_str.split(" - ")[0].strip()  # Supondo que o segundo item seja a matrícula

        # Busque a instância de Funcionario usando a matrícula
        funcionario = get_object_or_404(Funcionario, matricula=matricula)

        # Identifica o tipo de solicitação e recupera o objeto correspondente
        if tipo_solicitacao == "requisicao":
            # Extraia o código do item da string recebida
            item_codigo = item_str.split(" - ")[0].strip()  # Supondo que o primeiro item seja o código do item
            item = get_object_or_404(ItensSolicitacao, codigo=item_codigo, ativo=True)
            solicitacao = get_object_or_404(SolicitacaoRequisicao, id=solicitacao_id)
        elif tipo_solicitacao == "transferencia":
            # Extraia o código do item da string recebida
            item_codigo = item_str.split(" - ")[0].strip()  # Supondo que o primeiro item seja o código do item
            item = get_object_or_404(ItensTransferencia, codigo=item_codigo, ativo=True)
            solicitacao = get_object_or_404(SolicitacaoTransferencia, id=solicitacao_id)

        # Atualiza os campos da solicitação com os novos valores
        solicitacao.funcionario = funcionario
        solicitacao.item = item
        solicitacao.quantidade = quantidade
        solicitacao.save()

        return redirect("lista_solicitacoes")

    return redirect("lista_solicitacoes")

def editar_transferencia(request, id):
    
    transferencia = get_object_or_404(SolicitacaoTransferencia, id=id)
    if request.method == "POST":
        form = SolicitacaoTransferenciaForm(request.POST, instance=transferencia)
        if form.is_valid():
            form.save()
            return redirect('lista_solicitacoes')
    else:
        form = SolicitacaoTransferenciaForm(instance=transferencia)

    return render(request, 'home/editar_solicitacao.html', {'form': form})

@login_required    
def page_solicitacoes(request):
    return render(request, "home/lista_solicitacoes.html")

def processarCodigos(requisicoes,transferencias):

    codigos_produtos = set(req.item.codigo for req in requisicoes)
    codigos_produtos.update(transfer.item.codigo for transfer in transferencias)

    tempo_entrada = time()
    saldos,data = busca_saldo_recurso_central(codigos_produtos)
    tempo_saida = time()
    print("terminou a função em :" ,tempo_saida-tempo_entrada)

    todos_itens = list(requisicoes) + list(transferencias)

    # Atribuindo saldo para todos os itens
    # Atribuição de uma coluna de saldo para cada produto (não salvará no banco)
    for item in todos_itens:
        item.saldo = saldos.get(item.item.codigo, '0')
    
    return 'teste'


def _erros_do_form(form):
    """{campo: primeira mensagem} + mensagem geral, no formato do UI.marcarErros."""
    erros = {campo: lista[0] for campo, lista in form.errors.items() if campo != '__all__'}
    gerais = form.errors.get('__all__')
    return erros, (gerais[0] if gerais else "Corrija os campos destacados.")


@login_required
def configuracoes_sla(request):
    if not _usuario_pode_gerir_cadastro_almox(request):
        return HttpResponseForbidden("Sem permissao para gerenciar configuracoes do almoxarifado.")

    fetch = requisicao_fetch(request)

    if request.method == 'POST':
        acao = request.POST.get('acao')

        if acao == 'excluir':
            regra = get_object_or_404(RegraSlaAlmox, pk=request.POST.get('regra_id'))
            nome = regra.prioridade
            try:
                regra.delete()
            except ProtectedError:
                mensagem = (
                    f"A regra {nome} já foi usada em solicitações e não pode ser excluída. "
                    "Desative a regra para tirá-la de uso."
                )
                if fetch:
                    return resposta_erro(mensagem, status=409)
                return HttpResponse(mensagem, status=409)
            if fetch:
                return resposta_ok(f"Regra {nome} excluída.")
            return redirect('configuracoes_sla')

        regra_pk = request.POST.get('regra_id')
        regra_instancia = None
        if regra_pk:
            regra_instancia = get_object_or_404(RegraSlaAlmox, pk=regra_pk)

        form = RegraSlaAlmoxForm(request.POST, instance=regra_instancia)
        if form.is_valid():
            regra = form.save()
            if fetch:
                if regra_instancia:
                    return resposta_ok(f"Regra {regra.prioridade} atualizada.", item={"id": regra.id})
                return resposta_ok(f"Regra {regra.prioridade} cadastrada.", status=201, item={"id": regra.id})
            return redirect('configuracoes_sla')

        if fetch:
            erros, mensagem = _erros_do_form(form)
            return resposta_erro(mensagem, erros=erros)
        return redirect('configuracoes_sla')

    context = {
        'regras_sla': RegraSlaAlmox.objects.all(),
    }
    if fetch:
        return render(request, 'home/_configuracoes_sla_lista.html', context)
    return render(request, 'home/configuracoes_sla.html', context)


@login_required
def gerenciar_funcionarios_almox(request):
    if not _usuario_pode_gerir_cadastro_almox(request):
        return HttpResponseForbidden("Sem permissao para gerenciar solicitantes do almoxarifado.")

    fetch = requisicao_fetch(request)

    if request.method == 'POST':
        acao = request.POST.get('acao')

        if acao == 'alternar_status':
            funcionario = get_object_or_404(Funcionario, pk=request.POST.get('funcionario_id'))
            funcionario.ativo = not funcionario.ativo
            funcionario.save(update_fields=['ativo'])
            if fetch:
                situacao = 'ativado' if funcionario.ativo else 'desativado'
                return resposta_ok(f"Solicitante {funcionario.nome} {situacao}.", ativo=funcionario.ativo)
            return redirect('gerenciar_funcionarios_almox')

        funcionario_pk = request.POST.get('funcionario_id')
        funcionario_instancia = None
        if funcionario_pk:
            funcionario_instancia = get_object_or_404(Funcionario, pk=funcionario_pk)

        form = FuncionarioAlmoxForm(request.POST, instance=funcionario_instancia)
        if form.is_valid():
            funcionario = form.save()
            if fetch:
                if funcionario_instancia:
                    return resposta_ok(f"Solicitante {funcionario.nome} atualizado.", item={"id": funcionario.id})
                return resposta_ok(
                    f"Solicitante {funcionario.nome} cadastrado.",
                    status=201,
                    item={"id": funcionario.id, "matricula": funcionario.matricula},
                )
            return redirect('gerenciar_funcionarios_almox')

        if fetch:
            erros, mensagem = _erros_do_form(form)
            return resposta_erro(mensagem, erros=erros)
        return redirect('gerenciar_funcionarios_almox')

    search = (request.GET.get('search') or request.GET.get('search_nome') or '').strip()
    status = request.GET.get('status') or ''
    page = request.GET.get('page') or 1

    funcionarios_qs = Funcionario.objects.prefetch_related('cc')
    if search:
        funcionarios_qs = funcionarios_qs.filter(Q(nome__icontains=search) | Q(matricula__icontains=search))
    if status == 'ativos':
        funcionarios_qs = funcionarios_qs.filter(ativo=True)
    elif status == 'inativos':
        funcionarios_qs = funcionarios_qs.filter(ativo=False)

    funcionarios_qs = funcionarios_qs.order_by('-ativo', 'nome', 'matricula')
    page_obj = Paginator(funcionarios_qs, 20).get_page(page)

    query_base = {}
    if search:
        query_base['search'] = search
    if status:
        query_base['status'] = status

    context = {
        'funcionarios': page_obj,
        'page_obj': page_obj,
        'query_string': urlencode(query_base),
        'search': search,
        'status': status,
        'total_itens': page_obj.paginator.count,
        'centros_custo': Cc.objects.order_by('nome'),
    }
    if fetch:
        return render(request, 'home/_funcionarios_almox_lista.html', context)
    return render(request, 'home/funcionarios_almox.html', context)


# Configuração das duas telas de cadastro de produtos do almox (mesmo template).
CADASTROS_PRODUTO_ALMOX = {
    "requisicao": {
        "tipo": "requisicao",
        "modelo": ItensSolicitacao,
        "relacao_uso": "requisicao_itens",
        "com_classes": True,
        "url_name": "gerenciar_requisicoes_almox",
        "titulo": "Requisições do Almoxarifado",
        "titulo_lista": "Produtos requisitáveis",
        "rotulo_ativo": "Produto ativo para requisição",
        "rotulo_uso": "requisição",
        "max_nome": 120,
    },
    "transferencia": {
        "tipo": "transferencia",
        "modelo": ItensTransferencia,
        "relacao_uso": "transferencia_itens",
        "com_classes": False,
        "url_name": "gerenciar_transferencias_almox",
        "titulo": "Transferências do Almoxarifado",
        "titulo_lista": "Produtos transferíveis",
        "rotulo_ativo": "Produto ativo para transferência",
        "rotulo_uso": "transferência",
        "max_nome": 160,
    },
}


def _gerenciar_produtos_almox(request, tipo):
    config = CADASTROS_PRODUTO_ALMOX[tipo]
    modelo = config["modelo"]
    com_classes = config["com_classes"]

    search = (request.GET.get("search") or request.POST.get("search") or "").strip()
    status = (request.GET.get("status") or request.POST.get("status") or "").strip()
    page = request.GET.get("page") or request.POST.get("page") or 1
    erro_cadastro = ""
    item_form = {
        "id": "",
        "codigo": "",
        "nome": "",
        "unidade": "",
        "ativo": True,
        "classes": [],
    }

    def voltar_para_lista(busca=None):
        params = {}
        if busca is not None:
            params["search"] = busca
        else:
            if search:
                params["search"] = search
            if status:
                params["status"] = status
            if page:
                params["page"] = page
        url = redirect(config["url_name"]).url
        return redirect(f"{url}?{urlencode(params)}" if params else url)

    fetch = requisicao_fetch(request)

    if request.method == "POST":
        acao = request.POST.get("acao")

        if acao in ("criar", "editar"):
            item = None
            if acao == "editar":
                item = get_object_or_404(modelo, pk=request.POST.get("item_id"))

            codigo = (request.POST.get("codigo") or "").strip()
            nome = (request.POST.get("nome") or "").strip()
            unidade = (request.POST.get("unidade") or "").strip()
            classe_ids = request.POST.getlist("classes") if com_classes else []
            ativo = request.POST.get("ativo") == "on"

            item_form = {
                "id": item.id if item else "",
                "codigo": codigo,
                "nome": nome,
                "unidade": unidade,
                "ativo": ativo,
                "classes": classe_ids,
            }

            duplicado = modelo.objects.filter(codigo=codigo)
            if item:
                duplicado = duplicado.exclude(pk=item.pk)

            erros = {}
            if not codigo:
                erros["codigo"] = "Informe o código."
            if not nome:
                erros["nome"] = "Informe o nome."
            if com_classes and not classe_ids:
                erros["classes"] = "Selecione ao menos uma classe de requisição."
            if codigo and duplicado.exists():
                erros["codigo"] = "Já existe um produto com este código."
            if erros:
                if fetch:
                    return resposta_erro("Corrija os campos destacados.", erros=erros)
                erro_cadastro = next(iter(erros.values()))
            else:
                with transaction.atomic():
                    if item is None:
                        item = modelo(codigo=codigo)
                    item.codigo = codigo
                    item.nome = nome
                    item.unidade = unidade or None
                    item.ativo = ativo
                    item.save()
                    if com_classes:
                        item.classe_requisicao.set(classe_ids)
                if fetch:
                    return resposta_ok(
                        f"Produto {item.codigo} {'criado' if acao == 'criar' else 'atualizado'}.",
                        status=201 if acao == "criar" else 200,
                        item={"id": item.id, "codigo": item.codigo},
                    )
                if acao == "criar":
                    return voltar_para_lista(busca=codigo)
                return voltar_para_lista()

        elif acao == "excluir":
            item = get_object_or_404(modelo, pk=request.POST.get("item_id"))
            usos = getattr(item, config["relacao_uso"]).count()
            if usos:
                # Excluir apagaria em cascata as solicitações do produto.
                if fetch:
                    return resposta_erro(
                        f"O produto {item.codigo} não pode ser excluído: tem {usos} "
                        f"solicitaç{'ões' if usos > 1 else 'ão'} de {config['rotulo_uso']} no histórico. "
                        "Desative o produto para tirá-lo de uso.",
                        status=409,
                    )
                erro_cadastro = (
                    f"O produto {item.codigo} não pode ser excluído: tem {usos} "
                    f"solicitaç{'ões' if usos > 1 else 'ão'} de {config['rotulo_uso']} no histórico. "
                    "Desative o produto para tirá-lo de uso."
                )
                item_form = {
                    "id": item.id,
                    "codigo": item.codigo,
                    "nome": item.nome,
                    "unidade": item.unidade or "",
                    "ativo": item.ativo,
                    "classes": [str(c) for c in item.classe_requisicao.values_list("id", flat=True)] if com_classes else [],
                }
            else:
                codigo_excluido = item.codigo
                item.delete()
                if fetch:
                    return resposta_ok(f"Produto {codigo_excluido} excluído.")
                return voltar_para_lista()

        else:
            item = get_object_or_404(modelo, pk=request.POST.get("item_id"))
            item.ativo = not item.ativo
            item.save(update_fields=["ativo"])
            if fetch:
                return resposta_ok(f"Produto {item.codigo} {'ativado' if item.ativo else 'desativado'}.")
            return voltar_para_lista()

    itens_qs = modelo.objects.annotate(total_usos=Count(config["relacao_uso"], distinct=True))
    if com_classes:
        itens_qs = itens_qs.prefetch_related("classe_requisicao")
    if search:
        itens_qs = itens_qs.filter(Q(codigo__icontains=search) | Q(nome__icontains=search))
    if status == "ativos":
        itens_qs = itens_qs.filter(ativo=True)
    elif status == "inativos":
        itens_qs = itens_qs.filter(ativo=False)

    itens_qs = itens_qs.order_by("-ativo", "codigo", "nome")
    total_itens = itens_qs.count()
    paginator = Paginator(itens_qs, 20)
    page_obj = paginator.get_page(page)

    query_base = {}
    if search:
        query_base["search"] = search
    if status:
        query_base["status"] = status
    query_string = urlencode(query_base)

    context = {
        "config": config,
        "itens": page_obj,
        "page_obj": page_obj,
        "query_string": query_string,
        "search": search,
        "status": status,
        "total_itens": total_itens,
        "classes_requisicao": ClasseRequisicao.objects.order_by("nome") if com_classes else [],
        "erro_cadastro": erro_cadastro,
        "item_form": item_form,
    }
    if fetch:
        # filtro, busca, paginação e recarga depois de salvar: só a tabela
        return render(request, "home/_produtos_almox_lista.html", context)
    return render(request, "home/produtos_almox.html", context)


@login_required
def gerenciar_requisicoes_almox(request):
    if not _usuario_pode_gerir_cadastro_almox(request):
        return HttpResponseForbidden("Sem permissao para gerenciar produtos requisitaveis do almoxarifado.")
    return _gerenciar_produtos_almox(request, "requisicao")


@login_required
def gerenciar_transferencias_almox(request):
    if not _usuario_pode_gerir_cadastro_almox(request):
        return HttpResponseForbidden("Sem permissao para gerenciar produtos transferiveis do almoxarifado.")
    return _gerenciar_produtos_almox(request, "transferencia")
