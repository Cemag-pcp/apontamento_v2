import json
import re
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import requests
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from cadastro_almox.models import DepositoDestino, Funcionario, ItensTransferencia, OperadorAlmox
from core.models import Profile
from core_almox.models import EntradaNF
from core_almox.views import CHAVE_CONFIRMADA_MANUAL, CHAVE_VERIFICAR
from solicitacao_almox.models import SolicitacaoTransferencia


def _resposta_innovaro(json_data, status=200):
    resposta = MagicMock()
    resposta.ok = 200 <= status < 300
    resposta.status_code = status
    resposta.json.return_value = json_data
    resposta.text = str(json_data)
    return resposta


class FilaVerificacaoTransferenciaTests(TestCase):
    """Transferencia sem resposta do Innovaro (read timeout) nao pode ser
    liberada pra reenvio automatico: vai pra fila de verificacao manual."""

    def setUp(self):
        self.user = User.objects.create_user(username="almox_teste", password="123456")
        Profile.objects.create(user=self.user, tipo_acesso="admin")
        self.client.force_login(self.user)

        self.operador = OperadorAlmox.objects.create(matricula="12345", nome="Operador Teste")
        funcionario = Funcionario.objects.create(nome="Solicitante", matricula="999999")
        deposito = DepositoDestino.objects.create(nome="Almox Pintura - Embalagem")
        item = ItensTransferencia.objects.create(codigo="313210", nome="Tinta")
        self.sol = SolicitacaoTransferencia.objects.create(
            funcionario=funcionario, deposito_destino=deposito, item=item, quantidade=2,
        )
        self.url = reverse("lista_solicitacoes")

    def _entregar(self):
        return self.client.post(self.url, {
            "entregar": "1", "solicitacao_id": self.sol.id, "tipo_solicitacao": "transferencia",
            "matricula": self.operador.matricula, "data_entrega": "2026-10-02T10:00",
        })

    def _verificacao(self, acao, chave=""):
        return self.client.post(self.url, {
            acao: "1", "solicitacao_id": self.sol.id,
            "matricula": self.operador.matricula, "data_entrega": "2026-10-02T10:00",
            "chave_innovaro": chave,
        })

    @patch("core_almox.views.requests.post", side_effect=requests.exceptions.ReadTimeout("Read timed out"))
    def test_read_timeout_vai_para_fila_e_bloqueia_reenvio(self, post):
        resposta = self._entregar()
        self.assertEqual(resposta.status_code, 502)
        self.assertIn("verificação manual", resposta.json()["mensagem"])

        self.sol.refresh_from_db()
        self.assertEqual(self.sol.chave_innovaro, CHAVE_VERIFICAR)
        self.assertIsNone(self.sol.entregue_por)
        self.assertIn("VERIFICAR NO INNOVARO", self.sol.rpa)

        # clicar Entregar de novo NAO chama o Innovaro (evita a duplicidade)
        resposta = self._entregar()
        self.assertEqual(resposta.status_code, 409)
        self.assertEqual(post.call_count, 1)

    @patch("core_almox.views.requests.post", side_effect=requests.exceptions.ConnectionError("sem rede"))
    def test_falha_de_conexao_continua_liberando(self, post):
        self._entregar()
        self.sol.refresh_from_db()
        self.assertIsNone(self.sol.chave_innovaro)
        self.assertIsNone(self.sol.entregue_por)

    @patch("core_almox.views.requests.post", side_effect=requests.exceptions.ReadTimeout("Read timed out"))
    def test_confirmar_que_ja_esta_no_innovaro(self, post):
        self._entregar()
        resposta = self._verificacao("verificacao_confirmar", chave="102498868")

        self.assertEqual(resposta.status_code, 200)
        self.sol.refresh_from_db()
        self.assertEqual(self.sol.entregue_por, self.operador)
        self.assertEqual(self.sol.chave_innovaro, "102498868")
        self.assertIn("CONFIRMADA MANUALMENTE", self.sol.rpa)
        self.assertEqual(post.call_count, 1)  # nao reenviou

    @patch("core_almox.views.requests.post", side_effect=requests.exceptions.ReadTimeout("Read timed out"))
    def test_confirmar_sem_chave(self, post):
        self._entregar()
        self._verificacao("verificacao_confirmar")
        self.sol.refresh_from_db()
        self.assertEqual(self.sol.chave_innovaro, CHAVE_CONFIRMADA_MANUAL)

    def test_transferir_de_novo(self):
        with patch("core_almox.views.requests.post", side_effect=requests.exceptions.ReadTimeout("x")):
            self._entregar()

        sucesso = _resposta_innovaro({"status": "Success", "chaveTransferencia": 555})
        with patch("core_almox.views.requests.post", return_value=sucesso) as post:
            resposta = self._verificacao("verificacao_reenviar")

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(post.call_count, 1)
        self.sol.refresh_from_db()
        self.assertEqual(self.sol.chave_innovaro, "555")
        self.assertEqual(self.sol.entregue_por, self.operador)

    def test_resolver_duas_vezes_e_recusado(self):
        with patch("core_almox.views.requests.post", side_effect=requests.exceptions.ReadTimeout("x")):
            self._entregar()
        self._verificacao("verificacao_confirmar")
        resposta = self._verificacao("verificacao_reenviar")
        self.assertEqual(resposta.status_code, 409)

    def test_lote_com_item_ausente_na_resposta_vai_para_fila(self):
        resposta_lote = _resposta_innovaro([])  # Innovaro nao devolveu o item
        with patch("core_almox.views.requests.post", return_value=resposta_lote):
            resposta = self.client.post(self.url, {
                "entregar_lote": "1", "solicitacao_ids[]": [self.sol.id],
                "matricula": self.operador.matricula, "data_entrega": "2026-10-02T10:00",
            })
        self.assertEqual(resposta.json()["verificar"], [self.sol.id])
        self.sol.refresh_from_db()
        self.assertEqual(self.sol.chave_innovaro, CHAVE_VERIFICAR)
        self.assertIsNone(self.sol.entregue_por)

    @patch("core_almox.views.busca_saldo_recurso_central", return_value=({}, ""))
    def test_listagem_separa_a_fila(self, _saldo):
        with patch("core_almox.views.requests.post", side_effect=requests.exceptions.ReadTimeout("x")):
            self._entregar()
        dados = self.client.post(self.url, {"type_sol": "transferencia"}).json()
        self.assertEqual([t["id"] for t in dados["verificacao_manual"]], [self.sol.id])
        self.assertEqual(dados["transferencias"], [])


