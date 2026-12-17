"""Tela "Log do robô" do almoxarifado.

Cruza o log do robô que lança as requisições no ERP (schema
``log_requisicao``: execucao / tentativa / evento) com as requisições do
cmgprod (``solicitacao_almox_solicitacaorequisicao``).

O schema de log fica no mesmo banco, sem chave estrangeira para as tabelas do
sistema; a ligação é ``log_requisicao.tentativa.solicitacao_id = requisicao.id``.
As tabelas do sistema são referenciadas sem schema, então seguem o
``search_path`` da conexão (BASE_PROD ou BASE_TESTE). Tudo aqui é só leitura.
"""

from datetime import date, datetime, timedelta

import csv
import json

from django.contrib.auth.decorators import login_required
from django.db import connection, transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core_almox.models import RegistroAcaoSolicitacaoAlmox
from django.db.models import Q

from . import innovaro_requisicao

from cadastro_almox.models import Cc, Funcionario, ItensSolicitacao
from cadastro_almox.models import ClasseRequisicao
from .models import SolicitacaoRequisicao

LOG_SCHEMA = "log_requisicao"
TZ_LOCAL = "America/Sao_Paulo"
POR_PAGINA = 50
MAX_DIAS = 180

SITUACOES = {
    "lancada": "Lançada no ERP",
    "manual": "OK manual (sem chave)",
    "erro": "Erro",
    "verificar": "Verificar no ERP",
    "pendente": "Pendente (sem retorno)",
}


# Motivo do erro, agrupado. Usa a mensagem da última tentativa do log e, se a
# requisição não tem tentativa no log, o retorno gravado na própria requisição.
_MSG_SQL = "COALESCE(NULLIF(ut.mensagem_erro, ''), sr.rpa, '')"
_MOTIVO_SQL = f"""CASE
                        WHEN {_MSG_SQL} ILIKE '%%saldo insuficiente%%' THEN 'Saldo insuficiente'
                        WHEN {_MSG_SQL} ILIKE '%%regra cont%%' THEN 'Regra contábil não encontrada'
                        WHEN {_MSG_SQL} ILIKE '%%timeout%%' THEN 'Timeout na tela do ERP'
                        WHEN {_MSG_SQL} ILIKE '%%has been closed%%' THEN 'Navegador do robô fechado'
                        WHEN {_MSG_SQL} ILIKE '%%não foi aprovada%%' THEN 'Requisição não aprovada no ERP'
                        WHEN {_MSG_SQL} ILIKE 'VERIFICAR%%' THEN 'Verificar no ERP (sem resultado claro)'
                        WHEN {_MSG_SQL} = '' THEN '(sem mensagem)'
                        ELSE LEFT(REGEXP_REPLACE(REGEXP_REPLACE({_MSG_SQL},
                                  '^ERRO:\\s*', ''), '\\s+', ' ', 'g'), 80)
                    END"""


def _t(model):
    return connection.ops.quote_name(model._meta.db_table)


