import logging
from django.shortcuts import render
from django.http import JsonResponse
from django.conf import settings

logger = logging.getLogger(__name__)
from django.db import transaction, connection
from django.shortcuts import get_object_or_404
from django.core.paginator import Paginator, EmptyPage
from django.views.decorators.http import require_GET
from django.utils.timezone import now,localtime, localdate
from django.utils.dateparse import parse_date
from django.db.models import Q,Prefetch,Count,OuterRef, Subquery, Sum, F, Exists, Value, IntegerField, Case, When
from django.db.models.functions import Coalesce
from django.contrib.auth.decorators import login_required
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import Ordem,PecasOrdem
from core.models import OrdemProcesso,MaquinaParada, Profile
from cadastro.models import MotivoInterrupcao, Pecas, Operador, MotivoMaquinaParada, MotivoExclusao, Maquina, Setor
from inspecao.models import Inspecao, DadosExecucaoInspecao
from .utils_dashboard import *
from apontamento_serra.utils import formatar_timedelta
from core.utils import notificar_ordem
from core.permissoes import tem_subacesso
from core.erp_apontamento import (
    MENSAGEM_AGUARDANDO_ERP,
    MENSAGEM_ITEM_BLOQUEADO,
    TIMEOUT_ERP_APONTAMENTO,
    marcar_aguardando_confirmacao_erp,
    resolver_aguardando_erp,
    resposta_aguardando_erp,
    resposta_incerta,
    resposta_item_bloqueado,
)

# Sub-acessos da tela /estamparia/ (ver core/permissoes.py e a migracao 0021)
SUBACESSO_PLANEJAR = 'estamparia#planejar'
SUBACESSO_RETIRAR_PRIORIDADE = 'estamparia#retirar-prioridade'

from datetime import date, datetime, timedelta
import os
import re
import json
import requests
from collections import defaultdict

# Caminho para a pasta temporária dentro do projeto
TEMP_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'temp')

# Certifique-se de que a pasta existe
os.makedirs(TEMP_DIR, exist_ok=True)


class IntegracaoERPError(Exception):
    def __init__(self, message, *, http_status=502, description='', payload_enviado=None, retorno_api=None):
        super().__init__(message)
        self.message = message
        self.http_status = http_status
        self.description = description
        self.payload_enviado = payload_enviado
        self.retorno_api = retorno_api


def _extrair_chave_retorno_erp(retorno):
    if not isinstance(retorno, dict):
        return ''

    for campo in ('chaveProducao', 'chave', 'productionKey'):
        valor = retorno.get(campo)
        if valor not in (None, ''):
            return str(valor).strip()

    for valor in retorno.values():
        if isinstance(valor, dict):
            chave = _extrair_chave_retorno_erp(valor)
            if chave:
                return chave

    return ''


def _normalizar_chave_apontamento_erp(retorno_api, payload_integracao):
    chave = _extrair_chave_retorno_erp(retorno_api)
    if chave:
        return chave, None

    retorno_serializado = json.dumps(retorno_api, ensure_ascii=False, default=str)[:1200]
    chave_fallback = f"sem-chave:{payload_integracao.get('id')}"
    aviso = (
        'ERP confirmou o apontamento, mas não retornou chave explícita. '
        f'Retorno bruto: {retorno_serializado}'
    )
    return chave_fallback, aviso


def _marcar_apontamento_manual(item, user):
    item.apontado = True
    item.data_apontamento = now()
    item.tipo_apontamento = 'manual'
    item.resp_apontamento = user if getattr(user, 'is_authenticated', False) else None
    item.erro_apontamento = None
    item.save(update_fields=['apontado', 'data_apontamento', 'tipo_apontamento', 'resp_apontamento', 'erro_apontamento'])


def _apontar_item_via_api_erp_estamparia(item, user):
    if item.aguardando_confirmacao_erp:
        raise IntegracaoERPError(MENSAGEM_ITEM_BLOQUEADO, http_status=409)

    if (item.qtd_morta or 0) > 0:
        msg_qtd_morta = (
            'Apontamento via API bloqueado automaticamente: item com qtd_morta > 0. '
            'A funcionalidade de desvio precisa ser ajustada na API.'
        )
        item.erro_apontamento = msg_qtd_morta
        item.tipo_apontamento = 'api'
        item.resp_apontamento = user if getattr(user, 'is_authenticated', False) else None
        item.save(update_fields=['erro_apontamento', 'tipo_apontamento', 'resp_apontamento'])
        raise IntegracaoERPError(
            'Apontamento via API bloqueado para item com qtd_morta.',
            http_status=422,
            description=msg_qtd_morta,
        )

    if os.getenv("DISABLE_ERP_APONTAMENTO") == "true":
        item.erro_apontamento = "ERP desabilitado temporariamente."
        item.tipo_apontamento = 'api'
        item.resp_apontamento = user if getattr(user, 'is_authenticated', False) else None
        item.save(update_fields=['erro_apontamento', 'tipo_apontamento', 'resp_apontamento'])
        raise IntegracaoERPError("ERP desabilitado temporariamente.", http_status=503)

    data_producao = localtime(item.data) if item.data else localtime(now())
    payload_integracao = {
        "id": f"estamparia-item-{item.id}",
        "data": data_producao.strftime('%d/%m/%Y'),
        "pessoa": "4357",
        "recurso": str(item.peca.codigo if item.peca else ""),
        "processo": "S Estamparia",
        "produzido": item.qtd_boa,
        "observacao": str(item.ordem_id),
    }

    try:
        # apenas em producao
        # verifica se o ambiente é dev
        # pela var DJANGO_ENV, se for dev, não roda

        if os.getenv("DJANGO_ENV") == "dev":
            response_integracao = requests.post(
                "https://hcemag.innovaro.com.br/api/integracao/v1/producao/apontar",
                json=payload_integracao,
                auth=(settings.ERP_USER, settings.ERP_PASSWORD),
                timeout=TIMEOUT_ERP_APONTAMENTO,
            )
        else:
            response_integracao = requests.post(
                "https://cemag.innovaro.com.br/api/integracao/v1/producao/apontar",
                json=payload_integracao,
                auth=(settings.ERP_USER, settings.ERP_PASSWORD),
                timeout=TIMEOUT_ERP_APONTAMENTO,
            )
    except requests.RequestException as exc:
        if resposta_incerta(exc):
            # pode ter entrado no ERP: bloqueia até alguém conferir
            marcar_aguardando_confirmacao_erp(item, user, exc)
            raise IntegracaoERPError(
                MENSAGEM_AGUARDANDO_ERP,
                http_status=504,
                description=MENSAGEM_AGUARDANDO_ERP,
                payload_enviado=payload_integracao,
            )
        raise IntegracaoERPError(
            f'Falha de comunicação com API ERP: {exc}',
            http_status=502,
            payload_enviado=payload_integracao,
        )

    try:
        resposta_api_json = response_integracao.json()
    except ValueError:
        resposta_api_json = None

    if not response_integracao.ok:
        descricao_erro = ''
        if isinstance(resposta_api_json, dict):
            descricao_erro = str(resposta_api_json.get('description') or '')

        retorno_texto = ''
        try:
            retorno_texto = response_integracao.text[:500]
        except Exception:
            retorno_texto = 'Sem detalhes'

        item.erro_apontamento = descricao_erro or retorno_texto
        item.tipo_apontamento = 'api'
        item.resp_apontamento = user if getattr(user, 'is_authenticated', False) else None
        item.save(update_fields=['erro_apontamento', 'tipo_apontamento', 'resp_apontamento'])

        raise IntegracaoERPError(
            f'API ERP retornou status {response_integracao.status_code}.',
            http_status=502,
            description=descricao_erro,
            payload_enviado=payload_integracao,
            retorno_api=retorno_texto,
        )

    if not isinstance(resposta_api_json, dict):
        item.erro_apontamento = (response_integracao.text or '')[:2000]
        item.tipo_apontamento = 'api'
        item.resp_apontamento = user if getattr(user, 'is_authenticated', False) else None
        item.save(update_fields=['erro_apontamento', 'tipo_apontamento', 'resp_apontamento'])
        raise IntegracaoERPError(
            'API ERP não retornou JSON válido.',
            http_status=502,
            payload_enviado=payload_integracao,
            retorno_api=(response_integracao.text or '')[:500],
        )

    status_erp = str(resposta_api_json.get('status') or '').strip().lower()
    if status_erp == 'error':
        descricao_erro = str(resposta_api_json.get('description') or 'Erro retornado pela API ERP.')
        item.erro_apontamento = descricao_erro
        item.tipo_apontamento = 'api'
        item.resp_apontamento = user if getattr(user, 'is_authenticated', False) else None
        item.save(update_fields=['erro_apontamento', 'tipo_apontamento', 'resp_apontamento'])
        raise IntegracaoERPError(
            'API ERP retornou erro de negócio.',
            http_status=422,
            description=descricao_erro,
            payload_enviado=payload_integracao,
            retorno_api=resposta_api_json,
        )

    if status_erp != 'success':
        item.erro_apontamento = str(resposta_api_json)
        item.tipo_apontamento = 'api'
        item.resp_apontamento = user if getattr(user, 'is_authenticated', False) else None
        item.save(update_fields=['erro_apontamento', 'tipo_apontamento', 'resp_apontamento'])
        raise IntegracaoERPError(
            'Resposta da API ERP em formato inesperado.',
            http_status=502,
            payload_enviado=payload_integracao,
            retorno_api=resposta_api_json,
        )

    item.chave_apontamento, aviso_chave = _normalizar_chave_apontamento_erp(
        resposta_api_json,
        payload_integracao,
    )
    item.erro_apontamento = aviso_chave
    item.apontado = True
    item.data_apontamento = now()
    item.tipo_apontamento = 'api'
    item.resp_apontamento = user if getattr(user, 'is_authenticated', False) else None

    # Save separado: ERP já registrou a chave — se o banco falhar aqui precisamos saber.
    try:
        item.save(update_fields=[
            'chave_apontamento',
            'erro_apontamento',
            'apontado',
            'data_apontamento',
            'tipo_apontamento',
            'resp_apontamento',
        ])
    except Exception as exc_save:
        logger.error(
            "ERP apontou com sucesso mas falhou ao salvar no banco. "
            "item_id=%s chave_erp=%s erro=%s",
            item.id,
            item.chave_apontamento,
            exc_save,
            exc_info=True,
        )
        raise

    return {
        'payload_enviado': payload_integracao,
        'retorno_api': resposta_api_json,
    }

