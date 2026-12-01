"""Regras da integração com o sistema de visão computacional (MQTT da CEMAG).

Tópicos (doc "Integração MQTT · Contagem de Peças"):
  vc/cemag/<centro>/data    uma mensagem por peça: centro, contagem, timestamp, ordem_producao?
  vc/cemag/<centro>/status  texto para diagnóstico ("Peca ID 65 chegou a SAIDA ...")
  vc/cemag/<centro>/cmd     comandos iniciar/parar (não é assinado aqui)
  vc/cemag/<centro>/video   (proposta) link do vídeo da peça: centro, contagem, timestamp, peca_id?, url
                            o link também é aceito dentro do data/status na chave "video_url"
"""
import json
import logging
import re
from datetime import datetime, timezone as dt_timezone

from django.db import transaction
from datetime import timedelta

from django.conf import settings
from django.db.models import Count, F, Max, Min, Q, Sum
from django.utils import timezone

from core.models import Ordem, OrdemProcesso

from .models import CentroVisao, ConferenciaOrdem, EventoVisao, LeituraContagem, MensagemVisaoBruta, VideoVisao

logger = logging.getLogger(__name__)

TOPICO_RE = re.compile(r'^vc/cemag/(?P<centro>[^/]+)/(?P<tipo>[^/]+)$')
PECA_ID_RE = re.compile(r'[Pp]e[çc]a\s+ID\s+(\d+)')

# O status de uma peça chega logo depois do data; se o timestamp não bater
# exatamente, aceita o da mesma contagem dentro desta janela.
JANELA_CASAMENTO_STATUS = 120  # segundos


def _momento(timestamp):
    return datetime.fromtimestamp(int(timestamp), tz=dt_timezone.utc)


def _bruta(topico, raw, motivo):
    MensagemVisaoBruta.objects.create(topico=topico, payload=raw, motivo=motivo)
    logger.warning('visao: mensagem guardada como bruta (%s) em %s: %s', motivo, topico, raw[:200])
    return 'bruta', None, True


def ordem_em_producao(maquina, momento):
    """Ordem que estava iniciada na máquina no momento da peça (ou None)."""
    if maquina is None:
        return None
    processo = (
        OrdemProcesso.objects
        .filter(ordem__maquina=maquina, status='iniciada', data_inicio__lte=momento)
        .filter(Q(data_fim__isnull=True) | Q(data_fim__gte=momento))
        .select_related('ordem')
        .order_by('-data_inicio')
        .first()
    )
    return processo.ordem if processo else None


def registrar_mensagem(topico, payload):
    """Processa uma mensagem MQTT. Retorna (tipo, objeto, criado).

    tipo é 'contagem', 'evento', 'bruta' ou 'ignorada'. Nunca descarta em
    silêncio: o que não segue o padrão vai para MensagemVisaoBruta.
    """
    raw = payload.decode('utf-8', 'replace') if isinstance(payload, bytes) else str(payload)

    casamento = TOPICO_RE.match(topico)
    if not casamento:
        return _bruta(topico, raw, 'tópico fora do padrão')

    codigo, tipo = casamento.group('centro'), casamento.group('tipo')
    if tipo == 'cmd':
        # Comandos são ações, não dados; quem os publica guarda o próprio registro.
        return 'ignorada', None, False

    try:
        dados = json.loads(raw)
    except ValueError:
        return _bruta(topico, raw, 'payload não é JSON')
    if not isinstance(dados, dict):
        return _bruta(topico, raw, 'payload não é um objeto JSON')

    if tipo == 'data':
        return registrar_contagem(codigo, dados, raw, topico)
    if tipo == 'status':
        return registrar_evento(codigo, dados, raw)
    if tipo == 'video':
        return registrar_video(codigo, dados, raw, topico)
    return _bruta(topico, raw, f'tipo de tópico desconhecido: {tipo}')


