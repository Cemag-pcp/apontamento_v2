import pandas as pd
import numpy as np
import os
import re
import datetime
import gspread
import logging
from openpyxl import Workbook, load_workbook
from datetime import datetime, timedelta
from google.oauth2 import service_account
from dotenv import load_dotenv
from datetime import datetime, date
import time
import qrcode
import unicodedata
from io import BytesIO
from pathlib import Path
import environ
from typing import Optional
import redis, json, uuid
# import win32print

from django.core.files import File
from django.urls import reverse
from django.db.models import Max
from django.utils.timezone import now
from django.db import transaction
from django.conf import settings
from django.contrib.staticfiles import finders
from django.db.models import Max, F, Q

from apontamento_montagem.models import PecasOrdem as POM
from apontamento_pintura.models import PecasOrdem as POP
from apontamento_solda.models import PecasOrdem as POS
from core.models import Ordem
from cadastro.models import Maquina
from apontamento_exped.utils import chamar_impressora_pecas_montagem, chamar_impressora_pecas_montagem_2

import warnings
warnings.filterwarnings("ignore")

logger = logging.getLogger(__name__)

CODIGO_SUFIXOS_NORMALIZAR = ("AM", "AN", "VJ", "LC", "CE", "VM", "AV", "CO", "SA")


def normalizar_codigo_recurso_serie(valores):
    padrao = r"(" + "|".join(CODIGO_SUFIXOS_NORMALIZAR) + r")$"
    return (
        valores.astype(str)
        .str.strip()
        .str.replace(padrao, "", regex=True)
        .str.strip()
    )


def extrair_numero_serie_efetivo(row):
    return str(row.get('PED_NUMEROSERIE') or '').strip()

REDIS_URL = "redis://default:AWbmAbD4G2CfZPb3RxwuWQ4RfY7JOmxS@redis-19210.c262.us-east-1-3.ec2.redns.redis-cloud.com:19210"
QUEUE_NAME = "print-zebra"

# Carregar variáveis do arquivo .env
load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()
environ.Env.read_env(os.path.join(BASE_DIR, '.env'))

google_credentials_json={
            "type":os.environ.get('type'),
            "project_id":os.environ.get('project_id'),
            "private_key":os.environ.get('private_key'),
            "private_key_id":os.environ.get('private_key_id'),
            "client_x509_cert_url":os.environ.get('client_x509_cert_url'),
            "client_email":os.environ.get('client_email'),
            "auth_uri":os.environ.get('auth_uri'),
            "auth_provider_x509_cert_url":os.environ.get('auth_provider_x509_cert_url'),
            "universe_domain":os.environ.get('universe_domain'),
            "client_id":os.environ.get('client_id'),
            "token_uri":os.environ.get('token_uri'),
        }

if google_credentials_json["private_key"] and "\\n" in google_credentials_json["private_key"]:
    google_credentials_json["private_key"] = google_credentials_json["private_key"].replace("\\n", "\n")

scope = ['https://www.googleapis.com/auth/spreadsheets',
         "https://www.googleapis.com/auth/drive"]

# google_credentials_json["private_key"] = google_credentials_json["private_key"].replace("\\n", "\n")
# google_credentials_json["private_key"] = google_credentials_json["private_key"]#.replace(" ", "\n")

name_sheet = 'Bases para sequenciamento'

worksheet1 = 'Base_Carretas'
worksheet2 = 'Carga_Vendas'

# Conexao com o Google Sheets feita sob demanda: antes era aberta no import do
# modulo, o que impedia o Django de subir sem credencial do Google.
_sh = None

def _get_records(nome_aba):
    """Le uma aba da planilha como lista de dicts (mesmo formato do get_all_records).

    Com GSHEETS_LOCAL_FILE definido no .env, le de um .xlsx local
    (planilha simulada para desenvolvimento).
    """
    arquivo_local = os.environ.get('GSHEETS_LOCAL_FILE')
    if arquivo_local:
        caminho = Path(arquivo_local)
        if not caminho.is_absolute():
            caminho = BASE_DIR / caminho
        df = pd.read_excel(caminho, sheet_name=nome_aba, dtype=str).fillna('')
        return df.to_dict(orient='records')

    global _sh
    if _sh is None:
        credentials = service_account.Credentials.from_service_account_info(google_credentials_json, scopes=scope)
        _sh = gspread.authorize(credentials).open(name_sheet)
    return _sh.worksheet(nome_aba).get_all_records()

def get_data_from_sheets():
    """Carrega os dados das planilhas e retorna como DataFrames."""
    list1 = _get_records(worksheet1)
    list2 = _get_records(worksheet2)

    # Transformando em dataframes
    base_carretas = pd.DataFrame(list1)
    base_carga = pd.DataFrame(list2)

    return base_carretas, base_carga

def get_base_carreta(carretas: Optional[list] = None):

    """Carrega os dados das planilhas e retorna como DataFrames."""
    list1 = _get_records(worksheet1)

    # Transformando em dataframes
    base_carretas = pd.DataFrame(list1)

    if carretas:
        base_carretas = base_carretas[base_carretas['Recurso'].isin(carretas)]

    return base_carretas

def buscar_celulas(carretas):
    if not carretas:
        return []

    base_carretas = get_base_carreta()
    if base_carretas.empty:
        return []

    def _normalizar_nome_coluna(nome):
        texto = unicodedata.normalize("NFKD", str(nome))
        texto_ascii = texto.encode("ascii", "ignore").decode("ascii").strip().lower()
        if texto_ascii:
            return re.sub(r"[^a-z]", "", texto_ascii)
        return re.sub(r"[^a-z]", "", str(nome).strip().lower())

    coluna_recurso = next(
        (col for col in base_carretas.columns if _normalizar_nome_coluna(col) == "recurso"),
        None,
    )
    coluna_celula = next(
        (
            col
            for col in base_carretas.columns
            if _normalizar_nome_coluna(col) in {"celula", "clula"}
        ),
        None,
    )

    if not coluna_recurso or not coluna_celula:
        return []

    recursos = pd.Series(carretas, dtype="string").fillna("").astype(str).str.strip()
    recursos = normalizar_codigo_recurso_serie(recursos)
    recursos = recursos.apply(lambda x: "0" + x if len(x) == 5 else x)
    recursos = {recurso for recurso in recursos.tolist() if recurso}

    if not recursos:
        return []

    base_filtrada = base_carretas.copy()
    base_filtrada[coluna_recurso] = base_filtrada[coluna_recurso].astype(str).str.strip()
    base_filtrada[coluna_recurso] = normalizar_codigo_recurso_serie(base_filtrada[coluna_recurso])
    base_filtrada[coluna_recurso] = base_filtrada[coluna_recurso].apply(
        lambda x: "0" + x if len(x) == 5 else x
    )

    return (
        base_filtrada[base_filtrada[coluna_recurso].isin(recursos)][coluna_celula]
        .dropna()
        .astype(str)
        .str.strip()
        .loc[lambda serie: serie != ""]
        .unique()
    )

def tratando_dados(base_carretas, base_carga, data_carga, cliente=None, carga=None):

    ##### Tratando datas######

    # base_carretas, base_carga = get_data_from_sheets()

    dados_carga = base_carga
    dados_carreta = base_carretas

    dados_carga['PED_RECURSO.CODIGO'] = dados_carga['PED_RECURSO.CODIGO'].apply(lambda x: "0" + str(x) if len(str(x))==5 else str(x))
    dados_carreta['Recurso'] = dados_carreta['Recurso'].apply(lambda x: "0" + str(x) if len(str(x))==5 else str(x))

    base_carga = base_carga[['UF','Carga','Cidade','PED_PESSOA.CODIGO','PED_NUMEROSERIE','PED_PREVISAOEMISSAODOC','PED_RECURSO.CODIGO', 'PED_QUANTIDADE']]
    base_carga['PED_PREVISAOEMISSAODOC'] = pd.to_datetime(
        base_carga['PED_PREVISAOEMISSAODOC'], format='%d/%m/%Y', errors='coerce')
    
    # filtrando
    base_carga = base_carga[base_carga['PED_PREVISAOEMISSAODOC'] == data_carga]
    if carga:
        base_carga = base_carga[base_carga['Carga'] == carga]

    if cliente:
        base_carga = base_carga[base_carga['PED_PESSOA.CODIGO'] == cliente]

    # base_carga['Ano'] = base_carga['PED_PREVISAOEMISSAODOC'].dt.strftime('%Y')
    base_carga['PED_PREVISAOEMISSAODOC'] = base_carga.PED_PREVISAOEMISSAODOC.dt.strftime(
        '%d/%m/%Y')

    #### renomeando colunas#####
    base_carga = base_carga.rename(columns={'PED_PREVISAOEMISSAODOC': 'Datas',
                                            'PED_RECURSO.CODIGO': 'Recurso',
                                            'PED_QUANTIDADE': 'Qtde'})

    ##### Valores nulos######

    base_carga.dropna(inplace=True)
    base_carga.reset_index(drop=True)

    # base_carga[base_carga['Recurso'] == '034830CO']

    today = datetime.now()
    ts = pd.Timestamp(today)
    today = today.strftime('%d/%m/%Y')

    return dados_carreta,base_carga

def consultar_carretas(data_inicial, data_final):
    dados_detalhados = consultar_carretas_detalhado(data_inicial, data_final)

    agrupado = {}
    for row in dados_detalhados["cargas"]:
        chave = (row["data_carga"], row["codigo_recurso"], row["carga"])
        if chave not in agrupado:
            agrupado[chave] = {
                "data_carga": row["data_carga"],
                "codigo_recurso": row["codigo_recurso"],
                "quantidade": 0.0,
                "presente_no_carreta": row["presente_no_carreta"],
                "carga": row["carga"],
                "cliente": row["cliente_codigo"]
            }
        agrupado[chave]["quantidade"] += float(row["quantidade"] or 0)
        if row["presente_no_carreta"] == "✅":
            agrupado[chave]["presente_no_carreta"] = "✅"

    return {
        "cargas": list(agrupado.values()),
        "celulas": dados_detalhados["celulas"],
    }