def extrair_numeracao(nome_arquivo):
    match = re.search(r"(?i)OP(\d+)", nome_arquivo)  # (?i) torna a busca case insensitive
    if match:
        return match.group(1)
    return None


def _dados_inspecao_operador(inspecao):
    """Dados para abrir o modal de inspeção no apontamento (inspeção do operador)."""
    peca_ordem = inspecao.pecas_ordem_estamparia
    peca = peca_ordem.peca if peca_ordem else None
    ordem = peca_ordem.ordem if peca_ordem else None
    return {
        'id': inspecao.id,
        'ordem_id': ordem.id if ordem else None,
        'ordem_numero': ordem.ordem if ordem else None,  # número que o operador vê nos cards
        'peca': f"{peca.codigo} - {peca.descricao}" if peca else '',
        'maquina': ordem.maquina.nome if ordem and ordem.maquina else '',
        'qtd': peca_ordem.qtd_boa if peca_ordem else 0,
    }


@login_required
@require_GET
def api_inspecao_operador(request, inspecao_id):
    """Situação de uma inspeção aberta pelo operador ao finalizar a ordem.

    A tela de apontamento guarda a inspeção pendente no navegador e, ao
    recarregar, consulta aqui se ela ainda precisa ser feita (inspeção
    obrigatória). ``pendente`` é falso quando já foi inspecionada.
    """
    inspecao = (
        Inspecao.objects
        .select_related('pecas_ordem_estamparia__peca', 'pecas_ordem_estamparia__ordem__maquina')
        .filter(pk=inspecao_id, pecas_ordem_estamparia__isnull=False)
        .first()
    )
    if inspecao is None:
        return JsonResponse({'pendente': False, 'motivo': 'nao_encontrada'})
    pendente = not DadosExecucaoInspecao.objects.filter(inspecao=inspecao).exists()
    return JsonResponse({'pendente': pendente, **_dados_inspecao_operador(inspecao)})

@login_required
def planejamento(request):

    motivos = MotivoInterrupcao.objects.filter(setor__nome='estamparia', visivel=True)
    operadores = Operador.objects.filter(setor__nome='estamparia')
    motivos_maquina_parada = MotivoMaquinaParada.objects.filter(setor__nome='estamparia').exclude(nome='Finalizada parcial')
    motivos_exclusao = MotivoExclusao.objects.filter(setor__nome='estamparia')
    setor_estamparia = Setor.objects.filter(nome__iexact='estamparia').first()

    return render(request, 'apontamento_estamparia/planejamento.html', {
                                                                    'motivos': motivos,
                                                                    'operadores':operadores,
                                                                    'motivos_maquina_parada':motivos_maquina_parada,
                                                                    'motivos_exclusao': motivos_exclusao,
                                                                    'setor_estamparia_id': setor_estamparia.id if setor_estamparia else '',
                                                                    'pode_planejar': tem_subacesso(request.user, SUBACESSO_PLANEJAR),
                                                                    # Inspeção obrigatória ao finalizar: o inspetor é o usuário logado
                                                                    # (no chão de fábrica, o usuário "estamparia")
                                                                    'inspetor_logado': {'nome_usuario': request.user.username, 'id': request.user.id},
                                                                    'modo_operador': True})

def get_pecas_ordem(request, pk_ordem, name_maquina):
    try:
        # Busca a ordem com os relacionamentos necessários
        ordem = Ordem.objects.prefetch_related('ordem_pecas_estamparia').get(pk=pk_ordem)

        # Obtém a peça relacionada
        peca_ordem = ordem.ordem_pecas_estamparia.first()  # Obtém a primeira peça (ou única)

        if not peca_ordem:
            return JsonResponse({'error': 'Nenhuma peça encontrada para esta ordem.'}, status=404)

        # Monta o JSON com os dados da peça
        peca_data = {
            'peca': peca_ordem.peca.descricao,  # Substitua 'descricao' pelo campo correto do modelo `Pecas`
            'quantidade': peca_ordem.qtd_planejada,
            'qtd_morta': peca_ordem.qtd_morta  # Se existir
        }

        return JsonResponse({'peca': peca_data})

    except IntegracaoERPError as e:
        return JsonResponse({
            'error': e.description or e.message,
            'message': e.message,
            'description': e.description,
            'payload_enviado': e.payload_enviado,
            'retorno_api': e.retorno_api,
        }, status=e.http_status)
    except Ordem.DoesNotExist:
        return JsonResponse({'error': 'Ordem não encontrada.'}, status=404)

    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)

def get_ordens_criadas(request):
    # Captura os parâmetros de filtro
    filtro_ordem = request.GET.get('ordem', '').strip()
    filtro_peca = request.GET.get('peca', '').strip()
    filtro_maquina = request.GET.get('maquina', '').strip()
    status_atual = request.GET.get('status', '').strip()
    data_programada = request.GET.get('data-programada', '').strip()
    data_criacao_inicio = request.GET.get('data_criacao_inicio', '').strip()
    data_criacao_fim = request.GET.get('data_criacao_fim', '').strip()

    page = int(request.GET.get('page', 1))
    limit = int(request.GET.get('limit', 10))

    # Filtros base reutilizados no count e na query principal
    filtros_base = dict(grupo_maquina='estamparia', excluida=False)

    # Query principal das ordens — select_related evita N+1 em maquina
    # prefetch_related evita N+1 em pecas (1 query extra no total, não 1 por ordem)
    ordens_queryset = (
        Ordem.objects
        .filter(**filtros_base)
        .select_related('maquina')
        .prefetch_related(
            Prefetch(
                'ordem_pecas_estamparia',
                queryset=PecasOrdem.objects.select_related('peca').only(
                    'id', 'ordem_id', 'qtd_boa', 'qtd_morta', 'qtd_planejada',
                    'peca__id', 'peca__codigo', 'peca__descricao',
                ).order_by('id'),
            )
        )
        .only(
            'id', 'ordem', 'grupo_maquina', 'data_criacao', 'data_programacao',
            'obs', 'ordem_prioridade', 'status_atual', 'ultima_atualizacao',
            'status_prioridade', 'maquina__id', 'maquina__nome',
        )
        .annotate(
            prioridade_ordenacao=Case(
                # finalizada não está mais na fila: a prioridade que sobrou não pode empurrar
                # as finalizadas recentes para o fim da lista
                When(status_atual='finalizada', then=Value(999999)),
                default=Coalesce('ordem_prioridade', Value(999999)),
                output_field=IntegerField(),
            ),
        )
        .order_by('status_prioridade', 'prioridade_ordenacao', '-ultima_atualizacao')
    )

    if filtro_ordem:
        ordens_queryset = ordens_queryset.filter(ordem=filtro_ordem)
    if filtro_peca:
        ordens_queryset = ordens_queryset.filter(
            ordem_pecas_estamparia__peca__codigo=filtro_peca
        ).distinct()
    if filtro_maquina:
        ordens_queryset = ordens_queryset.filter(maquina__id=filtro_maquina)
    if status_atual:
        ordens_queryset = ordens_queryset.filter(status_atual=status_atual)
    if data_programada:
        ordens_queryset = ordens_queryset.filter(data_programacao=data_programada)
    if data_criacao_inicio:
        dt_inicio = parse_date(data_criacao_inicio)
        if dt_inicio:
            ordens_queryset = ordens_queryset.filter(data_criacao__date__gte=dt_inicio)
    if data_criacao_fim:
        dt_fim = parse_date(data_criacao_fim)
        if dt_fim:
            ordens_queryset = ordens_queryset.filter(data_criacao__date__lte=dt_fim)

    # COUNT separado sem anotações — muito mais rápido que paginator.count na queryset anotada
    count_queryset = Ordem.objects.filter(**filtros_base)
    if filtro_ordem:
        count_queryset = count_queryset.filter(ordem=filtro_ordem)
    if filtro_peca:
        count_queryset = count_queryset.filter(
            ordem_pecas_estamparia__peca__codigo=filtro_peca
        ).distinct()
    if filtro_maquina:
        count_queryset = count_queryset.filter(maquina__id=filtro_maquina)
    if status_atual:
        count_queryset = count_queryset.filter(status_atual=status_atual)
    if data_programada:
        count_queryset = count_queryset.filter(data_programacao=data_programada)
    if data_criacao_inicio:
        dt_inicio = parse_date(data_criacao_inicio)
        if dt_inicio:
            count_queryset = count_queryset.filter(data_criacao__date__gte=dt_inicio)
    if data_criacao_fim:
        dt_fim = parse_date(data_criacao_fim)
        if dt_fim:
            count_queryset = count_queryset.filter(data_criacao__date__lte=dt_fim)
    total_ordens = count_queryset.count()

    # Paginação
    paginator = Paginator(ordens_queryset, limit)
    try:
        ordens_page = paginator.page(page)
    except EmptyPage:
        return JsonResponse({'ordens': []})

    # Monta os dados para a resposta
    data = []
    for ordem in ordens_page:
        pecas = list(ordem.ordem_pecas_estamparia.all())  # usa cache do prefetch, sem query extra
        primeira_peca = pecas[0] if pecas else None
        maquina_nome = ordem.maquina.nome if ordem.maquina else "Sem máquina planejada"
        maquina_id = ordem.maquina.id if ordem.maquina else "Sem máquina planejada"

        data.append({
            'id': ordem.pk,
            'ordem': ordem.ordem,
            'grupo_maquina': ordem.get_grupo_maquina_display(),
            'data_criacao': localtime(ordem.data_criacao).strftime('%d/%m/%Y %H:%M'),
            'data_programacao': ordem.data_programacao.strftime('%d/%m/%Y'),
            'maquina': maquina_nome,
            'maquina_id': maquina_id,
            'obs': ordem.obs,
            'ordem_prioridade': ordem.ordem_prioridade,
            'status_atual': ordem.status_atual,
            'ultima_atualizacao': localtime(ordem.ultima_atualizacao).strftime('%d/%m/%Y %H:%M'),
            'peca': {
                'codigo': primeira_peca.peca.codigo if primeira_peca and primeira_peca.peca else None,
                'descricao': primeira_peca.peca.descricao if primeira_peca and primeira_peca.peca else None,
                'quantidade': primeira_peca.qtd_planejada if primeira_peca else None,
            } if primeira_peca else None,
            'info_pecas': [
                {
                    'ordem_id': ordem.pk,
                    'ordem': ordem.ordem,
                    'data_criacao': ordem.data_criacao,
                    'maquina': maquina_nome,
                    'id': p.id,
                    'peca_id': p.peca.id,
                    'peca_codigo': p.peca.codigo,
                    'peca_nome': p.peca.descricao if p.peca.descricao else 'Sem descrição',
                    'quantidade': p.qtd_planejada,
                    'qtd_morta': p.qtd_morta,
                    'qtd_boa': p.qtd_boa,
                }
                for p in pecas if p.qtd_boa > 0
            ],
        })

    return JsonResponse({
        'ordens': data,
        'total_ordens': total_ordens,
        'has_next': ordens_page.has_next(),
    })