def registrar_contagem(codigo, dados, raw, topico=''):
    try:
        contagem = int(dados['contagem'])
        timestamp = int(dados['timestamp'])
    except (KeyError, TypeError, ValueError):
        return _bruta(topico or f'vc/cemag/{codigo}/data', raw, 'data sem contagem/timestamp válidos')

    CentroVisao.objects.get_or_create(codigo=codigo)
    momento = _momento(timestamp)

    with transaction.atomic():
        # Trava o centro: duas mensagens ao mesmo tempo não podem usar a mesma
        # leitura como "anterior" na comparação da sequência.
        centro = CentroVisao.objects.select_for_update().get(codigo=codigo)

        repetida = LeituraContagem.objects.filter(centro=centro, timestamp=timestamp, contagem=contagem).first()
        if repetida:
            logger.debug('visao: duplicata ignorada %s contagem=%s ts=%s', codigo, contagem, timestamp)
            return 'contagem', repetida, False

        tipo, anterior, pecas, perdidas = classificar_sequencia(centro, contagem, timestamp)
        maquina = centro.maquina
        leitura = LeituraContagem.objects.create(
            centro=centro,
            contagem=contagem,
            contagem_anterior=anterior,
            tipo_sequencia=tipo,
            pecas=pecas,
            pecas_perdidas=perdidas,
            timestamp=timestamp,
            momento=momento,
            ordem_producao=str(dados.get('ordem_producao') or ''),
            maquina=maquina,
            ordem=ordem_em_producao(maquina, momento),
            peca_id=_peca_id_do_status(centro, timestamp, contagem),
            raw=raw,
        )
        _ligar_videos(leitura, dados.get('video_url'))

    nivel = logging.WARNING if tipo in ('pulo', 'fora_de_ordem') else logging.INFO
    logger.log(
        nivel, 'visao: %s contagem=%s (%s, anterior=%s, pecas=%s, perdidas=%s) maquina=%s ordem=%s',
        codigo, contagem, tipo, anterior, pecas, perdidas,
        maquina or '-', leitura.ordem.ordem if leitura.ordem else '-',
    )
    return 'contagem', leitura, True


def classificar_sequencia(centro, contagem, timestamp):
    """Compara a contagem com a leitura anterior do centro.

    Retorna (tipo, contagem_anterior, pecas, pecas_perdidas). A contagem é
    acumulada, então um pulo revela quantas mensagens se perderam e um valor
    menor ou igual ao anterior significa que o centro foi reiniciado.
    """
    leituras = LeituraContagem.objects.filter(centro=centro)
    anterior = leituras.filter(timestamp__lte=timestamp).order_by('-timestamp', '-id').first()
    contagem_anterior = anterior.contagem if anterior else None

    # Uma leitura mais nova já foi processada: o salto dela já contou esta peça.
    if leituras.filter(timestamp__gt=timestamp).exists():
        return 'fora_de_ordem', contagem_anterior, 0, 0

    if anterior is None:
        return 'primeira', None, 1, 0
    if contagem == contagem_anterior + 1:
        return 'sequencial', contagem_anterior, 1, 0
    if contagem > contagem_anterior + 1:
        return 'pulo', contagem_anterior, contagem - contagem_anterior, contagem - contagem_anterior - 1
    # Reiniciou e voltou a contar do zero: as peças desde o reinício são a própria contagem.
    return 'reinicio', contagem_anterior, max(contagem, 0), max(contagem - 1, 0)


def registrar_evento(codigo, dados, raw):
    centro, _ = CentroVisao.objects.get_or_create(codigo=codigo)
    contagem = dados.get('contagem')
    timestamp = dados.get('timestamp')
    evento = EventoVisao.objects.create(
        centro=centro,
        mensagem=str(dados.get('mensagem') or ''),
        contagem=int(contagem) if isinstance(contagem, (int, float)) else None,
        timestamp=int(timestamp) if isinstance(timestamp, (int, float)) else None,
        raw=raw,
    )

    if dados.get('video_url') and evento.contagem is not None and evento.timestamp is not None:
        registrar_video(codigo, {**dados, 'url': dados['video_url'], 'peca_id': _extrair_peca_id(evento.mensagem)}, raw)

    # O status costuma chegar depois do data: completa o peca_id da leitura.
    peca_id = _extrair_peca_id(evento.mensagem)
    if peca_id is not None and evento.contagem is not None and evento.timestamp is not None:
        leitura = _leitura_do_evento(centro, evento.timestamp, evento.contagem)
        if leitura and leitura.peca_id is None:
            leitura.peca_id = peca_id
            leitura.save(update_fields=['peca_id'])
    return 'evento', evento, True