def consultar_carretas_detalhado(
    data_inicial,
    data_final,
    incluir_sheet_rows_sem_numero_serie=None,
):
    dados_carreta, dados_carga = get_data_from_sheets()
    incluir_sheet_rows_sem_numero_serie = {
        int(sheet_row_index)
        for sheet_row_index in (incluir_sheet_rows_sem_numero_serie or [])
    }
    dados_carga_crua = dados_carga.copy()
    dados_carreta['Recurso'] = dados_carreta['Recurso'].astype(str)

    try:
        datas_carga_crua = pd.to_datetime(
            dados_carga_crua['PED_PREVISAOEMISSAODOC'],
            format="%d/%m/%Y",
            errors='coerce'
        )
        dados_carga_crua = dados_carga_crua.reset_index(drop=True)
        dados_carga_crua['sheet_row_index'] = dados_carga_crua.index + 2
        dados_carga_crua_periodo = dados_carga_crua[
            (datas_carga_crua >= data_inicial) &
            (datas_carga_crua <= data_final)
        ].copy()
        dataframe_cru_texto = dados_carga_crua_periodo.to_string()
        logger.warning(
            "buscar-carretas-base | sheet crua apos filtro data |\n%s",
            dataframe_cru_texto
        )
        print(
            "buscar-carretas-base | sheet crua apos filtro data |\n"
            f"{dataframe_cru_texto}"
        )
    except Exception:
        logger.exception("Falha ao imprimir sheet crua apos filtro de data")

    dados_carreta['Recurso'] = normalizar_codigo_recurso_serie(dados_carreta['Recurso'])

    dados_carreta['Recurso'] = dados_carreta['Recurso'].apply(lambda x: "0" + str(x) if len(str(x)) == 5 else str(x))
    dados_carga['PED_RECURSO.CODIGO'] = dados_carga['PED_RECURSO.CODIGO'].apply(lambda x: "0" + str(x) if len(str(x)) == 5 else str(x))

    # Preserva o código original (com sigla de cor, ex: 034567VM) antes de normalizar.
    # A sigla é usada para identificar a cor na pintura e deve ser armazenada no banco.
    dados_carga['PED_RECURSO.CODIGO_ORIGINAL'] = dados_carga['PED_RECURSO.CODIGO'].copy()

    dados_carga['PED_RECURSO.CODIGO'] = normalizar_codigo_recurso_serie(dados_carga['PED_RECURSO.CODIGO'])

    dados_carga['PED_RECURSO.CODIGO'] = dados_carga['PED_RECURSO.CODIGO'].apply(
        lambda x: x.rstrip()
    )

    dados_carga['PED_PREVISAOEMISSAODOC'] = pd.to_datetime(
        dados_carga['PED_PREVISAOEMISSAODOC'], 
        format="%d/%m/%Y",
        errors='coerce'
    )
    dados_carga = dados_carga.reset_index(drop=True)
    dados_carga['sheet_row_index'] = dados_carga.index + 2
    dados_carga['PED_NUMEROSERIE_EFETIVO'] = dados_carga.apply(extrair_numero_serie_efetivo, axis=1)

    # Filtra pelo intervalo de datas e apenas produtos com número de série preenchido
    dados_carga_data = dados_carga[
        (dados_carga['PED_PREVISAOEMISSAODOC'] >= data_inicial) &
        (dados_carga['PED_PREVISAOEMISSAODOC'] <= data_final)
    ].copy()

    try:
        logger.warning(
            "buscar-carretas-base | linhas apos filtro data | %s",
            dados_carga_data.to_dict(orient='records')
        )
        print("buscar-carretas-base | linhas apos filtro data |", dados_carga_data.to_dict(orient='records'))
    except Exception:
        logger.exception("Falha ao imprimir leitura da sheet apos filtro de data")

    linhas_sem_numero_serie = dados_carga_data[
        (dados_carga_data['PED_NUMEROSERIE_EFETIVO'].astype(str).str.strip() == '')
    ].copy()

    dados_carga_data_filtrada = dados_carga_data[
        (dados_carga_data['PED_NUMEROSERIE_EFETIVO'].astype(str).str.strip() != '')
    ].copy()

    if incluir_sheet_rows_sem_numero_serie:
        linhas_sem_numero_serie_selecionadas = linhas_sem_numero_serie[
            linhas_sem_numero_serie['sheet_row_index'].isin(incluir_sheet_rows_sem_numero_serie)
        ].copy()
        if not linhas_sem_numero_serie_selecionadas.empty:
            dados_carga_data_filtrada = pd.concat(
                [dados_carga_data_filtrada, linhas_sem_numero_serie_selecionadas],
                ignore_index=True,
            )

    dados_carga_data_filtrada['PED_QUANTIDADE'] = dados_carga_data_filtrada['PED_QUANTIDADE'].astype(float)

    # Agrupa os dados por data e código do recurso
    # Inclui CODIGO_ORIGINAL no groupby para manter siglas de cor separadas (ex: 034567VM ≠ 034567CO)
    carretas_unica = dados_carga_data_filtrada[
        [
            'PED_PREVISAOEMISSAODOC',
            'PED_RECURSO.CODIGO',
            'PED_RECURSO.CODIGO_ORIGINAL',
            'PED_QUANTIDADE',
            'Carga',
            'PED_PESSOA.CODIGO',
            'PED_NUMEROSERIE_EFETIVO',
        ]
    ]
    agrupado = carretas_unica.groupby(
        [
            'PED_PREVISAOEMISSAODOC',
            'PED_RECURSO.CODIGO',
            'PED_RECURSO.CODIGO_ORIGINAL',
            'Carga',
            'PED_PESSOA.CODIGO',
            'PED_NUMEROSERIE_EFETIVO',
        ],
        dropna=False,
    )['PED_QUANTIDADE'].sum().reset_index()

    # Ajusta os códigos dos recursos
    dados_carreta['Recurso'] = dados_carreta['Recurso'].apply(lambda x: "0" + str(x) if len(str(x)) == 5 else x)

    agrupado['Contém'] = agrupado['PED_RECURSO.CODIGO'].apply(
        lambda x: '✅' if x in dados_carreta['Recurso'].astype(str).values else '❌'
    )

    linhas_sem_numero_serie['Contém'] = linhas_sem_numero_serie['PED_RECURSO.CODIGO'].apply(
        lambda x: '✅' if x in dados_carreta['Recurso'].astype(str).values else '❌'
    )

    buscar_cel = buscar_celulas(
        agrupado['PED_RECURSO.CODIGO'].unique().tolist()
    )

    resultado = [
        {
            "data_carga": str(row['PED_PREVISAOEMISSAODOC'].date()),
            # Usa o código original (com sigla de cor, ex: 034567VM) para exibição e gravação no banco
            "codigo_recurso": str(row['PED_RECURSO.CODIGO_ORIGINAL']).strip(),
            "quantidade": float(row['PED_QUANTIDADE']),
            "presente_no_carreta": row['Contém'],
            "carga": row['Carga'],
            "cliente": "" if pd.isna(row['PED_PESSOA.CODIGO']) else str(row['PED_PESSOA.CODIGO']).strip(),
            "cliente_codigo": "" if pd.isna(row['PED_PESSOA.CODIGO']) else str(row['PED_PESSOA.CODIGO']).strip(),
            "numero_serie": "" if pd.isna(row['PED_NUMEROSERIE_EFETIVO']) else str(row['PED_NUMEROSERIE_EFETIVO']).strip(),
        }
        for _, row in agrupado.iterrows()
    ]

    itens_sem_numero_serie = [
        {
            "sheet_row_index": int(row["sheet_row_index"]),
            "data_carga": str(row["PED_PREVISAOEMISSAODOC"].date()),
            "codigo_recurso": str(row['PED_RECURSO.CODIGO_ORIGINAL']).strip(),
            "quantidade": float(row["PED_QUANTIDADE"] or 0),
            "presente_no_carreta": row['Contém'],
            "carga": "" if pd.isna(row['Carga']) else str(row['Carga']).strip(),
            "cliente": "" if pd.isna(row['PED_PESSOA.CODIGO']) else str(row['PED_PESSOA.CODIGO']).strip(),
            "cliente_codigo": "" if pd.isna(row['PED_PESSOA.CODIGO']) else str(row['PED_PESSOA.CODIGO']).strip(),
            "numero_serie": "",
        }
        for _, row in linhas_sem_numero_serie.iterrows()
    ]

    celulas = [{"celula": cel} for cel in buscar_cel]

    colunas_debug = [
        'sheet_row_index',
        'PED_CHCRIACAO',
        'COD_UNICO',
        'PED_PREVISAOEMISSAODOC',
        'PED_PROGRAMACA',
        'Carga',
        'PED_PESSOA.CODIGO',
        'PED_RECURSO.CODIGO',
        'PED_NUMEROSERIE',
        'PED_NUMEROSERIE_EFETIVO',
        'PED_QUANTIDADE',
    ]
    colunas_debug_existentes = [col for col in colunas_debug if col in dados_carga.columns]

    def _linhas_debug(df, limite=20):
        linhas = []
        for _, row in df[colunas_debug_existentes].head(limite).iterrows():
            linha = {}
            for coluna in colunas_debug_existentes:
                valor = row[coluna]
                if pd.isna(valor):
                    linha[coluna] = ""
                elif hasattr(valor, "strftime"):
                    linha[coluna] = valor.strftime("%Y-%m-%d")
                else:
                    linha[coluna] = str(valor).strip()
            linhas.append(linha)
        return linhas

    def _linhas_debug_completas(df):
        linhas = []
        for _, row in df[colunas_debug_existentes].iterrows():
            linha = {}
            for coluna in colunas_debug_existentes:
                valor = row[coluna]
                if pd.isna(valor):
                    linha[coluna] = ""
                elif hasattr(valor, "strftime"):
                    linha[coluna] = valor.strftime("%Y-%m-%d")
                else:
                    linha[coluna] = str(valor).strip()
            linhas.append(linha)
        return linhas

    debug = {
        "periodo_consultado": {
            "data_inicio": data_inicial.strftime("%Y-%m-%d") if hasattr(data_inicial, "strftime") else str(data_inicial),
            "data_fim": data_final.strftime("%Y-%m-%d") if hasattr(data_final, "strftime") else str(data_final),
        },
        "totais": {
            "linhas_planilha_total": int(len(dados_carga)),
            "linhas_apos_filtro_data": int(len(dados_carga_data)),
            "linhas_sem_numero_serie_no_periodo": int(len(linhas_sem_numero_serie)),
            "linhas_apos_filtro_numero_serie": int(len(dados_carga_data_filtrada)),
            "linhas_apos_groupby": int(len(agrupado)),
            "linhas_resultado": int(len(resultado)),
        },
        "codigos_unicos": {
            "apos_filtro_data": sorted(dados_carga_data['PED_RECURSO.CODIGO'].dropna().astype(str).str.strip().unique().tolist()),
            "apos_filtro_numero_serie": sorted(dados_carga_data_filtrada['PED_RECURSO.CODIGO'].dropna().astype(str).str.strip().unique().tolist()),
            "resultado": sorted({item["codigo_recurso"] for item in resultado}),
        },
        "amostras": {
            "linhas_sem_numero_serie": _linhas_debug(linhas_sem_numero_serie),
            "linhas_apos_filtro_data": _linhas_debug_completas(dados_carga_data),
            "linhas_apos_filtro_numero_serie": _linhas_debug(dados_carga_data_filtrada),
        },
    }

    return {
        "cargas": resultado,
        "itens_sem_numero_serie": itens_sem_numero_serie,
        "celulas": celulas,
        "debug": debug,
    }

def criar_array_datas(data_inicial, data_final):
    # Converte as strings de data para objetos datetime
    data_inicial = datetime.strptime(data_inicial, "%Y-%m-%d")  # Corrigido formato
    data_final = datetime.strptime(data_final, "%Y-%m-%d")  # Corrigido formato
    
    # Gera a lista de datas
    array_datas = []
    data_atual = data_inicial
    
    while data_atual <= data_final:
        # Adiciona a data atual formatada como string à lista
        array_datas.append(data_atual.strftime("%d/%m/%Y"))
        # Avança um dia
        data_atual += timedelta(days=1)
    
    return array_datas


MAPA_CORES_PINTURA = {
    "AM": "Amarelo", "AN": "Azul", "VJ": "Verde", "LJ": "Laranja Jacto",
    "LC": "Laranja", "VM": "Vermelho", "AV": "Amarelo", "CO": "Cinza", "CE": "Cinza escuro",
}


def consolidar_ordens_planejamento(ordens):
    agrupadas = {}

    for ordem in ordens:
        chave = (
            ordem.get("grupo_maquina", ""),
            str(ordem.get("data_carga", "")),
            ordem.get("setor_conjunto", "") or "",
            ordem.get("peca_nome", "") or "",
            ordem.get("cor", "") or "",
        )
        if chave not in agrupadas:
            agrupadas[chave] = {**ordem}
            continue

        agrupadas[chave]["qtd_planejada"] = int(agrupadas[chave].get("qtd_planejada", 0)) + int(
            ordem.get("qtd_planejada", 0)
        )

        if agrupadas[chave].get("carga_liberada_id") != ordem.get("carga_liberada_id"):
            agrupadas[chave]["carga_liberada_id"] = None

        if agrupadas[chave].get("carga_liberada_versao_id") != ordem.get("carga_liberada_versao_id"):
            agrupadas[chave]["carga_liberada_versao_id"] = None

    return list(agrupadas.values())


def _construir_ordens_planejamento_from_items(cargas_liberadas, setor, datas_finais_por_carga):
    """
    Gera ordens planejadas cruzando CargaLiberadaItem (banco) × Base_Carretas (Sheets).
    Substitui gerar_sequenciamento (que lia de Carga_Vendas no Sheets) para garantir
    que novos itens liberados no banco sejam incluídos no planejamento.

    Movida de cargas/views.py para cargas/utils.py pra poder ser reaproveitada tambem
    por gerar_arquivos() (garante que os arquivos impressos usem a MESMA fonte/quantidade
    que a geracao real de Ordem no sistema).
    """
    from cargas.models import CargaLiberadaVersao, CargaLiberadaItem

    base_carretas = get_base_carreta()
    base_carretas['Recurso'] = base_carretas['Recurso'].astype(str)
    base_carretas['Recurso'] = normalizar_codigo_recurso_serie(base_carretas['Recurso'])
    base_carretas['Recurso'] = base_carretas['Recurso'].apply(
        lambda x: '0' + x if len(str(x)) == 5 else str(x)
    )
    base_carretas['Qtde'] = pd.to_numeric(base_carretas['Qtde'], errors='coerce').fillna(0)

    if setor == 'pintura':
        if 'Etapa2' in base_carretas.columns:
            base_carretas = base_carretas[
                base_carretas['Etapa2'].fillna('') == 'Pintura'
            ].copy()
        colunas_carretas = ['Recurso', 'Código', 'Peca', 'Qtde', 'Célula', 'Etapa5']
    elif setor == 'solda':
        if 'Etapa3' in base_carretas.columns:
            base_carretas = base_carretas[base_carretas['Etapa3'].fillna('') != ''].copy()
        colunas_carretas = ['Recurso', 'Código', 'Peca', 'Qtde', 'Célula']
    else:  # montagem
        if 'Etapa' in base_carretas.columns:
            base_carretas = base_carretas[base_carretas['Etapa'].fillna('') != ''].copy()
        colunas_carretas = ['Recurso', 'Código', 'Peca', 'Qtde', 'Célula']

    colunas_carretas = [c for c in colunas_carretas if c in base_carretas.columns]

    # Remove apenas linhas EXATAMENTE iguais em (Recurso, Código, Peca, Célula).
    # Não usar só (Recurso, Célula) pois a mesma máquina pode produzir peças
    # diferentes na mesma célula — removeria linhas válidas.
    cols_dedup = [c for c in ['Recurso', 'Código', 'Peca', 'Célula'] if c in base_carretas.columns]
    antes_dedup = len(base_carretas)
    base_carretas = base_carretas.drop_duplicates(subset=cols_dedup).reset_index(drop=True)
    removidas_carreta = antes_dedup - len(base_carretas)
    if removidas_carreta:
        logger.warning(
            "[from_items] base_carretas | %d linhas exatamente duplicadas removidas (Recurso+Código+Peca+Célula)",
            removidas_carreta,
        )

    origens = {}  # chave: (peca_nome, celula, cor) → lista de itens que geraram a quantidade

    logger.info(
        "[from_items] setor=%s | base_carretas carregada | linhas=%d | colunas=%s",
        setor, len(base_carretas), list(base_carretas.columns),
    )

    ordens = []

    for carga_liberada in cargas_liberadas:
        data_carga_planejada = datas_finais_por_carga[carga_liberada["carga_liberada_id"]]

        # Sempre usa a versão mais alta da carga, garantindo que versões
        # antigas não sejam incluídas mesmo se o dict estiver desatualizado.
        ultima_versao_id_qs = (
            CargaLiberadaVersao.objects
            .filter(carga_liberada_id=carga_liberada["carga_liberada_id"])
            .order_by('-versao')
            .values('id')[:1]
        )
        itens_qs = CargaLiberadaItem.objects.filter(
            carga_versao_id__in=ultima_versao_id_qs
        ).values('codigo_recurso', 'quantidade', 'numero_serie')

        if not itens_qs.exists():
            logger.info("[from_items] carga=%s sem itens no banco", carga_liberada.get("carga"))
            continue

        df_itens = pd.DataFrame(list(itens_qs))

        # Deduplica por numero_serie para evitar dupla contagem caso múltiplas versões
        # sejam lidas acidentalmente (mesmo serial na versão 1 e versão 2).
        tem_serie = df_itens['numero_serie'].astype(str).str.strip().ne('')
        if tem_serie.any():
            antes = len(df_itens)
            df_itens = df_itens.drop_duplicates(subset=['codigo_recurso', 'numero_serie'])
            removidos = antes - len(df_itens)
            if removidos:
                logger.warning(
                    "[from_items] carga=%s | %d duplicatas removidas por numero_serie",
                    carga_liberada.get("carga"), removidos,
                )

        df_itens['Recurso_original'] = df_itens['codigo_recurso'].astype(str).str.strip()

        if setor == 'pintura':
            df_itens['Recurso_cor_sigla'] = df_itens['Recurso_original'].str[-2:].str.strip()
            df_itens['Recurso_cor_sigla'] = df_itens['Recurso_cor_sigla'].where(
                df_itens['Recurso_cor_sigla'].isin(MAPA_CORES_PINTURA.keys()), 'LC'
            )
            df_itens['cor'] = df_itens['Recurso_cor_sigla'].map(MAPA_CORES_PINTURA)

        df_itens['Recurso'] = normalizar_codigo_recurso_serie(df_itens['Recurso_original'])
        df_itens['Recurso'] = df_itens['Recurso'].apply(lambda x: '0' + x if len(x) == 5 else x)

        df_merged = pd.merge(df_itens, base_carretas[colunas_carretas], on='Recurso', how='left')

        df_merged = df_merged.dropna(subset=['Código', 'Peca', 'Célula']).copy()

        if df_merged.empty:
            logger.warning("[from_items] carga=%s | merge vazio apos dropna", carga_liberada.get("carga"))
            continue

        df_merged['Qtde_total'] = (
            pd.to_numeric(df_merged['quantidade'], errors='coerce').fillna(0).astype(int) *
            pd.to_numeric(df_merged['Qtde'], errors='coerce').fillna(0).astype(int)
        )

        df_merged = df_merged[df_merged['Qtde_total'] > 0].copy()

        df_merged['Código'] = (
            df_merged['Código'].fillna('').astype(str).str.strip()
            .str.replace(r'\.0$', '', regex=True)
        )
        df_merged['Código'] = df_merged['Código'].apply(
            lambda x: '0' + x if len(x) == 5 else (x[:6] if len(x) == 8 else x)
        )

        # Coleta origens ANTES do groupby: cada linha do merge mostra
        # qual recurso do banco (codigo_recurso + quantidade) gerou qual subtotal
        for _, mrow in df_merged.iterrows():
            peca_nome_orig = str(mrow.get('Código', '')).strip() + " - " + str(mrow.get('Peca', '')).strip()
            celula_orig = str(mrow.get('Célula', '')).strip()
            cor_orig = str(mrow.get('cor', '')).strip() if setor == 'pintura' else ''
            chave_orig = (peca_nome_orig, celula_orig, cor_orig)
            if chave_orig not in origens:
                origens[chave_orig] = []
            origens[chave_orig].append({
                "recurso": str(mrow.get('codigo_recurso', mrow.get('Recurso', ''))),
                "quantidade_item": int(pd.to_numeric(mrow.get('quantidade', 0), errors='coerce') or 0),
                "qtde_por_unidade": int(pd.to_numeric(mrow.get('Qtde', 0), errors='coerce') or 0),
                "subtotal": int(mrow.get('Qtde_total', 0)),
                "carga": carga_liberada.get("carga", ""),
            })

        if setor == 'pintura':
            if 'Etapa5' in df_merged.columns:
                etapa5 = df_merged['Etapa5'].fillna('').str.upper()
                df_merged.loc[etapa5.str.contains('CINZA'), 'cor'] = 'Cinza'
                df_merged.loc[etapa5.str.contains('PRETO'), 'cor'] = 'Preto'

            df_final = (
                df_merged.groupby(['Código', 'Peca', 'Célula', 'cor'], as_index=False)['Qtde_total'].sum()
            )
            df_final.drop_duplicates(subset=['Código', 'cor'], inplace=True)
        else:
            df_final = (
                df_merged.groupby(['Código', 'Peca', 'Célula'], as_index=False)['Qtde_total'].sum()
            )
            df_final.drop_duplicates(subset=['Código', 'Célula'], inplace=True)

        for _, row in df_final.iterrows():
            ordens.append({
                "grupo_maquina": setor.lower(),
                "cor": row.get("cor", '') if setor == 'pintura' else '',
                "obs": "Ordem gerada automaticamente",
                "peca_nome": str(row["Código"]) + " - " + row["Peca"],
                "qtd_planejada": int(row["Qtde_total"]),
                "data_carga": data_carga_planejada.isoformat(),
                "setor_conjunto": row["Célula"],
                "carga_liberada_id": carga_liberada["carga_liberada_id"],
                "carga_liberada_versao_id": carga_liberada["carga_liberada_versao_id"],
            })

    return consolidar_ordens_planejamento(ordens), origens


