from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.http import JsonResponse, Http404
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.views.decorators.http import require_GET
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Prefetch, Count, Q
from django.views.decorators.csrf import csrf_exempt

from .forms import UploadCSVForm
from .models import Pecas, Setor, Maquina, Operador, Mp, MotivoExclusao, MotivoInterrupcao, MotivoMaquinaParada, Conjuntos, Carretas, ItensExplodidos, CarretasExplodidas, EspessuraChapa, DestinatarioNotificacao
from core.models import PropriedadesOrdem
from core.respostas import requisicao_fetch, resposta_erro, resposta_ok
from . import views

import csv
import re
from urllib.parse import urlencode
import json
from decimal import Decimal, InvalidOperation

def crud(request):

    return render(request, "crud/crud.html")

TIPOS_NOTIFICACAO_VALIDOS = {choice[0] for choice in DestinatarioNotificacao.TIPO_CHOICES}

@login_required
def configuracoes(request):
    return render(request, 'configuracoes/configuracoes.html', {
        'tipos_notificacao': DestinatarioNotificacao.TIPO_CHOICES,
    })

@login_required
@require_GET
def api_destinatarios_notificacao(request):
    """Lista destinatários. ?tipo= filtra por tipo de notificação (vazio = todos)."""
    tipo = request.GET.get('tipo', '')
    if tipo and tipo not in TIPOS_NOTIFICACAO_VALIDOS:
        return resposta_erro('Tipo de notificação inválido.')

    rotulos = dict(DestinatarioNotificacao.TIPO_CHOICES)
    destinatarios = DestinatarioNotificacao.objects.order_by('nome')
    if tipo:
        destinatarios = destinatarios.filter(tipo_notificacao=tipo)

    return JsonResponse({
        'destinatarios': [
            {
                'id': d.id,
                'nome': d.nome,
                'telefone': d.telefone,
                'ativo': d.ativo,
                'tipo_notificacao': d.tipo_notificacao,
                'tipo_rotulo': rotulos.get(d.tipo_notificacao, d.tipo_notificacao),
            }
            for d in destinatarios
        ],
        'tipos': [{'valor': valor, 'rotulo': rotulo} for valor, rotulo in DestinatarioNotificacao.TIPO_CHOICES],
    })


def _ler_json(request):
    try:
        return json.loads(request.body or '{}'), None
    except json.JSONDecodeError:
        return None, resposta_erro('Dados inválidos.')


def _validar_destinatario(dados, destinatario=None):
    """Devolve (valores, erros) para criar/editar um destinatário de notificação."""
    atual = destinatario or DestinatarioNotificacao()
    nome = str(dados.get('nome', atual.nome) or '').strip()
    telefone = re.sub(r'\D', '', str(dados.get('telefone', atual.telefone) or ''))
    tipo = str(dados.get('tipo_notificacao', atual.tipo_notificacao if destinatario else '') or '')
    erros = {}
    if not nome:
        erros['nome'] = 'Informe o nome.'
    elif len(nome) > 100:
        erros['nome'] = 'Use no máximo 100 caracteres.'
    if not telefone:
        erros['telefone'] = 'Informe o telefone.'
    elif not 10 <= len(telefone) <= 15:
        erros['telefone'] = 'Use DDI + DDD + número, com 10 a 15 dígitos (ex.: 5585999012483).'
    if tipo not in TIPOS_NOTIFICACAO_VALIDOS:
        erros['tipo_notificacao'] = 'Selecione o tipo de notificação.'
    if not erros:
        repetido = DestinatarioNotificacao.objects.filter(telefone=telefone, tipo_notificacao=tipo)
        if destinatario is not None:
            repetido = repetido.exclude(pk=destinatario.pk)
        if repetido.exists():
            erros['telefone'] = 'Este telefone já recebe esta notificação.'
    ativo = dados.get('ativo', atual.ativo if destinatario else True)
    return {'nome': nome, 'telefone': telefone, 'tipo_notificacao': tipo, 'ativo': bool(ativo)}, erros


@login_required
def add_destinatario_notificacao(request):
    if request.method != 'POST':
        return resposta_erro('Método não permitido.', status=405)
    dados, erro = _ler_json(request)
    if erro:
        return erro
    valores, erros = _validar_destinatario(dados)
    if erros:
        return resposta_erro('Corrija os campos destacados.', erros=erros)
    destinatario = DestinatarioNotificacao.objects.create(**valores)
    return resposta_ok(f'Destinatário {destinatario.nome} cadastrado.', status=201, id=destinatario.id)


@login_required
def edit_destinatario_notificacao(request, pk):
    if request.method != 'PUT':
        return resposta_erro('Método não permitido.', status=405)
    destinatario = get_object_or_404(DestinatarioNotificacao, pk=pk)
    dados, erro = _ler_json(request)
    if erro:
        return erro
    so_status = set(dados) == {'ativo'}
    valores, erros = _validar_destinatario(dados, destinatario)
    if erros:
        return resposta_erro('Corrija os campos destacados.', erros=erros)
    for campo, valor in valores.items():
        setattr(destinatario, campo, valor)
    destinatario.save()
    if so_status:
        situacao = 'ativado' if destinatario.ativo else 'desativado'
        return resposta_ok(f'Destinatário {destinatario.nome} {situacao}.', ativo=destinatario.ativo)
    return resposta_ok(f'Destinatário {destinatario.nome} atualizado.')


@login_required
def delete_destinatario_notificacao(request, pk):
    if request.method != 'DELETE':
        return resposta_erro('Método não permitido.', status=405)
    destinatario = get_object_or_404(DestinatarioNotificacao, pk=pk)
    nome = destinatario.nome
    destinatario.delete()
    return resposta_ok(f'Destinatário {nome} excluído.')


@require_GET
def buscar_maquinas(request):

    setor = request.GET.get('setor','')

    # Busca máquinas relacionadas a esse setor
    setor_obj = get_object_or_404(Setor, nome=setor)

    maquina_object = Maquina.objects.filter(setor=setor_obj, tipo='maquina')

    maquinas = [{'id':maquina.id, 'nome': maquina.nome} for maquina in maquina_object]

    return JsonResponse({'maquinas': maquinas})

@require_GET
def buscar_processos(request):
    setor = request.GET.get('setor', '')

    # Busca máquinas relacionadas a esse setor
    setor_obj = get_object_or_404(Setor, nome=setor)

    processo_object = Maquina.objects.filter(setor=setor_obj, tipo='processo')

    processos = [{'id': processo.id, 'nome': processo.nome} for processo in processo_object]

    return JsonResponse({'processos': processos})