class AbaFalsa:
    """Imita a aba da planilha: guarda só as células digitadas, {'B7': valor}."""

    def __init__(self, celulas, erro=None):
        self.celulas = dict(celulas)
        self.erro = erro
        self.gravacoes = 0

    def batch_get(self, faixas, **kwargs):
        ultima = max(int(re.sub(r"\D", "", c)) for c in self.celulas)
        saida = []
        for faixa in faixas:
            ini, fim = faixa.split(":")
            colunas = [chr(c) for c in range(ord(ini[0]), ord(fim) + 1)]
            saida.append([[self.celulas.get(f"{c}{n}", "") for c in colunas] for n in range(1, ultima + 1)])
        return saida

    def batch_update(self, blocos, value_input_option=None):
        if self.erro:
            raise Exception(self.erro)
        assert value_input_option == "RAW"
        self.gravacoes += 1
        for bloco in blocos:
            ini = bloco["range"].split(":")[0]
            for i, valor in enumerate(bloco["values"][0]):
                self.celulas[f"{chr(ord(ini[0]) + i)}{ini[1:]}"] = valor


class EntradaNFTests(TestCase):
    URL = "/core/api/leitor-nf/entradas/"

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username="nf_teste", password="123456")
        Profile.objects.create(user=self.user, tipo_acesso="admin")
        self.client.force_login(self.user)
        self.aba = AbaFalsa({"B6": "Data", "C6": "Nº Nota fiscal", "B7": 46370, "C7": "111", "B8": 46370, "C8": "222"})
        patcher = patch("core_almox.entrada_nf._abrir_aba", side_effect=lambda: self.aba)
        patcher.start()
        self.addCleanup(patcher.stop)

    def enviar(self, **mudancas):
        corpo = {
            "data": "2026-01-15", "nf": "0034927", "pedido": "107503604", "cnpj": "02403486000134",
            "fornecedor": "CARMEHIL", "tipo": "Mat. Almoxarifado", "mat_conforme": "SIM", "emb_conforme": "SIM",
            "pedido_conforme": "NÃO TEM", "obs": "=1+1", "recebedor": "Evandro", "visto": True, **mudancas,
        }
        return self.client.post(self.URL, data=json.dumps(corpo), content_type="application/json")

    def test_salva_no_banco_e_na_primeira_linha_vazia(self):
        r = self.enviar()
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.json()["planilha_ok"], r.json()["linha"]), (True, 9))
        e = EntradaNF.objects.get()
        self.assertEqual((e.numero_nf, e.cnpj, e.criado_por, e.linha_planilha), ("34927", "02.403.486/0001-34", self.user, 9))
        c = self.aba.celulas
        self.assertEqual(date(1899, 12, 30) + timedelta(days=c["B9"]), date(2026, 1, 15))
        self.assertEqual([c[k] for k in ("C9", "D9", "E9", "G9", "K9", "L9", "M9", "O9", "P9", "R9")], [
            "34927", "107503604", "02.403.486/0001-34", "Mat. Almoxarifado", "SIM", "SIM", "NÃO TEM", "=1+1", "Evandro", True])
        for formula in "AFHIJNQST":
            self.assertNotIn(f"{formula}9", c)

    def test_usa_linha_vazia_no_meio_mas_nao_apaga_digitacao_sem_data(self):
        self.aba.celulas.update({"C9": "333", "B11": 46370, "C11": "444"})
        self.assertEqual(self.enviar().json()["linha"], 10)
        self.assertEqual(self.aba.celulas["C9"], "333")

    def test_falha_na_planilha_deixa_pendente_e_reenvio_grava(self):
        self.aba.erro = "APIError: You are trying to edit a protected cell or object."
        r = self.enviar()
        self.assertEqual((r.status_code, r.json()["planilha_ok"]), (200, False))
        e = EntradaNF.objects.get()
        self.assertEqual(e.situacao_planilha, "pendente")
        self.assertIn("protegida", e.erro_planilha)
        reenviar = f"{self.URL}{e.id}/reenviar/"
        self.assertEqual(self.client.post(reenviar).status_code, 502)
        self.aba.erro = None
        self.assertEqual(self.client.post(reenviar).json()["linha"], 9)
        self.client.post(reenviar)
        self.assertEqual(self.aba.gravacoes, 1)

    def test_reenvio_nao_duplica_quando_a_primeira_tentativa_gravou(self):
        self.enviar()
        EntradaNF.objects.update(situacao_planilha="pendente", linha_planilha=None)  # resposta perdida
        r = self.client.post(f"{self.URL}{EntradaNF.objects.get().id}/reenviar/")
        self.assertEqual(r.json()["linha"], 9)
        self.assertEqual(self.aba.gravacoes, 1)

    def test_nf_repetida_pede_confirmacao(self):
        self.enviar()
        r = self.enviar()
        self.assertEqual((r.status_code, r.json()["repetida"]), (409, True))
        self.assertEqual(EntradaNF.objects.count(), 1)
        self.assertEqual(self.enviar(confirmar_repetida=True).json()["linha"], 10)
        self.assertEqual(self.enviar(cnpj="11222333000181", fornecedor="OUTRO").status_code, 200)

    def test_campos_invalidos(self):
        r = self.enviar(data="", nf="12a", cnpj="123", tipo="x", mat_conforme="", recebedor="")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(set(r.json()["erros"]), {"data", "nf", "cnpj", "tipo", "mat_conforme", "recebedor"})
        self.assertIn("data", self.enviar(data="2099-01-01").json()["erros"])
        self.assertFalse(EntradaNF.objects.exists())
        self.assertEqual(self.aba.gravacoes, 0)

    def test_tela_lista_e_filtra(self):
        self.enviar()
        self.assertContains(self.client.get("/core/leitor-nf/"), "Linha 9")
        self.assertContains(
            self.client.get("/core/leitor-nf/?situacao=pendente", HTTP_X_REQUESTED_WITH="fetch"), "Nenhuma entrada encontrada")

    def test_exige_login(self):
        self.client.logout()
        self.assertEqual(self.enviar().status_code, 302)
