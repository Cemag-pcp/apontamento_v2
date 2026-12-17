"""Grava a entrada de NF na planilha "AL-005-000 (Controle de Entrada de notas)".

A linha usada é a primeira, depois do cabeçalho, com a coluna B (Data) vazia.
Só as colunas digitadas são preenchidas; as de fórmula (Fornecedor, Situação do
frete, Mat. Inspeção?, Classe, GCF, Inspeção e Responsável) não são tocadas.
"""
import logging
from datetime import date

from django.conf import settings
from django.db import connection, transaction
from django.db.models import F
from django.utils.timezone import now

from core_almox.models import EntradaNF

logger = logging.getLogger(__name__)

ABA_GID = 0
# Colunas digitadas, em blocos: entre eles ficam as colunas de fórmula
BLOCOS = (("B", "E"), ("G", "G"), ("K", "M"), ("O", "P"))
_TRAVA_PLANILHA = 5005000  # pg_advisory_xact_lock: um lançamento por vez
_EPOCA_PLANILHA = date(1899, 12, 30)


class ErroPlanilha(Exception):
    """Falha com mensagem pronta para o usuário."""


def _abrir_aba():
    import gspread
    from core.utils import get_google_credentials

    planilha_id = settings.ENTRADA_NF_PLANILHA_ID
    if not planilha_id:
        raise ErroPlanilha("A gravação na planilha está desligada neste ambiente.")
    credenciais = get_google_credentials()
    if credenciais is None:
        raise ErroPlanilha("Credenciais do Google não encontradas.")
    gc = gspread.service_account_from_dict(credenciais)
    gc.set_timeout((5, 25))
    return gc.open_by_key(planilha_id).get_worksheet_by_id(ABA_GID)


def _serial(dia):
    """Data como número de série da planilha (a coluna B é formatada como data)."""
    return (dia - _EPOCA_PLANILHA).days


def _ler_linhas(aba):
    """{nº da linha: [B, C, D, E, G, K, L, M, O, P]} a partir da linha 1."""
    faixas = aba.batch_get(
        [f"{ini}1:{fim}" for ini, fim in BLOCOS], value_render_option="UNFORMATTED_VALUE"
    )
    larguras = [ord(fim) - ord(ini) + 1 for ini, fim in BLOCOS]
    total = max((len(f) for f in faixas), default=0)
    linhas = {}
    for i in range(total):
        valores = []
        for faixa, largura in zip(faixas, larguras):
            linha = list(faixa[i]) if i < len(faixa) else []
            valores += (linha + [""] * largura)[:largura]
        linhas[i + 1] = valores
    return linhas


def _linha_do_cabecalho(linhas):
    for n in sorted(linhas)[:20]:
        if str(linhas[n][0]).strip() == "Data":
            return n
    raise ErroPlanilha("Não encontrei o cabeçalho da planilha (coluna B, \"Data\").")


def proxima_linha(linhas):
    """Primeira linha com a coluna B vazia depois do cabeçalho.

    Pula a linha em que alguém já digitou outro campo e só esqueceu a data:
    gravar nela apagaria o que a pessoa escreveu.
    """
    n = _linha_do_cabecalho(linhas) + 1
    while any(str(v).strip() for v in linhas.get(n, [])):
        n += 1
    return n


def _linha_ja_gravada(linhas, entrada):
    """Reenvio: a tentativa anterior pode ter gravado e só a resposta se perdeu."""
    de_outras = set(
        EntradaNF.objects.exclude(pk=entrada.pk)
        .filter(linha_planilha__isnull=False).values_list("linha_planilha", flat=True)
    )
    procurado = [_serial(entrada.data), entrada.numero_nf, entrada.pedido, entrada.cnpj]
    for n, valores in linhas.items():
        if n not in de_outras and [str(v).strip() for v in valores[:4]] == [str(v) for v in procurado]:
            return n
    return None


def _escrever(aba, n, entrada):
    # RAW: texto entra como texto (uma observação que comece com "=" não vira fórmula)
    aba.batch_update([
        {"range": f"B{n}:E{n}", "values": [[_serial(entrada.data), entrada.numero_nf, entrada.pedido, entrada.cnpj]]},
        {"range": f"G{n}", "values": [[entrada.tipo_material]]},
        {"range": f"K{n}:M{n}", "values": [[entrada.mat_conforme, entrada.emb_conforme, entrada.pedido_conforme]]},
        {"range": f"O{n}:P{n}", "values": [[entrada.observacao, entrada.recebedor]]},
        {"range": f"R{n}", "values": [[entrada.visto]]},
    ], value_input_option="RAW")


def _mensagem_amigavel(exc):
    if isinstance(exc, ErroPlanilha):
        return str(exc)
    texto = str(exc)
    if "protected" in texto.lower():
        return "A aba da planilha está protegida e a conta do sistema não tem permissão para editar."
    if "PERMISSION_DENIED" in texto or "403" in texto:
        return "A conta do sistema não tem permissão para editar a planilha."
    return "Não foi possível falar com a planilha do Google."


def gravar_na_planilha(entrada_id):
    """Lança a entrada na planilha. Devolve a entrada atualizada; não levanta erro:
    em falha ela fica 'pendente' com o motivo em erro_planilha."""
    # conta a tentativa antes (e fora da transação) para o reenvio saber que houve uma
    EntradaNF.objects.filter(pk=entrada_id, situacao_planilha="pendente").update(
        tentativas_planilha=F("tentativas_planilha") + 1
    )
    with transaction.atomic():
        if connection.vendor == "postgresql":
            # dois lançamentos ao mesmo tempo não podem achar a mesma linha vazia
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [_TRAVA_PLANILHA])
        entrada = EntradaNF.objects.get(pk=entrada_id)
        if entrada.situacao_planilha == "gravada":
            return entrada
        try:
            aba = _abrir_aba()
            linhas = _ler_linhas(aba)
            n = _linha_ja_gravada(linhas, entrada) if entrada.tentativas_planilha > 1 else None
            if n is None:
                n = proxima_linha(linhas)
                _escrever(aba, n, entrada)
        except Exception as exc:
            if not isinstance(exc, ErroPlanilha):
                logger.exception("Entrada de NF %s: falha ao gravar na planilha", entrada_id)
            entrada.erro_planilha = _mensagem_amigavel(exc)
            entrada.save(update_fields=["erro_planilha"])
            return entrada
        entrada.situacao_planilha = "gravada"
        entrada.linha_planilha = n
        entrada.erro_planilha = ""
        entrada.gravado_planilha_em = now()
        entrada.save(update_fields=["situacao_planilha", "linha_planilha", "erro_planilha", "gravado_planilha_em"])
    return entrada
