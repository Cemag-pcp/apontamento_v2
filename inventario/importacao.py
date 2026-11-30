"""Leitura da planilha da lista de contagem:
Lista | Almoxarifado | Código | Descrição | Etapa | Subdivisão
(Etapa e Subdivisão são opcionais; os nomes antigos Setor | Célula continuam
aceitos; no banco Lista = celula e Almoxarifado = setor.)

A coluna Lista pode trazer o nome da lista ou o nº dela (ex.: 21); com o nº,
a linha vai para a lista cadastrada com aquele nº no inventário.

Aceita .xlsx, .xls e .csv (separado por ";" ou ","). O cabeçalho pode estar em
qualquer uma das primeiras linhas e as colunas podem vir em qualquer ordem; os
nomes são comparados sem acento e sem diferenciar maiúsculas.
"""
import io
import re
import unicodedata

import pandas as pd

COLUNAS = {
    'setor': ('Almoxarifado', {'almoxarifado', 'almox', 'setor'}, 100),
    'celula': ('Lista', {'lista', 'celula'}, 100),
    'codigo': ('Código', {'codigo', 'cod', 'codigodapeca', 'codigodoitem', 'item'}, 60),
    'descricao': ('Descrição', {'descricao', 'desc', 'descricaodapeca', 'descricaodoitem'}, 255),
    'etapa': ('Etapa', {'etapa'}, 100),
    'subdivisao': ('Subdivisão', {'subdivisao', 'subdiv'}, 100),
}
OBRIGATORIAS = ('setor', 'celula', 'codigo')
LINHAS_PROCURA_CABECALHO = 10
MAXIMO_ERROS = 30


class ErroImportacao(Exception):
    def __init__(self, mensagem, detalhes=None):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.detalhes = detalhes or []


def _chave_coluna(valor):
    texto = unicodedata.normalize('NFKD', str(valor or '')).encode('ascii', 'ignore').decode()
    return re.sub(r'[^a-z0-9]', '', texto.lower())


def _texto(valor):
    texto = ' '.join(str(valor if valor is not None else '').split())
    return '' if texto.lower() == 'nan' else texto


def _codigo(valor):
    texto = _texto(valor)
    # código numérico que o Excel guardou como número decimal (1234.0)
    return texto[:-2] if re.fullmatch(r'\d+\.0', texto) else texto


def _ler_tabela(arquivo):
    nome = (arquivo.name or '').lower()
    conteudo = arquivo.read()
    try:
        if nome.endswith('.csv'):
            for codificacao in ('utf-8-sig', 'cp1252', 'latin-1'):  # latin-1 nunca falha
                try:
                    texto = conteudo.decode(codificacao)
                    break
                except UnicodeDecodeError:
                    continue
            return pd.read_csv(
                io.StringIO(texto), header=None, dtype=str, sep=None, engine='python',
                keep_default_na=False, skip_blank_lines=False,
            )
        if nome.endswith('.xlsx') or nome.endswith('.xlsm'):
            return pd.read_excel(io.BytesIO(conteudo), header=None, dtype=str, engine='openpyxl')
        if nome.endswith('.xls'):
            return pd.read_excel(io.BytesIO(conteudo), header=None, dtype=str, engine='xlrd')
    except Exception as erro:  # arquivo corrompido, senha, formato trocado...
        raise ErroImportacao(f'Não foi possível ler a planilha ({erro.__class__.__name__}).')
    raise ErroImportacao('Formato não aceito. Envie um arquivo .xlsx, .xls ou .csv.')


def _achar_cabecalho(tabela):
    """Devolve (índice da linha do cabeçalho, {campo: índice da coluna})."""
    for indice in range(min(LINHAS_PROCURA_CABECALHO, len(tabela))):
        colunas = {}
        for posicao, valor in enumerate(tabela.iloc[indice].tolist()):
            chave = _chave_coluna(valor)
            for campo, (_, apelidos, _) in COLUNAS.items():
                if chave in apelidos and campo not in colunas:
                    colunas[campo] = posicao
        if all(campo in colunas for campo in OBRIGATORIAS):
            return indice, colunas
    raise ErroImportacao(
        'Cabeçalho não encontrado. A planilha precisa das colunas Almoxarifado, Lista, Código e Descrição.'
    )