def _listar_cargas_liberadas_do_dia(data_carga):
    """
    Versao de _listar_cargas_liberadas_para_planejamento (cargas/services.py)
    restrita a UMA data especifica - usada por calcular_itens_planejamento_por_data.
    """
    from django.db.models import Prefetch
    from cargas.models import CargaLiberada, CargaLiberadaVersao

    versoes_prefetch = Prefetch(
        "versoes",
        queryset=CargaLiberadaVersao.objects.order_by("-versao"),
        to_attr="versoes_ordenadas",
    )
    cargas = (
        CargaLiberada.objects.filter(data_carga=data_carga, ativo=True)
        .prefetch_related(versoes_prefetch)
        .order_by("carga_nome")
    )

    resultado = []
    for carga in cargas:
        versoes_ordenadas = getattr(carga, "versoes_ordenadas", [])
        if not versoes_ordenadas:
            continue
        ultima_versao = versoes_ordenadas[0]
        resultado.append({
            "carga_liberada_id": carga.id,
            "carga_liberada_versao_id": ultima_versao.id,
            "data_carga": carga.data_carga,
            "carga": carga.carga_nome,
            "versao": ultima_versao.versao,
        })
    return resultado


def calcular_itens_planejamento_por_data(data_carga, setor):
    """
    Retorna um DataFrame (Código, Peca, Célula, Qtde_total, cor) com as MESMAS
    quantidades que seriam usadas para gerar Ordem nesse setor/data pelo sistema
    (mesma fonte de _construir_ordens_planejamento_from_items: CargaLiberadaItem
    congelado no momento da liberacao × Base_Carretas). Usada por gerar_arquivos()
    pra garantir que o arquivo impresso sempre bata com a Ordem gerada no sistema.

    data_carga: objeto date.
    Retorna DataFrame vazio (mesmas colunas) se nao houver carga liberada nessa data.
    """
    cargas_liberadas = _listar_cargas_liberadas_do_dia(data_carga)
    if not cargas_liberadas:
        return pd.DataFrame(columns=['Código', 'Peca', 'Célula', 'Qtde_total', 'cor'])

    datas_finais_por_carga = {c['carga_liberada_id']: data_carga for c in cargas_liberadas}
    ordens, _ = _construir_ordens_planejamento_from_items(cargas_liberadas, setor, datas_finais_por_carga)

    if not ordens:
        return pd.DataFrame(columns=['Código', 'Peca', 'Célula', 'Qtde_total', 'cor'])

    linhas = []
    for o in ordens:
        codigo, _, peca = o['peca_nome'].partition(' - ')
        linhas.append({
            'Código': codigo,
            'Peca': peca,
            'Célula': o['setor_conjunto'],
            'Qtde_total': o['qtd_planejada'],
            'cor': o.get('cor', ''),
        })
    return pd.DataFrame(linhas, columns=['Código', 'Peca', 'Célula', 'Qtde_total', 'cor'])