@login_required
def operadores(request):
    return render(request, 'operadores/operadores.html')

@login_required
def api_operadores(request):
    operadores = (
        Operador.objects
        .select_related('setor')
        .values('id', 'matricula', 'nome', 'setor__nome', 'status', 'setor')
    )

    operadores_data = [
        {
            'id': operador['id'],
            'matricula': operador['matricula'],
            'nome': operador['nome'],
            'setor': operador['setor__nome'],
            'setor_id': operador['setor'],
            'status': operador['status']
        } for operador in operadores
    ]

    return JsonResponse({'operadores': operadores_data})


def _salvar_operador(request, operador=None):
    """Cria (operador=None) ou atualiza um operador a partir do JSON da tela."""
    try:
        dados = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return resposta_erro('Dados inválidos.')

    matricula = str(dados.get('matricula') or '').strip()
    nome = str(dados.get('nome') or '').strip()
    setor_id = str(dados.get('setor') or '').strip()

    erros = {}
    if not matricula:
        erros['matricula'] = 'Informe a matrícula.'
    elif len(matricula) > 10:
        erros['matricula'] = 'Use no máximo 10 caracteres.'
    if not nome:
        erros['nome'] = 'Informe o nome.'
    elif len(nome) > 20:
        erros['nome'] = 'Use no máximo 20 caracteres.'
    setor = Setor.objects.filter(id=setor_id).first() if setor_id.isdigit() else None
    if not setor:
        erros['setor'] = 'Selecione o setor.'
    if erros:
        return resposta_erro('Corrija os campos destacados.', erros=erros)

    criando = operador is None
    if criando:
        operador = Operador(matricula=matricula, nome=nome, setor=setor)
    else:
        operador.matricula, operador.nome, operador.setor = matricula, nome, setor
    try:
        with transaction.atomic():
            operador.save()
    except IntegrityError:
        return resposta_erro(
            'Corrija os campos destacados.',
            erros={'matricula': 'Esta matrícula já está cadastrada neste setor.'},
        )

    if criando:
        return resposta_ok(f'Operador {operador.nome} cadastrado.', status=201, id=operador.id)
    return resposta_ok(f'Operador {operador.nome} atualizado.', id=operador.id)


@login_required
def add_operador(request):
    if request.method != 'POST':
        return resposta_erro('Método não permitido.', status=405)
    return _salvar_operador(request)


@login_required
def edit_operador(request, pk):
    operador = Operador.objects.filter(pk=pk).first()
    if not operador:
        return resposta_erro('Operador não encontrado.', status=404)

    if request.method == 'PUT':
        return _salvar_operador(request, operador)

    if request.method == 'PATCH':
        if operador.status != 'inativo':
            operador.status = 'inativo'
            operador.save(update_fields=['status'])
        return resposta_ok(f'Operador {operador.nome} desativado.')

    return resposta_erro('Método não permitido.', status=405)

def api_setores(request):
    setores = Setor.objects.all().values()

    setores_data = [{'id': setor['id'], 'nome': setor['nome']} for setor in setores]

    return JsonResponse({'setores': setores_data})

@login_required
def maquinas(request):
    return render(request, 'maquinas/maquinas.html')

@csrf_exempt
@login_required
def api_maquinas(request):
    if request.method == 'GET':
        page_number = int(request.GET.get('page', 1))
        page_size = int(request.GET.get('page_size', 20))
        search = (request.GET.get('search') or '').strip()
        setor_param = request.GET.get('setor', '').strip()
        tipo_param = request.GET.get('tipo', '').strip()
        ativo_param = request.GET.get('ativo', 'true').lower()

        queryset = Maquina.objects.select_related('setor').order_by('nome')

        if ativo_param == 'false':
            queryset = queryset.filter(ativo=False)
        elif ativo_param != 'all':
            queryset = queryset.filter(ativo=True)

        if search:
            queryset = queryset.filter(Q(nome__icontains=search))
        if setor_param:
            queryset = queryset.filter(setor_id=setor_param)
        if tipo_param:
            queryset = queryset.filter(tipo=tipo_param)

        paginator = Paginator(queryset, page_size)
        page_obj = paginator.get_page(page_number)

        results = [
            {
                'id': m.id,
                'nome': m.nome,
                'setor_id': m.setor_id,
                'setor_nome': m.setor.nome,
                'tipo': m.tipo,
                'ativo': m.ativo,
            }
            for m in page_obj.object_list
        ]

        setores = [{'id': s.id, 'nome': s.nome} for s in Setor.objects.all().order_by('nome')]

        return JsonResponse({
            'results': results,
            'page': page_obj.number,
            'page_size': page_obj.paginator.per_page,
            'total_pages': paginator.num_pages,
            'total_items': paginator.count,
            'has_next': page_obj.has_next(),
            'has_previous': page_obj.has_previous(),
            'meta': {'setores': setores},
        })

    try:
        data = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return resposta_erro('Dados inválidos.')

    if request.method in ('POST', 'PATCH'):
        maquina = None
        if request.method == 'PATCH':
            if not data.get('id'):
                return resposta_erro('Máquina não informada.')
            maquina = get_object_or_404(Maquina, id=data.get('id'))

        nome = (data.get('nome') or '').strip()
        setor_id = data.get('setor_id')
        tipo = (data.get('tipo') or '').strip()

        erros = {}
        if not nome:
            erros['nome'] = 'Informe o nome.'
        elif len(nome) > 100:
            erros['nome'] = 'Use no máximo 100 caracteres.'
        setor = Setor.objects.filter(id=setor_id).first() if str(setor_id or '').isdigit() else None
        if not setor:
            erros['setor_id'] = 'Selecione o setor.'
        if tipo not in ('maquina', 'processo'):
            erros['tipo'] = 'Selecione o tipo.'
        if erros:
            return resposta_erro('Corrija os campos destacados.', erros=erros)

        criando = maquina is None
        if criando:
            maquina = Maquina(nome=nome, setor=setor, tipo=tipo)
        else:
            maquina.nome, maquina.setor, maquina.tipo = nome, setor, tipo
        try:
            with transaction.atomic():
                maquina.save()
        except IntegrityError:
            return resposta_erro(
                'Corrija os campos destacados.',
                erros={'nome': 'Já existe uma máquina com este nome, setor e tipo.'},
            )

        if criando:
            return resposta_ok(f'Máquina {maquina.nome} criada.', status=201, id=maquina.id)
        return resposta_ok(f'Máquina {maquina.nome} atualizada.', id=maquina.id)

    if request.method == 'PUT':
        if not data.get('id'):
            return resposta_erro('Máquina não informada.')
        maquina = get_object_or_404(Maquina, id=data.get('id'))
        maquina.ativo = not maquina.ativo
        maquina.save(update_fields=['ativo'])
        situacao = 'ativada' if maquina.ativo else 'desativada'
        return resposta_ok(f'Máquina {maquina.nome} {situacao}.', ativo=maquina.ativo)

    return resposta_erro('Método não permitido.', status=405)