def _pode_retirar_prioridade(user):
    return tem_subacesso(user, SUBACESSO_RETIRAR_PRIORIDADE)


@require_GET
def get_painel_prioridades(request):
    usuario_tipo = (
        Profile.objects.filter(user=request.user).values_list('tipo_acesso', flat=True).first()
        if request.user.is_authenticated else None
    )
    ordens = (
        Ordem.objects.filter(
            grupo_maquina='estamparia',
            excluida=False,
            ordem_prioridade__isnull=False,
        )
        .exclude(status_atual__in=['iniciada', 'finalizada'])
        .annotate(
            prioridade_ordenacao=Coalesce('ordem_prioridade', Value(999999), output_field=IntegerField())
        )
        .prefetch_related('ordem_pecas_estamparia')
        .order_by('prioridade_ordenacao', 'status_prioridade', '-ultima_atualizacao')[:50]
    )

    data = []
    for ordem in ordens:
        primeira_peca = ordem.ordem_pecas_estamparia.first()
        data.append({
            'id': ordem.id,
            'ordem': ordem.ordem,
            'prioridade': ordem.ordem_prioridade,
            'status_atual': ordem.status_atual,
            'maquina': ordem.maquina.nome if ordem.maquina else 'Sem maquina planejada',
            'maquina_id': ordem.maquina.id if ordem.maquina else None,
            'data_programacao': ordem.data_programacao.strftime('%d/%m/%Y') if ordem.data_programacao else '',
            'peca_codigo': primeira_peca.peca.codigo if primeira_peca and primeira_peca.peca else '',
            'peca_descricao': primeira_peca.peca.descricao if primeira_peca and primeira_peca.peca else '',
            'qtd_planejada': primeira_peca.qtd_planejada if primeira_peca else 0,
        })

    return JsonResponse({
        'ordens': data,
        'usuario_tipo_acesso': usuario_tipo,
        'pode_retirar': _pode_retirar_prioridade(request.user),
    })


@require_GET
def get_indicador_planejado_concluido_hoje(request):
    hoje = localdate()
    ordens_hoje = Ordem.objects.filter(
        grupo_maquina='estamparia',
        excluida=False,
        data_programacao=hoje,
    )

    total_planejado = ordens_hoje.count()
    total_concluido = ordens_hoje.filter(status_atual='finalizada').count()

    return JsonResponse({
        'data_referencia': hoje.strftime('%d/%m/%Y'),
        'planejada': total_planejado,
        'concluida': total_concluido,
    })


@require_POST
def editar_ordem_prioridade(request):
    usuario_tipo = (
        Profile.objects.filter(user=request.user).values_list('tipo_acesso', flat=True).first()
        if request.user.is_authenticated else None
    )
    if usuario_tipo != 'pcp':
        return JsonResponse({'error': 'Apenas usuarios PCP podem editar prioridade.'}, status=403)

    try:
        body = json.loads(request.body)
        ordem_id = body.get('ordem_id')
        nova_prioridade = body.get('prioridade')

        if not ordem_id:
            return JsonResponse({'error': 'Ordem nao informada.'}, status=400)

        try:
            nova_prioridade = int(nova_prioridade)
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Informe uma prioridade numerica valida.'}, status=400)

        if nova_prioridade < 1:
            return JsonResponse({'error': 'A prioridade deve ser maior ou igual a 1.'}, status=400)

        ordem = Ordem.objects.get(pk=ordem_id, grupo_maquina='estamparia', excluida=False)
        ordem.ordem_prioridade = nova_prioridade
        ordem.save(update_fields=['ordem_prioridade'])
        transaction.on_commit(lambda: notificar_ordem(ordem))

        return JsonResponse({'message': 'Prioridade atualizada com sucesso.', 'prioridade': ordem.ordem_prioridade})
    except Ordem.DoesNotExist:
        return JsonResponse({'error': 'Ordem nao encontrada.'}, status=404)
    except json.JSONDecodeError:
        return JsonResponse({'error': 'JSON invalido.'}, status=400)


@require_POST
def retirar_ordem_prioridade(request):
    if not _pode_retirar_prioridade(request.user):
        return JsonResponse({'error': 'Voce nao tem permissao para retirar prioridade.'}, status=403)

    try:
        body = json.loads(request.body)
        ordem_id = body.get('ordem_id')
        if not ordem_id:
            return JsonResponse({'error': 'Ordem nao informada.'}, status=400)

        ordem = Ordem.objects.get(pk=ordem_id, grupo_maquina='estamparia', excluida=False)
        ordem.ordem_prioridade = None
        ordem.save(update_fields=['ordem_prioridade'])
        transaction.on_commit(lambda: notificar_ordem(ordem))
        return JsonResponse({'message': 'Prioridade removida com sucesso.'})
    except Ordem.DoesNotExist:
        return JsonResponse({'error': 'Ordem nao encontrada.'}, status=404)
    except json.JSONDecodeError:
        return JsonResponse({'error': 'JSON invalido.'}, status=400)

def atualizar_status_ordem(request):
    if request.method != 'PATCH':
        return JsonResponse({'error': 'Método não permitido.'}, status=405)

    try:
        # Parse do corpo da requisição
        body = json.loads(request.body)

        status = body.get('status')
        ordem_id = body.get('ordem_id')
        grupo_maquina = body.get('grupo_maquina', '').lower()
        qt_produzida = body.get('qt_realizada', 0)
        qt_mortas = body.get('qt_mortas', 0)
        maquina_nome = body.get('maquina_nome')

        if not ordem_id or not grupo_maquina or not status:
            return JsonResponse({'error': 'Campos obrigatórios não enviados.'}, status=400)

        if maquina_nome:
            maquina_nome = get_object_or_404(Maquina, pk=int(maquina_nome))

        with transaction.atomic():  # Entra na transação somente após garantir que todos os objetos existem
            ordem = Ordem.objects.select_for_update().get(pk=ordem_id)
            item_id_para_apontamento_erp = None
            inspecao_lote_final = None  # inspeção que o operador faz logo após finalizar

            # Validações com lock para evitar corrida/duplicidade de finalização
            if ordem.status_atual == status:
                return JsonResponse({'error': f'Essa ordem já está {status}. Atualize a página.'}, status=400)
            if ordem.status_atual == 'finalizada':
                return JsonResponse({'error': 'Essa ordem já foi finalizada e não pode ser alterada.'}, status=409)

            ###NÃO VERIFICA MAIS SE A MÁQUINA JA ESTÁ SENDO UTILIZADA, USUARIO PODE INICIAR OUTRA PEÇA NA MESMA MÁQUINA###
            # Verifica se já existe uma ordem iniciada na mesma máquina
            # if status == 'iniciada' and maquina_nome:
            #     ordem_em_andamento = Ordem.objects.filter(
            #         maquina=maquina_nome, status_atual='iniciada'
            #     ).exclude(id=ordem.id).exists()

            #     if ordem_em_andamento:
            #         return JsonResponse({
            #             'error': f'Já existe uma ordem iniciada para essa máquina ({maquina_nome}).'
            #         }, status=400)

            # Finaliza o processo atual (se existir)
            processo_atual = ordem.processos.filter(data_fim__isnull=True).first()
            if processo_atual:
                processo_atual.finalizar_atual()

            # Cria o novo processo
            novo_processo = OrdemProcesso.objects.create(
                ordem=ordem,
                status=status,
                data_inicio=now(),
                data_fim=now() if status == 'finalizada' else None,
            )

            # Atualiza o status da ordem
            ordem.status_atual = status

            if status == 'iniciada':
                # Finaliza a parada da máquina se necessário
                maquinas_paradas = MaquinaParada.objects.filter(maquina=maquina_nome, data_fim__isnull=True)
                for parada in maquinas_paradas:
                    parada.data_fim = now()
                    parada.save()

                ordem.maquina = maquina_nome
                ordem.status_prioridade = 1

                # Cria a inspeção já no início para o inspetor ver o lote
                peca_inicial = PecasOrdem.objects.filter(ordem=ordem).first()
                if peca_inicial and not Inspecao.objects.filter(pecas_ordem_estamparia__ordem=ordem).exists():
                    Inspecao.objects.create(pecas_ordem_estamparia=peca_inicial)

            elif status == 'finalizada':
                operador_final = get_object_or_404(Operador, pk=int(body.get('operador_final')))
                obs_final = body.get('obs_finalizar')

                ordem.operador_final = operador_final
                ordem.obs_operador = obs_final

                peca = PecasOrdem.objects.filter(ordem=ordem).first()

                nova_peca_ordem = PecasOrdem.objects.create(
                    ordem=ordem,
                    peca=peca.peca,
                    qtd_planejada=peca.qtd_planejada,
                    qtd_boa=int(qt_produzida),
                    qtd_morta=int(qt_mortas),
                    operador=operador_final
                )

                # Atualiza a inspeção existente (criada no início) para apontar para o lote final
                inspecao_existente = Inspecao.objects.filter(
                    pecas_ordem_estamparia__ordem=ordem
                ).order_by('-id').first()
                if inspecao_existente and not DadosExecucaoInspecao.objects.filter(inspecao=inspecao_existente).exists():
                    inspecao_existente.pecas_ordem_estamparia = nova_peca_ordem
                    inspecao_existente.save(update_fields=['pecas_ordem_estamparia'])
                    inspecao_lote_final = inspecao_existente
                elif not inspecao_existente:
                    inspecao_lote_final = Inspecao.objects.create(pecas_ordem_estamparia=nova_peca_ordem)

                item_id_para_apontamento_erp = nova_peca_ordem.id

                ordem.status_prioridade = 3

            elif status == 'interrompida':
                novo_processo.motivo_interrupcao = get_object_or_404(MotivoInterrupcao, nome=body['motivo'])
                novo_processo.save()
                ordem.status_prioridade = 2

            elif status == 'agua_prox_proc':
                ordem.maquina = maquina_nome
                novo_processo.maquina = maquina_nome

                peca = PecasOrdem.objects.filter(ordem=ordem).first()
                peca.qtd_planejada = int(body['qtd_prox_processo'])
                peca.save()
                novo_processo.save()

                ordem.status_prioridade = 4

            elif status == 'finalizada_parcial':

                peca = PecasOrdem.objects.filter(ordem=ordem).first()

                operador_final = get_object_or_404(Operador, pk=int(body.get('operador_final')))
                ordem.status_atual = 'interrompida'

                novo_processo.motivo_interrupcao = get_object_or_404(MotivoInterrupcao, nome='Finalizada parcial')
                novo_processo.save()
                ordem.status_prioridade = 2

                nova_peca_ordem_parcial = PecasOrdem.objects.create(
                    ordem=ordem,
                    peca=peca.peca,
                    qtd_planejada=peca.qtd_planejada,
                    qtd_boa=int(qt_produzida),
                    qtd_morta=int(qt_mortas),
                    operador=operador_final
                )

                Inspecao.objects.create(
                    pecas_ordem_estamparia=nova_peca_ordem_parcial
                )

            ordem.save()

            ordem_id = ordem.id
            request_user = getattr(request, 'user', None)

            def _executar_pos_commit():
                try:
                    ordem_pos_commit = Ordem.objects.get(pk=ordem_id)
                except Ordem.DoesNotExist:
                    return

                try:
                    notificar_ordem(ordem_pos_commit)
                except Exception:
                    # Notificação não deve quebrar o fluxo principal.
                    pass

                if item_id_para_apontamento_erp:
                    try:
                        item_erp = PecasOrdem.objects.get(pk=item_id_para_apontamento_erp)
                        _apontar_item_via_api_erp_estamparia(item_erp, request_user)
                    except PecasOrdem.DoesNotExist:
                        pass
                    except IntegracaoERPError:
                        # Erro de negócio/comunicação com ERP — já salvo em erro_apontamento.
                        pass
                    except Exception as exc_inesperado:
                        # Erro inesperado (ex: falha no banco ao salvar chave após ERP confirmar).
                        logger.error(
                            "Erro inesperado no pós-commit ERP estamparia. "
                            "item_id=%s erro=%s",
                            item_id_para_apontamento_erp,
                            exc_inesperado,
                            exc_info=True,
                        )

            transaction.on_commit(_executar_pos_commit)

            return JsonResponse({
                'message': 'Status atualizado com sucesso.',
                'ordem_id': ordem.id,
                'status': novo_processo.status,
                'data_inicio': novo_processo.data_inicio,
                # Ao finalizar, a tela abre a inspeção do lote final para o operador
                'inspecao': _dados_inspecao_operador(inspecao_lote_final) if inspecao_lote_final else None,
            })

    except Ordem.DoesNotExist:
        return JsonResponse({'error': 'Ordem não encontrada.'}, status=404)
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)
    