def chave_item(valores):
    """Identidade do item na lista: o mesmo código pode se repetir em
    etapa/subdivisão diferente."""
    return tuple(
        (valores.get(campo) or '').lower()
        for campo in ('setor', 'celula', 'codigo', 'etapa', 'subdivisao')
    )


def ler_planilha_contagem(arquivo, listas_por_numero=None):
    """Lê e valida a planilha. Devolve (linhas, repetidas):
    - linhas: dicts com setor, celula, codigo, descricao, etapa e subdivisao;
    - repetidas: avisos das linhas retiradas por repetir uma anterior (mesma
      lista + código + etapa + subdivisão). Fica a primeira ocorrência.
    Outros problemas levantam ErroImportacao (nada é importado se houver erro).

    listas_por_numero: {nº: (almoxarifado, lista)} das listas cadastradas,
    para a coluna Lista vir com o nº em vez do nome."""
    listas_por_numero = listas_por_numero or {}
    tabela = _ler_tabela(arquivo)
    if tabela.empty:
        raise ErroImportacao('A planilha está vazia.')
    linha_cabecalho, colunas = _achar_cabecalho(tabela)

    linhas, erros, repetidas, vistos = [], [], [], {}
    for indice in range(linha_cabecalho + 1, len(tabela)):
        bruta = tabela.iloc[indice].tolist()
        numero = indice + 1  # número da linha como aparece no Excel
        valores = {
            campo: (_codigo if campo == 'codigo' else _texto)(bruta[colunas[campo]]) if campo in colunas else ''
            for campo in COLUNAS
        }
        if not any(valores.values()):
            continue

        faltando = [COLUNAS[c][0] for c in OBRIGATORIAS if not valores[c]]
        if faltando:
            erros.append(f'Linha {numero}: falta {", ".join(faltando)}.')
            continue

        # Lista pelo nº: troca pelo nome cadastrado (e confere o almoxarifado)
        if re.fullmatch(r'\d+(\.0)?', valores['celula']):
            numero_lista = int(float(valores['celula']))
            cadastrada = listas_por_numero.get(numero_lista)
            if cadastrada is None:
                erros.append(f'Linha {numero}: a lista nº {numero_lista} não está cadastrada neste inventário.')
                continue
            almox, nome_lista = cadastrada
            if valores['setor'].lower() != almox.lower():
                erros.append(
                    f'Linha {numero}: a lista nº {numero_lista} ({nome_lista}) é do almoxarifado '
                    f'"{almox}", não "{valores["setor"]}".'
                )
                continue
            valores['setor'], valores['celula'] = almox, nome_lista
        grandes = [f'{COLUNAS[c][0]} (máx. {COLUNAS[c][2]})' for c in COLUNAS if len(valores[c]) > COLUNAS[c][2]]
        if grandes:
            erros.append(f'Linha {numero}: texto grande demais em {", ".join(grandes)}.')
            continue

        # linha repetida: retira (fica a primeira) em vez de recusar a planilha
        chave = chave_item(valores)
        if chave in vistos:
            onde = ' / '.join(filter(None, (valores['celula'], valores['etapa'], valores['subdivisao'])))
            repetidas.append(
                f'Linha {numero}: código {valores["codigo"]} em {onde} '
                f'(repete a linha {vistos[chave]}).'
            )
            continue
        vistos[chave] = numero
        linhas.append(valores)

    if erros:
        total = len(erros)
        detalhes = erros[:MAXIMO_ERROS]
        if total > MAXIMO_ERROS:
            detalhes.append(f'... e mais {total - MAXIMO_ERROS} erro(s).')
        raise ErroImportacao(
            f'A planilha tem {total} linha(s) com problema. Corrija e envie de novo; nada foi importado.',
            detalhes,
        )
    if not linhas:
        raise ErroImportacao('Nenhum item encontrado abaixo do cabeçalho.')
    return linhas, repetidas