def url_video_valida(url):
    return isinstance(url, str) and url.startswith(('https://', 's3://')) and len(url) <= 2000


def registrar_video(codigo, dados, raw, topico=''):
    url = dados.get('url') or dados.get('video_url')
    if not url_video_valida(url):
        return _bruta(topico or f'vc/cemag/{codigo}/video', raw, 'vídeo sem url https:// ou s3:// válida')

    centro, _ = CentroVisao.objects.get_or_create(codigo=codigo)
    contagem = dados.get('contagem')
    timestamp = dados.get('timestamp')
    peca_id = dados.get('peca_id')
    contagem = int(contagem) if isinstance(contagem, (int, float)) else None
    timestamp = int(timestamp) if isinstance(timestamp, (int, float)) else None

    leitura = (
        _leitura_do_evento(centro, timestamp, contagem)
        if contagem is not None and timestamp is not None else None
    )
    video, criado = VideoVisao.objects.get_or_create(
        centro=centro, url=url,
        defaults={
            'leitura': leitura, 'contagem': contagem, 'timestamp': timestamp,
            'peca_id': int(peca_id) if isinstance(peca_id, (int, float)) else None, 'raw': raw,
        },
    )
    return 'video', video, criado


def _ligar_videos(leitura, video_url_inline):
    """Liga à leitura recém-criada o vídeo que veio junto ou que chegou antes dela."""
    if url_video_valida(video_url_inline):
        VideoVisao.objects.get_or_create(
            centro=leitura.centro, url=video_url_inline,
            defaults={'leitura': leitura, 'contagem': leitura.contagem, 'timestamp': leitura.timestamp},
        )
    (
        VideoVisao.objects
        .filter(centro=leitura.centro, leitura__isnull=True, contagem=leitura.contagem,
                timestamp__gte=leitura.timestamp - JANELA_CASAMENTO_STATUS,
                timestamp__lte=leitura.timestamp + JANELA_CASAMENTO_STATUS)
        .update(leitura=leitura)
    )


def _extrair_peca_id(mensagem):
    casamento = PECA_ID_RE.search(mensagem or '')
    return int(casamento.group(1)) if casamento else None


def _leitura_do_evento(centro, timestamp, contagem):
    leituras = LeituraContagem.objects.filter(centro=centro, contagem=contagem)
    exata = leituras.filter(timestamp=timestamp).first()
    if exata:
        return exata
    return (
        leituras
        .filter(timestamp__gte=timestamp - JANELA_CASAMENTO_STATUS, timestamp__lte=timestamp + JANELA_CASAMENTO_STATUS)
        .order_by('-timestamp')
        .first()
    )


def _peca_id_do_status(centro, timestamp, contagem):
    """Se o status da mesma peça chegou antes do data, já traz o peca_id."""
    eventos = EventoVisao.objects.filter(centro=centro, contagem=contagem)
    evento = eventos.filter(timestamp=timestamp).first() or (
        eventos
        .filter(timestamp__gte=timestamp - JANELA_CASAMENTO_STATUS, timestamp__lte=timestamp + JANELA_CASAMENTO_STATUS)
        .order_by('-timestamp')
        .first()
    )
    return _extrair_peca_id(evento.mensagem) if evento else None