@require_GET
def get_ordens_iniciadas(request):

    usuario_tipo = (
        Profile.objects.filter(user=request.user).values_list('tipo_acesso', flat=True).first()
        if request.user.is_authenticated else None
    )

    # Filtra as ordens baseadas no status e no grupo da máquina
    ordens_queryset = Ordem.objects.filter(
        grupo_maquina='estamparia',
        status_atual='iniciada'
    )

    page = int(request.GET.get('page', 1))
    limit = int(request.GET.get('limit', 10))
    filtro_ordem = request.GET.get('ordem', '').strip()
    filtro_peca = request.GET.get('peca', '').strip()
    filtro_maquina = request.GET.get('maquina', '').strip()

    if filtro_ordem:
        ordens_queryset = ordens_queryset.filter(ordem=filtro_ordem)
    if filtro_peca:
        ordens_queryset = ordens_queryset.filter(
            ordem_pecas_estamparia__peca__codigo=filtro_peca
        )
    if filtro_maquina:
        ordens_queryset = ordens_queryset.filter(maquina__id=filtro_maquina)

    # Paginação
    paginator = Paginator(ordens_queryset, limit)
    try:
        ordens_page = paginator.page(page)
    except EmptyPage:
        return JsonResponse({'ordens': []})

    # Criamos um dicionário para armazenar as peças agrupadas por ordem
    ordens_dict = {}

    # Iteramos pelas ordens da página
    for ordem in ordens_page:
        if ordem.id not in ordens_dict:
            ordens_dict[ordem.id] = {
                'id': ordem.id,
                'ordem': ordem.ordem,
                'grupo_maquina': ordem.get_grupo_maquina_display(),
                'data_criacao': ordem.data_criacao.strftime('%d/%m/%Y %H:%M'),
                'obs': ordem.obs,
                'status_atual': ordem.status_atual,
                'maquina': ordem.maquina.nome if ordem.maquina else None,
                'ultima_atualizacao': ordem.ultima_atualizacao,
                'pecas': []  # Criamos uma lista para armazenar as peças da ordem
            }

        # Iteramos pelas peças associadas à ordem
        for peca_ordem in ordem.ordem_pecas_estamparia.all():
            # Verifica se já existe uma entrada para essa peça
            peca_existente = next(
                (item for item in ordens_dict[ordem.id]['pecas'] if item['codigo'] == peca_ordem.peca.codigo),
                None
            )

            if peca_existente:
                # Soma a quantidade de boas à peça existente
                peca_existente['qtd_boa'] += peca_ordem.qtd_boa
            else:
                # Adiciona uma nova entrada para a peça
                ordens_dict[ordem.id]['pecas'].append({
                    'codigo': peca_ordem.peca.codigo,
                    'descricao': peca_ordem.peca.descricao,
                    'qtd_boa': peca_ordem.qtd_boa,
                    'qtd_planejada': peca_ordem.qtd_planejada,
                    'qtd_morta': peca_ordem.qtd_morta,
                })

    return JsonResponse({
        'usuario_tipo_acesso': usuario_tipo,
        'ordens': list(ordens_dict.values()),  # Retorna apenas valores únicos
        'page': ordens_page.number,
        'total_pages': paginator.num_pages,
        'total_ordens': paginator.count
    })

@require_GET
def get_ordens_interrompidas(request):

    usuario_tipo = (
        Profile.objects.filter(user=request.user).values_list('tipo_acesso', flat=True).first()
        if request.user.is_authenticated else None
    )

    # Filtra as ordens com base no status 'interrompida'
    ordens_queryset = Ordem.objects.prefetch_related('processos', 'ordem_pecas_estamparia').filter(status_atual='interrompida', grupo_maquina='estamparia')

    # Paginação (opcional)
    page = request.GET.get('page', 1)  # Obtém o número da página
    limit = request.GET.get('limit', 10)  # Define o limite padrão por página
    paginator = Paginator(ordens_queryset, limit)  # Aplica a paginação
    ordens_page = paginator.get_page(page)  # Obtém a página atual

    # Monta os dados para retorno
    data = []
    for ordem in ordens_page:
        # Obtém o último processo interrompido (caso tenha mais de um)
        ultimo_processo_interrompido = ordem.processos.filter(motivo_interrupcao__isnull=False).order_by('-data_inicio').first()

        # Obtém as peças associadas à ordem
        pecas_data = []
        for peca_ordem in ordem.ordem_pecas_estamparia.all():
            # Verifica se já existe uma entrada para essa peça
            peca_existente = next((item for item in pecas_data if item['codigo'] == peca_ordem.peca.codigo), None)

            if peca_existente:
                # Soma a quantidade de boas à peça existente
                peca_existente['qtd_boa'] += peca_ordem.qtd_boa
            else:
                # Adiciona uma nova entrada para a peça
                pecas_data.append({
                    'codigo': peca_ordem.peca.codigo,
                    'descricao': peca_ordem.peca.descricao,
                    'qtd_boa': peca_ordem.qtd_boa,
                    'qtd_planejada': peca_ordem.qtd_planejada,
                    'qtd_morta': peca_ordem.qtd_morta,
                })

        data.append({
            'id': ordem.id,
            'ordem': ordem.ordem,
            'grupo_maquina': ordem.get_grupo_maquina_display(),
            'data_criacao': ordem.data_criacao.strftime('%d/%m/%Y %H:%M'),
            'obs': ordem.obs,
            'status_atual': ordem.status_atual,
            'maquina': ordem.maquina.nome if ordem.maquina else None,
            'maquina_id': ordem.maquina.id if ordem.maquina else None,
            'ultima_atualizacao': ordem.ultima_atualizacao,
            'motivo_interrupcao': ultimo_processo_interrompido.motivo_interrupcao.nome if ultimo_processo_interrompido and ultimo_processo_interrompido.motivo_interrupcao else None,
            'pecas': pecas_data,  # Adiciona informações das peças
        })

    # Retorna os dados paginados como JSON
    return JsonResponse({
        'usuario_tipo_acesso': usuario_tipo,
        'ordens': data,
        'page': ordens_page.number,
        'total_pages': paginator.num_pages,
        'total_ordens': paginator.count
    })