def gerar_arquivos(data_inicial, data_final, setor, celulas_filtro=None):
    """
    celulas_filtro: lista opcional de nomes de celula pra restringir quais
    arquivos sao gerados (montagem/solda geram 1 arquivo por celula). None
    ou lista vazia = gera pra todas as celulas encontradas (comportamento
    original).
    """
    filenames = []
    celulas_filtro = set(celulas_filtro) if celulas_filtro else None

    resultado = criar_array_datas(data_inicial, data_final)
    base_carretas_original, base_carga_original = get_data_from_sheets()

    resultado = pd.to_datetime(resultado, dayfirst=True, errors='coerce')

    base_carretas_original['Recurso'] = base_carretas_original['Recurso'].astype(str)

    # base_carretas_original['Recurso'] = base_carretas_original['Recurso'].str.replace('AM', '')
    # base_carretas_original['Recurso'] = base_carretas_original['Recurso'].str.replace('AN', '')
    # base_carretas_original['Recurso'] = base_carretas_original['Recurso'].str.replace('VJ', '')
    # base_carretas_original['Recurso'] = base_carretas_original['Recurso'].str.replace('LC', '')
    # base_carretas_original['Recurso'] = base_carretas_original['Recurso'].str.replace('VM', '')
    # base_carretas_original['Recurso'] = base_carretas_original['Recurso'].str.replace('AV', '')
    # base_carretas_original['Recurso'] = base_carretas_original['Recurso'].str.replace('CO', '')

    base_carretas_original['Recurso'] = base_carretas_original['Recurso'].apply(lambda x: "0" + str(x) if len(str(x)) == 5 else str(x))
    base_carga_original['PED_RECURSO.CODIGO'] = base_carga_original['PED_RECURSO.CODIGO'].apply(lambda x: "0" + str(x) if len(str(x)) == 5 else str(x))

    # base_carga_original['PED_RECURSO.CODIGO'] = base_carga_original['PED_RECURSO.CODIGO'].str.replace('AM', '')
    # base_carga_original['PED_RECURSO.CODIGO'] = base_carga_original['PED_RECURSO.CODIGO'].str.replace('AN', '')
    # base_carga_original['PED_RECURSO.CODIGO'] = base_carga_original['PED_RECURSO.CODIGO'].str.replace('VJ', '')
    # base_carga_original['PED_RECURSO.CODIGO'] = base_carga_original['PED_RECURSO.CODIGO'].str.replace('LC', '')
    # base_carga_original['PED_RECURSO.CODIGO'] = base_carga_original['PED_RECURSO.CODIGO'].str.replace('VM', '')
    # base_carga_original['PED_RECURSO.CODIGO'] = base_carga_original['PED_RECURSO.CODIGO'].str.replace('AV', '')
    # base_carga_original['PED_RECURSO.CODIGO'] = base_carga_original['PED_RECURSO.CODIGO'].str.replace('CO', '')

    base_carga_original['PED_RECURSO.CODIGO'] = base_carga_original['PED_RECURSO.CODIGO'].apply(
        lambda x: x.rstrip()
    )

    # Ajusta colunas
    base_carga_original = base_carga_original[['PED_PREVISAOEMISSAODOC','PED_RECURSO.CODIGO', 'PED_QUANTIDADE']]

    # Converte para datetime
    base_carga_original['PED_PREVISAOEMISSAODOC'] = pd.to_datetime(
        base_carga_original['PED_PREVISAOEMISSAODOC'], format='%d/%m/%Y', dayfirst=True, errors='coerce'
    )

    # Pega apenas o ano ANTES de formatar para string
    # base_carga_original['Ano'] = base_carga_original['PED_PREVISAOEMISSAODOC'].dt.year.astype(str)

    # Formata final para o formato desejado
    # base_carga_original['PED_PREVISAOEMISSAODOC'] = base_carga_original['PED_PREVISAOEMISSAODOC'].dt.strftime('%d/%m/%Y')

    # Renomeia
    base_carga_original = base_carga_original.rename(columns={
        'PED_PREVISAOEMISSAODOC': 'Datas',
        'PED_RECURSO.CODIGO': 'Recurso',
        'PED_QUANTIDADE': 'Qtde'
    })

    base_carga_original.dropna(inplace=True)
    base_carga_original.reset_index(drop=True)

    # base_carga_original[base_carga_original['Recurso'] == 'CHASSI F6 CS M17']
    # base_carretas_original[base_carretas_original['Recurso'] == 'CHASSI F6 CS M17']

    for idx, data_escolhida in enumerate(resultado):
        data_nome_planilha = str(data_escolhida.date()).replace("/","-")
        base_carretas = base_carretas_original.copy()
        base_carga = base_carga_original.copy()

        if setor == 'pintura':

            base_carretas['Recurso'] = base_carretas['Recurso'].astype(str)
            base_carga['Recurso'] = base_carga['Recurso'].astype(str)

            # base_carga['Recurso'] = base_carga['Recurso'].str.replace('AM', '')
            # base_carga['Recurso'] = base_carga['Recurso'].str.replace('AN', '')
            # base_carga['Recurso'] = base_carga['Recurso'].str.replace('VJ', '')
            # base_carga['Recurso'] = base_carga['Recurso'].str.replace('LC', '')
            # base_carga['Recurso'] = base_carga['Recurso'].str.replace('VM', '')
            # base_carga['Recurso'] = base_carga['Recurso'].str.replace('AV', '')
            # base_carga['Recurso'] = base_carga['Recurso'].str.replace('CO', '')

            base_carretas.drop(['Etapa', 'Etapa3', 'Etapa4'], axis=1, inplace=True)

            base_carretas.drop(
                base_carretas[(base_carretas['Etapa2'] == '')].index, inplace=True)

            base_carretas = base_carretas.reset_index(drop=True)

            base_carretas = base_carretas.astype(str)
            
            for d in range(0, base_carretas.shape[0]):

                if len(base_carretas['Código'][d]) == 5:
                    base_carretas['Código'][d] = '0' + base_carretas['Código'][d]

            # separando string por "-" e adicionando no dataframe antigo
            base_carga["Recurso"] = base_carga["Recurso"].astype(str)

            tratando_coluna = base_carga["Recurso"].str.split(
                " - ", n=1, expand=True)

            base_carga['Recurso'] = tratando_coluna[0]

            # tratando cores da string

            base_carga['Recurso_cor'] = base_carga['Recurso']

            base_carga = base_carga.reset_index(drop=True)

            df_cores = pd.DataFrame({'Recurso_cor': ['AN', 'VJ', 'LJ', 'LC', 'VM', 'AV', 'sem_cor', 'CO', 'CE'],
                                    'cor': ['Azul', 'Verde', 'Laranja Jacto', 'Laranja', 'Vermelho', 'Amarelo', 'Laranja', 'Cinza', 'Cinza escuro']})

            nome_cor_para_sigla = dict(zip(df_cores['cor'], df_cores['Recurso_cor']))

            cores = ['AM', 'AN', 'VJ', 'LJ', 'LC', 'VM', 'AV', 'CO', 'CE']

            base_carga = base_carga.astype(str)

            for r in range(0, base_carga.shape[0]):
                base_carga['Recurso_cor'][r] = base_carga['Recurso_cor'][r][len(
                    base_carga['Recurso_cor'][r])-3:len(base_carga['Recurso_cor'][r])]
                base_carga['Recurso_cor'] = base_carga['Recurso_cor'].str.strip()

                if len(base_carga['Recurso_cor'][r]) > 2:
                    base_carga['Recurso_cor'][r] = base_carga['Recurso_cor'][r][1:3]

                if base_carga['Recurso_cor'][r] not in cores:
                    base_carga['Recurso_cor'][r] = "LC"

            base_carga = pd.merge(base_carga, df_cores, on=[
                                'Recurso_cor'], how='left')

            base_carga['Recurso'] = base_carga['Recurso'].str.replace(
                'AN', '')  # Azul
            base_carga['Recurso'] = base_carga['Recurso'].str.replace(
                'VJ', '')  # Verde
            base_carga['Recurso'] = base_carga['Recurso'].str.replace(
                'LC', '')  # Laranja
            base_carga['Recurso'] = base_carga['Recurso'].str.replace(
                'VM', '')  # Vermelho
            base_carga['Recurso'] = base_carga['Recurso'].str.replace(
                'AV', '')  # Amarelo
            base_carga['Recurso'] = base_carga['Recurso'].str.replace(
                'CO', '')  # Cinza
            base_carga['Recurso'] = base_carga['Recurso'].str.replace(
                'SA', '')  # SEM ADESIVO
            base_carga['Recurso'] = base_carga['Recurso'].str.replace(
                'CE', '')  # Cinza escuro

            base_carga['Recurso'] = base_carga['Recurso'].str.strip()

            datas_unique = pd.DataFrame(base_carga['Datas'].unique())

            escolha_data = (base_carga['Datas'] == str(data_escolhida.date()))
            filtro_data = base_carga.loc[escolha_data]
            print(filtro_data)

            # filtro_data['Datas'] = pd.to_datetime(filtro_data.Datas)

            # procv e trazendo as colunas que quero ver

            filtro_data = filtro_data.reset_index(drop=True)

            # for i in range(len(filtro_data)):
            #     if filtro_data['Recurso'][i][0] == '0':
            #         filtro_data['Recurso'][i] = filtro_data['Recurso'][i][1:]

            # tab_completa['Recurso'] = tab_completa['Recurso'].apply(lambda x: "0" + str(x) if len(str(x)) == 5 else x)
            filtro_data['Recurso'] = filtro_data['Recurso'].apply(lambda x: "0" + str(x)  if len(str(x)) == 5 else x)

            tab_completa = pd.merge(filtro_data, base_carretas, on=[
                                    'Recurso'], how='left')

            tab_completa['Código'] = tab_completa['Código'].astype(str)

            tab_completa = tab_completa.reset_index(drop=True)

            celulas_unique = pd.DataFrame(tab_completa['Célula'].unique())
            celulas_unique = celulas_unique.dropna(axis=0)
            celulas_unique.reset_index(drop=True)

            recurso_unique = pd.DataFrame(tab_completa['Recurso'].unique())
            recurso_unique = recurso_unique.dropna(axis=0)

            # tratando coluna de código

            for t in range(0, tab_completa.shape[0]):

                if len(tab_completa['Código'][t]) == 5:
                    tab_completa['Código'][t] = '0' + \
                        tab_completa['Código'][t][0:5]

                if len(tab_completa['Código'][t]) == 8:
                    tab_completa['Código'][t] = tab_completa['Código'][t][0:6]

            # criando coluna de quantidade total de itens

            tab_completa = tab_completa.dropna()

            tab_completa['Qtde_x'] = pd.to_numeric(
                tab_completa['Qtde_x'].astype(str).str.replace(',', '.'),
                errors='coerce'
            )
            tab_completa['Qtde_y'] = pd.to_numeric(
                tab_completa['Qtde_y'],
                errors='coerce'
            )
            tab_completa = tab_completa[
                np.isfinite(tab_completa['Qtde_x']) & np.isfinite(tab_completa['Qtde_y'])
            ]

            tab_completa['Qtde_x'] = tab_completa['Qtde_x'].astype(int)
            tab_completa['Qtde_y'] = tab_completa['Qtde_y'].astype(int)

            tab_completa['Qtde_total'] = tab_completa['Qtde_x'] * \
                tab_completa['Qtde_y']
            tab_completa = tab_completa.drop(
                columns=['Recurso', 'Qtde_x', 'Qtde_y', 'LEAD TIME', 'flag peça', 'Etapa2'])

            tab_completa = tab_completa.groupby(
                ['Código', 'Peca', 'Célula', 'Datas', 'Recurso_cor', 'cor']).sum()
            tab_completa.reset_index(inplace=True)

            # linha abaixo exclui eixo simples do sequenciamento da pintura
            # tab_completa.drop(tab_completa.loc[tab_completa['Célula']=='EIXO SIMPLES'].index, inplace=True)
            tab_completa.reset_index(inplace=True, drop=True)

            # Normaliza os valores da coluna 'Etapa5' para identificar corretamente as cores
            tab_completa.loc[tab_completa['Etapa5'].str.contains('CINZA', na=False), 'Etapa5'] = 'CINZA'
            tab_completa.loc[tab_completa['Etapa5'].str.contains('COLORIDO', na=False), 'Etapa5'] = 'COLORIDO'
            tab_completa.loc[tab_completa['Etapa5'].str.contains('PRETO', na=False), 'Etapa5'] = 'PRETO'

            # Função para definir a coluna 'Recurso_cor'
            def definir_recurso_cor(row, corPlanilha, siglaCor):
                if row['Etapa5'] == corPlanilha:
                    return row['Código'] + siglaCor
                else:
                    return row['Código'] + row['Recurso_cor']

            # Função para definir a coluna 'cor'
            def definir_cor(row, corPlanilha, returnCor):
                if row['Etapa5'] == corPlanilha:
                    return returnCor
                else:
                    return row['cor']

            # Aplicando as funções corretamente
            tab_completa['Recurso_cor'] = tab_completa.apply(lambda row: definir_recurso_cor(row, 'CINZA', 'Cinza'), axis=1)
            tab_completa['cor'] = tab_completa.apply(lambda row: definir_cor(row, 'CINZA', 'Cinza'), axis=1)

            tab_completa['Recurso_cor'] = tab_completa.apply(lambda row: definir_recurso_cor(row, 'PRETO', 'Preto'), axis=1)
            tab_completa['cor'] = tab_completa.apply(lambda row: definir_cor(row, 'PRETO', 'Preto'), axis=1)

            # Consumo de tinta

            # tab_completa = tab_completa.merge(df_consumo_pu[['Codigo item','Consumo Pó (kg)','Consumo PU (L)','Consumo Catalisador (L)']], left_on='Código', right_on='Codigo item', how='left').fillna(0)
            
            # tab_completa['Consumo Pó (kg)'] = tab_completa['Consumo Pó (kg)'] * tab_completa['Qtde_total']
            # tab_completa['Consumo PU (L)'] = tab_completa['Consumo PU (L)'] * tab_completa['Qtde_total']
            # tab_completa['Consumo Catalisador (L)'] = tab_completa['Consumo Catalisador (L)'] * tab_completa['Qtde_total']

            # consumo_po = sum(tab_completa['Consumo Pó (kg)'])
            # consumo_po = f'{round(consumo_po / 25, 2)} caixa(s)'

            # consumo_pu_litros = sum(tab_completa['Consumo Pó (kg)'])
            # consumo_pu_latas = round(consumo_pu_litros / 3.08, 2)
            # consumo_pu = f'{consumo_pu_latas} lata(s)'

            # consumo_catalisador_litros = sum(tab_completa['Consumo Catalisador (L)'])
            # consumo_catalisador_latas = round(consumo_catalisador_litros * 1000 / 400, 2)
            # consumo_cata = f'{consumo_catalisador_latas} lata(s)'

            # diluente = f'{round((consumo_pu_litros * 0.80) / 5, 2)} lata(s)'

            ###########################################################################################

            cor_unique = tab_completa['cor'].unique()
            # if idx == 0:
            #     st.write("Arquivos para download")

            # if carga_escolhida != 'Selecione':
            #     tab_completa = tab_completa[tab_completa['Carga'] == carga_escolhida]
            
            tab_completa = tab_completa.reset_index(drop=True)

            # carga_unique = tab_completa['Carga'].unique()
            file_counter = 1
            rows_per_file = 21
            
            # for carga in carga_unique:
            for i in range(len(cor_unique)):

                start_index = 0
                
                filtro_excel = (tab_completa['cor'] == cor_unique[i])
                filtrar = tab_completa.loc[filtro_excel]
                filtrar = filtrar.reset_index(drop=True)
                filtrar = filtrar.groupby(
                    ['Código', 'Peca', 'Célula', 'Datas', 'Recurso_cor', 'cor']
                ).sum().reset_index()
                filtrar.sort_values(by=['Célula'], inplace=True)
                filtrar = filtrar.reset_index(drop=True)

                arquivo_modelo = 'modelo_excel/modelo_op_pintura.xlsx'

                while start_index < len(filtrar):
                # Criar um novo Workbook para cada conjunto de 21 linhas
                # Tente encontrar o arquivo usando finders
                    caminho_modelo = finders.find(arquivo_modelo)
                    print(f"Caminho retornado pelo finder: {caminho_modelo}")
                    
                    # Se não encontrou, vamos verificar o caminho manualmente
                    if not caminho_modelo:
                        # Tente construir caminhos alternativos para localizar o arquivo
                        caminhos_possiveis = [
                            os.path.join(settings.BASE_DIR, 'cargas', 'static', 'modelo_excel', os.path.basename(arquivo_modelo)),
                            os.path.join(settings.STATIC_ROOT, 'modelo_excel', os.path.basename(arquivo_modelo)) if hasattr(settings, 'STATIC_ROOT') else None,
                            os.path.join(settings.BASE_DIR, 'staticfiles', 'modelo_excel', os.path.basename(arquivo_modelo)),
                        ]
                        
                        # Filtra para remover caminhos None
                        caminhos_possiveis = [p for p in caminhos_possiveis if p]
                        
                        # Tente cada um dos caminhos possíveis
                        for caminho in caminhos_possiveis:
                            print(f"Verificando caminho: {caminho}")
                            if os.path.exists(caminho):
                                caminho_modelo = caminho
                                print(f"Arquivo encontrado em: {caminho_modelo}")
                                break
                    
                    # Se ainda não encontrou, levante erro personalizado
                    if not caminho_modelo:
                        raise FileNotFoundError(f"Arquivo {arquivo_modelo} não encontrado em nenhum caminho conhecido")
                    
                    # Carrega o workbook
                    wb = load_workbook(caminho_modelo)
                    ws = wb.active

                    k = 9  # Início da linha no Excel

                    # Define o limite superior para as linhas deste arquivo
                    end_index = min(start_index + rows_per_file, len(filtrar))

                    # Escreve os dados no Excel para as linhas entre start_index e end_index
                    for j in range(start_index, end_index):
                        
                        cor_nome = filtrar['cor'][j]
                        sigla_cor = nome_cor_para_sigla.get(cor_nome, 'sem_cor')

                        ws['F5'] = cor_unique[i]  # nome da coluna é '0'
                        ws['AD5'] = datetime.now()  # data de hoje
                        ws['M4'] = data_escolhida  # data da carga
                        ws['B' + str(k)] = f"{str(filtrar['Código'][j])}{sigla_cor}"
                        ws['G' + str(k)] = filtrar['Peca'][j]
                        ws['AD' + str(k)] = filtrar['Qtde_total'][j]
                        ws['K3'] = "N/A"
                        ws['Q3'] = "N/A"
                        ws['AE3'] = "N/A"
                        ws['AN3'] = "N/A"
                        k += 1

                    # Salvar o arquivo com numeração sequencial
                    file_name = f"Pintura {cor_unique[i]} {data_nome_planilha} {file_counter}.xlsx"
                    wb.save(file_name)
                    filenames.append(file_name)
                    
                    # Incrementar índice e contador de arquivos
                    start_index = end_index
                    file_counter += 1

        if setor == 'montagem':

            #### criando código único#####

            codigo_unico = str(data_escolhida.date())[:2] + str(data_escolhida.date())[3:5] + str(data_escolhida.date())[6:10]

            # Mesma fonte/quantidade usada pra gerar Ordem no sistema (CargaLiberadaItem
            # congelado na liberacao × Base_Carretas), em vez de ler Carga_Vendas direto
            # da planilha - garante que o arquivo impresso bate com o que o sistema cria.
            tab_completa = calcular_itens_planejamento_por_data(data_escolhida.date(), setor)

            celulas_unique = pd.DataFrame(tab_completa['Célula'].unique())
            celulas_unique = celulas_unique.dropna(axis=0)
            if celulas_filtro:
                celulas_unique = celulas_unique[celulas_unique[0].isin(celulas_filtro)]
            celulas_unique.reset_index(inplace=True)

            hoje = datetime.now()

            file_counter = 1  # Contador de arquivos
            rows_per_file = 21  # Número máximo de linhas por arquivo
            k = 9  # Posição inicial no Excel

            for i in range(0, len(celulas_unique)):
                # Filtrar os dados para a célula atual
                filtro_excel = (tab_completa['Célula'] == celulas_unique[0][i])
                filtrar = tab_completa.loc[filtro_excel].reset_index(drop=True)

                # Verificar se o DataFrame está vazio
                if filtrar.empty:
                    continue

                # Índice inicial para controle de divisão em blocos
                start_index = 0

                arquivo_modelo = 'modelo_excel/modelo_op_montagem.xlsx'

                while start_index < len(filtrar):
                    # Criar um novo Workbook para cada conjunto de 21 linhas
                    # Tente encontrar o arquivo usando finders
                    caminho_modelo = finders.find(arquivo_modelo)
                    print(f"Caminho retornado pelo finder: {caminho_modelo}")
                    
                    # Se não encontrou, vamos verificar o caminho manualmente
                    if not caminho_modelo:
                        # Tente construir caminhos alternativos para localizar o arquivo
                        caminhos_possiveis = [
                            os.path.join(settings.BASE_DIR, 'cargas', 'static', 'modelo_excel', os.path.basename(arquivo_modelo)),
                            os.path.join(settings.STATIC_ROOT, 'modelo_excel', os.path.basename(arquivo_modelo)) if hasattr(settings, 'STATIC_ROOT') else None,
                            os.path.join(settings.BASE_DIR, 'staticfiles', 'modelo_excel', os.path.basename(arquivo_modelo)),
                        ]
                        
                        # Filtra para remover caminhos None
                        caminhos_possiveis = [p for p in caminhos_possiveis if p]
                        
                        # Tente cada um dos caminhos possíveis
                        for caminho in caminhos_possiveis:
                            print(f"Verificando caminho: {caminho}")
                            if os.path.exists(caminho):
                                caminho_modelo = caminho
                                print(f"Arquivo encontrado em: {caminho_modelo}")
                                break
                    
                    # Se ainda não encontrou, levante erro personalizado
                    if not caminho_modelo:
                        raise FileNotFoundError(f"Arquivo {arquivo_modelo} não encontrado em nenhum caminho conhecido")
                    
                    # Carrega o workbook
                    wb = load_workbook(caminho_modelo)
                    ws = wb.active

                    # Define o limite superior para as linhas deste arquivo
                    end_index = min(start_index + rows_per_file, len(filtrar))
                    k = 9  # Reseta a linha inicial para cada novo arquivo

                    # Escreve os dados no Excel para as linhas entre start_index e end_index
                    for j in range(start_index, end_index):
                        ws['G5'] = celulas_unique[0][i]  # Nome da célula
                        ws['AD5'] = hoje  # Data de hoje

                        # Gerar código único baseado na célula
                        if celulas_unique[0][i] == "EIXO COMPLETO":
                            ws['AK4'] = celulas_unique[0][i][0:3] + codigo_unico + "C"
                        elif celulas_unique[0][i] == "EIXO SIMPLES":
                            ws['AK4'] = celulas_unique[0][i][0:3] + codigo_unico + "S"
                        else:
                            ws['AK4'] = celulas_unique[0][i][0:3] + codigo_unico

                        # Preenchimento das células do Excel
                        ws['M4'] = data_escolhida  # Data da carga
                        ws['B' + str(k)] = filtrar['Código'][j]
                        ws['G' + str(k)] = filtrar['Peca'][j]
                        ws['AD' + str(k)] = filtrar['Qtde_total'][j]
                        k += 1

                    # Salvar o arquivo com numeração sequencial
                    file_name = f"Montagem {celulas_unique[0][i]} {data_nome_planilha} {file_counter}.xlsx"
                    wb.template = False
                    wb.save(file_name)
                    filenames.append(file_name)

                    # Incrementar o índice de início e o contador de arquivos
                    start_index = end_index
                    file_counter += 1

        if setor == 'solda':

            #### criando código único#####

            codigo_unico = str(data_escolhida.date())[:2] + str(data_escolhida.date())[3:5] + str(data_escolhida.date())[6:10]

            # Mesma fonte/quantidade usada pra gerar Ordem no sistema (CargaLiberadaItem
            # congelado na liberacao × Base_Carretas), em vez de ler Carga_Vendas direto
            # da planilha - garante que o arquivo impresso bate com o que o sistema cria.
            tab_completa = calcular_itens_planejamento_por_data(data_escolhida.date(), setor)

            celulas_unique = pd.DataFrame(tab_completa['Célula'].unique())
            celulas_unique = celulas_unique.dropna(axis=0)
            if celulas_filtro:
                celulas_unique = celulas_unique[celulas_unique[0].isin(celulas_filtro)]
            celulas_unique.reset_index(inplace=True)

            hoje = datetime.now()

            tab_completa = tab_completa.reset_index(drop=True)

            # carga_unique = tab_completa['Carga'].unique()

            # for carga in carga_unique:
            file_counter = 1  # Contador de arquivos
            rows_per_file = 21  # Número máximo de linhas por arquivo
            k = 9  # Posição inicial no Excel

            for i in range(0, len(celulas_unique)):
                # Filtrar os dados para a célula atual
                filtro_excel = (tab_completa['Célula'] == celulas_unique[0][i])
                filtrar = tab_completa.loc[filtro_excel].reset_index(drop=True)

                # Verificar se o DataFrame está vazio
                if filtrar.empty:
                    continue

                # Índice inicial para controle de divisão em blocos
                start_index = 0

                arquivo_modelo = 'modelo_excel/modelo_op_solda.xlsx'

                while start_index < len(filtrar):
                    # Criar um novo Workbook para cada conjunto de 21 linhas
                    # Tente encontrar o arquivo usando finders
                    caminho_modelo = finders.find(arquivo_modelo)
                    print(f"Caminho retornado pelo finder: {caminho_modelo}")
                    
                    # Se não encontrou, vamos verificar o caminho manualmente
                    if not caminho_modelo:
                        # Tente construir caminhos alternativos para localizar o arquivo
                        caminhos_possiveis = [
                            os.path.join(settings.BASE_DIR, 'cargas', 'static', 'modelo_excel', os.path.basename(arquivo_modelo)),
                            os.path.join(settings.STATIC_ROOT, 'modelo_excel', os.path.basename(arquivo_modelo)) if hasattr(settings, 'STATIC_ROOT') else None,
                            os.path.join(settings.BASE_DIR, 'staticfiles', 'modelo_excel', os.path.basename(arquivo_modelo)),
                        ]
                        
                        # Filtra para remover caminhos None
                        caminhos_possiveis = [p for p in caminhos_possiveis if p]
                        
                        # Tente cada um dos caminhos possíveis
                        for caminho in caminhos_possiveis:
                            print(f"Verificando caminho: {caminho}")
                            if os.path.exists(caminho):
                                caminho_modelo = caminho
                                print(f"Arquivo encontrado em: {caminho_modelo}")
                                break
                    
                    # Se ainda não encontrou, levante erro personalizado
                    if not caminho_modelo:
                        raise FileNotFoundError(f"Arquivo {arquivo_modelo} não encontrado em nenhum caminho conhecido")
                    
                    # Carrega o workbook
                    wb = load_workbook(caminho_modelo)
                    ws = wb.active

                    # Define o limite superior para as linhas deste arquivo
                    end_index = min(start_index + rows_per_file, len(filtrar))
                    k = 9  # Reseta a linha inicial para cada novo arquivo

                    # Escreve os dados no Excel para as linhas entre start_index e end_index
                    for j in range(start_index, end_index):
                        ws['G5'] = celulas_unique[0][i]  # Nome da célula
                        ws['AD5'] = hoje  # Data de hoje

                        # Gerar código único baseado na célula
                        if celulas_unique[0][i] == "EIXO COMPLETO":
                            ws['AK4'] = celulas_unique[0][i][0:3] + codigo_unico + "C"
                        elif celulas_unique[0][i] == "EIXO SIMPLES":
                            ws['AK4'] = celulas_unique[0][i][0:3] + codigo_unico + "S"
                        else:
                            ws['AK4'] = celulas_unique[0][i][0:3] + codigo_unico

                        # Preenchimento das células do Excel
                        ws['M4'] = data_escolhida  # Data da carga
                        ws['B' + str(k)] = filtrar['Código'][j]
                        ws['G' + str(k)] = filtrar['Peca'][j]
                        ws['AD' + str(k)] = filtrar['Qtde_total'][j]
                        k += 1

                    # Salvar o arquivo com numeração sequencial
                    file_name = f"Solda {celulas_unique[0][i]} {data_nome_planilha} {file_counter}.xlsx"
                    wb.template = False
                    wb.save(file_name)
                    filenames.append(file_name)

                    # Incrementar o índice de início e o contador de arquivos
                    start_index = end_index
                    file_counter += 1

        tab_completa = pd.concat([tab_completa, tab_completa], ignore_index=True)
    
    return filenames