def contagens_por_maquina(setor_nome):
    """Resumo para a tela de status: por máquina vinculada a um centro da visão."""
    centros = (
        CentroVisao.objects
        .filter(ativo=True, maquina__setor__nome=setor_nome)
        .select_related('maquina')
    )
    resultado = []
    for centro in centros:
        ordem_atual = (
            Ordem.objects
            .filter(maquina=centro.maquina, status_atual='iniciada')
            .order_by('-ultima_atualizacao')
            .first()
        )
        ultima = centro.leituras.order_by('-timestamp', '-id').first()
        pecas_na_ordem = (
            _totais(LeituraContagem.objects.filter(ordem=ordem_atual))['pecas'] if ordem_atual else None
        )
        hoje = _totais(centro.leituras.filter(momento__gte=_inicio_do_dia_local()))
        resultado.append({
            'maquina_id': centro.maquina_id,
            'maquina': str(centro.maquina.nome),
            'centro': centro.codigo,
            'ordem_id': ordem_atual.id if ordem_atual else None,
            'ordem': ordem_atual.ordem if ordem_atual else None,
            'pecas_na_ordem': pecas_na_ordem,
            'pecas_hoje': hoje['pecas'],
            'pecas_perdidas_hoje': hoje['pecas_perdidas'],
            'pulos_hoje': hoje['pulos'],
            'reinicios_hoje': hoje['reinicios'],
            'ultima_contagem': ultima.contagem if ultima else None,
            'ultima_leitura_em': ultima.momento.isoformat() if ultima else None,
        })
    return resultado


def resumo_ordem(ordem):
    """Peças contadas pela visão numa ordem (usado para conferência na finalização)."""
    leituras = LeituraContagem.objects.filter(ordem=ordem)
    totais = _totais(leituras)
    return {
        'ordem_id': ordem.id,
        'pecas': totais['pecas'],
        'pecas_perdidas': totais['pecas_perdidas'],
        'pulos': totais['pulos'],
        'reinicios': totais['reinicios'],
        'leituras': totais['leituras'],
        'ultima_leitura_em': leituras.aggregate(ultima=Max('momento'))['ultima'],
    }


def conferencia_ordem(ordem):
    """Compara as peças da visão com o que o operador apontou na ordem.

    Operador = soma de qtd_boa + qtd_morta de todos os apontamentos da ordem
    (finalização e finalizações parciais). A câmera conta toda peça que passa,
    boa ou morta, então a comparação é com o total apontado.
    """
    from apontamento_usinagem.models import PecasOrdem

    visao = resumo_ordem(ordem)
    apontado = PecasOrdem.objects.filter(ordem=ordem).aggregate(
        boas=Sum('qtd_boa'), mortas=Sum('qtd_morta'), planejada=Max('qtd_planejada'),
    )
    boas = int(apontado['boas'] or 0)
    mortas = int(apontado['mortas'] or 0)
    tem_visao = CentroVisao.objects.filter(maquina_id=ordem.maquina_id, ativo=True).exists()
    finalizada = ordem.status_atual == 'finalizada'
    diferenca = (boas + mortas) - visao['pecas'] if finalizada else None

    if not tem_visao:
        situacao = 'sem_visao'
    elif not finalizada:
        situacao = 'em_andamento'
    elif abs(diferenca) <= settings.VISAO_TOLERANCIA_DIVERGENCIA:
        situacao = 'ok'
    else:
        situacao = 'divergente'

    return {
        **visao,
        'ordem': ordem.ordem,
        'maquina': ordem.maquina.nome if ordem.maquina else None,
        'status_ordem': ordem.status_atual,
        'tem_visao': tem_visao,
        'planejada': int(apontado['planejada'] or 0),
        'apontado_boas': boas,
        'apontado_mortas': mortas,
        'apontado_total': boas + mortas,
        'diferenca': diferenca,
        'situacao': situacao,
        'conferencia': dados_conferencia(ConferenciaOrdem.objects.filter(ordem=ordem).select_related('conferido_por').first()),
        'videos': VideoVisao.objects.filter(leitura__ordem=ordem).count(),
        'video_demo': settings.VISAO_VIDEO_DEMO,
    }


