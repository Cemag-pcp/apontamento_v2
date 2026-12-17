"""Lançamento da requisição no Innovaro pela API criaBaixada.

Cria, aprova e baixa a requisição numa chamada só. Adaptado da seção 6 da
documentação da API de requisição do Innovaro, com os tempos encurtados: a chamada roda
dentro da requisição web, e o gunicorn de um dos serviços derruba o worker
aos 30 s. Pior caso: consulta (6 s) + envio (12 s) + nova consulta (6 s).

Cada requisição vai com a marca "[CMGPROD#<id>]" na observação. Antes de
enviar, a marca é procurada no Innovaro: se uma tentativa anterior gravou e a
resposta se perdeu, devolve a chave dela em vez de baixar o estoque de novo.
"""
import requests
from django.conf import settings
from django.utils.timezone import localtime

DEPOSITO = "Almox Central"

TIMEOUT_CONSULTA = (4, 6)  # (conexão, leitura) em segundos
TIMEOUT_ENVIO = (4, 12)


class RequisicaoRecusada(Exception):
    """O Innovaro recusou ou nada foi enviado. Pode corrigir e tentar de novo."""


class ResultadoIncerto(Exception):
    """Não dá para saber se gravou. NÃO reenviar sem conferir no Innovaro."""


def habilitada():
    return bool(settings.INNOVARO_REQUISICAO_URL and settings.INNOVARO_REQUISICAO_TOKEN)


def _url():
    return settings.INNOVARO_REQUISICAO_URL.rstrip("/")


def _headers():
    return {"Authorization": f"Bearer {settings.INNOVARO_REQUISICAO_TOKEN}"}


def _mensagem(resp):
    try:
        return resp.json().get("message") or resp.text
    except (ValueError, AttributeError):
        return resp.text


def marca(solicitacao_id):
    return f"[CMGPROD#{solicitacao_id}]"


def _substitutos():
    substitutos = {}
    for par in (settings.INNOVARO_REQUISITANTE_SUBSTITUTOS or "").split(","):
        matricula, _, valor = par.partition(":")
        if matricula.strip() and valor.strip():
            substitutos[matricula.strip()] = valor.strip()
    return substitutos


def requisitante(matricula):
    matricula = str(matricula).strip()
    return _substitutos().get(matricula, matricula)


def centro_custo_innovaro(nome):
    """Nome do centro de custo como o Innovaro conhece.

    No Innovaro todos começam com "CC " (exceto "VERIF CC PROTOTIPOS"); no
    cadastro do cmgprod alguns estão sem o prefixo ("Corte/Estamparia",
    "Depto. Pessoal"). Com um nome que o Innovaro não conhece a criaBaixada não
    cria nada e responde "Não existe(m) requisição(ões) a ser(em) aprovada(s)".
    """
    nome = " ".join((nome or "").split())
    if not nome or nome.upper().startswith(("CC ", "VERIF ")):
        return nome
    return f"CC {nome}"


def emissao_da(solicitacao):
    """Sempre a mesma data para a mesma solicitação: é por ela que a marca é procurada."""
    return localtime(solicitacao.data_solicitacao).strftime("%Y-%m-%d")


def buscar_chave(solicitacao_id, emissao):
    """Chave da requisição já gravada para a solicitação, ou None."""
    try:
        resp = requests.get(
            _url(),
            params={"emissaoInicial": emissao, "emissaoFinal": emissao},
            headers=_headers(),
            timeout=TIMEOUT_CONSULTA,
        )
    except requests.RequestException as exc:
        raise ResultadoIncerto(f"Falha ao consultar o Innovaro: {exc}") from exc
    if resp.status_code == 400 and "Nenhuma requisi" in resp.text:
        return None
    if resp.status_code != 200:
        raise ResultadoIncerto(f"Falha ao consultar o Innovaro: {_mensagem(resp)}")
    try:
        requisicoes = resp.json()["requisicoes"]
    except (ValueError, KeyError, TypeError) as exc:
        raise ResultadoIncerto(f"Resposta inesperada na consulta: {resp.text[:300]}") from exc
    for req in requisicoes:
        if marca(solicitacao_id) in (req.get("observacao") or ""):
            return req.get("chave")
    return None


def criar_requisicao_baixada(
    *, solicitacao_id, classe, quantidade, recurso, matricula, centro_custo, emissao, obs="",
):
    """Cria, aprova e baixa a requisição. Retorna a chave gerada no Innovaro.

    emissao: "AAAA-MM-DD", sempre a mesma para a mesma solicitação.
    """
    if not quantidade or quantidade <= 0:
        raise RequisicaoRecusada("A quantidade precisa ser maior que zero.")

    # Evita baixa dupla se uma tentativa anterior gravou e a resposta se perdeu.
    try:
        chave = buscar_chave(solicitacao_id, emissao)
    except ResultadoIncerto as exc:
        raise RequisicaoRecusada(f"Nada foi enviado. {exc}") from exc
    if chave:
        return chave

    corpo = {
        "deposito": DEPOSITO,
        "requisicoes": [{
            "classe": classe,
            "quantidade": quantidade,
            "recurso": recurso,
            "requisitan": requisitante(matricula),
            "ccustres": centro_custo,
            "emissao": emissao,
            "observacao": f"{marca(solicitacao_id)} {obs or ''}".strip(),
        }],
    }
    try:
        resp = requests.post(
            f"{_url()}/criaBaixada", json=corpo, headers=_headers(), timeout=TIMEOUT_ENVIO
        )
    except requests.ConnectTimeout as exc:
        # Não chegou a conectar: o pedido não saiu daqui.
        raise RequisicaoRecusada(f"Nada foi enviado. Innovaro fora do ar: {exc}") from exc
    except requests.RequestException as exc:
        # O pedido saiu e a resposta se perdeu: procura pela marca antes de desistir.
        chave = buscar_chave(solicitacao_id, emissao)
        if chave:
            return chave
        raise ResultadoIncerto(f"Sem resposta do Innovaro: {exc}") from exc

    if 400 <= resp.status_code < 500:
        mensagem = _mensagem(resp)
        if "a ser(em) aprovada" in str(mensagem):
            # Nada foi criado: algum dado não existe no Innovaro.
            mensagem = (
                f"{mensagem} O Innovaro não criou a requisição: confira se o centro de custo "
                f"\"{centro_custo}\", a classe \"{classe}\", o item {recurso} e o requisitante "
                f"{requisitante(matricula)} existem no Innovaro com esses nomes."
            )
        raise RequisicaoRecusada(mensagem)
    try:
        req = resp.json()["requisicoes"][0]
        if req["movimentacoes"]:
            return req["chave"]
    except (ValueError, KeyError, IndexError, TypeError):
        pass
    raise ResultadoIncerto(f"Resposta inesperada ({resp.status_code}): {resp.text[:300]}")


def lancar(solicitacao):
    """Lança uma SolicitacaoRequisicao. Retorna a chave."""
    return criar_requisicao_baixada(
        solicitacao_id=solicitacao.id,
        classe=solicitacao.classe_requisicao.nome,
        # a quantidade que saiu de fato, quando o almox entregou diferente do pedido
        quantidade=(solicitacao.quantidade_entregue
                    if getattr(solicitacao, "quantidade_entregue", None) is not None
                    else solicitacao.quantidade),
        recurso=solicitacao.item.codigo,
        matricula=solicitacao.funcionario.matricula,
        centro_custo=centro_custo_innovaro(solicitacao.cc.nome),
        emissao=emissao_da(solicitacao),
        obs=solicitacao.obs,
    )