def gerar_sequenciamento(data_inicial, data_final, setor, carga: Optional[str] = None, celula: Optional[str]= None):
    filenames = []

    resultado = criar_array_datas(data_inicial, data_final)
    base_carretas_original, base_carga_original = get_data_from_sheets()

    base_carretas_original['Recurso'] = base_carretas_original['Recurso'].astype(str)

    # base_carretas_original['Recurso'] = base_carretas_original['Recurso'].str.replace('AM', '')
    # base_carretas_original['Recurso'] = base_carretas_original['Recurso'].str.replace('AN', '')
    # base_carretas_original['Recurso'] = base_carretas_original['Recurso'].str.replace('VJ', '')
    # base_carretas_original['Recurso'] = base_carretas_original['Recurso'].str.replace('LC', '')
    # base_carretas_original['Recurso'] = base_carretas_original['Recurso'].str.replace('VM', '')
    # base_carretas_original['Recurso'] = base_carretas_original['Recurso'].str.replace('AV', '')
    # base_carretas_original['Recurso'] = base_carretas_original['Recurso'].str.replace('CO', '')

    base_carretas_original['Recurso'] = base_carretas_original['Recurso'].apply(lambda x: "0" + str(x) if len(str(x)) == 5 else str(x))
    base_carga_original['PED_RECURSO.CODIGO'] = base_carga_original['PED_RECURSO.CODIGO'].apply(lambda x: "0" + str(x) if len(str(x)) == 5 else str(x))

    # base_carga_original['PED_RECURSO.CODIGO'] = base_carga_original['PED_RECURSO.CODIGO'].str.replace('AM', '')
    # base_carga_original['PED_RECURSO.CODIGO'] = base_carga_original['PED_RECURSO.CODIGO'].str.replace('AN', '')
    # base_carga_original['PED_RECURSO.CODIGO'] = base_carga_original['PED_RECURSO.CODIGO'].str.replace('VJ', '')
    # base_carga_original['PED_RECURSO.CODIGO'] = base_carga_original['PED_RECURSO.CODIGO'].str.replace('LC', '')
    # base_carga_original['PED_RECURSO.CODIGO'] = base_carga_original['PED_RECURSO.CODIGO'].str.replace('VM', '')
    # base_carga_original['PED_RECURSO.CODIGO'] = base_carga_original['PED_RECURSO.CODIGO'].str.replace('AV', '')
    # base_carga_original['PED_RECURSO.CODIGO'] = base_carga_original['PED_RECURSO.CODIGO'].str.replace('CO', '')

    base_carga_original['PED_RECURSO.CODIGO'] = base_carga_original['PED_RECURSO.CODIGO'].apply(
        lambda x: x.rstrip()
    )

    resultado = pd.to_datetime(resultado, dayfirst=True, errors='coerce')

    # Ajusta colunas
    if carga:
        base_carga_original = base_carga_original[['PED_PREVISAOEMISSAODOC','PED_RECURSO.CODIGO', 'PED_QUANTIDADE', 'Carga']]
    else:
        base_carga_original = base_carga_original[['PED_PREVISAOEMISSAODOC','PED_RECURSO.CODIGO', 'PED_QUANTIDADE']]
 
    # Apenas para pintura
    if celula and setor == 'pintura':
        base_carretas_original = base_carretas_original[(base_carretas_original['Célula'] == celula) & (base_carretas_original['Etapa2'] == 'Pintura')]

    # Converte para datetime
    base_carga_original['PED_PREVISAOEMISSAODOC'] = pd.to_datetime(
        base_carga_original['PED_PREVISAOEMISSAODOC'], format='%d/%m/%Y', dayfirst=True, errors='coerce'
    )

    # Pega apenas o ano ANTES de formatar para string
    # base_carga_original['Ano'] = base_carga_original['PED_PREVISAOEMISSAODOC'].dt.year.astype(str)

    # Formata final para o formato desejado
    # base_carga_original['PED_PREVISAOEMISSAODOC'] = base_carga_original['PED_PREVISAOEMISSAODOC'].dt.strftime('%d/%m/%Y')

    # Renomeia
    base_carga_original = base_carga_original.rename(columns={
        'PED_PREVISAOEMISSAODOC': 'Datas',
        'PED_RECURSO.CODIGO': 'Recurso',
        'PED_QUANTIDADE': 'Qtde'
    })

    base_carga_original.dropna(inplace=True)
    base_carga_original.reset_index(drop=True)

    tab_resultado = pd.DataFrame() 

    for idx, data_escolhida in enumerate(resultado):
        # data_nome_planilha = data_escolhida.replace("/","-")[:5]
        base_carretas = base_carretas_original.copy()
        base_carga = base_carga_original.copy()

        if setor == "pintura":

            # =========================================================
            # 1️⃣ Padronizações iniciais
            # =========================================================
            base_carretas["Recurso"] = base_carretas["Recurso"].astype(str)
            base_carga["Recurso"] = base_carga["Recurso"].astype(str)

            # Remove colunas desnecessárias
            base_carretas = (
                base_carretas
                .drop(columns=["Etapa", "Etapa3", "Etapa4"], errors="ignore")
                .query("Etapa2 != ''")
                .reset_index(drop=True)
            )

            # Código com 6 dígitos
            base_carretas["Código"] = (
                base_carretas["Código"]
                .astype(str)
                .str.strip()
                .apply(lambda x: f"0{x}" if len(x) == 5 else x)
            )

            # =========================================================
            # 2️⃣ Tratamento de Recurso + Cor
            # =========================================================

            # Separa "12345 - algo"
            base_carga["Recurso"] = base_carga["Recurso"].str.split(" - ", n=1).str[0]

            # Extrai últimos 2 caracteres como possível sigla de cor
            base_carga["Recurso_cor"] = (
                base_carga["Recurso"]
                .str[-2:]
                .str.strip()
            )

            mapa_cores = {
                "AM": "Amarelo",
                "AN": "Azul",
                "VJ": "Verde",
                "LJ": "Laranja Jacto",
                "LC": "Laranja",
                "VM": "Vermelho",
                "AV": "Amarelo",
                "CO": "Cinza",
                "CE": "Cinza escuro",
            }

            # Se não estiver no mapa → LC
            base_carga["Recurso_cor"] = base_carga["Recurso_cor"].where(
                base_carga["Recurso_cor"].isin(mapa_cores.keys()),
                "LC"
            )

            base_carga["cor"] = base_carga["Recurso_cor"].map(mapa_cores)

            # Remove siglas da coluna recurso
            base_carga["Recurso"] = (
                base_carga["Recurso"]
                .str.replace("|".join(mapa_cores.keys()), "", regex=True)
                .str.replace("SA", "", regex=False)
                .str.strip()
            )

            # Recurso com 6 dígitos
            base_carga["Recurso"] = base_carga["Recurso"].apply(
                lambda x: f"0{x}" if len(str(x)) == 5 else x
            )

            # =========================================================
            # 3️⃣ Filtro por data e carga
            # =========================================================

            filtro_data = base_carga.loc[
                base_carga["Datas"] == str(data_escolhida.date())
            ]

            if carga:
                filtro_data = filtro_data.loc[filtro_data["Carga"] == carga]

            filtro_data = filtro_data.reset_index(drop=True)

            # =========================================================
            # 4️⃣ Merge principal
            # =========================================================

            tab_merge = pd.merge(
                filtro_data,
                base_carretas,
                on="Recurso",
                how="left",
                indicator=True,
            )

            cruzamentos = tab_merge.loc[tab_merge["_merge"] == "both"].copy()
            nao_cruzados = tab_merge.loc[tab_merge["_merge"] == "left_only"].copy()

            logger.info(
                "Sequenciamento pintura cruzamento resumo: data=%s carga=%s linhas_carga=%s carretas_base=%s cruzadas=%s sem_carreta=%s",
                data_escolhida.date(),
                carga or "todas",
                len(filtro_data),
                len(base_carretas),
                len(cruzamentos),
                len(nao_cruzados),
            )

            if not cruzamentos.empty:
                colunas_cruzamentos_log = [
                    "Datas",
                    "Recurso",
                    "Código",
                    "Peca",
                    "Célula",
                    "cor",
                    "Qtde_x",
                    "Qtde_y",
                ]
                if "Carga" in cruzamentos.columns:
                    colunas_cruzamentos_log.insert(1, "Carga")

                cruzamentos_log = (
                    cruzamentos[colunas_cruzamentos_log]
                    .drop_duplicates()
                    .sort_values(["Recurso", "Código", "Peca"])
                )
                for row in cruzamentos_log.itertuples(index=False):
                    logger.info(
                        "Sequenciamento pintura cruzado: data=%s carga=%s recurso=%s codigo=%s peca=%s celula=%s cor=%s qtd_carga=%s qtd_carreta=%s",
                        row.Datas,
                        row.Carga if hasattr(row, "Carga") else carga or "sem_carga",
                        row.Recurso,
                        row.Código,
                        row.Peca,
                        row.Célula,
                        row.cor,
                        row.Qtde_x,
                        row.Qtde_y,
                    )

            if not nao_cruzados.empty:
                colunas_nao_cruzados_log = ["Datas", "Recurso", "cor", "Qtde_x"]
                if "Carga" in nao_cruzados.columns:
                    colunas_nao_cruzados_log.insert(1, "Carga")

                nao_cruzados_log = (
                    nao_cruzados[colunas_nao_cruzados_log]
                    .drop_duplicates()
                    .sort_values(["Recurso", "Datas"])
                )
                for row in nao_cruzados_log.itertuples(index=False):
                    logger.warning(
                        "Sequenciamento pintura sem carreta: data=%s carga=%s recurso=%s cor=%s qtd_carga=%s",
                        row.Datas,
                        row.Carga if hasattr(row, "Carga") else carga or "sem_carga",
                        row.Recurso,
                        row.cor,
                        row.Qtde_x,
                    )

            tab_completa = (
                cruzamentos
                .drop(columns=["_merge"], errors="ignore")
                .dropna()
                .reset_index(drop=True)
            )

            # =========================================================
            # 5️⃣ Cálculo de quantidade total
            # =========================================================

            tab_completa["Qtde_x"] = (
                tab_completa["Qtde_x"]
                .astype(str)
                .str.replace(",", ".", regex=False)
                .astype(float)
                .astype(int)
            )

            tab_completa["Qtde_y"] = (
                tab_completa["Qtde_y"]
                .astype(float)
                .astype(int)
            )

            tab_completa["Qtde_total"] = (
                tab_completa["Qtde_x"] * tab_completa["Qtde_y"]
            )

            tab_completa = tab_completa.drop(
                columns=[
                    "Recurso",
                    "Qtde_x",
                    "Qtde_y",
                    "LEAD TIME",
                    "flag peça",
                    "Etapa2"
                ],
                errors="ignore"
            )

            # =========================================================
            # 6️⃣ Agrupamento
            # =========================================================

            group_cols = [
                "Código",
                "Peca",
                "Célula",
                "Datas",
                "Recurso_cor",
                "cor"
            ]

            if carga:
                group_cols.append("Carga")

            tab_completa = (
                tab_completa
                .groupby(group_cols, as_index=False)
                .sum()
            )

            # =========================================================
            # 7️⃣ Normalização Etapa5
            # =========================================================

            tab_completa["Etapa5"] = (
                tab_completa["Etapa5"]
                .fillna("")
                .str.upper()
            )

            tab_completa.loc[
                tab_completa["Etapa5"].str.contains("CINZA"),
                "Etapa5"
            ] = "CINZA"

            tab_completa.loc[
                tab_completa["Etapa5"].str.contains("COLORIDO"),
                "Etapa5"
            ] = "COLORIDO"

            tab_completa.loc[
                tab_completa["Etapa5"].str.contains("PRETO"),
                "Etapa5"
            ] = "PRETO"

            # =========================================================
            # 8️⃣ Ajuste final de cor conforme Etapa5
            # =========================================================

            tab_completa["Código"] = tab_completa["Código"].astype(str)
            tab_completa["Recurso_cor"] = (
                tab_completa["Código"] + tab_completa["Recurso_cor"].astype(str)
            )

            mascara_cinza = tab_completa["Etapa5"] == "CINZA"
            mascara_preto = tab_completa["Etapa5"] == "PRETO"

            tab_completa.loc[mascara_cinza, "Recurso_cor"] = (
                tab_completa.loc[mascara_cinza, "Código"] + "Cinza"
            )
            tab_completa.loc[mascara_cinza, "cor"] = "Cinza"

            tab_completa.loc[mascara_preto, "Recurso_cor"] = (
                tab_completa.loc[mascara_preto, "Código"] + "Preto"
            )
            tab_completa.loc[mascara_preto, "cor"] = "Preto"

            tab_completa = tab_completa.reset_index(drop=True)
        
        if setor == 'montagem':

            base_carretas['Código'] = base_carretas['Código'].astype(str)
            base_carretas['Recurso'] = base_carretas['Recurso'].astype(str)

            ####### retirando cores dos códigos######

            base_carga['Recurso'] = base_carga['Recurso'].astype(str)

            base_carga['Recurso'] = normalizar_codigo_recurso_serie(base_carga['Recurso'])

            ###### retirando espaco em branco####

            base_carga['Recurso'] = base_carga['Recurso'].str.strip()

            ##### excluindo colunas e linhas#####

            base_carretas.drop(['Etapa2', 'Etapa3', 'Etapa4',
                            'Etapa5'], axis=1, inplace=True)

            # & (base_carretas['Unit_Price'] < 600)].index, inplace=True)
            base_carretas.drop(
                base_carretas[(base_carretas['Etapa'] == '')].index, inplace=True)
            
            base_carretas = base_carretas.reset_index(drop=True)
            
            for i in range(len(base_carretas)):
                recurso = base_carretas.loc[i, 'Recurso']
                if len(recurso) == 5:
                    base_carretas.loc[i, 'Recurso'] = "0" + recurso

            #### criando código único#####

            # codigo_unico = data_escolhida[:2] + data_escolhida[3:5] + data_escolhida[6:10]

            #### filtrando data da carga#####

            # datas_unique = pd.DataFrame(base_carga['Datas'].unique())

            escolha_data = (base_carga['Datas'] == str(data_escolhida.date()))
            filtro_data = base_carga.loc[escolha_data]
            # filtro_data[filtro_data['Recurso'] == '034550G']

            filtrar_por_carga = bool(carga and carga != "teste")

            if filtrar_por_carga:
                filtro_data = filtro_data.loc[filtro_data['Carga'] == carga]

            filtro_data = filtro_data.reset_index(drop=True)
            filtro_data['Recurso'] = filtro_data['Recurso'].astype(str)

            for i in range(len(filtro_data)):
                recurso = filtro_data.loc[i, 'Recurso']
                if recurso and recurso[0] == '0':
                    recurso = recurso[1:]
                if len(recurso) == 5:
                    recurso = "0" + recurso
                filtro_data.loc[i, 'Recurso'] = recurso
            
            ##### juntando planilhas de acordo com o recurso#######

            tab_completa = pd.merge(filtro_data, base_carretas[[
                                    'Recurso', 'Código', 'Peca', 'Qtde', 'Célula']], on=['Recurso'], how='left')
            tab_completa = tab_completa.dropna(axis=0)

            # tab_completa[tab_completa['Recurso'] == '034550G']

            # carretas_agrupadas = filtro_data[['Recurso','Qtde']]
            # carretas_agrupadas = pd.DataFrame(filtro_data.groupby('Recurso').sum())
            # carretas_agrupadas = carretas_agrupadas[['Qtde']]

            # st.dataframe(carretas_agrupadas)

            tab_completa['Código'] = (
                tab_completa['Código']
                    .fillna('')
                    .astype(str)
                    .str.strip()
                    .str.replace(r'\.0$', '', regex=True)
            )

            def _normaliza_codigo(codigo: str) -> str:
                if len(codigo) == 5:
                    return '0' + codigo
                if len(codigo) == 8:
                    return codigo[:6]
                return codigo

            tab_completa['Código'] = tab_completa['Código'].apply(_normaliza_codigo)

            tab_completa.reset_index(inplace=True, drop=True)

            celulas_unique = pd.DataFrame(tab_completa['Célula'].unique())
            celulas_unique = celulas_unique.dropna(axis=0)
            celulas_unique.reset_index(inplace=True)

            recurso_unique = pd.DataFrame(tab_completa['Recurso'].unique())
            recurso_unique = recurso_unique.dropna(axis=0)

            # criando coluna de quantidade total de itens

            try:
                tab_completa['Qtde_x'] = tab_completa['Qtde_x'].str.replace(
                    ',', '.')
            except:
                pass

            tab_completa['Qtde_x'] = tab_completa['Qtde_x'].astype(float)
            tab_completa['Qtde_x'] = tab_completa['Qtde_x'].astype(int)

            tab_completa['Qtde_y'] = tab_completa['Qtde_y'].astype(float)
            tab_completa['Qtde_y'] = tab_completa['Qtde_y'].astype(int)

            tab_completa['Qtde_total'] = tab_completa['Qtde_x'] * \
                tab_completa['Qtde_y']

            tab_completa = tab_completa.drop(
                columns=['Recurso', 'Qtde_x', 'Qtde_y'])

            if 'Carga' in tab_completa.columns:
                tab_completa = tab_completa.groupby(
                    ['Código', 'Peca', 'Célula', 'Datas', 'Carga']).sum()
            else:
                tab_completa = tab_completa.groupby(
                    ['Código', 'Peca', 'Célula', 'Datas']).sum()

            # tab_completa1 = tab_completa[['Código','Peca','Célula','Datas','Carga','Qtde_total']]

            # tab_completa = tab_completa.groupby(
            #     ['Código', 'Peca', 'Célula', 'Datas','Carga']).sum()

            # tab_completa = tab_completa.drop_duplicates()

            tab_completa.reset_index(inplace=True)

            # tratando coluna de código e recurso

            # criando coluna de código para arquivar

            hoje = datetime.now()

            ts = pd.Timestamp(hoje)

            hoje1 = hoje.strftime('%d%m%Y')

            controle_seq = tab_completa
            controle_seq["codigo"] = hoje1 + data_escolhida.strftime('%d%m%Y')

            k = 9

            # if carga_escolhida != 'Selecione':
            #     tab_completa = tab_completa[tab_completa['Carga'] == carga_escolhida]
            
            # print(tab_completa.columns)
            # tab_completa = tab_completa.groupby(
            #     ['Código', 'Peca', 'Célula', 'Datas', 'Carga', 'PED_CHCRIACAO', 'Ano', 'codigo']).sum()
        
            tab_completa = tab_completa.reset_index(drop=True)
            # tab_completa[tab_completa['Código'] == '034550'] 
            # carga_unique = tab_completa['Carga'].unique()

            # for carga in carga_unique:
            file_counter = 1  # Contador de arquivos
            rows_per_file = 21  # Número máximo de linhas por arquivo
            k = 9  # Posição inicial no Excel

            # for i in range(0, len(celulas_unique)):
            #     # Filtrar os dados para a célula atual
            #     filtro_excel = (tab_completa['Célula'] == celulas_unique[0][i])
            #     filtrar = tab_completa.loc[filtro_excel].reset_index(drop=True)

            #     # Verificar se o DataFrame está vazio
            #     if filtrar.empty:
            #         continue

            #     # Índice inicial para controle de divisão em blocos
            #     start_index = 0

            #     while start_index < len(filtrar):
            #         # Criar um novo Workbook para cada conjunto de 21 linhas
            #         wb = Workbook()
            #         wb = load_workbook('modelo_op_montagem.xlsx')
            #         ws = wb.active

            #         # Define o limite superior para as linhas deste arquivo
            #         end_index = min(start_index + rows_per_file, len(filtrar))
            #         k = 9  # Reseta a linha inicial para cada novo arquivo

            #         # Escreve os dados no Excel para as linhas entre start_index e end_index
            #         for j in range(start_index, end_index):
            #             ws['G5'] = celulas_unique[0][i]  # Nome da célula
            #             ws['AD5'] = hoje  # Data de hoje

            #             # Gerar código único baseado na célula
            #             if celulas_unique[0][i] == "EIXO COMPLETO":
            #                 ws['AK4'] = celulas_unique[0][i][0:3] + codigo_unico + "C"
            #             elif celulas_unique[0][i] == "EIXO SIMPLES":
            #                 ws['AK4'] = celulas_unique[0][i][0:3] + codigo_unico + "S"
            #             else:
            #                 ws['AK4'] = celulas_unique[0][i][0:3] + codigo_unico

            #             # Preenchimento das células do Excel
            #             ws['M4'] = data_escolhida  # Data da carga
            #             ws['B' + str(k)] = filtrar['Código'][j]
            #             ws['G' + str(k)] = filtrar['Peca'][j]
            #             ws['AD' + str(k)] = filtrar['Qtde_total'][j]
            #             k += 1

            #         # Salvar o arquivo com numeração sequencial
            #         file_name = f"Montagem {celulas_unique[0][i]} {data_nome_planilha} {file_counter}.xlsx"
            #         wb.template = False
            #         wb.save(file_name)
            #         filenames.append(file_name)

            #         # Incrementar o índice de início e o contador de arquivos
            #         start_index = end_index
            #         file_counter += 1

            # Preparar os dados para inserção no banco de dados
            # data_formatada = datetime.strptime(data_escolhida, '%d/%m/%Y').strftime('%Y-%m-%d')
            # tab_completa['Datas'] = data_formatada
            # data_insert_sql = tab_completa[['Célula', 'Código', 'Peca', 'Qtde_total', 'Datas']].values.tolist()

            # Chamar a função de inserção
            # insert_montagem(data_formatada, data_insert_sql, check_atualizar_base_carga)

        if setor == 'solda':

            base_carretas['Código'] = base_carretas['Código'].astype(str)
            base_carretas['Recurso'] = base_carretas['Recurso'].astype(str)

            ####### retirando cores dos códigos######

            base_carga['Recurso'] = base_carga['Recurso'].astype(str)

            base_carga['Recurso'] = normalizar_codigo_recurso_serie(base_carga['Recurso'])

            ###### retirando espaco em branco####

            base_carga['Recurso'] = base_carga['Recurso'].str.strip()

            ##### excluindo colunas e linhas#####

            base_carretas.drop(['Etapa2', 'Etapa', 'Etapa4',
                            'Etapa5'], axis=1, inplace=True)

            # & (base_carretas['Unit_Price'] < 600)].index, inplace=True)
            base_carretas.drop(
                base_carretas[(base_carretas['Etapa3'] == '')].index, inplace=True)
            
            base_carretas = base_carretas.reset_index(drop=True)
            colunas_dedup_solda = [
                coluna for coluna in ['Recurso', 'Código', 'Peca', 'Qtde', 'Célula']
                if coluna in base_carretas.columns
            ]
            if colunas_dedup_solda:
                base_carretas = base_carretas.drop_duplicates(
                    subset=colunas_dedup_solda
                ).reset_index(drop=True)
            
            for i in range(len(base_carretas)):
                if len(base_carretas['Recurso'][i]) == 5:
                    base_carretas['Recurso'][i] = "0" + base_carretas['Recurso'][i]

            #### criando código único#####

            # codigo_unico = data_escolhida[:2] + data_escolhida[3:5] + data_escolhida[6:10]

            #### filtrando data da carga#####

            # datas_unique = pd.DataFrame(base_carga['Datas'].unique())

            escolha_data = (base_carga['Datas'] == str(data_escolhida.date()))
            filtro_data = base_carga.loc[escolha_data]
            # filtro_data['Datas'] = pd.to_datetime(filtro_data.Datas)

            if carga:
                filtro_data = filtro_data.loc[filtro_data['Carga'] == carga]

            filtro_data = filtro_data.reset_index(drop=True)
            filtro_data['Recurso'] = filtro_data['Recurso'].astype(str)

            for i in range(len(filtro_data)):
                if filtro_data['Recurso'][i][0] == '0':
                    filtro_data['Recurso'][i] = filtro_data['Recurso'][i][1:]
                if len(filtro_data['Recurso'][i]) == 5:
                    filtro_data['Recurso'][i] = "0" + filtro_data['Recurso'][i]
            
            ##### juntando planilhas de acordo com o recurso#######

            tab_completa = pd.merge(filtro_data, base_carretas[[
                                    'Recurso', 'Código', 'Peca', 'Qtde', 'Célula']], on=['Recurso'], how='left')
            tab_completa = tab_completa.dropna(axis=0)

            # base_carretas[base_carretas['Recurso'] == '034538M21']

            # carretas_agrupadas = filtro_data[['Recurso','Qtde']]
            # carretas_agrupadas = pd.DataFrame(filtro_data.groupby('Recurso').sum())
            # carretas_agrupadas = carretas_agrupadas[['Qtde']]

            # st.dataframe(carretas_agrupadas)

            tab_completa['Código'] = tab_completa['Código'].astype(str)

            tab_completa.reset_index(inplace=True, drop=True)

            celulas_unique = pd.DataFrame(tab_completa['Célula'].unique())
            celulas_unique = celulas_unique.dropna(axis=0)
            celulas_unique.reset_index(inplace=True)

            recurso_unique = pd.DataFrame(tab_completa['Recurso'].unique())
            recurso_unique = recurso_unique.dropna(axis=0)

            # criando coluna de quantidade total de itens

            try:
                tab_completa['Qtde_x'] = tab_completa['Qtde_x'].str.replace(
                    ',', '.')
            except:
                pass

            tab_completa['Qtde_x'] = tab_completa['Qtde_x'].astype(float)
            tab_completa['Qtde_x'] = tab_completa['Qtde_x'].astype(int)

            tab_completa['Qtde_y'] = tab_completa['Qtde_y'].astype(float)
            tab_completa['Qtde_y'] = tab_completa['Qtde_y'].astype(int)

            tab_completa['Qtde_total'] = tab_completa['Qtde_x'] * \
                tab_completa['Qtde_y']

            tab_completa = tab_completa.drop(
                columns=['Recurso', 'Qtde_x', 'Qtde_y'])

            if carga:
                tab_completa = tab_completa.groupby(
                    ['Código', 'Peca', 'Célula', 'Datas', 'Carga']).sum()
            else:
                tab_completa = tab_completa.groupby(
                    ['Código', 'Peca', 'Célula', 'Datas']).sum()

            # tab_completa1 = tab_completa[['Código','Peca','Célula','Datas','Carga','Qtde_total']]

            # tab_completa = tab_completa.groupby(
            #     ['Código', 'Peca', 'Célula', 'Datas','Carga']).sum()

            # tab_completa = tab_completa.drop_duplicates()

            tab_completa.reset_index(inplace=True)

            # tratando coluna de código e recurso

            for d in range(0, tab_completa.shape[0]):

                if len(tab_completa['Código'][d]) == 5:
                    tab_completa['Código'][d] = '0' + tab_completa['Código'][d]

            # criando coluna de código para arquivar

            hoje = datetime.now()

            ts = pd.Timestamp(hoje)

            hoje1 = hoje.strftime('%d%m%Y')

            controle_seq = tab_completa
            controle_seq["codigo"] = hoje1 + data_escolhida.strftime('%d%m%Y')

            k = 9

            # if carga_escolhida != 'Selecione':
            #     tab_completa = tab_completa[tab_completa['Carga'] == carga_escolhida]
            
            # print(tab_completa.columns)
            # tab_completa = tab_completa.groupby(
            #     ['Código', 'Peca', 'Célula', 'Datas', 'Carga', 'PED_CHCRIACAO', 'Ano', 'codigo']).sum()
        
            tab_completa = tab_completa.reset_index(drop=True)

            # carga_unique = tab_completa['Carga'].unique()

            # for carga in carga_unique:
            file_counter = 1  # Contador de arquivos
            rows_per_file = 21  # Número máximo de linhas por arquivo
            k = 9  # Posição inicial no Excel

            # for i in range(0, len(celulas_unique)):
            #     # Filtrar os dados para a célula atual
            #     filtro_excel = (tab_completa['Célula'] == celulas_unique[0][i])
            #     filtrar = tab_completa.loc[filtro_excel].reset_index(drop=True)

            #     # Verificar se o DataFrame está vazio
            #     if filtrar.empty:
            #         continue

            #     # Índice inicial para controle de divisão em blocos
            #     start_index = 0

            #     while start_index < len(filtrar):
            #         # Criar um novo Workbook para cada conjunto de 21 linhas
            #         wb = Workbook()
            #         wb = load_workbook('modelo_op_montagem.xlsx')
            #         ws = wb.active

            #         # Define o limite superior para as linhas deste arquivo
            #         end_index = min(start_index + rows_per_file, len(filtrar))
            #         k = 9  # Reseta a linha inicial para cada novo arquivo

            #         # Escreve os dados no Excel para as linhas entre start_index e end_index
            #         for j in range(start_index, end_index):
            #             ws['G5'] = celulas_unique[0][i]  # Nome da célula
            #             ws['AD5'] = hoje  # Data de hoje

            #             # Gerar código único baseado na célula
            #             if celulas_unique[0][i] == "EIXO COMPLETO":
            #                 ws['AK4'] = celulas_unique[0][i][0:3] + codigo_unico + "C"
            #             elif celulas_unique[0][i] == "EIXO SIMPLES":
            #                 ws['AK4'] = celulas_unique[0][i][0:3] + codigo_unico + "S"
            #             else:
            #                 ws['AK4'] = celulas_unique[0][i][0:3] + codigo_unico

            #             # Preenchimento das células do Excel
            #             ws['M4'] = data_escolhida  # Data da carga
            #             ws['B' + str(k)] = filtrar['Código'][j]
            #             ws['G' + str(k)] = filtrar['Peca'][j]
            #             ws['AD' + str(k)] = filtrar['Qtde_total'][j]
            #             k += 1

            #         # Salvar o arquivo com numeração sequencial
            #         file_name = f"Montagem {celulas_unique[0][i]} {data_nome_planilha} {file_counter}.xlsx"
            #         wb.template = False
            #         wb.save(file_name)
            #         filenames.append(file_name)

            #         # Incrementar o índice de início e o contador de arquivos
            #         start_index = end_index
            #         file_counter += 1

            # Preparar os dados para inserção no banco de dados
            # data_formatada = datetime.strptime(data_escolhida, '%d/%m/%Y').strftime('%Y-%m-%d')
            # tab_completa['Datas'] = data_formatada
            # data_insert_sql = tab_completa[['Célula', 'Código', 'Peca', 'Qtde_total', 'Datas']].values.tolist()

            # Chamar a função de inserção
            # insert_montagem(data_formatada, data_insert_sql, check_atualizar_base_carga)

        tab_resultado = pd.concat([tab_completa, tab_resultado], ignore_index=True)
    
    return tab_resultado

