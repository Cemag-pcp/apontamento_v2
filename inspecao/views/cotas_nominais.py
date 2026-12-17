"""Cadastro de cotas nominais por peça e processo, e a consulta usada pela
inspeção de serra/usinagem e de estamparia para preencher a tabela de medições."""
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Max, Q
from django.shortcuts import render
from django.views.decorators.http import require_GET

from cadastro.models import Pecas
from core.respostas import requisicao_fetch, resposta_erro, resposta_ok
from inspecao.models import CotaNominal, Inspecao, formatar_numero_cota

POR_PAGINA = 20
PROCESSOS = dict(CotaNominal.PROCESSO_CHOICES)


def _decimal(texto):
    texto = (texto or "").strip().replace(" ", "")
    if not texto:
        return None
    if "," in texto:
        texto = texto.replace(".", "").replace(",", ".")
    try:
        valor = Decimal(texto)
    except InvalidOperation:
        raise ValueError
    if not valor.is_finite():
        raise ValueError
    return valor.quantize(Decimal("0.001"))


def _contexto_lista(request):
    processo = request.GET.get("processo", "").strip()
    busca = request.GET.get("search", "").strip()

    cotas = CotaNominal.objects.select_related("peca")
    if processo in PROCESSOS:
        cotas = cotas.filter(processo=processo)
    else:
        processo = ""
    if busca:
        cotas = cotas.filter(
            Q(peca__codigo__icontains=busca) | Q(peca__descricao__icontains=busca) | Q(nome__icontains=busca)
        )

    page_obj = Paginator(cotas, POR_PAGINA).get_page(request.GET.get("page"))
    filtros = {k: v for k, v in (("processo", processo), ("search", busca)) if v}
    return {
        "page_obj": page_obj,
        "itens": page_obj.object_list,
        "total_itens": page_obj.paginator.count,
        "processo": processo,
        "search": busca,
        "query_string": urlencode(filtros),
        "processos": CotaNominal.PROCESSO_CHOICES,
    }


RE_LINHA = re.compile(r"^linha-(\d+)-(nome|nominal|tolerancia_inferior|tolerancia_superior)$")
CAMPOS_LINHA = ("nome", "nominal", "tolerancia_inferior", "tolerancia_superior")
MAX_LINHAS = max(CotaNominal.LIMITE_POR_PROCESSO.values())


def _indices_das_linhas(dados):
    """Índices das linhas enviadas (linha-0-nome, linha-1-nome...), ignorando as que não têm
    nome nem nominal (a tela copia as tolerâncias para a linha nova)."""
    indices = sorted({int(m.group(1)) for m in map(RE_LINHA.match, dados.keys()) if m})
    preenchidas = [
        i for i in indices
        if any((dados.get(f"linha-{i}-{c}") or "").strip() for c in ("nome", "nominal"))
    ]
    return preenchidas or indices[:1]


def _validar_grupo(dados):
    """Peça e processo, comuns a todas as linhas. Retorna (peca, processo, erros)."""
    erros = {}
    peca = None
    peca_id = (dados.get("peca") or "").strip()
    if not peca_id:
        erros["peca"] = "Escolha a peça."
    else:
        peca = Pecas.objects.filter(pk=peca_id).first() if peca_id.isdigit() else None
        if peca is None:
            erros["peca"] = "Peça não encontrada."

    processo = (dados.get("processo") or "").strip()
    if processo not in PROCESSOS:
        erros["processo"] = "Escolha o processo."
        processo = ""
    return peca, processo, erros


def _validar_linha(dados, prefixo):
    """Nome, nominal e tolerâncias de uma linha. Retorna (campos, erros) com as chaves já prefixadas."""
    erros = {}
    campos = {}

    nome = " ".join((dados.get(prefixo + "nome") or "").split())
    if not nome:
        erros[prefixo + "nome"] = "Informe o nome da cota."
    elif len(nome) > 20:
        erros[prefixo + "nome"] = "Use no máximo 20 caracteres."
    campos["nome"] = nome

    rotulos = {
        "nominal": "o valor nominal",
        "tolerancia_inferior": "a tolerância para baixo (0 se não houver)",
        "tolerancia_superior": "a tolerância para cima (0 se não houver)",
    }
    for campo, rotulo in rotulos.items():
        chave = prefixo + campo
        try:
            valor = _decimal(dados.get(chave))
        except ValueError:
            erros[chave] = "Número inválido."
            continue
        if valor is None:
            erros[chave] = f"Informe {rotulo}."
        elif campo != "nominal" and valor < 0:
            erros[chave] = "A tolerância não pode ser negativa."
        elif abs(valor) >= Decimal("1000000"):
            erros[chave] = "Valor muito grande."
        else:
            campos[campo] = valor

    if prefixo + "nome" not in erros and "nominal" in campos:
        cabecalho = f"{nome} · {formatar_numero_cota(campos['nominal'])}"
        if len(cabecalho) > CotaNominal.MAX_CABECALHO:
            erros[prefixo + "nome"] = (
                f"Nome e nominal juntos passam de {CotaNominal.MAX_CABECALHO} caracteres "
                f"(“{cabecalho}”). Encurte o nome."
            )
    return campos, erros