@require_GET
def get_ordens_ag_prox_proc(request):

    usuario_tipo = (
        Profile.objects.filter(user=request.user).values_list('tipo_acesso', flat=True).first()
        if request.user.is_authenticated else None
    )

    # Filtra as ordens com base no status 'agua_prox_proc' e prefetch da peça relacionada
    ordens_queryset = Ordem.objects.prefetch_related(
        'ordem_pecas_estamparia'
    ).filter(grupo_maquina='estamparia', status_atual='agua_prox_proc')

    # Paginação
    page = int(request.GET.get('page', 1))  # Obtém o número da página
    limit = int(request.GET.get('limit', 10))  # Define o limite padrão por página
    paginator = Paginator(ordens_queryset, limit)  # Aplica a paginação
    try:
        ordens_page = paginator.page(page)  # Obtém a página atual
    except EmptyPage:
        return JsonResponse({'ordens': []})  # Retorna vazio se a página não existir

    # Monta os dados para retorno
    data = []
    for ordem in ordens_page:
        pecas_data = []
        total_qtd_boa = 0
        total_qtd_planejada = 0
        total_qtd_morta = 0

        # Itera sobre todas as peças relacionadas
        for peca_ordem in ordem.ordem_pecas_estamparia.all():
            # Soma os totais
            total_qtd_boa += peca_ordem.qtd_boa
            total_qtd_planejada += peca_ordem.qtd_planejada
            total_qtd_morta += peca_ordem.qtd_morta

            pecas_data.append({
                'codigo': peca_ordem.peca.codigo,
                'descricao': peca_ordem.peca.descricao,
                'qtd_boa': peca_ordem.qtd_boa,
                'qtd_planejada': peca_ordem.qtd_planejada,
                'qtd_morta': peca_ordem.qtd_morta,
            })

        data.append({
            'id': ordem.id,
            'ordem': ordem.ordem,
            'grupo_maquina': ordem.get_grupo_maquina_display(),
            'data_criacao': ordem.data_criacao.strftime('%d/%m/%Y %H:%M'),
            'obs': ordem.obs,
            'status_atual': ordem.status_atual,
            'maquina': ordem.maquina.nome if ordem.maquina else None,
            'maquina_id': ordem.maquina.id if ordem.maquina else None,
            'ultima_atualizacao': ordem.ultima_atualizacao,
            'totais': {
                'qtd_boa': total_qtd_boa,
                'qtd_planejada': total_qtd_planejada,
                'qtd_morta': total_qtd_morta
            },
            'pecas': pecas_data,  # Lista consolidada de peças
        })

    # Retorna os dados paginados como JSON
    return JsonResponse({
        'usuario_tipo_acesso': usuario_tipo,
        'ordens': data,
        'page': ordens_page.number,
        'total_pages': paginator.num_pages,
        'total_ordens': paginator.count
    })

def get_pecas(request):
    """
    Retorna uma lista paginada de pecas, com suporte a busca por codigo ou descricao.
    """
    search = request.GET.get('search', '').strip()
    page = int(request.GET.get('page', 1))
    per_page = int(request.GET.get('per_page', 10))
    search_normalizado = ''.join(search.split())

    pecas_query = Pecas.objects.filter(ativo=True)
    if search:
        pecas_query = pecas_query.filter(
            Q(codigo__icontains=search) | Q(descricao__icontains=search)
        ).order_by('codigo')
    else:
        pecas_query = pecas_query.order_by('codigo')

    existe_codigo_exato = False
    if search_normalizado:
        existe_codigo_exato = Pecas.objects.filter(codigo__iexact=search_normalizado, ativo=True).exists()

    paginator = Paginator(pecas_query, per_page)
    pecas_page = paginator.get_page(page)

    data = {
        'results': [
            {'id': peca.codigo, 'text': f"{peca.codigo} - {peca.descricao}"} for peca in pecas_page
        ],
        'pagination': {
            'more': pecas_page.has_next()
        },
        'exact_match': existe_codigo_exato,
    }

    return JsonResponse(data)

def _validar_e_montar_ordem(item, index=None):
    """Valida um dict de dados de ordem e retorna (dados_prontos, erro)."""
    prefix = f"Ordem {index}: " if index is not None else ""

    try:
        prioridade = int(item.get('ordemPrioridade'))
    except (TypeError, ValueError):
        return None, f"{prefix}Informe uma prioridade numerica valida."

    if prioridade < 1:
        return None, f"{prefix}A prioridade deve ser maior ou igual a 1."

    peca = Pecas.objects.filter(codigo=item.get('pecaSelect'), ativo=True).first()
    if not peca:
        return None, f"{prefix}Peça '{item.get('pecaSelect')}' não encontrada."

    maquina = Maquina.objects.filter(id=item.get('maquinaPlanejada')).first()
    if not maquina:
        return None, f"{prefix}Máquina com id '{item.get('maquinaPlanejada')}' não encontrada."

    obs_raw = item.get('observacoes') or ''

    return {
        'peca': peca,
        'maquina': maquina,
        'obs': obs_raw,
        'data_programacao': item.get('dataProgramacao'),
        'prioridade': prioridade,
        'qtd_planejada': item.get('qtdPlanejada'),
    }, None


@csrf_exempt
def planejar_ordem_estamparia(request):

    if request.method == 'POST' and not tem_subacesso(request.user, SUBACESSO_PLANEJAR):
        return JsonResponse({'error': 'Você não tem permissão para planejar ordens.'}, status=403)

    if request.method == 'POST':

        content_type = request.content_type or ''

        if 'application/json' in content_type:
            try:
                body = json.loads(request.body)
            except json.JSONDecodeError:
                return JsonResponse({'error': 'JSON inválido.'}, status=400)

            is_batch = isinstance(body, list)
            itens = body if is_batch else [body]
        else:
            # form-urlencoded — uso atual do frontend (compatibilidade)
            is_batch = False
            itens = [request.POST]

        if not is_batch:
            # Fluxo único — valida e cria, retorna erro direto se falhar
            dados, erro = _validar_e_montar_ordem(itens[0])
            if erro:
                return JsonResponse({'error': erro}, status=400)

            with transaction.atomic():
                nova_ordem = Ordem.objects.create(
                    obs=dados['obs'],
                    grupo_maquina='estamparia',
                    data_programacao=dados['data_programacao'],
                    maquina=dados['maquina'],
                    ordem_prioridade=dados['prioridade'],
                )
                PecasOrdem.objects.create(
                    qtd_planejada=dados['qtd_planejada'],
                    ordem=nova_ordem,
                    peca=dados['peca'],
                )
                transaction.on_commit(lambda: notificar_ordem(nova_ordem))

            return JsonResponse({
                'message': 'Status atualizado com sucesso.',
                'ordem_id': nova_ordem.pk,
                'maquina_id': dados['maquina'].id,
            })

        # Fluxo batch — cada ordem é independente
        resultados = []
        for i, item in enumerate(itens):
            dados, erro = _validar_e_montar_ordem(item, index=i + 1)
            if erro:
                resultados.append({'index': i + 1, 'status': 'erro', 'error': erro})
                continue

            try:
                with transaction.atomic():
                    nova_ordem = Ordem.objects.create(
                        obs=dados['obs'],
                        grupo_maquina='estamparia',
                        data_programacao=dados['data_programacao'],
                        maquina=dados['maquina'],
                        ordem_prioridade=dados['prioridade'],
                    )
                    PecasOrdem.objects.create(
                        qtd_planejada=dados['qtd_planejada'],
                        ordem=nova_ordem,
                        peca=dados['peca'],
                    )
                    transaction.on_commit(lambda o=nova_ordem: notificar_ordem(o))

                resultados.append({'index': i + 1, 'status': 'criada', 'ordem_id': nova_ordem.pk, 'maquina_id': dados['maquina'].id})
            except Exception as e:
                resultados.append({'index': i + 1, 'status': 'erro', 'error': str(e)})

        total_criadas = sum(1 for r in resultados if r['status'] == 'criada')
        total_erros = len(resultados) - total_criadas

        return JsonResponse({
            'message': f'{total_criadas} ordem(ns) criada(s), {total_erros} com erro.',
            'resultados': resultados,
        }, status=200)

def api_apontamentos_peca(request):

    pecas_ordenadas = (
        PecasOrdem.objects.filter(operador__isnull=False, ordem__grupo_maquina='estamparia')
        .select_related('ordem', 'peca', 'operador')  # Carrega os relacionamentos necessários
        .order_by('-data')  # Ordena por data decrescente
    )

    resultado = []
    for apontamento in pecas_ordenadas:
        resultado.append({
            "ordem": apontamento.ordem.ordem,
            "codigo_peca": apontamento.peca.codigo,
            "descricao_peca": apontamento.peca.descricao or "Sem descrição",
            "qtd_boa": apontamento.qtd_boa,
            "qtd_morta": apontamento.qtd_morta,
            "qtd_planejada": apontamento.qtd_planejada,
            "obs_plano": apontamento.ordem.obs or "Sem observações",
            "maquina": apontamento.ordem.maquina.nome,
            'maquina_id': apontamento.ordem.maquina.id,
            "obs_operador": apontamento.ordem.obs_operador or "Sem observações",
            "operador": f"{apontamento.operador.matricula} - {apontamento.operador.nome}",
            "data": localtime(apontamento.data).strftime('%d/%m/%Y %H:%M'),
        })

    return JsonResponse(resultado, safe=False)

def historico(request):
    maquinas = Maquina.objects.filter(setor__nome='estamparia', tipo='maquina').order_by('nome').values('id', 'nome')
    return render(request, "apontamento_estamparia/historico.html", {'maquinas': maquinas})


@login_required
def erp_apontamentos_estamparia(request):
    return render(request, "apontamento_estamparia/erp_apontamentos_estamparia.html")