def processar_ordens_montagem(request, ordens_data, atualizacao_ordem=None, grupo_maquina='montagem'):

    print(ordens_data)

    if not ordens_data:
        return {"error": "Nenhuma ordem nova adicionada, caso tivesse ordem para ser excluída, foi excluída.", "status": 400}

    # Coletar datas únicas e validar
    try:
        datas_requisicao = set()
        for o in ordens_data:
            data_carga = o.get("data_carga")
            if data_carga:
                if isinstance(data_carga, str):
                    # Se for string, converte usando strptime
                    data_obj = datetime.strptime(data_carga, "%Y-%m-%d").date()
                elif isinstance(data_carga, (datetime, date)):
                    # Se já for datetime ou date, converte para date (se necessário)
                    data_obj = data_carga.date() if isinstance(data_carga, datetime) else data_carga
                else:
                    raise ValueError(f"Tipo inválido de data: {type(data_carga)}")
                datas_requisicao.add(data_obj)
    except Exception as e:
        print(f"Erro ao processar datas: {e}")
        return {"error": "Formato de data inválido! Use YYYY-MM-DD.", "status": 400}

    # Verifica datas já com carga
    datas_existentes = set(
        Ordem.objects.filter(data_carga__in=datas_requisicao, grupo_maquina=grupo_maquina)
        .values_list("data_carga", flat=True)
    )

    datas_bloqueadas = datas_existentes & datas_requisicao
    if not atualizacao_ordem and datas_bloqueadas:
        return {
            "error": f"Datas já com carga alocada: {', '.join(map(str, datas_bloqueadas))}",
            "status": 400
        }

    # Verifica máquinas existentes
    maquinas_requisicao = {o.get("setor_conjunto") for o in ordens_data if o.get("setor_conjunto")}
    maquinas_existentes = set(Maquina.objects.filter(nome__in=maquinas_requisicao).values_list("nome", flat=True))
    maquinas_faltantes = maquinas_requisicao - maquinas_existentes
    if maquinas_faltantes:
        return {
            "error": f"Máquinas não cadastradas: {', '.join(maquinas_faltantes)}",
            "status": 400
        }

    # Coletar datas únicas e validar
    # try:
    #     # formato_data = "%Y-%m-%m" if grupo_maquina == "montagem" else "%Y-%m-%d"
    #     datas_requisicao = {
    #         datetime.strptime(o["data_carga"], "%Y-%m-%d").date()
    #         for o in ordens_data if o.get("data_carga")
    #     }
    # except ValueError:
    #     return {"error": "Formato de data inválido! Use YYYY-MM-DD.", "status": 400}

    # Criação em lote
    # Pega a última ordem atual no banco
    ultimo_numero = Ordem.objects.filter(grupo_maquina=grupo_maquina).aggregate(Max('ordem'))['ordem__max'] or 0

    with transaction.atomic():
        ordens_objs = []
        ordens_metadata = []

        for i, o in enumerate(ordens_data):
            
            # try:
            #     data_carga = datetime.strptime(o["data_carga"], "%Y-%d-%m").date()
            # except:
            # data_carga pode ser str, datetime ou date
            data_carga = o.get("data_carga")

            if isinstance(data_carga, str):
                data_carga = datetime.strptime(data_carga, "%Y-%m-%d").date()
            elif isinstance(data_carga, datetime):
                data_carga = data_carga.date()
            elif isinstance(data_carga, date):
                data_carga = data_carga
            else:
                raise ValueError(f"Tipo inválido para data_carga: {type(data_carga)}")

            nova_ordem = Ordem(
                grupo_maquina=grupo_maquina,
                status_atual="aguardando_iniciar",
                obs=o.get("obs", ""),
                cor=o.get("cor"),
                data_criacao=now(),
                data_carga=data_carga,
                carga_liberada_id=o.get("carga_liberada_id"),
                carga_liberada_versao_id=o.get("carga_liberada_versao_id"),
                ordem=ultimo_numero + i + 1  # atribui manualmente a ordem
            )

            try:
                maquina = Maquina.objects.get(nome=o["setor_conjunto"],setor__nome='montagem')
                nova_ordem.maquina = maquina
                # calcula data_programacao manualmente
                nova_ordem.data_programacao = data_carga - timedelta(days=3)
                while nova_ordem.data_programacao.weekday() in [5, 6]:
                    nova_ordem.data_programacao -= timedelta(days=1)
            except Maquina.DoesNotExist:
                return {"error": f"Máquina '{o['setor_conjunto']}' não cadastrada.", "status": 400}

            ordens_objs.append(nova_ordem)
            ordens_metadata.append({
                "peca_nome": o["peca_nome"],
                "qtd_planejada": o.get("qtd_planejada", 0),
                "data_carga": data_carga,
                "cor": o.get("cor")
            })

        Ordem.objects.bulk_create(ordens_objs)
        
        ordens_numbers = [o.ordem for o in ordens_objs] 

        ordens_criadas = list(Ordem.objects.filter(
            ordem__in=ordens_numbers, 
            grupo_maquina=grupo_maquina
        ).order_by('ordem'))

        ordens_a_atualizar = []

        for ordem in ordens_criadas:
            
            caminho_qr_code = gerar_e_salvar_qrcode(request, ordem)
            
            if caminho_qr_code:
                ordem.caminho_relativo_qr_code = caminho_qr_code
                ordens_a_atualizar.append(ordem)

        if ordens_a_atualizar:
            Ordem.objects.bulk_update(ordens_a_atualizar, ['caminho_relativo_qr_code'])

        pecas_objs = [
            POM(
                ordem=ordem,
                peca=meta["peca_nome"],
                qtd_planejada=meta["qtd_planejada"],
                qtd_boa=0,
                qtd_morta=0
            ) for ordem, meta in zip(ordens_objs, ordens_metadata)
        ]

        POM.objects.bulk_create(pecas_objs)
    
        return {
            "message": "Ordens criadas com sucesso.",
            "ordens": [
                {
                    "id": ordem.id,
                    "data_carga": meta["data_carga"]#.strftime("%Y-%m-%d")
                } for ordem, meta in zip(ordens_objs, ordens_metadata)
            ]
        }