@login_required
def cadastro_pecas(request):
    setor_estamparia = Setor.objects.filter(nome__iexact='estamparia').first()
    return render(
        request,
        'cadastro_pecas.html',
        {'default_setor_id': setor_estamparia.id if setor_estamparia else ''}
    )

@csrf_exempt
@login_required
def cadastro_pecas_api(request):
    
    """
    GET: lista pecas paginadas (com filtro opcional por setor).
    POST: cria nova peca.
    PATCH: atualiza peca.
    DELETE: remove peca.
    """

    def parse_float(value, field):
        if value in (None, ''):
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            raise ValueError(f'{field} invalido.')

    def parse_fk(model, value, field):
        if value in (None, ''):
            return None
        try:
            return model.objects.get(pk=int(value))
        except (TypeError, ValueError, model.DoesNotExist):
            raise ValueError(f'{field} invalido.')

    def parse_setores(value):
        if value in (None, ''):
            return []
        if isinstance(value, list):
            ids = value
        elif isinstance(value, str):
            ids = [item for item in value.split(',') if item]
        else:
            raise ValueError('setores invalidos.')
        try:
            ids = [int(item) for item in ids]
        except (TypeError, ValueError):
            raise ValueError('setores invalidos.')
        if not ids:
            return []
        setores = list(Setor.objects.filter(id__in=ids))
        if len(setores) != len(set(ids)):
            raise ValueError('setores invalidos.')
        return setores

    if request.method == 'GET':
        page_number = request.GET.get('page', 1)
        page_size = request.GET.get('page_size', 10)

        try:
            page_number = int(page_number)
            page_size = int(page_size)
        except ValueError:
            return JsonResponse({'error': 'Parametros de paginacao invalidos.'}, status=400)

        queryset = (
            Pecas.objects
            .select_related('conjunto', 'processo_1')
            .prefetch_related('setor')
            .order_by('codigo')
        )

        ativo_param = request.GET.get('ativo', 'true').lower()
        if ativo_param == 'false':
            queryset = queryset.filter(ativo=False)
        elif ativo_param == 'all':
            pass  # sem filtro
        else:
            queryset = queryset.filter(ativo=True)

        search_param = request.GET.get('search')
        setor_param = request.GET.get('setor')
        
        if search_param:
            queryset = queryset.filter(
                Q(codigo__icontains=search_param) |
                Q(descricao__icontains=search_param) |
                Q(apelido__icontains=search_param)
            )
        
        if setor_param:
            try:
                setores_filtro = parse_setores(setor_param)
            except ValueError as exc:
                return JsonResponse({'error': str(exc)}, status=400)
            if setores_filtro:
                queryset = queryset.filter(setor__in=setores_filtro).distinct()

        paginator = Paginator(queryset, page_size)
        page_obj = paginator.get_page(page_number)

        pecas = []
        for peca in page_obj.object_list:
            conjunto_display = None
            if peca.conjunto:
                conjunto_display = f"{peca.conjunto.codigo} - {peca.conjunto.descricao}" if peca.conjunto.descricao else peca.conjunto.codigo

            pecas.append({
                'id': peca.id,
                'codigo': peca.codigo,
                'descricao': peca.descricao,
                'materia_prima': peca.materia_prima,
                'comprimento': peca.comprimento,
                'apelido': peca.apelido,
                'conjunto_id': peca.conjunto_id,
                'conjunto_display': conjunto_display,
                'processo_1_id': peca.processo_1_id,
                'processo_1_nome': peca.processo_1.nome if peca.processo_1 else None,
                # usa o prefetch_related('setor') em vez de 2 consultas por peça
                'setor_ids': [setor.id for setor in peca.setor.all()],
                'setor_nomes': [setor.nome for setor in peca.setor.all()],
                'ativo': peca.ativo,
            })

        # ?sem_meta=1: a tela já tem as opções dos selects (evita reenviar 300+ conjuntos a cada página)
        if request.GET.get('sem_meta') == '1':
            return JsonResponse({
                'results': pecas,
                'page': page_obj.number,
                'page_size': page_obj.paginator.per_page,
                'total_pages': paginator.num_pages,
                'total_items': paginator.count,
                'has_next': page_obj.has_next(),
                'has_previous': page_obj.has_previous(),
            })

        conjuntos = [
            {
                'id': conjunto.id,
                'label': f"{conjunto.codigo} - {conjunto.descricao}" if conjunto.descricao else conjunto.codigo
            }
            for conjunto in Conjuntos.objects.all().order_by('codigo')
        ]
        maquinas = [
            {'id': maquina.id, 'label': maquina.nome}
            for maquina in Maquina.objects.all().order_by('nome')
        ]
        setores = [
            {'id': setor.id, 'label': setor.nome}
            for setor in Setor.objects.all().order_by('nome')
        ]

        return JsonResponse({
            'results': pecas,
            'page': page_obj.number,
            'page_size': page_obj.paginator.per_page,
            'total_pages': paginator.num_pages,
            'total_items': paginator.count,
            'has_next': page_obj.has_next(),
            'has_previous': page_obj.has_previous(),
            'meta': {
                'conjuntos': conjuntos,
                'maquinas': maquinas,
                'setores': setores,
            }
        })

    # Respostas de escrita: formato padrão (ok/mensagem/erros) + 'error', que as
    # telas de planejamento (estamparia/usinagem) ainda leem ao criar peça.
    def erro(mensagem, status=400, erros=None):
        return resposta_erro(mensagem, status=status, erros=erros, error=mensagem)

    if request.method in ('POST', 'PATCH', 'PUT', 'DELETE'):
        try:
            data = json.loads(request.body or '{}')
        except json.JSONDecodeError:
            return erro('Dados inválidos.')

    if request.method in ('POST', 'PATCH'):
        peca = None
        if request.method == 'PATCH':
            if not data.get('id'):
                return erro('Peça não informada.')
            peca = get_object_or_404(Pecas, id=data.get('id'))

        codigo = str(data.get('codigo') or '').strip()
        erros = {}
        if not codigo:
            erros['codigo'] = 'Informe o código.'
        elif len(codigo) > 255:
            erros['codigo'] = 'Use no máximo 255 caracteres.'
        for campo, limite in (('descricao', 255), ('materia_prima', 100), ('apelido', 255)):
            if len(str(data.get(campo) or '').strip()) > limite:
                erros[campo] = f'Use no máximo {limite} caracteres.'

        conjunto = processo_1 = comprimento = None
        setores = []
        try:
            conjunto = parse_fk(Conjuntos, data.get('conjunto_id'), 'conjunto')
        except ValueError:
            erros['conjunto_id'] = 'Conjunto inválido.'
        try:
            processo_1 = parse_fk(Maquina, data.get('processo_1_id'), 'processo_1')
        except ValueError:
            erros['processo_1_id'] = 'Processo inválido.'
        try:
            comprimento = parse_float(data.get('comprimento'), 'comprimento')
        except ValueError:
            erros['comprimento'] = 'Comprimento inválido.'
        try:
            setores = parse_setores(data.get('setor_ids'))
        except ValueError:
            erros['setor_ids'] = 'Setores inválidos.'
        if peca is None and not setores and 'setor_ids' not in erros:
            erros['setor_ids'] = 'Selecione ao menos um setor.'

        if erros:
            mensagem = 'Corrija os campos destacados.'
            if list(erros) == ['setor_ids'] or list(erros) == ['codigo']:
                mensagem = next(iter(erros.values()))
            return erro(mensagem, erros=erros)

        criando = peca is None
        if criando:
            peca = Pecas(codigo=codigo)
        peca.codigo = codigo
        peca.descricao = str(data.get('descricao') or '').strip() or None
        peca.materia_prima = str(data.get('materia_prima') or '').strip() or None
        peca.comprimento = comprimento
        peca.apelido = str(data.get('apelido') or '').strip() or None
        peca.conjunto = conjunto
        peca.processo_1 = processo_1

        try:
            with transaction.atomic():
                peca.save()
                if setores:
                    peca.setor.set(setores)
        except IntegrityError:
            return erro('Código já cadastrado.', erros={'codigo': 'Já existe uma peça com este código.'})

        if criando:
            return resposta_ok(f'Peça {peca.codigo} criada.', status=201, id=peca.id, success='Peça criada.')
        return resposta_ok(f'Peça {peca.codigo} atualizada.', id=peca.id, success='Peça atualizada.')

    if request.method == 'DELETE':
        if not data.get('id'):
            return erro('Peça não informada.')
        peca = get_object_or_404(Pecas, id=data.get('id'))
        codigo = peca.codigo
        peca.delete()
        return resposta_ok(f'Peça {codigo} removida.', success='Peça removida.')

    if request.method == 'PUT':
        if not data.get('id'):
            return erro('Peça não informada.')
        peca = get_object_or_404(Pecas, id=data.get('id'))
        peca.ativo = not peca.ativo
        peca.save(update_fields=['ativo'])
        situacao = 'ativada' if peca.ativo else 'desativada'
        return resposta_ok(f'Peça {peca.codigo} {situacao}.', ativo=peca.ativo, success=f'Peça {situacao}.')

    return erro('Método não permitido.', status=405)