@login_required
@require_GET
def api_erp_apontamentos_estamparia(request):
    page = max(int(request.GET.get('page', 1) or 1), 1)
    limit = int(request.GET.get('limit', 50) or 50)
    limit = min(max(limit, 10), 200)

    filtros = {
        'ordem': request.GET.get('ordem', '').strip(),
        'peca': request.GET.get('peca', '').strip(),
        'chave_apontamento': request.GET.get('chave_apontamento', '').strip(),
        'apontado': request.GET.get('apontado', '').strip().lower(),
        'resp_apontamento': request.GET.get('resp_apontamento', '').strip(),
        'data_apontamento_inicio': request.GET.get('data_apontamento_inicio', '').strip(),
        'data_apontamento_fim': request.GET.get('data_apontamento_fim', '').strip(),
        'data_producao_inicio': request.GET.get('data_producao_inicio', '').strip(),
        'data_producao_fim': request.GET.get('data_producao_fim', '').strip(),
    }

    subquery_ordem_apontada = (
        PecasOrdem.objects
        .filter(ordem_id=OuterRef('ordem_id'), apontado=True)
        .order_by('-data_apontamento', '-id')
    )

    queryset = (
        PecasOrdem.objects
        .filter(
            qtd_boa__gt=0,
            ordem__grupo_maquina='estamparia',
            data__date__gte=date(2026, 2, 23),
        )
        .select_related('ordem', 'ordem__maquina', 'peca', 'operador', 'resp_apontamento')
        .annotate(
            ordem_ja_apontada=Exists(subquery_ordem_apontada),
            ordem_item_apontado_id=Subquery(subquery_ordem_apontada.values('id')[:1]),
            ordem_tipo_apontamento=Subquery(subquery_ordem_apontada.values('tipo_apontamento')[:1]),
            ordem_data_apontamento_ref=Subquery(subquery_ordem_apontada.values('data_apontamento')[:1]),
            ordem_chave_apontamento_ref=Subquery(subquery_ordem_apontada.values('chave_apontamento')[:1]),
            ordem_resp_username_ref=Subquery(subquery_ordem_apontada.values('resp_apontamento__username')[:1]),
        )
        .order_by('-data_apontamento', '-id')
    )

    if filtros['ordem']:
        queryset = queryset.filter(ordem__ordem__icontains=filtros['ordem'])

    if filtros['peca']:
        queryset = queryset.filter(
            Q(peca__codigo__icontains=filtros['peca']) |
            Q(peca__descricao__icontains=filtros['peca'])
        )

    if filtros['chave_apontamento']:
        queryset = queryset.filter(chave_apontamento__icontains=filtros['chave_apontamento'])

    if filtros['resp_apontamento']:
        queryset = queryset.filter(
            Q(resp_apontamento__username__icontains=filtros['resp_apontamento']) |
            Q(resp_apontamento__first_name__icontains=filtros['resp_apontamento']) |
            Q(resp_apontamento__last_name__icontains=filtros['resp_apontamento'])
        )

    if filtros['apontado'] == 'true':
        queryset = queryset.filter(apontado=True)
    elif filtros['apontado'] == 'false':
        queryset = queryset.filter(apontado=False)
    elif filtros['apontado'] == 'aguardando':
        queryset = queryset.filter(aguardando_confirmacao_erp=True)

    data_apontamento_inicio = parse_date(filtros['data_apontamento_inicio']) if filtros['data_apontamento_inicio'] else None
    data_apontamento_fim = parse_date(filtros['data_apontamento_fim']) if filtros['data_apontamento_fim'] else None
    data_producao_inicio = parse_date(filtros['data_producao_inicio']) if filtros['data_producao_inicio'] else None
    data_producao_fim = parse_date(filtros['data_producao_fim']) if filtros['data_producao_fim'] else None

    if data_apontamento_inicio:
        queryset = queryset.filter(data_apontamento__date__gte=data_apontamento_inicio)
    if data_apontamento_fim:
        queryset = queryset.filter(data_apontamento__date__lte=data_apontamento_fim)
    if data_producao_inicio:
        queryset = queryset.filter(data__date__gte=data_producao_inicio)
    if data_producao_fim:
        queryset = queryset.filter(data__date__lte=data_producao_fim)

    paginator = Paginator(queryset, limit)
    pagina = paginator.get_page(page)

    itens = []
    for item in pagina.object_list:
        resp = item.resp_apontamento
        nome_resp = ''
        if resp:
            nome_resp = (resp.get_full_name() or resp.username).strip()

        itens.append({
            'id': item.id,
            'ordem_id': item.ordem_id,
            'ordem': item.ordem.ordem if item.ordem else '',
            'obs_operador': item.ordem.obs_operador if item.ordem else '',
            'peca_codigo': item.peca.codigo if item.peca else '',
            'peca_descricao': item.peca.descricao if item.peca else '',
            'qtd_boa': item.qtd_boa,
            'qtd_morta': item.qtd_morta,
            'qtd_planejada': item.qtd_planejada,
            'maquina': item.ordem.maquina.nome if item.ordem and item.ordem.maquina else '',
            'operador': f"{item.operador.matricula} - {item.operador.nome}" if item.operador else '',
            'apontado': item.apontado,
            'tipo_apontamento': item.tipo_apontamento or '',
            'chave_apontamento': item.chave_apontamento or '',
            'erro_apontamento': item.erro_apontamento or '',
            'aguardando_confirmacao_erp': item.aguardando_confirmacao_erp,
            'resp_apontamento': nome_resp,
            'resp_apontamento_username': resp.username if resp else '',
            'data_producao': localtime(item.data).strftime('%d/%m/%Y %H:%M') if item.data else '',
            'data_apontamento': localtime(item.data_apontamento).strftime('%d/%m/%Y %H:%M') if item.data_apontamento else '',
            'ordem_ja_apontada': bool(getattr(item, 'ordem_ja_apontada', False)),
            'ordem_item_apontado_id': getattr(item, 'ordem_item_apontado_id', None),
            'ordem_tipo_apontamento': getattr(item, 'ordem_tipo_apontamento', '') or '',
            'ordem_chave_apontamento': getattr(item, 'ordem_chave_apontamento_ref', '') or '',
            'ordem_resp_apontamento_username': getattr(item, 'ordem_resp_username_ref', '') or '',
            'ordem_data_apontamento': (
                localtime(item.ordem_data_apontamento_ref).strftime('%d/%m/%Y %H:%M')
                if getattr(item, 'ordem_data_apontamento_ref', None)
                else ''
            ),
        })

    return JsonResponse({
        'results': itens,
        'pagination': {
            'page': pagina.number,
            'page_size': limit,
            'total_items': paginator.count,
            'total_pages': paginator.num_pages,
            'has_next': pagina.has_next(),
            'has_previous': pagina.has_previous(),
        }
    })


@login_required
@require_POST
def api_erp_apontar_item_estamparia(request, pk):
    try:
        body = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        body = {}

    tipo_apontamento = (body.get('tipo_apontamento') or 'manual').strip().lower()
    if tipo_apontamento not in ('manual', 'api'):
        return JsonResponse({'status': 'error', 'message': 'tipo_apontamento inválido.'}, status=400)

    with transaction.atomic():
        # select_for_update mantem o lock na linha durante toda a checagem + chamada ao ERP:
        # uma segunda requisicao concorrente para o mesmo item (duplo clique, retry de rede, etc.)
        # fica bloqueada ate essa transacao terminar e so entao ve o 'apontado' real, em vez de
        # fazer uma segunda chamada duplicada ao Innovaro.
        item = get_object_or_404(
            PecasOrdem.objects.select_for_update(of=('self',)).select_related('ordem', 'peca'),
            pk=pk,
            ordem__grupo_maquina='estamparia'
        )

        item_ja_apontado_ordem = (
            PecasOrdem.objects
            .filter(ordem_id=item.ordem_id, apontado=True)
            .exclude(pk=item.pk)
            .select_related('resp_apontamento')
            .order_by('-data_apontamento', '-id')
            .first()
        )

        if item.apontado or item_ja_apontado_ordem:
            item_referencia = item if item.apontado else item_ja_apontado_ordem
            resp_ref = getattr(item_referencia, 'resp_apontamento', None)
            return JsonResponse(
                {
                    'status': 'error',
                    'message': 'Esta ordem já foi apontada e não pode ser apontada novamente.',
                    'already_apontado': True,
                    'detalhes': {
                        'item_id': item_referencia.id,
                        'ordem_id': item_referencia.ordem_id,
                        'tipo_apontamento': item_referencia.tipo_apontamento or '',
                        'data_apontamento': localtime(item_referencia.data_apontamento).strftime('%d/%m/%Y %H:%M') if item_referencia.data_apontamento else '',
                        'resp_apontamento': (resp_ref.get_full_name() or resp_ref.username) if resp_ref else '',
                        'chave_apontamento': item_referencia.chave_apontamento or '',
                    }
                },
                status=409
            )

        # a ordem é apontada uma vez só: outro item dela aguardando confirmação também bloqueia
        if item.aguardando_confirmacao_erp or PecasOrdem.objects.filter(
            ordem_id=item.ordem_id, aguardando_confirmacao_erp=True
        ).exists():
            return resposta_item_bloqueado()

        if tipo_apontamento == 'api':
            data_producao = localtime(item.data) if item.data else localtime(now())
            payload_integracao = {
                "id": f"estamparia-item-{item.id}",
                "data": data_producao.strftime('%d/%m/%Y'),
                "pessoa": "4357",
                "recurso": str(item.peca.codigo if item.peca else ""),
                "processo": "S Estamparia",
                "produzido": item.qtd_boa,
                "observacao": str(item.ordem_id),
            }
            if (item.qtd_morta or 0) > 0:
                payload_integracao["depositodesv"] = 61912804
                payload_integracao["desviado"] = item.qtd_morta

            if settings.DEBUG:
                print(
                    "[ESTAMPARIA][INNOVARO][PAYLOAD]",
                    json.dumps(payload_integracao, ensure_ascii=False, indent=2)
                )

            if (item.qtd_morta or 0) > 0:
                msg_qtd_morta = (
                    'Apontamento via API bloqueado automaticamente: item com qtd_morta > 0. '
                    'A funcionalidade de desvio precisa ser ajustada na API.'
                )
                item.erro_apontamento = msg_qtd_morta
                item.tipo_apontamento = 'api'
                item.resp_apontamento = request.user
                item.save(update_fields=['erro_apontamento', 'tipo_apontamento', 'resp_apontamento'])
                return JsonResponse(
                    {
                        'status': 'error',
                        'message': 'Apontamento via API bloqueado para item com qtd_morta.',
                        'description': msg_qtd_morta,
                    },
                    status=422
                )

            try:
                # se for dev não roda
                # DJANGO_ENV
                if os.getenv("DJANGO_ENV") == "dev":
                    response_integracao = requests.post(
                        "https://hcemag.innovaro.com.br/api/integracao/v1/producao/apontar",
                        json=payload_integracao,
                        auth=(settings.ERP_USER, settings.ERP_PASSWORD),
                        timeout=TIMEOUT_ERP_APONTAMENTO,
                    )
                else:
                    response_integracao = requests.post(
                        "https://cemag.innovaro.com.br/api/integracao/v1/producao/apontar",
                        json=payload_integracao,
                        auth=(settings.ERP_USER, settings.ERP_PASSWORD),
                        timeout=TIMEOUT_ERP_APONTAMENTO,
                    )
            except requests.RequestException as exc:
                if resposta_incerta(exc):
                    marcar_aguardando_confirmacao_erp(item, request.user, exc)
                    return resposta_aguardando_erp(payload_integracao)
                return JsonResponse(
                    {
                        'status': 'error',
                        'message': f'Falha de comunicação com API ERP: {exc}',
                        'payload_enviado': payload_integracao,
                    },
                    status=502
                )

            resposta_api_json = None
            try:
                resposta_api_json = response_integracao.json()
            except ValueError:
                resposta_api_json = None

            if not response_integracao.ok:
                descricao_erro = ''
                if isinstance(resposta_api_json, dict):
                    descricao_erro = str(resposta_api_json.get('description') or '')

                retorno_texto = ''
                try:
                    retorno_texto = response_integracao.text[:500]
                except Exception:
                    retorno_texto = 'Sem detalhes'

                item.erro_apontamento = descricao_erro or retorno_texto
                item.tipo_apontamento = 'api'
                item.resp_apontamento = request.user
                item.save(update_fields=['erro_apontamento', 'tipo_apontamento', 'resp_apontamento'])

                return JsonResponse(
                    {
                        'status': 'error',
                        'message': f'API ERP retornou status {response_integracao.status_code}.',
                        'payload_enviado': payload_integracao,
                        'description': descricao_erro,
                        'retorno_api': retorno_texto,
                    },
                    status=502
                )

            if isinstance(resposta_api_json, dict):
                status_erp = str(resposta_api_json.get('status') or '').strip()

                if status_erp.lower() == 'error':
                    descricao_erro = str(resposta_api_json.get('description') or 'Erro retornado pela API ERP.')
                    item.erro_apontamento = descricao_erro
                    item.tipo_apontamento = 'api'
                    item.resp_apontamento = request.user
                    item.save(update_fields=['erro_apontamento', 'tipo_apontamento', 'resp_apontamento'])

                    return JsonResponse(
                        {
                            'status': 'error',
                            'message': 'API ERP retornou erro de negócio.',
                            'description': descricao_erro,
                            'payload_enviado': payload_integracao,
                            'retorno_api': resposta_api_json,
                        },
                        status=422
                    )

                if status_erp.lower() == 'success':
                    item.chave_apontamento, aviso_chave = _normalizar_chave_apontamento_erp(
                        resposta_api_json,
                        payload_integracao,
                    )
                    item.erro_apontamento = aviso_chave
                else:
                    item.erro_apontamento = str(resposta_api_json)
                    item.tipo_apontamento = 'api'
                    item.resp_apontamento = request.user
                    item.save(update_fields=['erro_apontamento', 'tipo_apontamento', 'resp_apontamento'])
                    return JsonResponse(
                        {
                            'status': 'error',
                            'message': 'Resposta da API ERP em formato inesperado.',
                            'payload_enviado': payload_integracao,
                            'retorno_api': resposta_api_json,
                        },
                        status=502
                    )
            else:
                item.erro_apontamento = (response_integracao.text or '')[:2000]
                item.tipo_apontamento = 'api'
                item.resp_apontamento = request.user
                item.save(update_fields=['erro_apontamento', 'tipo_apontamento', 'resp_apontamento'])
                return JsonResponse(
                    {
                        'status': 'error',
                        'message': 'API ERP não retornou JSON válido.',
                        'payload_enviado': payload_integracao,
                        'retorno_api': (response_integracao.text or '')[:500],
                    },
                    status=502
                )

        item.apontado = True
        item.data_apontamento = now()
        item.tipo_apontamento = tipo_apontamento
        item.resp_apontamento = request.user
        update_fields = ['apontado', 'data_apontamento', 'tipo_apontamento', 'resp_apontamento']
        if tipo_apontamento == 'api':
            update_fields.extend(['chave_apontamento', 'erro_apontamento'])
        item.save(update_fields=update_fields)

        return JsonResponse({
            'status': 'success',
            'message': 'Apontamento confirmado com sucesso.',
            'item_id': item.id,
            'apontado': item.apontado,
            'tipo_apontamento': item.tipo_apontamento,
            'data_apontamento': localtime(item.data_apontamento).strftime('%d/%m/%Y %H:%M'),
            'resp_apontamento': request.user.get_full_name() or request.user.username,
            'chave_apontamento': item.chave_apontamento or '',
            'erro_apontamento': item.erro_apontamento or '',
            'payload_enviado': payload_integracao if tipo_apontamento == 'api' else None,
        })

