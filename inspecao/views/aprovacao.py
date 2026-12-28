"""Aba "Aprovação" das telas de inspeção (estamparia e serra/usinagem).

Lista as saídas não conformes pendentes (HTML parcial, UI.carregarParcial) com
os contadores do período, e recebe a decisão do gestor (JSON, UI.enviar).
Todos veem a aba; aprovar/reprovar exige o sub-acesso da tela.
"""
import json
from datetime import datetime
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import Http404
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from core.respostas import resposta_erro, resposta_ok

from ..aprovacao import TELAS, DecisaoInvalida, decidir, pode_aprovar
from ..models import AprovacaoNaoConforme
from .serra_usinagem import maquina_da_inspecao

POR_PAGINA = 20


def _data(valor):
    try:
        return datetime.strptime(valor, "%Y-%m-%d").date() if valor else None
    except ValueError:
        return None


def _base(tela):
    """Pedidos da tela. Serra/usinagem: só de inspeção finalizada (o "salvar
    parcial" recria as não conformidades a cada gravação)."""
    qs = AprovacaoNaoConforme.objects.filter(setor__in=TELAS[tela])
    if tela == "serra-usinagem":
        qs = qs.filter(nc_serra_usinagem__dados_execucao__info_adicionais__inspecao_finalizada=True)
    return qs


def _peca_ordem(inspecao):
    return (
        inspecao.pecas_ordem_estamparia
        or inspecao.pecas_ordem_serra
        or inspecao.pecas_ordem_usinagem
    )


def _linha(aprovacao):
    inspecao = aprovacao.inspecao
    peca_ordem = _peca_ordem(inspecao)
    if aprovacao.setor == "estamparia":
        maquina = peca_ordem.ordem.maquina if peca_ordem else None
        nc = aprovacao.nc_estamparia
        causas = [c.nome for c in nc.causas.all()] if nc else []
        fotos = [img.imagem.url for img in nc.imagens.all() if img.imagem] if nc else []
    else:
        maquina = maquina_da_inspecao(inspecao, peca_ordem)
        nc = aprovacao.nc_serra_usinagem
        causas = [c.nome for c in nc.causa.all()] if nc else []
        fotos = [arq.arquivo.url for arq in nc.arquivos.all() if arq.arquivo] if nc else []
    return {
        "id": aprovacao.id,
        "criado_em": timezone.localtime(aprovacao.criado_em),
        "codigo": peca_ordem.peca.codigo if peca_ordem else "",
        "descricao": peca_ordem.peca.descricao if peca_ordem else "",
        "setor": aprovacao.get_setor_display(),
        "maquina": getattr(maquina, "nome", "") or "",
        "quantidade": aprovacao.quantidade,
        "causas": causas,
        "fotos": fotos,
        "inspetor": aprovacao.solicitado_por.user.username if aprovacao.solicitado_por else "",
    }


@login_required
@require_GET
def lista_aprovacao(request, tela):
    if tela not in TELAS:
        raise Http404
    base = _base(tela)
    pendentes_total = base.filter(status=AprovacaoNaoConforme.STATUS_PENDENTE).count()

    busca = (request.GET.get("busca") or "").strip()
    setor = request.GET.get("setor") or ""
    de = _data(request.GET.get("de"))
    ate = _data(request.GET.get("ate"))

    qs = base
    if setor in TELAS[tela]:
        qs = qs.filter(setor=setor)
    else:
        setor = ""
    if busca:
        qs = qs.filter(
            Q(inspecao__pecas_ordem_estamparia__peca__codigo__icontains=busca)
            | Q(inspecao__pecas_ordem_estamparia__peca__descricao__icontains=busca)
            | Q(inspecao__pecas_ordem_serra__peca__codigo__icontains=busca)
            | Q(inspecao__pecas_ordem_serra__peca__descricao__icontains=busca)
            | Q(inspecao__pecas_ordem_usinagem__peca__codigo__icontains=busca)
            | Q(inspecao__pecas_ordem_usinagem__peca__descricao__icontains=busca)
        )
    if de:
        qs = qs.filter(criado_em__date__gte=de)
    if ate:
        qs = qs.filter(criado_em__date__lte=ate)

    # Contadores do período/filtro (peças e pedidos) — o "número" a controlar
    totais = qs.aggregate(
        pendentes_pecas=Sum("quantidade", filter=Q(status="pendente")),
        pendentes_itens=Count("id", filter=Q(status="pendente")),
        aprovadas_pecas=Sum("quantidade", filter=Q(status="aprovado")),
        aprovadas_itens=Count("id", filter=Q(status="aprovado")),
        reprovadas_pecas=Sum("quantidade", filter=Q(status="reprovado")),
        reprovadas_itens=Count("id", filter=Q(status="reprovado")),
        reprovadas_sucata=Sum("quantidade", filter=Q(status="reprovado", destino_reprovado="sucata")),
        reprovadas_retrabalho=Sum("quantidade", filter=Q(status="reprovado", destino_reprovado="retrabalho")),
    )
    totais = {chave: valor or 0 for chave, valor in totais.items()}

    pendentes = (
        qs.filter(status=AprovacaoNaoConforme.STATUS_PENDENTE)
        .select_related(
            "solicitado_por__user",
            "inspecao__maquina",
            "inspecao__pecas_ordem_estamparia__peca",
            "inspecao__pecas_ordem_estamparia__ordem__maquina",
            "inspecao__pecas_ordem_serra__peca",
            "inspecao__pecas_ordem_serra__ordem__maquina",
            "inspecao__pecas_ordem_usinagem__peca",
            "inspecao__pecas_ordem_usinagem__ordem__maquina",
            "nc_estamparia",
            "nc_serra_usinagem",
        )
        .prefetch_related(
            "nc_estamparia__causas",
            "nc_estamparia__imagens",
            "nc_serra_usinagem__causa",
            "nc_serra_usinagem__arquivos",
        )
        .order_by("criado_em", "id")  # fila: o mais antigo primeiro
    )
    page_obj = Paginator(pendentes, POR_PAGINA).get_page(request.GET.get("page"))

    filtros = {k: v for k, v in {
        "busca": busca, "setor": setor,
        "de": de.isoformat() if de else "", "ate": ate.isoformat() if ate else "",
    }.items() if v}
    query_string = urlencode(filtros)

    return render(request, "aprovacao/_lista.html", {
        "tela": tela,
        "itens": [_linha(a) for a in page_obj],
        "page_obj": page_obj,
        "query_string": query_string,
        "tem_filtro": bool(filtros),
        "totais": totais,
        "pendentes_total": pendentes_total,
        "pode_aprovar": pode_aprovar(request.user, tela),
        "mostrar_setor": len(TELAS[tela]) > 1,
    })


@login_required
@require_POST
def decidir_aprovacao(request, aprovacao_id):
    try:
        dados = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return resposta_erro("Requisição inválida.")
    try:
        aprovacao = decidir(
            aprovacao_id,
            request.user,
            dados.get("decisao"),
            destino=dados.get("destino"),
            observacao=dados.get("observacao", ""),
        )
    except DecisaoInvalida as e:
        return resposta_erro(e.mensagem, status=e.status, erros=e.erros)

    if aprovacao.status == AprovacaoNaoConforme.STATUS_APROVADO:
        mensagem = "Saída não conforme aprovada."
    elif aprovacao.destino_reprovado == "retrabalho":
        mensagem = "Reprovada: enviada para reinspeção (retrabalho)."
    else:
        mensagem = "Reprovada: peças enviadas para sucata."
    return resposta_ok(mensagem, id=aprovacao.id, status_aprovacao=aprovacao.status)