@login_required
def cadastro_tubos(request):
    return render(request, 'cadastro_tubos.html')

@csrf_exempt
@login_required
def cadastro_tubos_api(request):
    """
    Tubos = materia-prima (Mp) do setor 'serra'.

    GET: lista tubos paginados (busca por codigo/descricao, filtro ativo).
    POST: cria novo tubo.
    PATCH: atualiza tubo.
    PUT: alterna ativo/inativo.
    DELETE: remove tubo - bloqueado se houver ordem vinculada (PropriedadesOrdem).
    """
    setor_serra = get_object_or_404(Setor, nome='serra')

    if request.method == 'GET':
        page_number = request.GET.get('page', 1)
        page_size = request.GET.get('page_size', 10)

        try:
            page_number = int(page_number)
            page_size = int(page_size)
        except ValueError:
            return resposta_erro('Parâmetros de paginação inválidos.')

        queryset = Mp.objects.filter(setor=setor_serra).order_by('codigo')

        ativo_param = request.GET.get('ativo', 'true').lower()
        if ativo_param == 'false':
            queryset = queryset.filter(ativo=False)
        elif ativo_param == 'all':
            pass  # sem filtro
        else:
            queryset = queryset.filter(ativo=True)

        search_param = request.GET.get('search')
        if search_param:
            queryset = queryset.filter(
                Q(codigo__icontains=search_param) | Q(descricao__icontains=search_param)
            )

        paginator = Paginator(queryset, page_size)
        page_obj = paginator.get_page(page_number)

        tubos = [
            {
                'id': tubo.id,
                'codigo': tubo.codigo,
                'descricao': tubo.descricao,
                'ativo': tubo.ativo,
            }
            for tubo in page_obj.object_list
        ]

        return JsonResponse({
            'results': tubos,
            'page': page_obj.number,
            'page_size': page_obj.paginator.per_page,
            'total_pages': paginator.num_pages,
            'total_items': paginator.count,
            'has_next': page_obj.has_next(),
            'has_previous': page_obj.has_previous(),
        })

    try:
        data = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return resposta_erro('Dados inválidos.')

    if request.method in ('POST', 'PATCH'):
        tubo = None
        if request.method == 'PATCH':
            if not data.get('id'):
                return resposta_erro('Tubo não informado.')
            tubo = get_object_or_404(Mp, id=data.get('id'), setor=setor_serra)

        codigo = str(data.get('codigo') or '').strip()
        descricao = str(data.get('descricao') or '').strip()
        erros = {}
        if not codigo:
            erros['codigo'] = 'Informe o código.'
        elif len(codigo) > 100:
            erros['codigo'] = 'Use no máximo 100 caracteres.'
        else:
            repetido = Mp.objects.filter(setor=setor_serra, codigo__iexact=codigo)
            if tubo is not None:
                repetido = repetido.exclude(id=tubo.id)
            if repetido.exists():
                erros['codigo'] = 'Já existe um tubo com este código.'
        if len(descricao) > 255:
            erros['descricao'] = 'Use no máximo 255 caracteres.'
        if erros:
            return resposta_erro('Corrija os campos destacados.', erros=erros)

        if tubo is None:
            tubo = Mp.objects.create(codigo=codigo, descricao=descricao or codigo, setor=setor_serra)
            return resposta_ok(f'Tubo {tubo.codigo} criado.', status=201, id=tubo.id)

        tubo.codigo = codigo
        tubo.descricao = descricao or codigo
        tubo.save(update_fields=['codigo', 'descricao'])
        return resposta_ok(f'Tubo {tubo.codigo} atualizado.', id=tubo.id)

    if request.method in ('PUT', 'DELETE'):
        if not data.get('id'):
            return resposta_erro('Tubo não informado.')
        tubo = get_object_or_404(Mp, id=data.get('id'), setor=setor_serra)

        if request.method == 'PUT':
            tubo.ativo = not tubo.ativo
            tubo.save(update_fields=['ativo'])
            situacao = 'ativado' if tubo.ativo else 'desativado'
            return resposta_ok(f'Tubo {tubo.codigo} {situacao}.', ativo=tubo.ativo)

        qtd_ordens = PropriedadesOrdem.objects.filter(mp_codigo=tubo).count()
        if qtd_ordens:
            return resposta_erro(
                f'O tubo {tubo.codigo} já foi usado em {qtd_ordens} ordem(ns) e não pode ser excluído. '
                'Desative o tubo para tirá-lo de uso.',
                status=409,
            )
        codigo = tubo.codigo
        tubo.delete()
        return resposta_ok(f'Tubo {codigo} excluído.')

    return resposta_erro('Método não permitido.', status=405)

