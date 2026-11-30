"""Saldo real do estoque (planilha do ERP) x contagem do inventário.

Planilha (o cabeçalho pode estar nas primeiras linhas; colunas em qualquer
ordem; nomes comparados sem acento/maiúsculas/símbolos):

    Depósito - Almoxarifado | Classe Recursos | Recursos ( Código - Descrição )
    | Unid. Medida | Etapa | Saldo | Custo#Total | Custo#Médio

O cruzamento é por almoxarifado + código + etapa (a etapa vem no mesmo
formato nos dois lados, ex.: "60037864(ordem: 1 processo: S C Serras)").
Do lado da contagem soma todas as linhas da chave (listas e subdivisões
diferentes do mesmo almoxarifado); vale a recontagem quando houver.
"""
import re
from collections import OrderedDict
from decimal import Decimal, InvalidOperation

from .importacao import (
    LINHAS_PROCURA_CABECALHO,
    MAXIMO_ERROS,
    ErroImportacao,
    _chave_coluna,
    _codigo,
    _ler_tabela,
    _texto,
)

COLUNAS_SALDO = {
    'setor': ('Depósito - Almoxarifado', {
        'depositoalmoxarifado', 'depositoalmozarifado', 'deposito', 'almoxarifado', 'almox',
    }),
    'classe': ('Classe Recursos', {'classerecursos', 'classerecurso', 'classe'}),
    'recurso': ('Recursos (Código - Descrição)', {
        'recursoscodigodescricao', 'recursocodigodescricao', 'recursos', 'recurso',
    }),
    'unidade': ('Unid. Medida', {'unidmedida', 'unidademedida', 'unidade', 'unid', 'um'}),
    'etapa': ('Etapa', {'etapa'}),
    'saldo': ('Saldo', {'saldo'}),
    'custo_total': ('Custo Total', {'custototal'}),
    'custo_medio': ('Custo Médio', {'customedio'}),
}
OBRIGATORIAS_SALDO = ('setor', 'recurso', 'saldo')


def _numero(valor):
    """'1.234,56' / '20,00' / '20.5' / 20.0 -> Decimal; vazio -> None."""
    texto = _texto(valor).replace(' ', '')
    if not texto:
        return None
    if ',' in texto:  # formato brasileiro: ponto de milhar, vírgula decimal
        texto = texto.replace('.', '').replace(',', '.')
    try:
        return Decimal(texto)
    except InvalidOperation:
        raise ValueError(texto)


def _normalizar_codigo(codigo):
    # código numérico de 5 dígitos perdeu o zero à esquerda no Excel
    return '0' + codigo if re.fullmatch(r'\d{5}', codigo) else codigo


def _achar_cabecalho(tabela):
    for indice in range(min(LINHAS_PROCURA_CABECALHO, len(tabela))):
        colunas = {}
        for posicao, valor in enumerate(tabela.iloc[indice].tolist()):
            chave = _chave_coluna(valor)
            for campo, (_, apelidos) in COLUNAS_SALDO.items():
                if chave in apelidos and campo not in colunas:
                    colunas[campo] = posicao
        if all(campo in colunas for campo in OBRIGATORIAS_SALDO):
            return indice, colunas
    raise ErroImportacao(
        'Cabeçalho não encontrado. A planilha de saldo precisa das colunas '
        'Depósito - Almoxarifado, Recursos (Código - Descrição) e Saldo.'
    )