def processar_ordens_pintura(ordens_data, atualizacao_ordem=None, grupo_maquina="pintura"):

    if not ordens_data:
        return {"error": "Nenhuma ordem nova adicionada, caso tivesse ordem para ser excluída, foi excluída.", "status": 400}

    # Coletar datas únicas e validar
    try:
        formato_data = "%Y-%d-%m" if grupo_maquina == "montagem" or "solda" else "%Y-%m-%d"
        datas_requisicao = {
            pd.to_datetime(o["data_carga"]).date()
            for o in ordens_data if o.get("data_carga")
        }
    except ValueError:
        return {"error": "Formato de data inválido! Use YYYY-MM-DD.", "status": 400}

    # Verifica datas já com carga
    datas_existentes = set(
        Ordem.objects.filter(data_carga__in=datas_requisicao, grupo_maquina=grupo_maquina)
        .values_list("data_carga", flat=True)
    )
    
    datas_bloqueadas = datas_existentes & datas_requisicao
    if not atualizacao_ordem and datas_bloqueadas:
        return {
            "error": f"Datas já com carga alocada: {', '.join(map(str, datas_bloqueadas))}",
            "status": 400
        }

    pecas_objs = []

    ultimo_numero = Ordem.objects.filter(grupo_maquina=grupo_maquina).aggregate(
        Max('ordem')
    )['ordem__max'] or 0

    with transaction.atomic():
        ordens_objs = []
        ordens_metadata = []

        for i, o in enumerate(ordens_data):
            data_carga = pd.to_datetime(o["data_carga"]).date()
            peca_nome = o["peca_nome"]
            cor = o["cor"]

            # Tenta encontrar ordem existente com essa peça e data
            ordem_existente = Ordem.objects.filter(
                grupo_maquina=grupo_maquina,
                data_carga=data_carga,
                ordem_pecas_pintura__peca=peca_nome,
                cor=cor
            ).first()

            if ordem_existente:
                # Atualiza a qtd_planejada na peça vinculada
                POP.objects.filter(
                    ordem=ordem_existente,
                    peca=peca_nome
                ).update(qtd_planejada=o.get("qtd_planejada", 0))

                continue  # Não cria nova ordem, já atualizou

            # Cria nova ordem
            nova_ordem = Ordem(
                grupo_maquina=grupo_maquina,
                status_atual="aguardando_iniciar",
                obs=o.get("obs", ""),
                cor=o.get("cor"),
                data_criacao=now(),
                data_carga=data_carga,
                carga_liberada_id=o.get("carga_liberada_id"),
                carga_liberada_versao_id=o.get("carga_liberada_versao_id"),
                ordem=ultimo_numero + i + 1
            )

            nova_ordem.data_programacao = data_carga - timedelta(days=1)
            while nova_ordem.data_programacao.weekday() in [5, 6]:
                nova_ordem.data_programacao -= timedelta(days=1)

            ordens_objs.append(nova_ordem)
            ordens_metadata.append({
                "peca_nome": o["peca_nome"],
                "qtd_planejada": o.get("qtd_planejada", 0),
                "data_carga": data_carga,
                "cor": o.get("cor")
            })

        Ordem.objects.bulk_create(ordens_objs)

        pecas_objs = [
            POP(
                ordem=ordem,
                peca=meta["peca_nome"],
                qtd_planejada=meta["qtd_planejada"],
                qtd_boa=0,
                qtd_morta=0
            ) for ordem, meta in zip(ordens_objs, ordens_metadata)
        ]

        POP.objects.bulk_create(pecas_objs)

        return {
            "message": "Ordens criadas com sucesso.",
            "ordens": [
                {
                    "id": ordem.id,
                    "cor": meta["cor"],
                    "data_carga": meta["data_carga"].strftime("%Y-%m-%d")
                } for ordem, meta in zip(ordens_objs, ordens_metadata)
            ]
        }

def processar_ordens_solda(ordens_data, atualizacao_ordem=None, grupo_maquina='solda'):

    if not ordens_data:
        return {"error": "Nenhuma ordem nova adicionada, caso tivesse ordem para ser excluída, foi excluída.", "status": 400}

    # Coletar datas únicas e validar
    try:
        datas_requisicao = set()
        for o in ordens_data:
            data_carga = o.get("data_carga")
            if data_carga:
                if isinstance(data_carga, str):
                    # Se for string, converte usando strptime
                    data_obj = datetime.strptime(data_carga, "%Y-%m-%d").date()
                elif isinstance(data_carga, (datetime, date)):
                    # Se já for datetime ou date, converte para date (se necessário)
                    data_obj = data_carga.date() if isinstance(data_carga, datetime) else data_carga
                else:
                    raise ValueError(f"Tipo inválido de data: {type(data_carga)}")
                datas_requisicao.add(data_obj)
    except Exception as e:
        print(f"Erro ao processar datas: {e}")
        return {"error": "Formato de data inválido! Use YYYY-MM-DD.", "status": 400}

    # Verifica datas já com carga
    datas_existentes = set(
        Ordem.objects.filter(data_carga__in=datas_requisicao, grupo_maquina=grupo_maquina)
        .values_list("data_carga", flat=True)
    )

    datas_bloqueadas = datas_existentes & datas_requisicao
    if not atualizacao_ordem and datas_bloqueadas:
        return {
            "error": f"Datas já com carga alocada: {', '.join(map(str, datas_bloqueadas))}",
            "status": 400
        }

    # Verifica máquinas existentes
    maquinas_requisicao = {o.get("setor_conjunto") for o in ordens_data if o.get("setor_conjunto")}
    maquinas_existentes = set(Maquina.objects.filter(nome__in=maquinas_requisicao).values_list("nome", flat=True))
    maquinas_faltantes = maquinas_requisicao - maquinas_existentes
    if maquinas_faltantes:
        return {
            "error": f"Máquinas não cadastradas: {', '.join(maquinas_faltantes)}",
            "status": 400
        }

    # Criação em lote
    # Pega a última ordem atual no banco
    ultimo_numero = Ordem.objects.filter(grupo_maquina=grupo_maquina).aggregate(Max('ordem'))['ordem__max'] or 0

    with transaction.atomic():
        ordens_objs = []
        ordens_metadata = []

        for i, o in enumerate(ordens_data):
            # try:
            #     data_carga = datetime.strptime(o["data_carga"], "%Y-%d-%m").date()
            # except:
            # data_carga pode ser str, datetime ou date
            data_carga = o.get("data_carga")

            if isinstance(data_carga, str):
                data_carga = datetime.strptime(data_carga, "%Y-%m-%d").date()
            elif isinstance(data_carga, datetime):
                data_carga = data_carga.date()
            elif isinstance(data_carga, date):
                data_carga = data_carga
            else:
                raise ValueError(f"Tipo inválido para data_carga: {type(data_carga)}")

            nova_ordem = Ordem(
                grupo_maquina=grupo_maquina,
                status_atual="aguardando_iniciar",
                obs=o.get("obs", ""),
                cor=o.get("cor"),
                data_criacao=now(),
                data_carga=data_carga,
                carga_liberada_id=o.get("carga_liberada_id"),
                carga_liberada_versao_id=o.get("carga_liberada_versao_id"),
                ordem=ultimo_numero + i + 1  # atribui manualmente a ordem
            )

            print(o['setor_conjunto'])

            try:
                maquina = Maquina.objects.get(nome=o["setor_conjunto"], setor__nome='solda')
                nova_ordem.maquina = maquina
                # calcula data_programacao manualmente
                nova_ordem.data_programacao = data_carga - timedelta(days=3)
                while nova_ordem.data_programacao.weekday() in [5, 6]:
                    nova_ordem.data_programacao -= timedelta(days=1)
            except Maquina.DoesNotExist:
                return {"error": f"Máquina '{o['setor_conjunto']}' não cadastrada.", "status": 400}

            ordens_objs.append(nova_ordem)
            ordens_metadata.append({
                "peca_nome": o["peca_nome"],
                "qtd_planejada": o.get("qtd_planejada", 0),
                "data_carga": data_carga,
                "cor": o.get("cor")
            })

        Ordem.objects.bulk_create(ordens_objs)

        pecas_objs = [
            POS(
                ordem=ordem,
                peca=meta["peca_nome"],
                qtd_planejada=meta["qtd_planejada"],
                qtd_boa=0,
                qtd_morta=0
            ) for ordem, meta in zip(ordens_objs, ordens_metadata)
        ]

        POS.objects.bulk_create(pecas_objs)
    
        return {
            "message": "Ordens criadas com sucesso.",
            "ordens": [
                {
                    "id": ordem.id,
                    "data_carga": meta["data_carga"]#.strftime("%Y-%m-%d")
                } for ordem, meta in zip(ordens_objs, ordens_metadata)
            ]
        }