@login_required
def cadastro_conjuntos(request):
    return render(request, 'cadastro_conjuntos.html')

@csrf_exempt
@login_required
def cadastro_conjuntos_api(request):
    """
    GET: lista conjuntos paginados (com filtro opcional por carreta).
    POST: cria novo conjunto.
    PATCH: atualiza conjunto.
    PUT: alterna ativo/inativo.
    DELETE: remove conjunto.
    """

    def parse_int(value, field):
        if value in (None, ''):
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            raise ValueError(f'{field} invalido.')

    def parse_carretas(value):
        if value in (None, ''):
            return []
        if isinstance(value, list):
            ids = value
        elif isinstance(value, str):
            ids = [item for item in value.split(',') if item]
        else:
            raise ValueError('carretas invalidas.')
        try:
            ids = [int(item) for item in ids]
        except (TypeError, ValueError):
            raise ValueError('carretas invalidas.')
        if not ids:
            return []
        carretas = list(Carretas.objects.filter(id__in=ids))
        if len(carretas) != len(set(ids)):
            raise ValueError('carretas invalidas.')
        return carretas

    if request.method == 'GET':
        page_number = request.GET.get('page', 1)
        page_size = request.GET.get('page_size', 50)

        try:
            page_number = int(page_number)
            page_size = int(page_size)
        except ValueError:
            return JsonResponse({'error': 'Parametros de paginacao invalidos.'}, status=400)

        queryset = Conjuntos.objects.prefetch_related('carreta').order_by('codigo')

        search_param = request.GET.get('search')
        carreta_param = request.GET.get('carreta')

        ativo_param = (request.GET.get('ativo') or 'all').lower()
        if ativo_param == 'true':
            queryset = queryset.filter(ativo=True)
        elif ativo_param == 'false':
            queryset = queryset.filter(ativo=False)

        if search_param:
            queryset = queryset.filter(
                Q(codigo__icontains=search_param) |
                Q(descricao__icontains=search_param)
            )

        if carreta_param:
            try:
                carretas_filtro = parse_carretas(carreta_param)
            except ValueError as exc:
                return JsonResponse({'error': str(exc)}, status=400)
            if carretas_filtro:
                queryset = queryset.filter(carreta__in=carretas_filtro).distinct()

        paginator = Paginator(queryset, page_size)
        page_obj = paginator.get_page(page_number)

        conjuntos = []
        for conjunto in page_obj.object_list:
            # usa o prefetch_related('carreta'); ordenar no banco faria 1 consulta por conjunto
            carretas = sorted(conjunto.carreta.all(), key=lambda carreta: carreta.codigo)
            conjuntos.append({
                'id': conjunto.id,
                'codigo': conjunto.codigo,
                'descricao': conjunto.descricao,
                'quantidade': conjunto.quantidade,
                'ativo': conjunto.ativo,
                'carreta_ids': [carreta.id for carreta in carretas],
                'carreta_labels': [
                    f"{carreta.codigo} - {carreta.descricao}" if carreta.descricao else carreta.codigo
                    for carreta in carretas
                ],
            })

        if request.GET.get('sem_meta') == '1':
            return JsonResponse({
                'results': conjuntos,
                'page': page_obj.number,
                'page_size': page_obj.paginator.per_page,
                'total_pages': paginator.num_pages,
                'total_items': paginator.count,
                'has_next': page_obj.has_next(),
                'has_previous': page_obj.has_previous(),
            })

        carretas_meta = [
            {
                'id': carreta.id,
                'label': f"{carreta.codigo} - {carreta.descricao}" if carreta.descricao else carreta.codigo
            }
            for carreta in Carretas.objects.all().order_by('codigo')
        ]

        return JsonResponse({
            'results': conjuntos,
            'page': page_obj.number,
            'page_size': page_obj.paginator.per_page,
            'total_pages': paginator.num_pages,
            'total_items': paginator.count,
            'has_next': page_obj.has_next(),
            'has_previous': page_obj.has_previous(),
            'meta': {
                'carretas': carretas_meta,
            }
        })

    if request.method in ('POST', 'PATCH', 'PUT', 'DELETE'):
        try:
            data = json.loads(request.body or '{}')
        except json.JSONDecodeError:
            return resposta_erro('Dados inválidos.')

    if request.method in ('POST', 'PATCH'):
        conjunto = None
        if request.method == 'PATCH':
            if not data.get('id'):
                return resposta_erro('Conjunto não informado.')
            conjunto = get_object_or_404(Conjuntos, id=data.get('id'))

        codigo = str(data.get('codigo') or '').strip()
        descricao = str(data.get('descricao') or '').strip()
        erros = {}
        if not codigo:
            erros['codigo'] = 'Informe o código.'
        elif len(codigo) > 255:
            erros['codigo'] = 'Use no máximo 255 caracteres.'
        if len(descricao) > 200:
            erros['descricao'] = 'Use no máximo 200 caracteres.'
        quantidade = None
        try:
            quantidade = parse_int(data.get('quantidade'), 'quantidade')
            if quantidade is None:
                erros['quantidade'] = 'Informe a quantidade.'
            elif quantidade < 0:
                erros['quantidade'] = 'A quantidade não pode ser negativa.'
        except ValueError:
            erros['quantidade'] = 'Quantidade inválida.'
        # carretas só mudam quando vierem no pedido (a tela não edita carretas:
        # antes, salvar a linha apagava todos os vínculos do conjunto)
        mudar_carretas = 'carreta_ids' in data
        carretas = []
        if mudar_carretas:
            try:
                carretas = parse_carretas(data.get('carreta_ids'))
            except ValueError:
                erros['carreta_ids'] = 'Carretas inválidas.'
        if erros:
            return resposta_erro('Corrija os campos destacados.', erros=erros)

        criando = conjunto is None
        if criando:
            conjunto = Conjuntos(codigo=codigo, quantidade=quantidade)
        conjunto.codigo = codigo
        conjunto.descricao = descricao or None
        conjunto.quantidade = quantidade
        try:
            with transaction.atomic():
                conjunto.save()
                if mudar_carretas:
                    conjunto.carreta.set(carretas)
        except IntegrityError:
            return resposta_erro('Não foi possível salvar o conjunto.')

        if criando:
            return resposta_ok(f'Conjunto {conjunto.codigo} criado.', status=201, id=conjunto.id)
        return resposta_ok(f'Conjunto {conjunto.codigo} atualizado.', id=conjunto.id)

    if request.method == 'PUT':
        if not data.get('id'):
            return resposta_erro('Conjunto não informado.')
        conjunto = get_object_or_404(Conjuntos, id=data.get('id'))
        conjunto.ativo = not conjunto.ativo
        conjunto.save(update_fields=['ativo'])
        situacao = 'ativado' if conjunto.ativo else 'inativado'
        return resposta_ok(f'Conjunto {conjunto.codigo} {situacao}.', ativo=conjunto.ativo)

    if request.method == 'DELETE':
        if not data.get('id'):
            return resposta_erro('Conjunto não informado.')
        conjunto = get_object_or_404(Conjuntos, id=data.get('id'))
        codigo = conjunto.codigo
        conjunto.delete()
        return resposta_ok(f'Conjunto {codigo} removido.')

    return resposta_erro('Método não permitido.', status=405)