def _parse_data(valor, padrao):
    try:
        return datetime.strptime(valor, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return padrao


def _filtros(request):
    """Monta o WHERE comum (sobre a requisição + última tentativa)."""
    hoje = date.today()
    data_fim = _parse_data(request.GET.get("data_fim"), hoje)
    data_ini = _parse_data(request.GET.get("data_ini"), data_fim - timedelta(days=6))
    if data_ini > data_fim:
        data_ini, data_fim = data_fim, data_ini
    if (data_fim - data_ini).days > MAX_DIAS:
        data_ini = data_fim - timedelta(days=MAX_DIAS)

    where = [
        "sr.data_entrega IS NOT NULL",
        f"(sr.data_entrega AT TIME ZONE '{TZ_LOCAL}')::date BETWEEN %s AND %s",
    ]
    params = [data_ini, data_fim]

    situacao = request.GET.get("situacao") or ""
    if situacao in SITUACOES:
        where.append("situacao = %s")
        params.append(situacao)

    resultado = request.GET.get("resultado") or ""
    if resultado == "sem_tentativa":
        where.append("ut.id IS NULL")
    elif resultado:
        where.append("ut.resultado = %s")
        params.append(resultado)

    motivo = request.GET.get("motivo") or ""
    if motivo:
        where.append("motivo = %s")
        params.append(motivo)

    item = (request.GET.get("item") or "").strip()
    if item:
        where.append("i.codigo = %s")
        params.append(item)

    etapa = request.GET.get("etapa") or ""
    if etapa:
        where.append("ut.etapa_falha = %s")
        params.append(etapa)

    busca = (request.GET.get("busca") or "").strip()
    if busca:
        like = f"%{busca}%"
        cond = ["i.codigo ILIKE %s", "i.nome ILIKE %s", "f.matricula ILIKE %s",
                "f.nome ILIKE %s", "sr.chave_innovaro ILIKE %s", "ut.mensagem_erro ILIKE %s"]
        params_busca = [like] * len(cond)
        if busca.isdigit():
            cond.append("sr.id = %s")
            params_busca.append(int(busca))
        where.append("(" + " OR ".join(cond) + ")")
        params.extend(params_busca)

    return where, params, data_ini, data_fim


def _base_sql():
    """Requisição + dados de cadastro + agregados do log (CTE ``base``)."""
    return f"""
        WITH base AS (
            SELECT sr.id, sr.quantidade, sr.data_solicitacao, sr.data_entrega,
                   sr.rpa, sr.chave_innovaro,
                   i.codigo AS item_codigo, i.nome AS item_nome,
                   f.matricula, f.nome AS funcionario_nome,
                   cc.nome AS cc_nome, cr.nome AS classe_nome,
                   CASE
                       WHEN sr.rpa = 'OK' AND COALESCE(sr.chave_innovaro, '') <> '' THEN 'lancada'
                       WHEN sr.rpa = 'OK' THEN 'manual'
                       WHEN sr.rpa IS NULL OR sr.rpa = '' THEN 'pendente'
                       WHEN sr.rpa ILIKE 'VERIFICAR%%' THEN 'verificar'
                       ELSE 'erro'
                   END AS situacao,
                   CASE WHEN sr.rpa IS NULL OR sr.rpa IN ('', 'OK') THEN NULL
                        ELSE {_MOTIVO_SQL}
                   END AS motivo,
                   ut.id AS ut_id, ut.resultado AS ut_resultado, ut.etapa_falha AS ut_etapa,
                   ut.mensagem_erro AS ut_mensagem, ut.iniciado_em AS ut_iniciado_em,
                   ut.chave_erp AS ut_chave_erp, ut.duracao_ms AS ut_duracao_ms,
                   COALESCE(agg.qtd_tentativas, 0) AS qtd_tentativas,
                   COALESCE(agg.qtd_erros, 0) AS qtd_erros,
                   agg.primeira_tentativa
            FROM {_t(SolicitacaoRequisicao)} sr
            JOIN {_t(ItensSolicitacao)} i ON i.id = sr.item_id
            JOIN {_t(Funcionario)} f ON f.id = sr.funcionario_id
            JOIN {_t(Cc)} cc ON cc.id = sr.cc_id
            JOIN {_t(ClasseRequisicao)} cr ON cr.id = sr.classe_requisicao_id
            LEFT JOIN LATERAL (
                SELECT t.* FROM {LOG_SCHEMA}.tentativa t
                WHERE t.solicitacao_id = sr.id
                ORDER BY t.id DESC LIMIT 1
            ) ut ON true
            LEFT JOIN LATERAL (
                SELECT COUNT(*) AS qtd_tentativas,
                       COUNT(*) FILTER (WHERE t.resultado <> 'OK') AS qtd_erros,
                       MIN(t.iniciado_em) AS primeira_tentativa
                FROM {LOG_SCHEMA}.tentativa t
                WHERE t.solicitacao_id = sr.id
            ) agg ON true
            WHERE {{where}}
        )
    """


# Colunas calculadas na CTE: o filtro delas vai para fora (WHERE sobre "base").
_COLUNAS_CTE = ("situacao", "motivo")


def _fora_da_cte(condicao):
    return condicao.startswith(_COLUNAS_CTE)


def _where_sql(where):
    dentro, fora = [], []
    for w in where:
        (fora if _fora_da_cte(w) else dentro).append(w)
    return " AND ".join(dentro) or "TRUE", " AND ".join(fora) or "TRUE"


def _split_params(where, params):
    """Separa os parâmetros do filtro de situação (aplicado fora da CTE)."""
    dentro, fora = [], []
    idx = 0
    for w in where:
        n = w.count("%s")
        alvo = fora if _fora_da_cte(w) else dentro
        alvo.extend(params[idx:idx + n])
        idx += n
    return dentro, fora


def _executar(sql, params):
    with connection.cursor() as cur:
        cur.execute(sql, params)
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def _fmt_dt(valor):
    if not valor:
        return ""
    from django.utils import timezone
    return timezone.localtime(valor).strftime("%d/%m/%Y %H:%M")


def _resumir_erro(msg):
    if not msg:
        return ""
    msg = " ".join(str(msg).split())
    return msg[:220] + ("…" if len(msg) > 220 else "")


@login_required
def log_robo(request):
    return render(request, "log_robo.html", {"situacoes": SITUACOES})


@login_required
def api_log_robo_resumo(request):
    where, params, data_ini, data_fim = _filtros(request)
    w_in, w_out = _where_sql(where)
    p_in, p_out = _split_params(where, params)
    base = _base_sql().replace("{where}", w_in)

    por_situacao = _executar(
        base + f"SELECT situacao, COUNT(*) AS qtd FROM base WHERE {w_out} GROUP BY situacao",
        p_in + p_out,
    )
    totais = _executar(
        base + f"""
        SELECT COUNT(*) AS solicitacoes,
               COALESCE(SUM(qtd_tentativas), 0) AS tentativas,
               COALESCE(SUM(qtd_erros), 0) AS tentativas_erro,
               COUNT(*) FILTER (WHERE qtd_tentativas = 0) AS sem_tentativa,
               COUNT(*) FILTER (WHERE qtd_tentativas > 1) AS com_retentativa
        FROM base WHERE {w_out}
        """,
        p_in + p_out,
    )[0]
    top_erros = _executar(
        base + f"""
        SELECT motivo,
               STRING_AGG(DISTINCT COALESCE(ut_etapa, 'sem log'), ', ') AS etapa,
               COUNT(*) AS qtd
        FROM base
        WHERE {w_out} AND motivo IS NOT NULL
        GROUP BY 1 ORDER BY qtd DESC, motivo LIMIT 10
        """,
        p_in + p_out,
    )
    top_itens = _executar(
        base + f"""
        SELECT item_codigo, item_nome, COUNT(*) AS qtd
        FROM base
        WHERE {w_out} AND motivo IS NOT NULL
        GROUP BY 1, 2 ORDER BY qtd DESC LIMIT 8
        """,
        p_in + p_out,
    )
    etapas = _executar(
        f"SELECT DISTINCT etapa_falha FROM {LOG_SCHEMA}.tentativa "
        "WHERE etapa_falha IS NOT NULL ORDER BY 1",
        [],
    )
    execucoes = _executar(
        f"""SELECT id, maquina, versao, status, motivo_fim, iniciado_em, finalizado_em
            FROM {LOG_SCHEMA}.execucao ORDER BY id DESC LIMIT 5""",
        [],
    )

    return JsonResponse({
        "periodo": {"data_ini": data_ini.isoformat(), "data_fim": data_fim.isoformat()},
        "por_situacao": {r["situacao"]: r["qtd"] for r in por_situacao},
        "totais": {k: int(v or 0) for k, v in totais.items()},
        "top_erros": top_erros,
        "top_itens": top_itens,
        "etapas": [r["etapa_falha"] for r in etapas],
        "execucoes": [
            {**e, "iniciado_em": _fmt_dt(e["iniciado_em"]), "finalizado_em": _fmt_dt(e["finalizado_em"])}
            for e in execucoes
        ],
    })


@login_required
def api_log_robo_solicitacoes(request):
    where, params, _, _ = _filtros(request)
    w_in, w_out = _where_sql(where)
    p_in, p_out = _split_params(where, params)
    base = _base_sql().replace("{where}", w_in)

    try:
        pagina = max(1, int(request.GET.get("pagina", 1)))
    except ValueError:
        pagina = 1
    offset = (pagina - 1) * POR_PAGINA

    total = _executar(base + f"SELECT COUNT(*) AS n FROM base WHERE {w_out}", p_in + p_out)[0]["n"]
    linhas = _executar(
        base + f"""
        SELECT * FROM base WHERE {w_out}
        ORDER BY data_entrega DESC, id DESC
        LIMIT %s OFFSET %s
        """,
        p_in + p_out + [POR_PAGINA, offset],
    )

    dados = [_linha(r) for r in linhas]
    return JsonResponse({
        "total": total,
        "pagina": pagina,
        "por_pagina": POR_PAGINA,
        "paginas": max(1, -(-total // POR_PAGINA)),
        "dados": dados,
    })


def _linha(r):
    """Uma linha da tabela (mesmo formato da lista), a partir da CTE ``base``."""
    return {
            "id": r["id"],
            "item": f"{r['item_codigo']} - {r['item_nome']}",
            "quantidade": float(r["quantidade"]) if r["quantidade"] is not None else None,
            "solicitante": f"{r['matricula']} - {r['funcionario_nome']}",
            "cc": r["cc_nome"],
            "classe": r["classe_nome"],
            "data_entrega": _fmt_dt(r["data_entrega"]),
            "situacao": r["situacao"],
            "situacao_display": SITUACOES.get(r["situacao"], r["situacao"]),
            "chave": r["chave_innovaro"] or "",
            "rpa": _resumir_erro(r["rpa"]),
            "qtd_tentativas": r["qtd_tentativas"],
            "qtd_erros": r["qtd_erros"],
            "ultimo_resultado": r["ut_resultado"] or "",
            "ultima_etapa": r["ut_etapa"] or "",
            "ultima_mensagem": _resumir_erro(r["ut_mensagem"]),
            "ultima_tentativa": _fmt_dt(r["ut_iniciado_em"]),
    }


def _texto_csv(valor):
    return " ".join(str(valor or "").split())


@login_required
def api_log_robo_exportar(request):
    """CSV da tabela com os mesmos filtros da tela (todas as páginas)."""
    where, params, data_ini, data_fim = _filtros(request)
    w_in, w_out = _where_sql(where)
    p_in, p_out = _split_params(where, params)
    base = _base_sql().replace("{where}", w_in)
    linhas = _executar(
        base + f"SELECT * FROM base WHERE {w_out} ORDER BY data_entrega DESC, id DESC",
        p_in + p_out,
    )

    resposta = HttpResponse(content_type="text/csv; charset=utf-8")
    resposta["Content-Disposition"] = (
        f'attachment; filename="log_robo_{data_ini:%Y%m%d}_{data_fim:%Y%m%d}.csv"'
    )
    resposta.write("﻿")
    writer = csv.writer(resposta, delimiter=";")
    writer.writerow([
        "ID", "Data entrega", "Item", "Descricao", "Quantidade", "Matricula", "Solicitante",
        "CC", "Classe", "Situacao", "Chave ERP", "Retorno do robo", "Tentativas",
        "Tentativas com erro", "Ultimo resultado", "Ultima tentativa", "Etapa", "Mensagem",
    ])
    for r in linhas:
        quantidade = "" if r["quantidade"] is None else f"{float(r['quantidade']):g}".replace(".", ",")
        writer.writerow([
            r["id"],
            _fmt_dt(r["data_entrega"]),
            r["item_codigo"],
            r["item_nome"],
            quantidade,
            r["matricula"],
            r["funcionario_nome"],
            r["cc_nome"],
            r["classe_nome"],
            SITUACOES.get(r["situacao"], r["situacao"]),
            r["chave_innovaro"] or "",
            _texto_csv(r["rpa"]),
            r["qtd_tentativas"],
            r["qtd_erros"],
            r["ut_resultado"] or "",
            _fmt_dt(r["ut_iniciado_em"]),
            r["ut_etapa"] or "",
            _texto_csv(r["ut_mensagem"]),
        ])
    return resposta


def _linha_por_id(solicitacao_id):
    """Linha atualizada de uma requisição, para a tela trocar só ela."""
    base = _base_sql().replace("{where}", "sr.id = %s")
    linhas = _executar(base + "SELECT * FROM base", [solicitacao_id])
    return _linha(linhas[0]) if linhas else None


@login_required
@require_POST
def api_log_robo_retornar_fila(request, solicitacao_id):
    """Devolve para a fila do robô uma requisição que ficou em VERIFICAR.

    Volta ao estado de "pendente" (sem retorno e sem chave), que é o que o robô
    busca. O retorno e a chave anteriores ficam guardados no registro de ações
    do almoxarifado. Só funciona enquanto a requisição continua em VERIFICAR:
    se o robô ou outra pessoa já resolveu, devolve 409.
    """
    try:
        corpo = json.loads(request.body or "{}")
    except ValueError:
        corpo = {}
    observacao = (corpo.get("observacao") or "").strip()

    with transaction.atomic():
        solicitacao = (
            SolicitacaoRequisicao.objects.select_for_update()
            .select_related("item", "funcionario", "cc", "classe_requisicao")
            .filter(pk=solicitacao_id)
            .first()
        )
        if solicitacao is None:
            return JsonResponse({"status": "erro", "mensagem": "Requisição não encontrada."}, status=404)
        if _enviando_agora(solicitacao.rpa):
            return JsonResponse({
                "status": "erro",
                "mensagem": "Esta requisição está sendo enviada ao Innovaro agora. Aguarde e atualize a página.",
            }, status=409)
        if not (solicitacao.rpa or "").upper().startswith("VERIFICAR"):
            return JsonResponse({
                "status": "erro",
                "mensagem": "Esta requisição não está mais em VERIFICAR (já foi resolvida). Atualize a página.",
            }, status=409)

        rpa_anterior = solicitacao.rpa
        chave_anterior = solicitacao.chave_innovaro

        usuario = request.user.get_full_name() or request.user.username
        motivo = (
            f"Retornada para a fila do robô pela tela Log do robô em "
            f"{timezone.localtime().strftime('%d/%m/%Y %H:%M')} por {usuario}."
        )
        if observacao:
            motivo += f" Obs: {observacao}"

        RegistroAcaoSolicitacaoAlmox.objects.create(
            tipo_solicitacao="requisicao",
            acao="retorno_fila",
            solicitacao_id_original=solicitacao.pk,
            motivo=motivo,
            payload={
                "item": f"{solicitacao.item.codigo} - {solicitacao.item.nome}",
                "quantidade": str(solicitacao.quantidade),
                "funcionario": str(solicitacao.funcionario),
                "cc": str(solicitacao.cc),
                "classe_requisicao": str(solicitacao.classe_requisicao),
                "rpa_anterior": rpa_anterior,
                "chave_innovaro_anterior": chave_anterior,
            },
            usuario=request.user,
        )

        solicitacao.rpa = None
        solicitacao.chave_innovaro = None
        solicitacao.save(update_fields=["rpa", "chave_innovaro"])

    return JsonResponse({
        "status": "ok",
        "mensagem": f"Requisição #{solicitacao_id} voltou para a fila do robô.",
        "chave_anterior": chave_anterior or "",
        "linha": _linha_por_id(solicitacao_id),
    })


@login_required
@require_POST
def api_log_robo_confirmar_ok(request, solicitacao_id):
    """Marca como OK uma requisição pendente de conferência (VERIFICAR ou erro).

    Para quando o usuário conferiu no ERP que a requisição já está lançada (ou
    foi lançada à mão): grava ``rpa = 'OK'`` e, se informada, a chave do ERP, e
    o robô não mexe mais nela. Sem chave fica como "OK manual (sem chave)". O
    retorno e a chave anteriores ficam guardados no registro de ações do
    almoxarifado. Requisição pendente (na fila) ou já OK devolve 409.
    """
    try:
        corpo = json.loads(request.body or "{}")
    except ValueError:
        corpo = {}
    observacao = (corpo.get("observacao") or "").strip()
    chave = (corpo.get("chave") or "").strip()[:255]

    with transaction.atomic():
        solicitacao = (
            SolicitacaoRequisicao.objects.select_for_update()
            .select_related("item", "funcionario", "cc", "classe_requisicao")
            .filter(pk=solicitacao_id)
            .first()
        )
        if solicitacao is None:
            return JsonResponse({"status": "erro", "mensagem": "Requisição não encontrada."}, status=404)
        rpa_atual = (solicitacao.rpa or "").strip()
        if _enviando_agora(rpa_atual):
            return JsonResponse({
                "status": "erro",
                "mensagem": "Esta requisição está sendo enviada ao Innovaro agora. Aguarde e atualize a página.",
            }, status=409)
        if not rpa_atual or rpa_atual.upper() == "OK":
            return JsonResponse({
                "status": "erro",
                "mensagem": (
                    "Esta requisição já está OK. Atualize a página." if rpa_atual
                    else "Esta requisição está na fila do robô; aguarde o processamento. Atualize a página."
                ),
            }, status=409)

        rpa_anterior = solicitacao.rpa
        chave_anterior = solicitacao.chave_innovaro
        chave_final = chave or chave_anterior or None

        usuario = request.user.get_full_name() or request.user.username
        motivo = (
            f"Confirmada OK no ERP pela tela Log do robô em "
            f"{timezone.localtime().strftime('%d/%m/%Y %H:%M')} por {usuario}"
            f"{f' (chave {chave_final})' if chave_final else ' (sem chave)'}."
        )
        if observacao:
            motivo += f" Obs: {observacao}"

        RegistroAcaoSolicitacaoAlmox.objects.create(
            tipo_solicitacao="requisicao",
            acao="confirmado_ok",
            solicitacao_id_original=solicitacao.pk,
            motivo=motivo,
            payload={
                "item": f"{solicitacao.item.codigo} - {solicitacao.item.nome}",
                "quantidade": str(solicitacao.quantidade),
                "funcionario": str(solicitacao.funcionario),
                "cc": str(solicitacao.cc),
                "classe_requisicao": str(solicitacao.classe_requisicao),
                "rpa_anterior": rpa_anterior,
                "chave_innovaro_anterior": chave_anterior,
                "chave_innovaro": chave_final,
            },
            usuario=request.user,
        )

        solicitacao.rpa = "OK"
        solicitacao.chave_innovaro = chave_final
        solicitacao.save(update_fields=["rpa", "chave_innovaro"])

    return JsonResponse({
        "status": "ok",
        "mensagem": (
            f"Requisição #{solicitacao_id} confirmada OK no ERP"
            f"{f' (chave {chave_final})' if chave_final else ' (sem chave)'}."
        ),
        "chave": chave_final or "",
        "linha": _linha_por_id(solicitacao_id),
    })


# --- Envio direto ao Innovaro (API criaBaixada) pela tela ---
# As requisições daqui já foram entregues (data_entrega preenchida) e ficaram
# pendentes ou com erro no robô. Enquanto envia, o retorno começa com
# "VERIFICAR" para o robô (que ainda pode estar ligado) não pegar a mesma
# requisição; se o envio morrer no meio, ela aparece em "Verificar no ERP".
PREFIXO_ENVIANDO_TELA = "VERIFICAR - ENVIANDO AO INNOVARO desde "
PREFIXO_VERIFICAR_API = "VERIFICAR NO INNOVARO:"
LIMITE_ENVIO = timedelta(minutes=2)


def _pode_enviar_q():
    """Entregue, sem chave e pendente (sem retorno) ou com erro."""
    sem_retorno = Q(rpa__isnull=True) | Q(rpa="")
    com_erro = ~Q(rpa__iexact="OK") & ~Q(rpa__istartswith="VERIFICAR")
    sem_chave = Q(chave_innovaro__isnull=True) | Q(chave_innovaro="")
    return Q(data_entrega__isnull=False) & sem_chave & (sem_retorno | com_erro)


def _enviando_agora(rpa):
    """True se outro envio pela tela começou há menos de LIMITE_ENVIO."""
    rpa = rpa or ""
    if not rpa.startswith(PREFIXO_ENVIANDO_TELA):
        return False
    try:
        desde = datetime.fromisoformat(rpa[len(PREFIXO_ENVIANDO_TELA):])
    except ValueError:
        return False
    return timezone.now() - desde < LIMITE_ENVIO


@login_required
@require_POST
def api_log_robo_enviar_innovaro(request, solicitacao_id):
    """Lança no Innovaro, pela API, uma requisição pendente ou com erro.

    Reserva a requisição (só uma pessoa envia cada uma) e chama
    ``innovaro_requisicao.lancar``, que antes de criar procura a marca
    [CMGPROD#id] no Innovaro para não lançar duas vezes. Resultado:
    OK (rpa='OK' e chave), erro (volta a "Erro" com a mensagem do Innovaro)
    ou incerto (vai para "Verificar no ERP").
    """
    if not innovaro_requisicao.habilitada():
        return JsonResponse({
            "status": "erro",
            "mensagem": "O envio ao Innovaro pela API não está configurado neste servidor.",
        }, status=400)

    reservada = SolicitacaoRequisicao.objects.filter(_pode_enviar_q(), pk=solicitacao_id).update(
        chave_innovaro="PROCESSANDO",
        rpa=PREFIXO_ENVIANDO_TELA + timezone.now().isoformat(),
    )
    if not reservada:
        atual = SolicitacaoRequisicao.objects.filter(pk=solicitacao_id).values(
            "rpa", "chave_innovaro", "data_entrega"
        ).first()
        if atual is None:
            return JsonResponse({"status": "erro", "mensagem": "Requisição não encontrada."}, status=404)
        rpa = (atual["rpa"] or "").strip()
        if _enviando_agora(rpa):
            msg = f"A requisição #{solicitacao_id} já está sendo enviada por outro usuário. Aguarde."
        elif rpa.upper() == "OK":
            msg = f"A requisição #{solicitacao_id} já está lançada no Innovaro. Atualize a página."
        elif rpa.upper().startswith("VERIFICAR"):
            msg = (f"A requisição #{solicitacao_id} está em \"Verificar no ERP\": confira no Innovaro e use "
                   "\"Manual\" ou \"Retornar à fila\" antes de enviar de novo.")
        elif not atual["data_entrega"]:
            msg = f"A requisição #{solicitacao_id} ainda não foi entregue."
        else:
            msg = (f"A requisição #{solicitacao_id} já tem chave no Innovaro "
                   f"({atual['chave_innovaro']}). Atualize a página.")
        return JsonResponse({"status": "erro", "mensagem": msg, "linha": _linha_por_id(solicitacao_id)},
                            status=409)

    solicitacao = SolicitacaoRequisicao.objects.select_related(
        "item", "funcionario", "cc", "classe_requisicao"
    ).get(pk=solicitacao_id)
    usuario = request.user.get_full_name() or request.user.username
    quando = timezone.localtime().strftime("%d/%m/%Y %H:%M")

    try:
        chave = innovaro_requisicao.lancar(solicitacao)
    except innovaro_requisicao.RequisicaoRecusada as exc:
        solicitacao.rpa = f"ERRO: {exc}"
        solicitacao.chave_innovaro = None
        solicitacao.save(update_fields=["rpa", "chave_innovaro"])
        return JsonResponse({
            "status": "erro", "situacao": "erro",
            "mensagem": f"O Innovaro não lançou a requisição #{solicitacao_id}: {exc}",
            "linha": _linha_por_id(solicitacao_id),
        }, status=502)
    except Exception as exc:  # ResultadoIncerto ou falha inesperada: pode ter gravado
        print(f"[Innovaro requisicao #{solicitacao_id} (log robô)] incerto: {exc!r}")
        solicitacao.rpa = f"{PREFIXO_VERIFICAR_API} {quando} | enviada por {usuario} pela tela Log do robô | {exc}"
        solicitacao.chave_innovaro = None
        solicitacao.save(update_fields=["rpa", "chave_innovaro"])
        return JsonResponse({
            "status": "erro", "situacao": "verificar",
            "mensagem": (f"O Innovaro não respondeu a tempo para a requisição #{solicitacao_id}: ela pode "
                         "ter sido lançada. Foi para \"Verificar no ERP\": confira no Innovaro."),
            "linha": _linha_por_id(solicitacao_id),
        }, status=502)

    solicitacao.rpa = "OK"
    solicitacao.chave_innovaro = str(chave)
    solicitacao.save(update_fields=["rpa", "chave_innovaro"])
    RegistroAcaoSolicitacaoAlmox.objects.create(
        tipo_solicitacao="requisicao",
        acao="envio_api",
        solicitacao_id_original=solicitacao.pk,
        motivo=f"Lançada no Innovaro pela API na tela Log do robô em {quando} por {usuario} (chave {chave}).",
        payload={
            "item": f"{solicitacao.item.codigo} - {solicitacao.item.nome}",
            "quantidade": str(solicitacao.quantidade),
            "funcionario": str(solicitacao.funcionario),
            "cc": str(solicitacao.cc),
            "classe_requisicao": str(solicitacao.classe_requisicao),
            "chave_innovaro": str(chave),
        },
        usuario=request.user,
    )
    return JsonResponse({
        "status": "ok", "situacao": "ok", "chave": str(chave),
        "mensagem": f"Requisição #{solicitacao_id} lançada no Innovaro (chave {chave}).",
        "linha": _linha_por_id(solicitacao_id),
    })


def _em_erro(rpa):
    """Situação "erro": tem retorno do robô, não é OK nem VERIFICAR."""
    rpa = (rpa or "").strip().upper()
    return bool(rpa) and rpa != "OK" and not rpa.startswith("VERIFICAR")


def _label_item(item):
    return f"{item.codigo} - {item.nome}"


@login_required
def api_log_robo_editar(request, solicitacao_id):
    """Corrige quantidade, item e classe de uma requisição com erro.

    GET devolve os dados atuais para o formulário. POST grava a correção e
    devolve a requisição para a fila do robô (sem retorno e sem chave), para
    ele lançar de novo com os dados corrigidos. Só vale para requisição com
    erro: em VERIFICAR o robô pode já ter lançado no ERP (confira e use
    "Confirmar OK" ou "Retornar à fila"). O antes e o depois ficam no
    registro de ações do almoxarifado.
    """
    if request.method == "GET":
        sol = (
            SolicitacaoRequisicao.objects.select_related("item", "classe_requisicao")
            .filter(pk=solicitacao_id).first()
        )
        if sol is None:
            return JsonResponse({"status": "erro", "mensagem": "Requisição não encontrada."}, status=404)
        return JsonResponse({
            "id": sol.pk,
            "editavel": _em_erro(sol.rpa),
            "rpa": sol.rpa or "",
            "quantidade": sol.quantidade,
            "item": {"id": sol.item_id, "label": _label_item(sol.item)},
            "classe_id": sol.classe_requisicao_id,
            "classes": list(ClasseRequisicao.objects.order_by("nome").values("id", "nome")),
        })
    if request.method != "POST":
        return JsonResponse({"status": "erro", "mensagem": "Método não permitido."}, status=405)

    try:
        corpo = json.loads(request.body or "{}")
    except ValueError:
        corpo = {}
    observacao = (corpo.get("observacao") or "").strip()
    try:
        quantidade = float(str(corpo.get("quantidade", "")).replace(",", "."))
    except ValueError:
        quantidade = 0
    if not quantidade or quantidade <= 0:
        return JsonResponse({"status": "erro", "mensagem": "Informe uma quantidade maior que zero."}, status=400)
    item = ItensSolicitacao.objects.filter(pk=corpo.get("item_id") or 0, ativo=True).first()
    if item is None:
        return JsonResponse({"status": "erro", "mensagem": "Selecione um item ativo."}, status=400)
    classe = ClasseRequisicao.objects.filter(pk=corpo.get("classe_id") or 0).first()
    if classe is None:
        return JsonResponse({"status": "erro", "mensagem": "Selecione a classe."}, status=400)

    with transaction.atomic():
        sol = (
            SolicitacaoRequisicao.objects.select_for_update()
            .select_related("item", "funcionario", "cc", "classe_requisicao")
            .filter(pk=solicitacao_id)
            .first()
        )
        if sol is None:
            return JsonResponse({"status": "erro", "mensagem": "Requisição não encontrada."}, status=404)
        if not _em_erro(sol.rpa):
            return JsonResponse({
                "status": "erro",
                "mensagem": "Esta requisição não está mais com erro. Atualize a página.",
            }, status=409)

        antes = {
            "item": _label_item(sol.item),
            "quantidade": str(sol.quantidade),
            "classe_requisicao": str(sol.classe_requisicao),
        }
        depois = {
            "item": _label_item(item),
            "quantidade": str(quantidade),
            "classe_requisicao": str(classe),
        }
        alteracoes = [
            f"{rotulo}: {antes[campo]} -> {depois[campo]}"
            for campo, rotulo in (("item", "item"), ("quantidade", "quantidade"), ("classe_requisicao", "classe"))
            if antes[campo] != depois[campo]
        ]

        usuario = request.user.get_full_name() or request.user.username
        motivo = (
            f"Editada e retornada para a fila do robô pela tela Log do robô em "
            f"{timezone.localtime().strftime('%d/%m/%Y %H:%M')} por {usuario}. "
            + ("; ".join(alteracoes) + "." if alteracoes else "Sem alteração nos dados.")
        )
        if observacao:
            motivo += f" Obs: {observacao}"

        RegistroAcaoSolicitacaoAlmox.objects.create(
            tipo_solicitacao="requisicao",
            acao="edicao",
            solicitacao_id_original=sol.pk,
            motivo=motivo,
            payload={
                "antes": antes,
                "depois": depois,
                "funcionario": str(sol.funcionario),
                "cc": str(sol.cc),
                "rpa_anterior": sol.rpa,
                "chave_innovaro_anterior": sol.chave_innovaro,
            },
            usuario=request.user,
        )

        sol.item = item
        sol.quantidade = quantidade
        sol.classe_requisicao = classe
        sol.rpa = None
        sol.chave_innovaro = None
        sol.save(update_fields=["item", "quantidade", "classe_requisicao", "rpa", "chave_innovaro"])

    return JsonResponse({
        "status": "ok",
        "mensagem": f"Requisição #{solicitacao_id} corrigida e devolvida para a fila do robô.",
        "linha": _linha_por_id(solicitacao_id),
    })


@login_required
def api_log_robo_tentativas(request, solicitacao_id):
    tentativas = _executar(
        f"""
        SELECT t.id, t.execucao_id, t.item, t.quantidade, t.classe, t.matricula, t.cc,
               t.chave_erp, t.iniciado_em, t.finalizado_em, t.duracao_ms, t.resultado,
               t.etapa_falha, t.mensagem_erro, t.texto_modal, t.screenshot,
               e.maquina, e.versao
        FROM {LOG_SCHEMA}.tentativa t
        LEFT JOIN {LOG_SCHEMA}.execucao e ON e.id = t.execucao_id
        WHERE t.solicitacao_id = %s
        ORDER BY t.id DESC
        """,
        [solicitacao_id],
    )
    ids = [t["id"] for t in tentativas]
    eventos_por_tentativa = {}
    if ids:
        for ev in _executar(
            f"""SELECT tentativa_id, criado_em, nivel, mensagem, detalhe
                FROM {LOG_SCHEMA}.evento
                WHERE tentativa_id = ANY(%s)
                ORDER BY criado_em, id""",
            [ids],
        ):
            eventos_por_tentativa.setdefault(ev["tentativa_id"], []).append({
                "criado_em": timezone_hms(ev["criado_em"]),
                "nivel": ev["nivel"],
                "mensagem": ev["mensagem"],
                "detalhe": ev["detalhe"] or "",
            })

    sol = SolicitacaoRequisicao.objects.filter(pk=solicitacao_id).values("rpa", "chave_innovaro").first() or {}
    rpa_atual = sol.get("rpa") or ""

    return JsonResponse({
        "solicitacao_id": solicitacao_id,
        "verificar": rpa_atual.upper().startswith("VERIFICAR"),
        # VERIFICAR ou erro: o usuário pode confirmar OK no ERP
        "pendencia": bool(rpa_atual.strip()) and rpa_atual.strip().upper() != "OK",
        "erro": _em_erro(rpa_atual),
        "rpa": rpa_atual,
        "chave": sol.get("chave_innovaro") or "",
        "tentativas": [
            {
                **{k: t[k] for k in ("id", "execucao_id", "item", "classe", "matricula", "cc",
                                     "chave_erp", "duracao_ms", "resultado", "etapa_falha",
                                     "mensagem_erro", "texto_modal", "screenshot", "maquina", "versao")},
                "quantidade": float(t["quantidade"]) if t["quantidade"] is not None else None,
                "iniciado_em": _fmt_dt(t["iniciado_em"]),
                "finalizado_em": _fmt_dt(t["finalizado_em"]),
                "eventos": eventos_por_tentativa.get(t["id"], []),
            }
            for t in tentativas
        ],
    })


def timezone_hms(valor):
    if not valor:
        return ""
    from django.utils import timezone
    return timezone.localtime(valor).strftime("%d/%m %H:%M:%S")