def imprimir_ordens_montagem(itens_agrupado_filtrado):#data_carga_str, ):

    CODIGOS_EXCLUIR = [
        '023590', '030679', '031517', '032470', '032546', '032531', '032681', '032731', '032871',
        '411528', '032637', '411267', '030499', '033053', '034015', '033884', '025118', '034316',
        '033601', '033387', '033400', '033750', '034375', '034306', '034467', '035939', '035945',
        '032705', '032992', '033121','033331','025782',
    ]

    impressas = 0
    ultima_celula = None
    zpl_batch = []

    itens_agrupado_filtrado = itens_agrupado_filtrado.sort_values(['Célula','Datas'])

    for index, row in itens_agrupado_filtrado.iterrows():

        if any(codigo in str(row['Código']) for codigo in CODIGOS_EXCLUIR):
            continue

        celula_atual = row['Célula']
        carga_atual = row['Carga']
        data_carga = pd.to_datetime(row["Datas"], errors="coerce")
        data_carga_fmt = data_carga.strftime("%d/%m/%Y") if pd.notna(data_carga) else ""

        qtd = int(row.get("Qtde_total", 0))
        if qtd <= 0:
            continue

        if celula_atual != ultima_celula:
            print(f"indo para celula {celula_atual}")
            zpl_batch.append(f"""^XA
^CI28
^PW560
^LL240
^LT0
^LH0,0
^FO10,35^A0N,32,32^FB540,1,0,C,0^FD{celula_atual}^FS
^XZ""")
            ultima_celula = celula_atual

        for _ in range(qtd):
            zpl_batch.append(f"""^XA
^MMT
^PW560
^LL220
^LS0
^PR1,1,1
~SD14
^FO25,10^A0N,28,28^FB525,2,0,L,0^FD{row["Código"]}-{str(row["Peca"])[:80]}-{qtd}un.^FS
^FO25,80^A0N,24,24^FB525,1,0,L,0^FDCelula: {celula_atual}^FS
^FO25,130^A0N,24,24^FB525,1,0,L,0^FDCarga: {carga_atual}^FS
^FO25,180^A0N,24,24^FB525,1,0,L,0^FDDt. Carga: {data_carga_fmt}^FS
^XZ""")
            impressas += 1

    if impressas == 0:
        return ({"error": "Nenhuma etiqueta a imprimir (qtd_planejada <= 0)."}, 422)

    chamar_impressora_pecas_montagem("\n".join(zpl_batch))

    return ({"message": "Impressão enviada com sucesso.", "total_etiquetas": impressas}, 200)

def imprimir_ordens_montagem_unitaria(ordem_id):
    # 1) buscar
    qs = (POM.objects
          .filter(
              ordem__id=ordem_id,
              qtd_boa=0,
          )
          .select_related('ordem'))

    if not qs.exists():
        return ({"error": "Nenhuma ordem encontrada para esse dia."}, 404)

    # 2) imprimir
    impressas = 0
    for peca in qs:
        qtd = int(peca.qtd_planejada or 0)
        if qtd <= 0:
            continue

        # Adiciona caminho_relativo_qr_code se não existir
        if not getattr(peca.ordem, 'caminho_relativo_qr_code', None):
            caminho_relativo = (
                reverse("montagem:apontamento_qrcode") + f"?ordem_id={peca.ordem.pk}&selecao_setor=pendente"
            )
            peca.ordem.caminho_relativo_qr_code = caminho_relativo
            peca.ordem.save(update_fields=['caminho_relativo_qr_code'])

        zpl = f"""
^XA

^MMT
^PW799
^LL0400
^LS0
^PR1,1,1
~SD14
^FO10,10
^A0N,40,40
^FB400,10,10,L,0
^FD{peca.peca[:80]}-{qtd}^FS

^FO10,280
^A0N,40,40
^FB400,10,10,L,0
^FDCarga: {peca.ordem.data_carga.strftime("%d/%m/%Y")}^FS

^FT500,330^BQN,2,7
^FDLA,{env('URI_QR_CODE')}{getattr(peca.ordem, 'caminho_relativo_qr_code', '')}^FS

^XZ
""".strip()

        chamar_impressora_pecas_montagem(zpl)
        impressas += qtd

    if impressas == 0:
        return ({"error": "Nenhuma etiqueta a imprimir (qtd_planejada <= 0)."}, 422)

    return ({"message": "Impressão enviada com sucesso.", "total_etiquetas": impressas}, 200)

def imprimir_ordens_pintura(data_carga, carga, itens_agrupados, pausa_s: float = 2.0):
    """
    data_carga: str | datetime | date  -> data que vai na etiqueta
    carga: str                          -> ex.: "Carga 01"
    itens_agrupados: pandas.DataFrame   -> precisa ter colunas: ["Código","Peca","Qtde_total"]
    pausa_s: float                      -> pausa entre etiquetas (segundos)
    """

    # Normaliza a data para datetime
    if isinstance(data_carga, str):
        try:
            data_carga_dt = datetime.fromisoformat(data_carga)
        except ValueError:
            # tenta outro formato comum
            data_carga_dt = datetime.strptime(data_carga, "%Y-%m-%d")
    elif isinstance(data_carga, date) and not isinstance(data_carga, datetime):
        data_carga_dt = datetime.combine(data_carga, datetime.min.time())
    else:
        data_carga_dt = data_carga

    total_impressoes = 0

    # Itera por cada linha agrupada
    for _, row in itens_agrupados.iterrows():
        codigo = str(row["Código"])
        peca = str(row["Peca"])[:80]  # limita a 80 chars para caber bem
        qtde_total = int(row.get("Qtde_total", 0) or 0)
        cor = str(row['cor'])
        if qtde_total <= 0:
            continue

        # Uma etiqueta por unidade: 1/Qtde_total, 2/Qtde_total, ...
        for i in range(1, qtde_total + 1):
            zpl = f"""
^XA
^MMT
^PW799
^LL0400
^LS0
^PR1,1,1
~SD14

^FO10,10
^A0N,40,40
^FB760,3,10,L,0
^FD{codigo} - {peca} - {i}/{qtde_total}^FS

^FO10,160
^A0N,40,40
^FB400,10,10,L,0
^FDCor: {cor}^FS

^FO10,220
^A0N,40,40
^FB760,2,10,L,0
^FDCarga: {carga}^FS

^FO10,280
^A0N,40,40
^FB760,2,10,L,0
^FDData carga: {data_carga_dt.strftime("%d/%m/%Y")}^FS

^XZ
""".lstrip()

            chamar_impressora_pecas_montagem(zpl)
            total_impressoes += 1
            time.sleep(pausa_s)  # controla o ritmo entre etiquetas

    return total_impressoes

# def send_raw_windows(zpl: str, printer_name: str) -> int:
#     data = zpl.encode("cp437", errors="replace")
#     h = win32print.OpenPrinter(printer_name)
#     try:
#         win32print.StartDocPrinter(h, 1, ("RAW ZPL", None, "RAW"))
#         win32print.StartPagePrinter(h)
#         written = win32print.WritePrinter(h, data)
#         win32print.EndPagePrinter(h)
#         win32print.EndDocPrinter(h)
#         return written or 0
#     finally:
#         win32print.ClosePrinter(h)

def enviar_para_impressao(zpl, str_celula, max_tentativas=3):
    """Envia uma etiqueta para impressão e aguarda confirmação do worker."""

    REDIS_URL = "redis://default:AWbmAbD4G2CfZPb3RxwuWQ4RfY7JOmxS@redis-19210.c262.us-east-1-3.ec2.redns.redis-cloud.com:19210"
    QUEUE_NAME = "print-zebra"
    r = redis.from_url(REDIS_URL)

    for tentativa in range(1, max_tentativas + 1):
        job_id = str(uuid.uuid4())
        resposta_queue = f"print-zebra:resposta:{job_id}"

        payload = {
            "job_id": job_id,
            "resposta_queue": resposta_queue,
            "zpl": zpl,
        }

        print(f"[{tentativa}/{max_tentativas}] Enviando job para impressão...")
        r.rpush(QUEUE_NAME, json.dumps(payload))

        # Espera até 10 segundos pela resposta do worker
        res = r.blpop(resposta_queue, timeout=0.2)

        if res:
            resposta = json.loads(res[1])
            status = resposta.get("status")
            print(f"[RESPOSTA] {status}")

            if status == "OK":
                print(f"✅ Impressão confirmada para célula {str_celula}")
                return True
            else:
                print(f"❌ Erro na impressão: {status}. Tentando novamente...")
        else:
            print("⚠️ Sem resposta do worker (timeout). Tentando reenviar...")

        time.sleep(0.2)  # espera antes de tentar novamente

    print(f"❌ Falha após {max_tentativas} tentativas. Impressora pode estar offline.")
    return False

def imprimir_ordens_pcp_qualidade(data_carga, carga, itens_agrupados, pausa_s: float = 1):
    """
    data_carga: str | datetime | date  -> data que vai na etiqueta
    carga: str                          -> ex.: "Carga 01"
    itens_agrupados: pandas.DataFrame   -> precisa ter colunas: ["Código","Peca","Qtde_total","Célula","cor"]
    pausa_s: float                      -> pausa entre etiquetas (segundos)
    """

    # Normaliza a data para datetime
    # if isinstance(data_carga, str):
    #     try:
    #         data_carga_dt = datetime.fromisoformat(data_carga)
    #     except ValueError:
    #         data_carga_dt = datetime.strptime(data_carga, "%Y-%m-%d")
    # elif isinstance(data_carga, date) and not isinstance(data_carga, datetime):
    #     data_carga_dt = datetime.combine(data_carga, datetime.min.time())
    # else:
    #     data_carga_dt = data_carga

    data_carga_dt = datetime.strptime(data_carga, "%Y-%m-%d")
    data_carga_str = datetime.strftime(data_carga_dt, "%d/%m/%Y")

    total_impressoes = 0
    ultima_str_celula = ''  # controla mudança de célula

    # Lê o logo e remove a âncora ^FO0,0 para reposicionar
    logo_gfa = open('logo.zpl').read().strip()
    logo_gfa_block = logo_gfa.replace("^FO0,0", "", 1)

    # Ordena as peças por célula (importante para o agrupamento)
    itens_agrupados = itens_agrupados.sort_values(by='Célula')

    reps = itens_agrupados['Qtde_total'].fillna(0).astype(int).clip(lower=0)

    # repete as linhas conforme a quantidade
    out = itens_agrupados.loc[itens_agrupados.index.repeat(reps)].copy()

    # cada linha passa a representar 1 unidade
    out['Qtde_total'] = 1

    # (opcional) numeração 1..N por linha original
    out["seq"] = out.groupby(level=0).cumcount() + 1
    out["seq_total"] = reps.loc[itens_agrupados.index.repeat(reps)].groupby(level=0).transform("size")
    out = out.reset_index(drop=True)

    printer = "ZDesigner ZD220-203dpi ZPL"

    timeout=60
    r = redis.from_url(REDIS_URL)
    ultima_cor = ""

    # out.to_csv("out1.csv")  
    # Itera por cada linha agrupada
    for _, row in out.iterrows():
        codigo = str(row["Código"])
        peca = str(row["Peca"])[:80]  # limita a 80 chars
        qtde_total = int(row.get("Qtde_total", 0) or 0)
        cor = str(row["cor"])
        str_celula = str(row["Célula"])

        # if qtde_total <= 0:
        #     continue

        if str_celula != ultima_str_celula or cor != ultima_cor:
            print(f"CELULA DIFERENTE: {str_celula[:11]} - {cor}")
            zpl = f"""
                ^XA
                ^CI28
                ^PW800
                ^LL320
                ^LT0
                ^LH0,0

                ^FX CÉLULA
                ^FO100,60^A0N,30,30^FB600,1,0,C,0^FDCélula: {str_celula}^FS

                ^FX COR
                ^FO100,160^A0N,30,30^FB600,1,0,C,0^FDCor: {cor}^FS

                ^FX DATA DA CARGA
                ^FO100,260^A0N,30,30^FB600,1,0,C,0^FDDATA CARGA: {data_carga_str}^FS

                ^XZ
            """.lstrip()

            sucesso = enviar_para_impressao(zpl, str_celula)
            if sucesso:
                total_impressoes += 1
                ultima_str_celula = str_celula
                ultima_cor = cor
                time.sleep(2)  # pausa antes do próximo job
            else:
                print(f"❌ Impressão da célula {str_celula} não confirmada.")
            # send_raw_windows(zpl_celula, printer)

            ultima_str_celula = str_celula

        # --- etiqueta normal da peça ---
        zpl = f"""
^XA
^CI28
^PW800
^LL320
^LT0
^LH0,0

^FX Logo centralizado
^FO220,1{logo_gfa_block}

^FX Código da peça e descrição
^FO50,110^A0N,28,28^FDCódigo: {codigo} - {peca}^FS

^FX Linha divisória vertical
^FO400,140^GB2,200,2^FS

^FX Coluna PCP (esquerda)
^FO50,160^A0N,36,36^FB350,1,0,C,0^FDPCP^FS
^FO60,210^A0N,30,30^FDCélula: {str_celula[:80]}^FS
^FO60,240^A0N,30,30^FDCor: {cor}^FS

^FX Coluna Qualidade (direita)
^FO420,160^A0N,36,36^FB330,1,0,C,0^FDQualidade^FS
^FO430,205^A0N,30,30^FDAprovado:^FS
^FO560,205^A0N,30,30^FDSim^FS
^FO610,205^GB20,20,20^FS
^FO650,205^A0N,30,30^FDNão^FS
^FO700,205^GB20,20,2^FS
^FO430,235^A0N,30,30^FDData: ___/___/___^FS
^FO430,270^A0N,30,30^FDInspetor: _____________^FS

^XZ
""".lstrip()

        sucesso = enviar_para_impressao(zpl, str_celula)
        print(codigo, peca)
        if sucesso:
            total_impressoes += 1
            ultima_str_celula = str_celula
            ultima_cor = cor
            time.sleep(2)  # pausa antes do próximo job
        else:
            print(f"❌ Impressão da célula {str_celula} não confirmada.")

        total_impressoes += 1
        # time.sleep(2)
        # send_raw_windows(zpl, printer)

    print(f"✅ Total de etiquetas impressas: {total_impressoes}")
    return total_impressoes

def gerar_e_salvar_qrcode(request, ordem):
    """
    Verifica as condições de uma ordem e, se atendidas,
    gera um QR Code e o salva no objeto.
    """

    # 74 = Chassi de Montagem, 37 = PLAT. TANQUE. CAÇAM.
    if (
        ordem.maquina
        and ordem.maquina.nome in ["CHASSI", "PLAT. TANQUE. CAÇAM."]
        and ordem.maquina.setor.nome == "montagem"
        and ordem.grupo_maquina == "montagem"
    ):

        # Gera a URL para o QR Code (agora temos certeza que o .pk existe)
        caminho_relativo = (
            reverse("montagem:apontamento_qrcode") + f"?ordem_id={ordem.pk}&selecao_setor=pendente"
        )

        url_completa = request.build_absolute_uri(caminho_relativo)

        print(url_completa)

        qr = qrcode.make(url_completa)
        qr_io = BytesIO()
        qr.save(qr_io, "PNG")

        file_name = f"ordem_{ordem.pk}_qrcode.png"

        ordem.qrcode.save(file_name, File(qr_io), save=False) 
        
        ordem.save(update_fields=['qrcode']) 
        
        return caminho_relativo