def _clean_produto(value):
    if value is None:
        return None
    produto = str(value).strip()
    if not produto:
        return None
    return produto


@login_required
def cadastro_itens_explodidos(request):
    """
    Lista de produtos explodidos. Filtro/paginação devolvem só a lista (parcial) quando a
    requisição vem por fetch; cadastrar, importar CSV e excluir respondem JSON.
    """
    fetch = requisicao_fetch(request)

    def falha(mensagem, status=400, erros=None):
        if fetch:
            return resposta_erro(mensagem, status=status, erros=erros)
        messages.error(request, mensagem)
        return redirect('cadastro:cadastro_itens_explodidos')

    def sucesso(mensagem, status=200, tipo='success', **dados):
        if fetch:
            return resposta_ok(mensagem, status=status, **dados)
        getattr(messages, tipo)(request, mensagem)
        return redirect('cadastro:cadastro_itens_explodidos')

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'add_single':
            produto = _clean_produto(request.POST.get('produto'))
            if not produto:
                return falha('Corrija os campos destacados.', erros={'produto': 'Informe o produto.'})
            if len(produto) > 255:
                return falha('Corrija os campos destacados.', erros={'produto': 'Use no máximo 255 caracteres.'})
            obj, created = ItensExplodidos.objects.get_or_create(produto=produto)
            if not created:
                return falha('Corrija os campos destacados.', erros={'produto': f'O produto {obj.produto} já está cadastrado.'})
            return sucesso(f'Produto {obj.produto} cadastrado.', status=201, id=obj.id)

        if action == 'upload_csv':
            file = request.FILES.get('file')
            if not file:
                return falha('Selecione o arquivo CSV.', erros={'file': 'Selecione o arquivo CSV.'})
            if not file.name.lower().endswith('.csv'):
                return falha('Envie um arquivo .csv.', erros={'file': 'Envie um arquivo .csv.'})

            raw_bytes = file.read()
            try:
                decoded = raw_bytes.decode('utf-8-sig')
            except UnicodeDecodeError:
                decoded = raw_bytes.decode('latin-1')

            produtos = set()
            for row in csv.reader(decoded.splitlines()):
                if not row:
                    continue
                produto = _clean_produto(row[0])
                if not produto or produto.lower() == 'produto' or len(produto) > 255:
                    continue
                produtos.add(produto)

            if not produtos:
                return falha('Nenhum produto válido encontrado no arquivo.', erros={'file': 'Nenhum produto válido encontrado no arquivo.'})

            existentes = set(
                ItensExplodidos.objects.filter(produto__in=produtos).values_list('produto', flat=True)
            )
            novos = [ItensExplodidos(produto=produto) for produto in produtos if produto not in existentes]
            ItensExplodidos.objects.bulk_create(novos, ignore_conflicts=True)
            return sucesso(
                f'Importação concluída: {len(novos)} novo(s), {len(existentes)} já cadastrado(s).',
                novos=len(novos), existentes=len(existentes),
            )

        if action == 'delete':
            item_id = request.POST.get('id')
            if not item_id:
                return falha('Item não informado.')
            item = get_object_or_404(ItensExplodidos, id=item_id)
            produto = item.produto
            item.delete()
            return sucesso(f'Produto {produto} excluído.')

        return falha('Ação inválida.')

    search = (request.GET.get('search') or '').strip()
    queryset = ItensExplodidos.objects.all().order_by('produto')
    if search:
        queryset = queryset.filter(produto__icontains=search)

    paginator = Paginator(queryset, 50)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    context = {
        'page_obj': page_obj,
        'search': search,
        'total_items': paginator.count,
        'query_string': urlencode({'search': search}) if search else '',
    }
    if fetch:
        return render(request, 'cadastro/_itens_explodidos_lista.html', context)
    return render(request, 'cadastro_itens_explodidos.html', context)


@login_required
def cadastro_carretas_explodidas(request):
    return render(request, 'cadastro_carretas_explodidas.html')


@login_required
def chapas_corte(request):
    return render(request, 'chapas_corte.html')