def ler_planilha_saldo(arquivo):
    """Devolve (linhas, avisos). linhas: dicts com setor, classe, codigo,
    descricao, unidade, etapa, saldo, custo_total, custo_medio. Linhas com a
    mesma chave (almox + código + etapa) são somadas. Erros levantam
    ErroImportacao (nada é importado)."""
    tabela = _ler_tabela(arquivo)
    if tabela.empty:
        raise ErroImportacao('A planilha está vazia.')
    linha_cabecalho, colunas = _achar_cabecalho(tabela)

    agrupadas = OrderedDict()
    erros, somadas = [], 0
    for indice in range(linha_cabecalho + 1, len(tabela)):
        bruta = tabela.iloc[indice].tolist()
        numero = indice + 1
        valor = lambda campo: bruta[colunas[campo]] if campo in colunas else ''
        setor, recurso = _texto(valor('setor')), _texto(valor('recurso'))
        if not setor and not recurso:
            continue
        if not setor or not recurso:
            erros.append(f'Linha {numero}: falta {"o almoxarifado" if not setor else "o recurso (código - descrição)"}.')
            continue

        codigo, _, descricao = recurso.partition(' - ')
        codigo = _normalizar_codigo(_codigo(codigo))
        if not codigo or len(codigo) > 60:
            erros.append(f'Linha {numero}: código inválido em "{recurso[:60]}".')
            continue

        try:
            saldo = _numero(valor('saldo'))
            custo_total = _numero(valor('custo_total'))
            custo_medio = _numero(valor('custo_medio'))
        except ValueError as erro:
            erros.append(f'Linha {numero}: número inválido "{erro}".')
            continue

        etapa = _texto(valor('etapa'))[:100]
        chave = (setor.lower(), codigo.lower(), etapa.lower())
        if chave in agrupadas:
            # mesma chave em mais de uma linha (ex.: lotes): soma
            somadas += 1
            atual = agrupadas[chave]
            atual['saldo'] += saldo or 0
            if custo_total is not None:
                atual['custo_total'] = (atual['custo_total'] or 0) + custo_total
            continue
        agrupadas[chave] = {
            'setor': setor[:100],
            'classe': _texto(valor('classe'))[:120],
            'codigo': codigo,
            'descricao': _texto(descricao)[:255],
            'unidade': _texto(valor('unidade'))[:20],
            'etapa': etapa,
            'saldo': saldo or Decimal(0),
            'custo_total': custo_total,
            'custo_medio': custo_medio,
        }

    if erros:
        total = len(erros)
        detalhes = erros[:MAXIMO_ERROS]
        if total > MAXIMO_ERROS:
            detalhes.append(f'... e mais {total - MAXIMO_ERROS} erro(s).')
        raise ErroImportacao(
            f'A planilha tem {total} linha(s) com problema. Corrija e envie de novo; nada foi importado.',
            detalhes,
        )
    if not agrupadas:
        raise ErroImportacao('Nenhum saldo encontrado abaixo do cabeçalho.')

    linhas = list(agrupadas.values())
    for linha in linhas:
        # linhas somadas: custo médio = total / saldo
        if linha['custo_total'] is not None and linha['saldo']:
            linha['custo_medio'] = (linha['custo_total'] / linha['saldo']).quantize(Decimal('0.000001'))
    return linhas, somadas


# ---------------------------------------------------------------------------
# Cruzamento
# ---------------------------------------------------------------------------

SITUACOES = OrderedDict([
    ('divergente', 'Divergente'),
    ('ok', 'Confere'),
    ('parcial', 'Contagem parcial'),
    ('nao_contado', 'Não contado'),
    ('sem_saldo', 'Sem saldo no ERP'),
    ('fora_lista', 'Fora das listas'),
])


def _valor_contado(item):
    # vale a recontagem quando houver
    if item['recontagem'] is not None:
        return item['recontagem']
    return item['quantidade']


