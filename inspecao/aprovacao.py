"""Aprovação de saída não conforme (destino "Aprovação" na inspeção).

Usado pela estamparia e pela serra/usinagem: o salvamento da inspeção cria o
pedido (criar_pedido_*), a aba "Aprovação" lista e o gestor decide (decidir).
"""
from django.db import transaction
from django.utils import timezone

from core.permissoes import tem_subacesso

from .models import AprovacaoNaoConforme, Reinspecao

DESTINO_APROVACAO = "aprovacao"

# Tela (nome da RotaAcesso da página) -> setores que ela mostra
TELAS = {
    "estamparia": ("estamparia",),
    "serra-usinagem": ("serra", "usinagem"),
}
TELA_DO_SETOR = {setor: tela for tela, setores in TELAS.items() for setor in setores}


def subacesso_aprovar(tela):
    return f"inspecao/{tela}#aprovar-nao-conforme"


def pode_aprovar(user, tela):
    return tem_subacesso(user, subacesso_aprovar(tela))


ROTULOS_DESTINO = {"retrabalho": "Retrabalho", "sucata": "Sucata", DESTINO_APROVACAO: "Aprovação"}


def rotulo_destino(destino, aprovacao=None):
    """Destino para exibir no histórico, com a situação da aprovação quando houver."""
    rotulo = ROTULOS_DESTINO.get((destino or "").lower(), destino or "")
    if aprovacao is None:
        return rotulo
    if aprovacao.status == AprovacaoNaoConforme.STATUS_PENDENTE:
        return f"{rotulo} (pendente)"
    if aprovacao.status == AprovacaoNaoConforme.STATUS_APROVADO:
        return f"{rotulo} (aprovada)"
    return f"{rotulo} (reprovada na aprovação)"


def aprovacao_da_nc(nc):
    """A AprovacaoNaoConforme da não conformidade, ou None (OneToOne reverso)."""
    try:
        return nc.aprovacao
    except AprovacaoNaoConforme.DoesNotExist:
        return None


def criar_pedido_estamparia(inspecao, nao_conformidade, inspetor):
    """Pedido para uma DadosNaoConformidade da estamparia com destino "aprovacao"."""
    if nao_conformidade.destino != DESTINO_APROVACAO or nao_conformidade.qt_nao_conformidade <= 0:
        return None
    return AprovacaoNaoConforme.objects.create(
        inspecao=inspecao,
        setor="estamparia",
        nc_estamparia=nao_conformidade,
        quantidade=nao_conformidade.qt_nao_conformidade,
        solicitado_por=inspetor,
    )


def criar_pedido_serra_usinagem(inspecao, nao_conformidade, inspetor):
    """Pedido para uma CausasNaoConformidade da serra/usinagem com destino "aprovacao"."""
    if (nao_conformidade.destino or "").lower() != DESTINO_APROVACAO or nao_conformidade.quantidade <= 0:
        return None
    return AprovacaoNaoConforme.objects.create(
        inspecao=inspecao,
        setor="serra" if inspecao.pecas_ordem_serra_id else "usinagem",
        nc_serra_usinagem=nao_conformidade,
        quantidade=nao_conformidade.quantidade,
        solicitado_por=inspetor,
    )


class DecisaoInvalida(Exception):
    def __init__(self, mensagem, erros=None, status=400):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.erros = erros or {}
        self.status = status


def decidir(aprovacao_id, user, decisao, destino=None, observacao=""):
    """Aprova ou reprova um pedido pendente. Reprovado vira sucata ou retrabalho
    (destino escolhido pelo gestor), que passa a ser o destino da não
    conformidade; retrabalho manda a inspeção para a aba Reinspeção."""
    observacao = (observacao or "").strip()
    if decisao not in ("aprovar", "reprovar"):
        raise DecisaoInvalida("Decisão inválida.")
    erros = {}
    if decisao == "reprovar" and destino not in ("sucata", "retrabalho"):
        erros["destino"] = "Escolha sucata ou retrabalho."
    if not observacao:
        erros["observacao"] = "Informe o motivo da decisão."
    if erros:
        raise DecisaoInvalida("Corrija os campos destacados.", erros=erros)
    if len(observacao) > 500:
        raise DecisaoInvalida(
            "Corrija os campos destacados.", erros={"observacao": "Use no máximo 500 caracteres."}
        )

    with transaction.atomic():
        aprovacao = (
            AprovacaoNaoConforme.objects.select_for_update()
            .filter(pk=aprovacao_id)
            .first()
        )
        if aprovacao is None:
            raise DecisaoInvalida("Pedido de aprovação não encontrado.", status=404)
        if not pode_aprovar(user, TELA_DO_SETOR[aprovacao.setor]):
            raise DecisaoInvalida("Sem permissão para aprovar saída não conforme.", status=403)
        if aprovacao.status != AprovacaoNaoConforme.STATUS_PENDENTE:
            raise DecisaoInvalida(
                f"Este pedido já foi {aprovacao.get_status_display().lower()}. Atualize a lista.",
                status=409,
            )

        aprovacao.decidido_por = user
        aprovacao.decidido_em = timezone.now()
        aprovacao.observacao = observacao
        if decisao == "aprovar":
            aprovacao.status = AprovacaoNaoConforme.STATUS_APROVADO
        else:
            aprovacao.status = AprovacaoNaoConforme.STATUS_REPROVADO
            aprovacao.destino_reprovado = destino
            nc = aprovacao.nc_estamparia or aprovacao.nc_serra_usinagem
            nc.destino = destino
            nc.save(update_fields=["destino"])
            if destino == "retrabalho":
                _abrir_reinspecao(aprovacao.inspecao)
        aprovacao.save()
    return aprovacao


def _abrir_reinspecao(inspecao):
    # A tela usa uma Reinspecao por inspeção: reaproveita (reabrindo) se já existir
    reinspecao = Reinspecao.objects.filter(inspecao=inspecao).order_by("-id").first()
    if reinspecao is None:
        Reinspecao.objects.create(inspecao=inspecao, reinspecionado=False)
    elif reinspecao.reinspecionado:
        reinspecao.reinspecionado = False
        reinspecao.save(update_fields=["reinspecionado"])