def conferencia_ordens_finalizadas(setor_nome, dias=7):
    """Ordens finalizadas nos últimos `dias` em máquinas com câmera, para o PCP."""
    desde = timezone.now() - timedelta(days=dias)
    finalizadas = (
        OrdemProcesso.objects
        .filter(status='finalizada', data_inicio__gte=desde,
                ordem__maquina__centros_visao__ativo=True,
                ordem__maquina__setor__nome=setor_nome)
        .values('ordem_id')
        .annotate(finalizada_em=Max('data_inicio'))
        .order_by('-finalizada_em')
    )
    finalizada_em = {linha['ordem_id']: linha['finalizada_em'] for linha in finalizadas}
    ordens = Ordem.objects.filter(id__in=finalizada_em).select_related('maquina', 'operador_final')

    resultado = []
    for ordem in ordens:
        conf = conferencia_ordem(ordem)
        conf['finalizada_em'] = finalizada_em[ordem.id].isoformat()
        conf['operador'] = ordem.operador_final.nome if ordem.operador_final else None
        conf['ultima_leitura_em'] = conf['ultima_leitura_em'].isoformat() if conf['ultima_leitura_em'] else None
        resultado.append(conf)
    # Divergentes primeiro, depois as mais recentes
    resultado.sort(key=lambda c: c['finalizada_em'], reverse=True)
    # Pendentes de conferência (divergentes ainda não conferidas) no topo
    resultado.sort(key=lambda c: not (c['situacao'] == 'divergente' and c['conferencia'] is None))
    return resultado


# Intervalo entre peças acima do qual a linha do tempo marca "parada".
INTERVALO_SUSPEITO = 15 * 60  # segundos


def linha_do_tempo_ordem(ordem):
    """Peças da OP em ordem cronológica, com os pontos que merecem conferência."""
    leituras = (
        LeituraContagem.objects.filter(ordem=ordem)
        .select_related('centro')
        .prefetch_related('videos')
        .order_by('timestamp', 'id')
    )
    itens = []
    anterior_ts = None
    for leitura in leituras:
        intervalo = leitura.timestamp - anterior_ts if anterior_ts is not None else None
        anterior_ts = leitura.timestamp
        alertas = []
        if leitura.tipo_sequencia == 'pulo':
            alertas.append(f'{leitura.pecas_perdidas} peça(s) sem mensagem própria (pulo)')
        elif leitura.tipo_sequencia == 'reinicio':
            alertas.append('contagem reiniciada no centro')
        elif leitura.tipo_sequencia == 'fora_de_ordem':
            alertas.append('mensagem chegou fora de ordem')
        if intervalo is not None and intervalo > INTERVALO_SUSPEITO:
            alertas.append(f'{intervalo // 60} min sem peça antes desta')
        videos = [{'id': v.id, 'url': f'/visao/videos/{v.id}/', 'demo': False} for v in leitura.videos.all()]
        if not videos and settings.VISAO_VIDEO_DEMO and settings.VISAO_VIDEO_DEMO_URLS:
            demos = settings.VISAO_VIDEO_DEMO_URLS
            videos = [{'id': None, 'url': demos[leitura.contagem % len(demos)], 'demo': True}]
        itens.append({
            'id': leitura.id,
            'momento': leitura.momento.isoformat(),
            'centro': leitura.centro.codigo,
            'contagem': leitura.contagem,
            'tipo': leitura.tipo_sequencia,
            'pecas': leitura.pecas,
            'peca_id': leitura.peca_id,
            'intervalo_s': intervalo,
            'alertas': alertas,
            'videos': videos,
        })
    return itens


def dados_conferencia(conferencia):
    if conferencia is None:
        return None
    return {
        'resultado': conferencia.resultado,
        'resultado_texto': conferencia.get_resultado_display(),
        'observacao': conferencia.observacao,
        'pecas_camera': conferencia.pecas_camera,
        'pecas_apontadas': conferencia.pecas_apontadas,
        'conferido_por': conferencia.conferido_por.get_full_name() or conferencia.conferido_por.username
        if conferencia.conferido_por else None,
        'conferido_em': conferencia.conferido_em.isoformat(),
    }