@csrf_exempt
@login_required
def chapas_corte_api(request):

    def parse_decimal(value):
        if value in (None, ''):
            raise ValueError('Espessura e obrigatoria.')
        try:
            return Decimal(str(value).strip().replace(',', '.'))
        except (InvalidOperation, ValueError):
            raise ValueError('Espessura invalida.')

    def parse_decimal_optional(value, field):
        if value in (None, ''):
            return None
        try:
            return Decimal(str(value).strip().replace(',', '.'))
        except (InvalidOperation, ValueError):
            raise ValueError(f'{field} invalida.')

    def format_decimal_optional(value):
        if value in (None, ''):
            return ''
        return str(value).replace('.', ',').rstrip('0').rstrip(',')

    def format_intervalo_largura(largura_minima, largura_maxima):
        minima = format_decimal_optional(largura_minima)
        maxima = format_decimal_optional(largura_maxima)
        if minima and maxima and minima == maxima:
            return minima
        if minima and maxima:
            return f'{minima} até {maxima}'
        if minima:
            return f'{minima}+'
        if maxima:
            return f'até {maxima}'
        return ''

    def get_tipos_chapa(obj):
        tipos = obj.tipos_chapa or []
        if not tipos and obj.tipo_chapa:
            tipos = [obj.tipo_chapa]
        return tipos

    def get_tipos_chapa_display(obj):
        labels = dict(EspessuraChapa.TIPO_CHAPA_CHOICES)
        return ', '.join(labels.get(tipo, tipo) for tipo in get_tipos_chapa(obj))

    def tipos_chapa_conflitam(tipos_a, tipos_b):
        if not tipos_a or not tipos_b:
            return True
        return bool(set(tipos_a) & set(tipos_b))

    def intervalos_largura_sobrepostos(min_a, max_a, min_b, max_b):
        if max_a is not None and min_b is not None and max_a < min_b:
            return False
        if max_b is not None and min_a is not None and max_b < min_a:
            return False
        return True

    def buscar_conflito_intervalo_largura(como_aparece, espessura, largura_minima, largura_maxima, tipos_chapa, item_id=None):
        queryset = EspessuraChapa.objects.filter(
            como_aparece_planilha__iexact=como_aparece,
            espessura=espessura,
            ativo=True,
        )
        if item_id:
            queryset = queryset.exclude(id=item_id)

        for chapa in queryset:
            if not tipos_chapa_conflitam(get_tipos_chapa(chapa), tipos_chapa):
                continue
            if intervalos_largura_sobrepostos(chapa.largura, chapa.largura_maxima, largura_minima, largura_maxima):
                return chapa
        return None

    def serialize(obj):
        return {
            'id': obj.id,
            'como_aparece_planilha': obj.como_aparece_planilha,
            'espessura': str(obj.espessura).replace('.', ',').rstrip('0').rstrip(','),
            'codigo': obj.codigo or '',
            'largura': format_decimal_optional(obj.largura),
            'largura_maxima': format_decimal_optional(obj.largura_maxima),
            'largura_intervalo': format_intervalo_largura(obj.largura, obj.largura_maxima),
            'tipo_chapa': obj.tipo_chapa or '',
            'tipos_chapa': get_tipos_chapa(obj),
            'tipo_chapa_display': get_tipos_chapa_display(obj),
            'ativo': obj.ativo,
        }

    if request.method == 'GET':
        page_number = request.GET.get('page', 1)
        page_size = request.GET.get('page_size', 50)
        ativo_param = request.GET.get('ativo', 'true').lower()
        search = (request.GET.get('search') or '').strip()

        try:
            page_number = int(page_number)
            page_size = int(page_size)
        except ValueError:
            return JsonResponse({'error': 'Parametros de paginacao invalidos.'}, status=400)

        queryset = EspessuraChapa.objects.all().order_by('espessura', 'como_aparece_planilha')

        if ativo_param == 'false':
            queryset = queryset.filter(ativo=False)
        elif ativo_param != 'all':
            queryset = queryset.filter(ativo=True)

        if search:
            queryset = queryset.filter(
                Q(como_aparece_planilha__icontains=search) |
                Q(codigo__icontains=search)
            )

        paginator = Paginator(queryset, page_size)
        page_obj = paginator.get_page(page_number)

        return JsonResponse({
            'results': [serialize(item) for item in page_obj.object_list],
            'page': page_obj.number,
            'page_size': page_obj.paginator.per_page,
            'total_pages': paginator.num_pages,
            'total_items': paginator.count,
            'has_next': page_obj.has_next(),
            'has_previous': page_obj.has_previous(),
        })

    if request.method in ('POST', 'PATCH', 'PUT'):
        try:
            data = json.loads(request.body or '{}')
        except json.JSONDecodeError:
            return resposta_erro('Dados inválidos.')

    if request.method in ('POST', 'PATCH'):
        item = None
        if request.method == 'PATCH':
            if not data.get('id'):
                return resposta_erro('Chapa não informada.')
            item = get_object_or_404(EspessuraChapa, id=data.get('id'))

        como_aparece = str(data.get('como_aparece_planilha') or '').strip()
        codigo = str(data.get('codigo') or '').strip() or None
        tipos_chapa = data.get('tipos_chapa')

        erros = {}
        if not como_aparece:
            erros['como_aparece_planilha'] = 'Informe como a chapa aparece na planilha.'
        elif len(como_aparece) > 80:
            erros['como_aparece_planilha'] = 'Use no máximo 80 caracteres.'
        if codigo and len(codigo) > 20:
            erros['codigo'] = 'Use no máximo 20 caracteres.'

        espessura = largura = largura_maxima = None
        if data.get('espessura') in (None, ''):
            erros['espessura'] = 'Informe a espessura.'
        else:
            try:
                espessura = parse_decimal(data.get('espessura'))
            except ValueError:
                erros['espessura'] = 'Espessura inválida.'
        try:
            largura = parse_decimal_optional(data.get('largura'), 'Largura minima')
        except ValueError:
            erros['largura'] = 'Largura mínima inválida.'
        try:
            largura_maxima = parse_decimal_optional(data.get('largura_maxima'), 'Largura maxima')
        except ValueError:
            erros['largura_maxima'] = 'Largura máxima inválida.'
        if largura is not None and largura_maxima is not None and largura_maxima < largura:
            erros['largura_maxima'] = 'A largura máxima deve ser maior ou igual à mínima.'

        tipos_validos = {choice[0] for choice in EspessuraChapa.TIPO_CHAPA_CHOICES}
        if tipos_chapa in (None, ''):
            tipos_chapa = []
        elif isinstance(tipos_chapa, str):
            tipos_chapa = [tipos_chapa]
        if not isinstance(tipos_chapa, list):
            erros['tipos_chapa'] = 'Tipos de chapa inválidos.'
            tipos_chapa = []
        tipos_chapa = [str(tipo).strip() for tipo in tipos_chapa if str(tipo).strip()]
        if any(tipo not in tipos_validos for tipo in tipos_chapa):
            erros['tipos_chapa'] = 'Tipo de chapa inválido.'

        if erros:
            return resposta_erro('Corrija os campos destacados.', erros=erros)

        tipo_chapa = tipos_chapa[0] if tipos_chapa else None

        conflito = buscar_conflito_intervalo_largura(
            como_aparece,
            espessura,
            largura,
            largura_maxima,
            tipos_chapa,
            item_id=item.id if item else None,
        )
        if conflito:
            intervalo = format_intervalo_largura(conflito.largura, conflito.largura_maxima) or 'sem limite'
            aviso = 'Faixa de largura sobreposta a outra chapa ativa.'
            return resposta_erro(
                'Já existe uma chapa ativa com esta espessura, tipo e faixa de largura sobreposta: '
                f'{conflito.como_aparece_planilha} | código {conflito.codigo or "-"} | largura {intervalo}.',
                erros={'largura': aviso, 'largura_maxima': aviso},
            )

        criando = item is None
        if criando:
            item = EspessuraChapa(como_aparece_planilha=como_aparece)
        item.como_aparece_planilha = como_aparece
        item.espessura = espessura
        item.codigo = codigo
        item.largura = largura
        item.largura_maxima = largura_maxima
        item.tipo_chapa = tipo_chapa
        item.tipos_chapa = tipos_chapa

        try:
            with transaction.atomic():
                item.save()
        except IntegrityError:
            return resposta_erro('Não foi possível salvar a chapa de corte.')

        if criando:
            return resposta_ok(f'Chapa {item.como_aparece_planilha} criada.', status=201, id=item.id)
        return resposta_ok(f'Chapa {item.como_aparece_planilha} atualizada.', id=item.id)

    if request.method == 'PUT':
        if not data.get('id'):
            return resposta_erro('Chapa não informada.')
        item = get_object_or_404(EspessuraChapa, id=data.get('id'))
        item.ativo = not item.ativo
        item.save(update_fields=['ativo'])
        situacao = 'ativada' if item.ativo else 'inativada'
        return resposta_ok(f'Chapa {item.como_aparece_planilha} {situacao}.', ativo=item.ativo)

    return resposta_erro('Método não permitido.', status=405)


