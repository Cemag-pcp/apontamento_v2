from django.contrib.auth.decorators import login_required
import json

from django.http import Http404, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET, require_http_methods

from cadastro.models import Maquina
from core.models import Ordem

from .models import VideoVisao
from .services import (
    conferencia_ordem, conferencia_ordens_finalizadas, contagens_por_maquina, dados_conferencia, detalhe_maquina,
    incluir_pecas_sem_ordem, linha_do_tempo_ordem, link_assistir_video, pecas_sem_ordem,
    pecas_sem_ordem_hoje, pecas_sem_ordem_setor, registrar_conferencia,
)


# As rotas com "api/" passam pelo RotaAccessMiddleware sem checar login,
# então a proteção fica aqui na view.
@login_required
@require_GET
def api_contagens_maquinas(request):
    setor = request.GET.get('setor', '').strip()
    if not setor:
        return JsonResponse({'error': 'Informe o setor.'}, status=400)
    return JsonResponse({'maquinas': contagens_por_maquina(setor)})


@login_required
@require_GET
def api_contagem_ordem(request, ordem_id):
    ordem = get_object_or_404(Ordem.objects.select_related('maquina'), pk=ordem_id)
    return JsonResponse(conferencia_ordem(ordem))


@login_required
@require_GET
def api_conferencia(request):
    """Visão × operador nas ordens finalizadas recentes de um setor."""
    setor = request.GET.get('setor', '').strip()
    if not setor:
        return JsonResponse({'error': 'Informe o setor.'}, status=400)
    try:
        dias = min(max(int(request.GET.get('dias', 7)), 1), 90)
    except ValueError:
        return JsonResponse({'error': 'dias inválido.'}, status=400)
    return JsonResponse({
        'dias': dias,
        'ordens': conferencia_ordens_finalizadas(setor, dias),
        'sem_op_hoje': pecas_sem_ordem_hoje(setor),
    })


@login_required
@require_GET
def api_pecas_sem_op_setor(request):
    """Aviso da tela do operador: máquinas que a câmera contou peças sem OP."""
    setor = request.GET.get('setor', '').strip()
    if not setor:
        return JsonResponse({'error': 'Informe o setor.'}, status=400)
    return JsonResponse({'maquinas': pecas_sem_ordem_setor(setor)})


@login_required
@require_GET
def api_pecas_sem_op_maquina(request, maquina_id):
    """Consultado antes de iniciar uma OP: há peças contadas antes do início?"""
    maquina = get_object_or_404(Maquina, pk=maquina_id)
    return JsonResponse(pecas_sem_ordem(maquina))


@login_required
@require_GET
def api_detalhe_maquina(request, maquina_id):
    """Painel de status: o que a câmera está contando na máquina agora."""
    maquina = get_object_or_404(Maquina, pk=maquina_id)
    return JsonResponse(detalhe_maquina(maquina))


@login_required
@require_http_methods(['POST'])
def api_incluir_pecas_sem_op(request, ordem_id):
    """O operador respondeu "Sim": as peças sem OP passam para a OP recém-iniciada."""
    ordem = get_object_or_404(Ordem.objects.select_related('maquina'), pk=ordem_id)
    try:
        resultado = incluir_pecas_sem_ordem(ordem, request.user)
    except ValueError as erro:
        return JsonResponse({'error': str(erro)}, status=400)
    return JsonResponse(resultado)


@login_required
@require_GET
def api_linha_do_tempo(request, ordem_id):
    """Detalhe para conferir uma OP: resumo + peça a peça com alertas e vídeos."""
    ordem = get_object_or_404(Ordem.objects.select_related('maquina'), pk=ordem_id)
    return JsonResponse({'resumo': conferencia_ordem(ordem), 'pecas': linha_do_tempo_ordem(ordem)})


@login_required
@require_http_methods(['POST'])
def api_registrar_conferencia(request, ordem_id):
    ordem = get_object_or_404(Ordem, pk=ordem_id)
    try:
        corpo = json.loads(request.body or '{}')
        conferencia = registrar_conferencia(
            ordem, request.user, corpo.get('resultado', ''), str(corpo.get('observacao', '')),
        )
    except ValueError as erro:
        return JsonResponse({'error': str(erro)}, status=400)
    return JsonResponse({'conferencia': dados_conferencia(conferencia)})


@login_required
@require_GET
def assistir_video(request, video_id):
    """Redireciona para o vídeo; link do S3 privado sai assinado e expira."""
    video = get_object_or_404(VideoVisao, pk=video_id)
    try:
        return HttpResponseRedirect(link_assistir_video(video))
    except Exception:
        raise Http404('Não foi possível gerar o link do vídeo.')