def registrar_conferencia(ordem, usuario, resultado, observacao=''):
    validos = dict(ConferenciaOrdem.RESULTADO_CHOICES)
    if resultado not in validos:
        raise ValueError('Resultado inválido.')
    if resultado == 'outro' and not observacao.strip():
        raise ValueError('Descreva o que aconteceu na observação.')
    conf = conferencia_ordem(ordem)
    conferencia, _ = ConferenciaOrdem.objects.update_or_create(
        ordem=ordem,
        defaults={
            'resultado': resultado,
            'observacao': observacao.strip(),
            'pecas_camera': conf['pecas'],
            'pecas_apontadas': conf['apontado_total'],
            'conferido_por': usuario,
        },
    )
    return conferencia


def link_assistir_video(video):
    """URL para o navegador tocar o vídeo: s3:// e links de S3 viram link assinado."""
    from urllib.parse import urlparse

    url = video.url
    alvo = None
    if url.startswith('s3://'):
        partes = urlparse(url)
        alvo = (partes.netloc, partes.path.lstrip('/'))
    else:
        partes = urlparse(url)
        host = partes.hostname or ''
        if '.s3.' in host or host.endswith('.s3.amazonaws.com'):
            if 'X-Amz-Signature' in (partes.query or ''):
                return url  # já veio assinado pela visão
            alvo = (host.split('.s3')[0], partes.path.lstrip('/'))
    if not alvo:
        return url

    import boto3
    cliente = boto3.client(
        's3',
        aws_access_key_id=settings.VISAO_VIDEO_AWS_ACCESS_KEY_ID,
        aws_secret_access_key=settings.VISAO_VIDEO_AWS_SECRET_ACCESS_KEY,
        region_name=settings.VISAO_VIDEO_AWS_REGION,
    )
    return cliente.generate_presigned_url(
        'get_object', Params={'Bucket': alvo[0], 'Key': alvo[1]},
        ExpiresIn=settings.VISAO_VIDEO_LINK_EXPIRA,
    )


def _totais(leituras):
    """Soma as peças de um conjunto de leituras (nunca a soma de `contagem`)."""
    dados = leituras.aggregate(
        pecas=Sum('pecas'),
        pecas_perdidas=Sum('pecas_perdidas'),
        leituras=Count('id'),
        pulos=Count('id', filter=Q(tipo_sequencia='pulo')),
        reinicios=Count('id', filter=Q(tipo_sequencia='reinicio')),
    )
    return {chave: valor or 0 for chave, valor in dados.items()}


def _inicio_do_dia_local():
    agora = timezone.localtime()
    return agora.replace(hour=0, minute=0, second=0, microsecond=0)


# ---------------------------------------------------------------- peças sem OP
# A câmera conta mesmo sem OP iniciada (operador esqueceu de iniciar). Essas
# leituras ficam com ordem vazia; a tela avisa o operador e, ao iniciar a
# próxima OP naquela máquina, pergunta se elas entram nela.

def leituras_sem_ordem(maquina, excluir_processo=None, antes_de=None):
    """Leituras sem OP na máquina desde que a última OP saiu dela.

    Nunca volta além do fim da última OP (não pega peças da OP anterior) nem
    além de VISAO_SEM_OP_JANELA_HORAS. Com OP rodando na máquina não há
    pendência: a pergunta já foi feita quando ela foi iniciada.
    """
    if maquina is None:
        return LeituraContagem.objects.none()
    processos = OrdemProcesso.objects.filter(ordem__maquina=maquina, status='iniciada')
    if excluir_processo is not None:
        processos = processos.exclude(pk=excluir_processo.pk)
    if processos.filter(data_fim__isnull=True).exists():
        return LeituraContagem.objects.none()

    inicio = timezone.now() - timedelta(hours=settings.VISAO_SEM_OP_JANELA_HORAS)
    ultimo_fim = processos.aggregate(fim=Max('data_fim'))['fim']
    if ultimo_fim and ultimo_fim > inicio:
        inicio = ultimo_fim

    leituras = LeituraContagem.objects.filter(maquina=maquina, ordem__isnull=True, momento__gt=inicio)
    if antes_de is not None:
        leituras = leituras.filter(momento__lte=antes_de)
    return leituras