def _validar(dados, cota=None):
    """Valida o envio de criar (uma ou várias linhas) ou de editar (uma linha).

    Retorna (peca, processo, linhas, erros); linhas = [(prefixo, campos)].
    """
    peca, processo, erros = _validar_grupo(dados)

    indices = [0] if cota is not None else _indices_das_linhas(dados)
    if not indices:
        indices = [0]
    if len(indices) > MAX_LINHAS:
        erros["processo"] = f"Envie no máximo {MAX_LINHAS} cotas de uma vez."
        return peca, processo, [], erros

    linhas = []
    for i in indices:
        prefixo = f"linha-{i}-"
        campos, erros_linha = _validar_linha(dados, prefixo)
        erros.update(erros_linha)
        linhas.append((prefixo, campos))

    # nomes repetidos dentro do próprio envio
    vistos = {}
    for prefixo, campos in linhas:
        chave = campos["nome"].casefold()
        if not chave or prefixo + "nome" in erros:
            continue
        if chave in vistos:
            erros[prefixo + "nome"] = "Nome repetido nesta lista."
        vistos[chave] = prefixo

    if peca and processo:
        outras = CotaNominal.objects.filter(peca=peca, processo=processo)
        if cota is not None:
            outras = outras.exclude(pk=cota.pk)
        # casefold no Python: "Ø" e "ø" contam como o mesmo nome em qualquer banco
        existentes = {n.casefold() for n in outras.values_list("nome", flat=True)}
        for prefixo, campos in linhas:
            if prefixo + "nome" not in erros and campos["nome"].casefold() in existentes:
                erros[prefixo + "nome"] = "Esta peça já tem uma cota com esse nome neste processo."

        limite = CotaNominal.LIMITE_POR_PROCESSO[processo]
        mudou_de_grupo = cota is None or cota.peca_id != peca.id or cota.processo != processo
        ja_tem = len(existentes)
        if mudou_de_grupo and ja_tem + len(linhas) > limite:
            livres = max(limite - ja_tem, 0)
            erros["processo"] = (
                f"{PROCESSOS[processo]} aceita até {limite} cotas por peça (colunas da tabela de inspeção). "
                f"Esta peça já tem {ja_tem}; dá para incluir mais {livres}."
            )

    if cota is not None:
        ordem_texto = (dados.get("ordem") or "").strip()
        if ordem_texto:
            if not ordem_texto.isdigit() or int(ordem_texto) < 1:
                erros["ordem"] = "Use um número a partir de 1."
            else:
                linhas[0][1]["ordem"] = int(ordem_texto)

    return peca, processo, linhas, erros


@login_required
def cotas_nominais(request):
    if request.method == "POST":
        return _salvar(request)

    contexto = _contexto_lista(request)
    if requisicao_fetch(request):
        return render(request, "cotas_nominais/_lista.html", contexto)
    return render(request, "cotas_nominais/cotas_nominais.html", contexto)