def cruzar(inventario):
    """Lista de linhas do cruzamento (uma por almoxarifado + código + etapa),
    juntando saldo do ERP e contagem. Situação:
    - fora_lista: tem saldo no ERP, mas nenhuma linha nas listas de contagem
    - sem_saldo: está nas listas, mas não tem saldo no ERP
    - nao_contado / parcial: nenhuma / só parte das linhas foi contada
    - ok / divergente: tudo contado, igual / diferente do saldo"""
    linhas = OrderedDict()

    def linha(setor, codigo, etapa):
        chave = (setor.lower(), codigo.lower(), etapa.lower())
        if chave not in linhas:
            linhas[chave] = {
                'setor': setor, 'codigo': codigo, 'etapa': etapa,
                'descricao': '', 'unidade': '', 'classe': '',
                'saldo': None, 'custo_medio': None, 'custo_total': None,
                'contado': Decimal(0), 'linhas_lista': 0, 'linhas_contadas': 0, 'listas': [],
                # lista (local) -> contado nela; o mesmo código pode estar em
                # mais de um local do almoxarifado
                'locais': OrderedDict(),
            }
        return linhas[chave]

    for s in inventario.saldos.values(
        'setor', 'codigo', 'etapa', 'descricao', 'unidade', 'classe', 'saldo', 'custo_medio', 'custo_total'
    ):
        dados = linha(s['setor'], s['codigo'], s['etapa'])
        dados.update(
            descricao=s['descricao'], unidade=s['unidade'], classe=s['classe'],
            saldo=(dados['saldo'] or 0) + s['saldo'],
            custo_medio=s['custo_medio'], custo_total=s['custo_total'],
        )

    for item in inventario.itens_contagem.values(
        'setor', 'codigo', 'etapa', 'descricao', 'celula', 'fora_da_lista', 'quantidade', 'recontagem'
    ):
        dados = linha(item['setor'], item['codigo'], item['etapa'])
        dados['linhas_lista'] += 1
        if not dados['descricao']:
            dados['descricao'] = item['descricao']
        lista = 'Fora da lista' if item['fora_da_lista'] else item['celula']
        if lista not in dados['listas']:
            dados['listas'].append(lista)
        local = dados['locais'].setdefault(lista, {'linhas': 0, 'contadas': 0, 'contado': Decimal(0)})
        local['linhas'] += 1
        valor = _valor_contado(item)
        if valor is not None:
            dados['linhas_contadas'] += 1
            dados['contado'] += valor
            local['contadas'] += 1
            local['contado'] += valor

    resultado = []
    for dados in linhas.values():
        tem_saldo = dados['saldo'] is not None
        if not dados['linhas_lista']:
            situacao = 'fora_lista'
        elif not tem_saldo:
            situacao = 'sem_saldo'
        elif not dados['linhas_contadas']:
            situacao = 'nao_contado'
        elif dados['linhas_contadas'] < dados['linhas_lista']:
            situacao = 'parcial'
        elif dados['contado'] == dados['saldo']:
            situacao = 'ok'
        else:
            situacao = 'divergente'
        saldo = dados['saldo'] or Decimal(0)
        contado = dados['contado'] if dados['linhas_contadas'] else None
        diferenca = (contado - saldo) if contado is not None else None
        custo = dados['custo_medio']
        dados.update(
            situacao=situacao,
            contado=contado,
            diferenca=diferenca,
            valor_diferenca=(diferenca * custo).quantize(Decimal('0.01')) if diferenca is not None and custo is not None else None,
        )
        resultado.append(dados)
    resultado.sort(key=lambda d: (d['setor'].lower(), d['codigo'].lower(), d['etapa'].lower()))
    return resultado


def por_local(linhas):
    """Uma linha por local (lista) de cada item: o contado é o do local; o
    saldo do ERP, a diferença e a situação continuam sendo do item (soma dos
    locais) e se repetem nas linhas do mesmo item. Item só no ERP (fora das
    listas) fica numa linha sem local."""
    resultado = []
    for dados in linhas:
        locais = dados['locais'] or {'': None}
        for lista, local in locais.items():
            linha = dict(dados)
            linha.update(
                local=lista,
                total_locais=len(dados['locais']),
                contado_local=(local['contado'] if local and local['contadas'] else None),
                linhas_local=local['linhas'] if local else 0,
                contadas_local=local['contadas'] if local else 0,
            )
            resultado.append(linha)
    return resultado


def resumo_cruzamento(linhas):
    por_situacao = {chave: 0 for chave in SITUACOES}
    valor_sobra = valor_falta = Decimal(0)
    for dados in linhas:
        por_situacao[dados['situacao']] += 1
        if dados['situacao'] == 'divergente' and dados['valor_diferenca'] is not None:
            if dados['valor_diferenca'] > 0:
                valor_sobra += dados['valor_diferenca']
            else:
                valor_falta += dados['valor_diferenca']
    return {
        'total': len(linhas),
        'por_situacao': por_situacao,
        'valor_sobra': valor_sobra,
        'valor_falta': valor_falta,
    }