def _resumo_sem_ordem(maquina, leituras):
    totais = _totais(leituras)
    datas = leituras.aggregate(desde=Min('momento'), ate=Max('momento'))
    return {
        'maquina_id': maquina.id,
        'maquina': str(maquina.nome),
        'pecas': totais['pecas'],
        'leituras': totais['leituras'],
        'desde': datas['desde'].isoformat() if datas['desde'] else None,
        'ate': datas['ate'].isoformat() if datas['ate'] else None,
    }


def pecas_sem_ordem(maquina):
    """Peças pendentes (sem OP) de uma máquina, para perguntar ao iniciar a OP."""
    return _resumo_sem_ordem(maquina, leituras_sem_ordem(maquina))


def _maquinas_com_camera(setor_nome):
    centros = (
        CentroVisao.objects
        .filter(ativo=True, maquina__setor__nome=setor_nome)
        .select_related('maquina')
        .order_by('maquina__nome')
    )
    vistas = {}
    for centro in centros:
        vistas.setdefault(centro.maquina_id, centro.maquina)
    return list(vistas.values())


def pecas_sem_ordem_setor(setor_nome):
    """Aviso da tela do operador: máquinas com peças contadas sem OP agora."""
    resultado = []
    for maquina in _maquinas_com_camera(setor_nome):
        resumo = pecas_sem_ordem(maquina)
        if resumo['pecas'] > 0:
            resultado.append(resumo)
    return resultado


def pecas_sem_ordem_hoje(setor_nome):
    """Para o PCP: tudo o que ficou sem OP hoje, inclusive o que o operador não quis incluir."""
    resultado = []
    for maquina in _maquinas_com_camera(setor_nome):
        leituras = LeituraContagem.objects.filter(
            maquina=maquina, ordem__isnull=True, momento__gte=_inicio_do_dia_local(),
        )
        resumo = _resumo_sem_ordem(maquina, leituras)
        if resumo['pecas'] > 0:
            # Quantas ainda podem ir para a próxima OP (as outras já tiveram resposta "Não")
            resumo['pendentes'] = pecas_sem_ordem(maquina)['pecas']
            resultado.append(resumo)
    return resultado


def incluir_pecas_sem_ordem(ordem, usuario=None):
    """Passa para a OP recém-iniciada as peças contadas antes do início dela."""
    processo = (
        ordem.processos.filter(status='iniciada', data_fim__isnull=True)
        .order_by('-data_inicio').first()
    )
    if processo is None or ordem.maquina_id is None:
        raise ValueError('A OP precisa estar iniciada numa máquina.')

    with transaction.atomic():
        leituras = leituras_sem_ordem(ordem.maquina, excluir_processo=processo, antes_de=processo.data_inicio)
        ids = list(leituras.select_for_update().values_list('id', flat=True))
        alvo = LeituraContagem.objects.filter(id__in=ids)
        totais = _totais(alvo)
        alvo.update(ordem=ordem)

    logger.info(
        'visao: %s peça(s) sem OP incluída(s) na OP %s (%s) por %s',
        totais['pecas'], ordem.ordem, ordem.maquina, usuario or '-',
    )
    return {'pecas': totais['pecas'], 'leituras': totais['leituras'], 'ordem': ordem.ordem}