def _salvar(request):
    acao = request.POST.get("acao")

    if acao == "excluir":
        cota = CotaNominal.objects.select_related("peca").filter(pk=request.POST.get("item_id")).first()
        if cota is None:
            return resposta_erro("Cota não encontrada.", status=404)
        descricao = f"{cota.cabecalho} da peça {cota.peca.codigo}"
        cota.delete()
        return resposta_ok(f"Cota {descricao} excluída.")

    if acao not in ("criar", "editar"):
        return resposta_erro("Ação inválida.")

    cota = None
    if acao == "editar":
        cota = CotaNominal.objects.filter(pk=request.POST.get("item_id")).first()
        if cota is None:
            return resposta_erro("Cota não encontrada.", status=404)

    peca, processo, linhas, erros = _validar(request.POST, cota)
    if erros:
        return resposta_erro("Corrija os campos destacados.", erros=erros)

    with transaction.atomic():
        if cota is not None:
            campos = linhas[0][1]
            mudou_de_grupo = cota.peca_id != peca.id or cota.processo != processo
            cota.peca, cota.processo = peca, processo
            for campo in CAMPOS_LINHA:
                setattr(cota, campo, campos[campo])
            if "ordem" in campos:
                cota.ordem = campos["ordem"]
            elif mudou_de_grupo:
                cota.ordem = _proxima_coluna(peca, processo, excluir=cota.pk)
            cota.save()
            return resposta_ok(
                f"Cota {cota.cabecalho} atualizada na peça {peca.codigo}.",
                item={**cota.como_dict(), "peca": peca.codigo},
            )

        proxima = _proxima_coluna(peca, processo)
        criadas = []
        for deslocamento, (_prefixo, campos) in enumerate(linhas):
            criadas.append(CotaNominal.objects.create(
                peca=peca, processo=processo, ordem=proxima + deslocamento, criado_por=request.user,
                **{campo: campos[campo] for campo in CAMPOS_LINHA},
            ))

    if len(criadas) == 1:
        mensagem = f"Cota {criadas[0].cabecalho} cadastrada na peça {peca.codigo}."
    else:
        mensagem = f"{len(criadas)} cotas cadastradas na peça {peca.codigo} ({PROCESSOS[processo]})."
    return resposta_ok(
        mensagem,
        status=201,
        item={"peca": peca.codigo},
        itens=[c.como_dict() for c in criadas],
    )


def _proxima_coluna(peca, processo, excluir=None):
    """Última coluna daquela peça/processo + 1."""
    qs = CotaNominal.objects.filter(peca=peca, processo=processo)
    if excluir:
        qs = qs.exclude(pk=excluir)
    return (qs.aggregate(m=Max("ordem"))["m"] or 0) + 1


@login_required
@require_GET
def api_cotas_peca(request, peca_id):
    """Cotas já cadastradas de uma peça (para o modal mostrar o que já existe)."""
    processos = {chave: [] for chave in PROCESSOS}
    for cota in CotaNominal.objects.filter(peca_id=peca_id).order_by("processo", "ordem", "id"):
        processos[cota.processo].append(cota.como_dict())
    return resposta_ok(processos=processos, limites=CotaNominal.LIMITE_POR_PROCESSO)


def _peca_da_inspecao(inspecao):
    for campo in ("pecas_ordem_estamparia", "pecas_ordem_usinagem", "pecas_ordem_serra"):
        peca_ordem = getattr(inspecao, campo, None)
        if peca_ordem is not None:
            return peca_ordem.peca_id
    return None


@login_required
@require_GET
def api_cotas_inspecao(request, inspecao_id):
    """Cotas da peça da inspeção, agrupadas por processo e na ordem das colunas."""
    inspecao = Inspecao.objects.select_related(
        "pecas_ordem_estamparia", "pecas_ordem_usinagem", "pecas_ordem_serra"
    ).filter(pk=inspecao_id).first()
    if inspecao is None:
        return resposta_erro("Inspeção não encontrada.", status=404)

    agrupadas = {chave: [] for chave in PROCESSOS}
    peca_id = _peca_da_inspecao(inspecao)
    if peca_id:
        for cota in CotaNominal.objects.filter(peca_id=peca_id).order_by("processo", "ordem", "id"):
            agrupadas[cota.processo].append(cota)
    processos = {
        processo: _distribuir_nas_colunas(lista, CotaNominal.LIMITE_POR_PROCESSO[processo])
        for processo, lista in agrupadas.items()
    }
    return resposta_ok(processos=processos)


def _distribuir_nas_colunas(cotas, limite):
    """Põe cada cota na coluna do cadastro (ordem). Se a coluna já estiver ocupada ou
    passar do limite da tabela, vai para a primeira coluna livre. Retorna os dicts com
    "coluna", na ordem das colunas."""
    ocupadas = {}
    sobra = []
    for cota in cotas:
        if 1 <= cota.ordem <= limite and cota.ordem not in ocupadas:
            ocupadas[cota.ordem] = cota
        else:
            sobra.append(cota)
    livres = (c for c in range(1, limite + 1) if c not in ocupadas)
    for cota in sobra:
        coluna = next(livres, None)
        if coluna is None:
            break
        ocupadas[coluna] = cota
    return [{**ocupadas[c].como_dict(), "coluna": c} for c in sorted(ocupadas)]
