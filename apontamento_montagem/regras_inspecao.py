"""Regra de quais peças da montagem geram inspeção.

Usada na finalização da ordem (apontamento_montagem.views) e na tela de
gestão das peças inspecionadas (inspecao.views.montagem), pra que as duas
sigam exatamente a mesma regra.

Uma peça finalizada gera inspeção quando:
- o código dela está em ConjuntosInspecionados (comparando pela chave:
  sem espaços, maiúsculo, sem ".0" no fim e sem zeros à esquerda); ou
- a célula é uma das CELULAS_SEMPRE_INSPECIONADAS (qualquer peça).
"""

# Comparadas em minúsculo, sem espaços nas pontas.
CELULAS_SEMPRE_INSPECIONADAS = {"serralheria", "transbordo", "roçadeira"}


def _normalizar_codigo_inspecao(valor):
    codigo = str(valor or "").strip().replace(" ", "")
    if codigo.endswith(".0"):
        codigo = codigo[:-2]
    return codigo.upper()


def _chave_codigo_inspecao(valor):
    return _normalizar_codigo_inspecao(valor).lstrip("0")


def _extrair_codigo_peca(peca_nome):
    texto = str(peca_nome or "").strip()
    if " - " in texto:
        return texto.split(" - ", maxsplit=1)[0].strip()
    if "-" in texto:
        return texto.split("-", maxsplit=1)[0].strip()
    return texto


def _extrair_descricao_peca(peca_nome):
    texto = str(peca_nome or "").strip()
    if " - " in texto:
        return texto.split(" - ", maxsplit=1)[1].strip()
    if "-" in texto:
        return texto.split("-", maxsplit=1)[1].strip()
    return ""


def celula_sempre_inspecionada(nome_celula):
    return str(nome_celula or "").strip().lower() in CELULAS_SEMPRE_INSPECIONADAS