@csrf_exempt
def atualizar_pecas_ordem(request):

    data = json.loads(request.body)

    if request.method == 'POST':

        edit_info_apontamento = get_object_or_404(PecasOrdem, pk=int(data['ordemId']))
        edit_info_apontamento.qtd_boa = int(data['novaQtBoa'])
        edit_info_apontamento.qtd_morta = int(data['novaQtMorta'])

        edit_info_apontamento.save()

    return JsonResponse({'status':'success'})

def api_ordens_finalizadas(request):

    hoje = localdate()

    data_inicio_str = request.GET.get('data_inicio')
    data_fim_str = request.GET.get('data_fim')

    try:
        data_inicio = datetime.strptime(data_inicio_str, '%Y-%m-%d').date() if data_inicio_str else hoje - timedelta(days=1)
        data_fim = datetime.strptime(data_fim_str, '%Y-%m-%d').date() if data_fim_str else hoje
    except ValueError:
        return JsonResponse({'erro': 'Formato de data inválido. Use YYYY-MM-DD.'}, status=400)

    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT
                o.ordem AS ordem,
                m.nome AS maquina,
                p.codigo AS peca,
                p.descricao AS descricao,
                -- qtd_boa já é só as boas (a tela pede "Qt. peças boas" e
                -- "Qt. mortas" separadas): não descontar as mortas de novo
                ope.qtd_boa AS total_produzido,
                TO_CHAR(o.data_programacao, 'DD/MM/YYYY HH24:MI') AS data_programacao,
                TO_CHAR(o.ultima_atualizacao AT TIME ZONE 'America/Sao_Paulo', 'DD/MM/YYYY HH24:MI') AS data_finalizacao,
                CONCAT(f.matricula, ' - ', f.nome) AS operador,
                o.obs_operador AS obs,

                NULL::text AS espaco_1,
                NULL::text AS espaco_2,
                NULL::text AS espaco_3,
                NULL::text AS espaco_4,
                NULL::text AS espaco_5,

                ope.qtd_morta AS qtd_morta
            FROM apontamento_v2.core_ordem o
            JOIN apontamento_v2.apontamento_estamparia_pecasordem ope ON ope.ordem_id = o.id
            JOIN apontamento_v2.cadastro_pecas p ON ope.peca_id = p.id
            LEFT JOIN apontamento_v2.cadastro_maquina m ON o.maquina_id = m.id
            LEFT JOIN apontamento_v2.cadastro_operador f ON o.operador_final_id = f.id
            WHERE
                o.status_atual = 'finalizada'
                AND (o.ultima_atualizacao AT TIME ZONE 'America/Sao_Paulo')::date BETWEEN %s AND %s
                AND ope.qtd_boa > 0
            ORDER BY o.ultima_atualizacao;
        """, [data_inicio, data_fim])
        columns = [col[0] for col in cursor.description]

        results_raw = [dict(zip(columns, row)) for row in cursor.fetchall()]

    return JsonResponse(results_raw, safe=False)

def retornar_processo(request):
    if request.method != 'POST':
        return JsonResponse(
            {'status': 'error', 'message': 'Método não permitido'}, 
            status=405
        )

    try:
        data = json.loads(request.body)
        ordem_id = data.get('ordemId')
        
        if not ordem_id:
            return JsonResponse(
                {'status': 'error', 'message': 'ordemId não fornecido'}, 
                status=400
            )

        with transaction.atomic():
            ordem_process = OrdemProcesso.objects.filter(ordem_id=ordem_id)

            ordem_process.delete()

            # A inspeção é criada quando a ordem é iniciada; ao retornar para
            # "Aguardando Iniciar" ela não pode continuar nas pendências.
            # Só sai a que ainda não foi inspecionada e aponta para um lote sem
            # produção (o lote inicial). Lotes de finalização parcial já
            # produzidos continuam pendentes.
            Inspecao.objects.filter(
                pecas_ordem_estamparia__ordem_id=ordem_id,
                pecas_ordem_estamparia__qtd_boa=0,
                pecas_ordem_estamparia__qtd_morta=0,
            ).exclude(
                id__in=DadosExecucaoInspecao.objects.values('inspecao')
            ).delete()

            updated_count = Ordem.objects.filter(id=ordem_id).update(
                maquina=None,
                status_atual='aguardando_iniciar'
            )
            
            if updated_count == 0:
                raise Ordem.DoesNotExist(f"Ordem com id {ordem_id} não encontrada")

        return JsonResponse({
            'status': 'success', 
            'message': 'Processo retornado com sucesso'
        })

    except json.JSONDecodeError:
        return JsonResponse(
            {'status': 'error', 'message': 'JSON inválido'}, 
            status=400
        )
    except Ordem.DoesNotExist:
        return JsonResponse(
            {'status': 'error', 'message': 'Ordem não encontrada'}, 
            status=404
        )
    except Exception as e:
        return JsonResponse(
            {'status': 'error', 'message': str(e)}, 
            status=500
        )
    
#### dashboard

def dashboard(request):

    return render(request, 'dashboard/dashboard-estamparia.html')

def parse_tempo(hora_str):
    h, m, s = map(float, hora_str.split(':'))
    return timedelta(hours=h, minutes=m, seconds=s)

def merge_metricas(horas_producao, horas_parada):
    resultado = defaultdict(dict)

    # Produção
    for item in horas_producao:
        key = (item['maquina'], item['dia'])
        resultado[key]['maquina'] = item['maquina']
        resultado[key]['dia'] = item['dia']
        resultado[key]['producao_total'] = item.get('total_dia', '00:00:00')

    # Parada
    for item in horas_parada:
        key = (item['maquina'], item['dia'])
        resultado[key].setdefault('maquina', item['maquina'])
        resultado[key].setdefault('dia', item['dia'])
        resultado[key]['parada_total'] = item.get('total_dia', '00:00:00')

    # Calcular tempo ocioso
    for key, val in resultado.items():
        prod = parse_tempo(val.get('producao_total', '00:00:00'))
        parada = parse_tempo(val.get('parada_total', '00:00:00'))
        usado = prod + parada

        ocioso = timedelta(hours=20) - usado
        ocioso = max(ocioso, timedelta(seconds=0))  # nunca negativo
        val['tempo_ocioso'] = formatar_timedelta(ocioso)

    return sorted(resultado.values(), key=lambda x: (x['dia'], x['maquina']))

@login_required
def indicador_hora_operacao_maquina(request):
    data_inicio = request.GET.get('data_inicio')
    data_fim = request.GET.get('data_fim')
    maquina_param = request.GET.get('maquina')

    horas_producao = hora_operacao_maquina(maquina_param, data_inicio, data_fim)
    horas_parada = hora_parada_maquina(maquina_param, data_inicio, data_fim)

    resultado_unificado = merge_metricas(horas_producao, horas_parada)

    return JsonResponse(resultado_unificado, safe=False)

@login_required
def indicador_ordem_finalizada_maquina(request):
    data_inicio = request.GET.get('data_inicio')
    data_fim = request.GET.get('data_fim')

    resultado = ordem_por_maquina(data_inicio, data_fim)

    return JsonResponse(resultado)

@login_required
def indicador_peca_produzida_maquina(request):
    data_inicio = request.GET.get('data_inicio')
    data_fim = request.GET.get('data_fim')

    resultado = producao_por_maquina(data_inicio, data_fim)

    return JsonResponse(resultado)

@login_required
def dashboard_kpis_consolidado(request):
    """
    Retorna todos os KPIs consolidados para os cards do dashboard:
    - Total de peças produzidas
    - Tempo total de produção
    - Tempo total de parada
    - Total de ordens finalizadas
    """
    data_inicio = request.GET.get('data_inicio')
    data_fim = request.GET.get('data_fim')
    maquina_param = request.GET.get('maquina')

    if not data_inicio or not data_fim:
        return JsonResponse({'error': 'data_inicio e data_fim são obrigatórios'}, status=400)

    try:
        # Busca dados de produção/parada
        horas_producao = hora_operacao_maquina(maquina_param, data_inicio, data_fim)
        horas_parada = hora_parada_maquina(maquina_param, data_inicio, data_fim)
        resultado_horas = merge_metricas(horas_producao, horas_parada)

        # Busca ordens finalizadas
        ordens_por_maquina = ordem_por_maquina(data_inicio, data_fim)
        
        # Busca peças produzidas
        pecas_por_maquina = producao_por_maquina(data_inicio, data_fim)

        # Calcula totais
        tempo_producao_total = timedelta()
        tempo_parada_total = timedelta()
        total_ordens = 0
        total_pecas = 0

        # Processa tempo de produção/parada/ocioso
        for item in resultado_horas:
            # Se maquina_param estiver vazio, processa todas; senão, apenas a selecionada
            if maquina_param and maquina_param != '' and item.get('maquina') != maquina_param:
                continue
            
            # Converte strings de tempo para timedelta
            prod = item.get('producao_total', '00:00:00')
            parada = item.get('parada_total', '00:00:00')
            ocioso = item.get('tempo_ocioso', '00:00:00')
            
            if prod != '00:00:00':
                h, m, s = map(int, prod.split(':'))
                tempo_producao_total += timedelta(hours=h, minutes=m, seconds=s)
            
            if parada != '00:00:00':
                h, m, s = map(int, parada.split(':'))
                tempo_parada_total += timedelta(hours=h, minutes=m, seconds=s)
            
        # Processa ordens finalizadas
        for dia, maquinas in ordens_por_maquina.items():
            for maq_data in maquinas:
                # Se maquina_param estiver vazio, processa todas; senão, apenas a selecionada
                if maquina_param and maquina_param != '' and maq_data.get('maquina') != maquina_param:
                    continue
                total_ordens += maq_data.get('total_ordens_finalizadas', 0)

        # Processa peças produzidas
        for dia, maquinas in pecas_por_maquina.items():
            for maq_data in maquinas:
                # Se maquina_param estiver vazio, processa todas; senão, apenas a selecionada
                if maquina_param and maquina_param != '' and maq_data.get('maquina') != maquina_param:
                    continue
                total_pecas += maq_data.get('total_ordens_finalizadas', 0)

        # Formata timedeltas para string HH:MM:SS
        def format_timedelta(td):
            total_seconds = int(td.total_seconds())
            hours = total_seconds // 3600
            minutes = (total_seconds % 3600) // 60
            seconds = total_seconds % 60
            return f"{hours:02d}:{minutes:02d}:{seconds:02d}"

        return JsonResponse({
            'total_pecas': total_pecas,
            'tempo_producao': format_timedelta(tempo_producao_total),
            'tempo_parada': format_timedelta(tempo_parada_total),
            'total_ordens': total_ordens
        })

    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)

@login_required
def dashboard_producao_inspecao(request):
    """
    Retorna dados cruzados de produção e inspeção por máquina/período
    Agrupa por máquina e data, mostrando:
    - Total de ordens finalizadas
    - Total de peças produzidas
    - Total de peças inspecionadas
    - Total de peças aprovadas
    - Taxa de aprovação (%)
    """
    data_inicio = request.GET.get('data_inicio')
    data_fim = request.GET.get('data_fim')
    maquina_param = request.GET.get('maquina')

    if not data_inicio or not data_fim:
        return JsonResponse({'error': 'data_inicio e data_fim são obrigatórios'}, status=400)

    try:
        # Converte strings de data
        data_inicio_obj = datetime.strptime(data_inicio, "%Y-%m-%d").date()
        data_fim_obj = datetime.strptime(data_fim, "%Y-%m-%d").date()

        # Query para dados de produção
        producao_query = (
            PecasOrdem.objects
            .filter(
                ordem__data_carga__range=[data_inicio_obj, data_fim_obj],
                ordem__grupo_maquina='estamparia'
            )
            .select_related('ordem', 'ordem__maquina')
        )

        # Se maquina_param foi fornecida e não está vazia, filtra
        if maquina_param and maquina_param != '':
            producao_query = producao_query.filter(ordem__maquina__nome=maquina_param)

        # Agrupa dados de produção por máquina e data
        producao_por_data = defaultdict(lambda: defaultdict(lambda: {
            'ordens': 0,
            'pecas_produzidas': 0
        }))

        for peca in producao_query:
            maq_nome = peca.ordem.maquina.nome if peca.ordem.maquina else 'Sem máquina'
            data = peca.ordem.data_carga.strftime('%Y-%m-%d')
            
            if maq_nome not in producao_por_data[data]:
                producao_por_data[data][maq_nome] = {'ordens': 0, 'pecas_produzidas': 0}
            
            producao_por_data[data][maq_nome]['ordens'] += 1
            producao_por_data[data][maq_nome]['pecas_produzidas'] += int(peca.qtd_boa or 0)

        # Query para dados de inspeção (apenas estamparia)
        inspecao_query = (
            DadosExecucaoInspecao.objects
            .filter(
                data_execucao__range=[data_inicio_obj, data_fim_obj],
                inspecao__pecas_ordem_estamparia__isnull=False
            )
            .select_related('inspecao', 'inspecao__pecas_ordem_estamparia')
        )

        # Se maquina_param foi fornecida e não está vazia, filtra
        if maquina_param and maquina_param != '':
            inspecao_query = inspecao_query.filter(
                inspecao__pecas_ordem_estamparia__ordem__maquina__nome__icontains=maquina_param
            )

        # Agrupa dados de inspeção por máquina e data
        inspecao_por_data = defaultdict(lambda: defaultdict(lambda: {
            'inspecionadas': 0,
            'aprovadas': 0
        }))

        for insp in inspecao_query:
            # Obtém o nome da máquina a partir da PecasOrdem
            maq_nome = 'Sem máquina'
            if insp.inspecao.pecas_ordem_estamparia:
                maq_nome = insp.inspecao.pecas_ordem_estamparia.ordem.maquina.nome
            
            data = insp.data_execucao.strftime('%Y-%m-%d')
            
            if maq_nome not in inspecao_por_data[data]:
                inspecao_por_data[data][maq_nome] = {'inspecionadas': 0, 'aprovadas': 0}

            inspecionadas_total = int(insp.conformidade or 0) + int(insp.nao_conformidade or 0)
            aprovadas_total = int(insp.conformidade or 0)

            inspecao_por_data[data][maq_nome]['inspecionadas'] += inspecionadas_total
            inspecao_por_data[data][maq_nome]['aprovadas'] += aprovadas_total

        # Mescla dados de produção e inspeção
        resultado = defaultdict(list)
        
        todas_datas = set(list(producao_por_data.keys()) + list(inspecao_por_data.keys()))
        
        for data in sorted(todas_datas):
            prod_data = producao_por_data.get(data, {})
            insp_data = inspecao_por_data.get(data, {})
            
            todas_maquinas = set(list(prod_data.keys()) + list(insp_data.keys()))
            
            for maquina in sorted(todas_maquinas):
                prod = prod_data.get(maquina, {'ordens': 0, 'pecas_produzidas': 0})
                insp = insp_data.get(maquina, {'inspecionadas': 0, 'aprovadas': 0})
                
                taxa_aprovacao = 0
                if insp['inspecionadas'] > 0:
                    taxa_aprovacao = round((insp['aprovadas'] / insp['inspecionadas']) * 100, 2)
                
                resultado[data].append({
                    'maquina': maquina,
                    'ordens_finalizadas': prod['ordens'],
                    'pecas_produzidas': prod['pecas_produzidas'],
                    'pecas_inspecionadas': insp['inspecionadas'],
                    'pecas_aprovadas': insp['aprovadas'],
                    'taxa_aprovacao': taxa_aprovacao
                })

        return JsonResponse(dict(resultado))

    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)




@login_required
@require_POST
def api_erp_resolver_aguardando_estamparia(request, pk):
    """Confirmar que entrou no ERP / liberar para reenviar (ver core/erp_apontamento.py)."""
    return resolver_aguardando_erp(
        request,
        PecasOrdem.objects.filter(ordem__grupo_maquina='estamparia'),
        pk,
    )