@csrf_exempt
@login_required
def cadastro_carretas_explodidas_api(request):
    """
    GET: lista paginada (busca por código/descrição da peça, filtro por carreta).
         ?carreta_exata=1 filtra pela carreta exata; ?sem_meta=1 não devolve a lista de carretas.
    POST: cria registro. PATCH: atualiza registro. DELETE: remove registro.
    """

    CAMPOS_TEXTO = [
        'grupo1', 'grupo2', 'codigo_peca', 'descricao_peca',
        'mp_peca', 'total_peca', 'conjunto_peca',
        'primeiro_processo', 'segundo_processo', 'carreta', 'grupo', 'peso',
    ]

    if request.method == 'GET':
        try:
            page_number = int(request.GET.get('page', 1))
            page_size = int(request.GET.get('page_size', 50))
        except ValueError:
            return resposta_erro('Parâmetros de paginação inválidos.')

        queryset = CarretasExplodidas.objects.all().order_by('id')

        search = request.GET.get('search', '').strip()
        carreta_filtro = request.GET.get('carreta', '').strip()

        if search:
            queryset = queryset.filter(
                Q(codigo_peca__icontains=search) |
                Q(descricao_peca__icontains=search)
            )
        if carreta_filtro:
            if request.GET.get('carreta_exata') == '1':
                queryset = queryset.filter(carreta=carreta_filtro)
            else:
                queryset = queryset.filter(carreta__icontains=carreta_filtro)

        paginator = Paginator(queryset, page_size)
        page_obj = paginator.get_page(page_number)

        results = [
            {campo: getattr(obj, campo) for campo in ['id'] + CAMPOS_TEXTO}
            for obj in page_obj.object_list
        ]

        resposta = {
            'results': results,
            'page': page_obj.number,
            'page_size': page_obj.paginator.per_page,
            'total_pages': paginator.num_pages,
            'total_items': paginator.count,
            'has_next': page_obj.has_next(),
            'has_previous': page_obj.has_previous(),
        }
        if request.GET.get('sem_meta') != '1':
            carretas_lista = (
                CarretasExplodidas.objects
                .exclude(carreta__isnull=True)
                .exclude(carreta='')
                .values_list('carreta', flat=True)
                .distinct()
                .order_by('carreta')
            )
            resposta['meta'] = {'carretas': list(carretas_lista)}
        return JsonResponse(resposta)

    try:
        data = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return resposta_erro('Dados inválidos.')

    if request.method in ('POST', 'PATCH'):
        obj = CarretasExplodidas()
        if request.method == 'PATCH':
            if not data.get('id'):
                return resposta_erro('Registro não informado.')
            obj = get_object_or_404(CarretasExplodidas, id=data.get('id'))

        valores = {campo: str(data.get(campo) or '').strip() for campo in CAMPOS_TEXTO}
        erros = {}
        if not valores['codigo_peca']:
            erros['codigo_peca'] = 'Informe o código da peça.'
        if not valores['carreta']:
            erros['carreta'] = 'Informe a carreta.'
        for campo in CAMPOS_TEXTO:
            limite = CarretasExplodidas._meta.get_field(campo).max_length
            if campo not in erros and len(valores[campo]) > limite:
                erros[campo] = f'Use no máximo {limite} caracteres.'
        if erros:
            return resposta_erro('Corrija os campos destacados.', erros=erros)

        criando = obj.pk is None
        for campo in CAMPOS_TEXTO:
            setattr(obj, campo, valores[campo] or None)
        obj.save()
        if criando:
            return resposta_ok(f'Peça {obj.codigo_peca} adicionada à carreta {obj.carreta}.', status=201, id=obj.id)
        return resposta_ok(f'Peça {obj.codigo_peca} da carreta {obj.carreta} atualizada.', id=obj.id)

    if request.method == 'DELETE':
        if not data.get('id'):
            return resposta_erro('Registro não informado.')
        obj = get_object_or_404(CarretasExplodidas, id=data.get('id'))
        descricao = f'Peça {obj.codigo_peca or "-"} removida da carreta {obj.carreta or "-"}.'
        obj.delete()
        return resposta_ok(descricao)

    return resposta_erro('Método não permitido.', status=405)