# ------------------------------------------------------- detalhe da máquina
def detalhe_maquina(maquina, ultimas=15):
    """Tudo o que a câmera está contando numa máquina, para o painel de status."""
    from apontamento_usinagem.models import PecasOrdem
    from core.models import MaquinaParada

    agora = timezone.now()
    centro = CentroVisao.objects.filter(maquina=maquina, ativo=True).first()
    parada = (
        MaquinaParada.objects.filter(maquina=maquina, data_fim__isnull=True)
        .select_related('motivo').order_by('-data_inicio').first()
    )
    ordem = (
        Ordem.objects.filter(maquina=maquina, status_atual='iniciada')
        .order_by('-ultima_atualizacao').first()
    )

    dados_ordem = None
    if ordem:
        processos = list(ordem.processos.filter(status='iniciada').order_by('data_inicio'))
        segundos = sum(((p.data_fim or agora) - p.data_inicio).total_seconds() for p in processos)
        pecas_ordem = PecasOrdem.objects.filter(ordem=ordem).select_related('peca').order_by('id')
        primeira = pecas_ordem.first()
        apontado = pecas_ordem.aggregate(boas=Sum('qtd_boa'), mortas=Sum('qtd_morta'), planejada=Max('qtd_planejada'))
        visao = resumo_ordem(ordem)
        # Ritmo: conta desde a primeira peça da OP (pode ser anterior ao início,
        # quando o operador incluiu peças contadas sem OP)
        primeira_leitura = LeituraContagem.objects.filter(ordem=ordem).aggregate(m=Min('momento'))['m']
        extra = (processos[0].data_inicio - primeira_leitura).total_seconds() if processos and primeira_leitura else 0
        horas = (segundos + max(extra, 0)) / 3600
        dados_ordem = {
            'id': ordem.id,
            'ordem': ordem.ordem,
            'peca': f'{primeira.peca.codigo} - {primeira.peca.descricao}' if primeira else '',
            'planejada': int(apontado['planejada'] or 0),
            'apontado_boas': int(apontado['boas'] or 0),
            'apontado_mortas': int(apontado['mortas'] or 0),
            'iniciada_em': processos[0].data_inicio.isoformat() if processos else None,
            'rodando_desde': processos[-1].data_inicio.isoformat() if processos else None,
            'segundos_produzindo': int(segundos),
            'interrupcoes': max(len(processos) - 1, 0),
            'pecas_camera': visao['pecas'],
            'pecas_perdidas': visao['pecas_perdidas'],
            'pulos': visao['pulos'],
            'reinicios': visao['reinicios'],
            'pecas_por_hora': round(visao['pecas'] / horas, 1) if horas >= 0.05 and visao['pecas'] else None,
            'minutos_por_peca': round(horas * 60 / visao['pecas'], 1) if visao['pecas'] else None,
        }

    resultado = {
        'maquina_id': maquina.id,
        'maquina': str(maquina.nome),
        'tem_camera': centro is not None,
        'centro': centro.codigo if centro else None,
        'parada': {
            'motivo': parada.motivo.nome if parada and parada.motivo else 'Sem motivo',
            'desde': parada.data_inicio.isoformat(),
        } if parada else None,
        'ordem': dados_ordem,
        'hoje': None,
        'ultima_leitura_em': None,
        'minutos_sem_peca': None,
        'sem_op': None,
        'ultimas_leituras': [],
    }
    if centro is None:
        return resultado

    leituras = LeituraContagem.objects.filter(centro=centro)
    ultima = leituras.order_by('-timestamp', '-id').first()
    resultado['hoje'] = _totais(leituras.filter(momento__gte=_inicio_do_dia_local()))
    if ultima:
        resultado['ultima_leitura_em'] = ultima.momento.isoformat()
        resultado['minutos_sem_peca'] = int((agora - ultima.momento).total_seconds() // 60)
    resultado['sem_op'] = pecas_sem_ordem(maquina)
    resultado['ultimas_leituras'] = [
        {
            'contagem': leitura.contagem,
            'momento': leitura.momento.isoformat(),
            'tipo': leitura.tipo_sequencia,
            'pecas': leitura.pecas,
            'peca_id': leitura.peca_id,
            'ordem': leitura.ordem.ordem if leitura.ordem else None,
        }
        for leitura in leituras.select_related('ordem').order_by('-timestamp', '-id')[:ultimas]
    ]
    return resultado
