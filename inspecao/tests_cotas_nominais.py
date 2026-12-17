from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from cadastro.models import Pecas
from core.models import Profile
from inspecao.models import CotaNominal, Inspecao, formatar_numero_cota


class FormatarNumeroCotaTests(TestCase):
    def test_formato_brasileiro_sem_zeros(self):
        self.assertEqual(formatar_numero_cota(Decimal("20.000")), "20")
        self.assertEqual(formatar_numero_cota(Decimal("20.500")), "20,5")
        self.assertEqual(formatar_numero_cota(Decimal("0.050")), "0,05")
        self.assertEqual(formatar_numero_cota(Decimal("100")), "100")


LINHA = ("nome", "nominal", "tolerancia_inferior", "tolerancia_superior")


def _linhas(*linhas):
    """[{nome:..}, ...] -> {'linha-0-nome': .., ...}"""
    corpo = {}
    for i, linha in enumerate(linhas):
        for campo, valor in linha.items():
            corpo[f"linha-{i}-{campo}"] = valor
    return corpo


class CadastroCotasNominaisTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="qualidade", password="123456")
        Profile.objects.create(user=self.user, tipo_acesso="admin")
        self.client.force_login(self.user)
        self.peca = Pecas.objects.create(codigo="031520", descricao="EIXO DIANTEIRO")
        self.outra = Pecas.objects.create(codigo="040111", descricao="CHAPA BASE")
        self.url = reverse("inspecao:cotas-nominais")

    def _post(self, corpo):
        return self.client.post(self.url, corpo, HTTP_X_REQUESTED_WITH="fetch")

    def _criar(self, **dados):
        linha = {"nome": "Ø Furo", "nominal": "20,5", "tolerancia_inferior": "0,1", "tolerancia_superior": "0,2"}
        linha.update({k: v for k, v in dados.items() if k in LINHA})
        corpo = {"acao": "criar", "peca": self.peca.id, "processo": "usinagem"}
        corpo.update({k: v for k, v in dados.items() if k not in LINHA})
        corpo.update(_linhas(linha))
        return self._post(corpo)

    def _editar(self, cota, processo="usinagem", **linha):
        corpo = {"acao": "editar", "item_id": cota.id, "peca": self.peca.id, "processo": processo}
        corpo.update(_linhas(linha))
        return self._post(corpo)

    def test_cria_cota_com_cabecalho_e_faixa(self):
        resposta = self._criar()
        self.assertEqual(resposta.status_code, 201, resposta.content)
        item = resposta.json()["itens"][0]
        self.assertEqual(item["cabecalho"], "Ø Furo · 20,5")
        self.assertEqual(item["faixa"], "20,4 a 20,7")
        self.assertEqual(item["ordem"], 1)
        self.assertEqual(resposta.json()["item"]["peca"], "031520")
        cota = CotaNominal.objects.get()
        self.assertEqual(cota.nominal, Decimal("20.500"))
        self.assertEqual(cota.criado_por, self.user)

    def test_ordem_segue_a_proxima_coluna(self):
        self._criar(nome="A")
        self._criar(nome="B")
        self.assertEqual(list(CotaNominal.objects.order_by("ordem").values_list("nome", "ordem")), [("A", 1), ("B", 2)])

    def test_cria_varias_de_uma_vez_nas_colunas_seguintes(self):
        self._criar(nome="Existente")
        corpo = {"acao": "criar", "peca": self.peca.id, "processo": "usinagem"}
        corpo.update(_linhas(
            {"nome": "A", "nominal": "10", "tolerancia_inferior": "0", "tolerancia_superior": "0,1"},
            {"nome": "", "nominal": "", "tolerancia_inferior": "0,1", "tolerancia_superior": "0,1"},  # só tolerância: ignorada
            {"nome": "B", "nominal": "20", "tolerancia_inferior": "0,2", "tolerancia_superior": "0,2"},
        ))
        resposta = self._post(corpo)
        self.assertEqual(resposta.status_code, 201, resposta.content)
        self.assertIn("2 cotas cadastradas", resposta.json()["mensagem"])
        self.assertEqual(
            list(CotaNominal.objects.order_by("ordem").values_list("nome", "ordem")),
            [("Existente", 1), ("A", 2), ("B", 3)],
        )

    def test_lote_com_erro_nao_grava_nenhuma(self):
        corpo = {"acao": "criar", "peca": self.peca.id, "processo": "usinagem"}
        corpo.update(_linhas(
            {"nome": "A", "nominal": "10", "tolerancia_inferior": "0", "tolerancia_superior": "0"},
            {"nome": "B", "nominal": "x", "tolerancia_inferior": "0", "tolerancia_superior": ""},
            {"nome": "a", "nominal": "5", "tolerancia_inferior": "0", "tolerancia_superior": "0"},
        ))
        resposta = self._post(corpo)
        self.assertEqual(resposta.status_code, 400)
        erros = resposta.json()["erros"]
        self.assertEqual(erros["linha-1-nominal"], "Número inválido.")
        self.assertIn("linha-1-tolerancia_superior", erros)
        self.assertEqual(erros["linha-2-nome"], "Nome repetido nesta lista.")
        self.assertNotIn("linha-0-nome", erros)
        self.assertFalse(CotaNominal.objects.exists())

    def test_lote_que_passa_do_limite(self):
        self._criar(processo="estamparia", nome="A")
        self._criar(processo="estamparia", nome="B")
        corpo = {"acao": "criar", "peca": self.peca.id, "processo": "estamparia"}
        corpo.update(_linhas(*[
            {"nome": n, "nominal": "1", "tolerancia_inferior": "0", "tolerancia_superior": "0"} for n in "CDE"
        ]))
        resposta = self._post(corpo)
        self.assertEqual(resposta.status_code, 400)
        self.assertIn("mais 2", resposta.json()["erros"]["processo"])
        self.assertEqual(CotaNominal.objects.count(), 2)

    def test_obrigatorios_e_numeros(self):
        resposta = self._criar(peca="", processo="", nome="", nominal="abc", tolerancia_inferior="-1", tolerancia_superior="")
        self.assertEqual(resposta.status_code, 400)
        erros = resposta.json()["erros"]
        self.assertEqual(set(erros), {
            "peca", "processo", "linha-0-nome", "linha-0-nominal",
            "linha-0-tolerancia_inferior", "linha-0-tolerancia_superior",
        })
        self.assertEqual(erros["linha-0-tolerancia_inferior"], "A tolerância não pode ser negativa.")

    def test_aceita_ponto_como_decimal(self):
        self.assertEqual(self._criar(nominal="20.5").status_code, 201)
        self.assertEqual(CotaNominal.objects.get().nominal, Decimal("20.500"))

    def test_nome_repetido_na_mesma_peca_e_processo(self):
        self._criar()
        resposta = self._criar(nome="ø furo")
        self.assertEqual(resposta.status_code, 400)
        self.assertIn("linha-0-nome", resposta.json()["erros"])
        # em outro processo pode
        self.assertEqual(self._criar(processo="furacao").status_code, 201)

    def test_cabecalho_maior_que_30_caracteres(self):
        resposta = self._criar(nome="Comprimento total ab", nominal="123456,789")
        self.assertEqual(resposta.status_code, 400)
        self.assertIn("Encurte o nome", resposta.json()["erros"]["linha-0-nome"])

    def test_limite_de_colunas_da_estamparia(self):
        for nome in "ABCD":
            self.assertEqual(self._criar(processo="estamparia", nome=nome).status_code, 201)
        resposta = self._criar(processo="estamparia", nome="E")
        self.assertEqual(resposta.status_code, 400)
        self.assertIn("4 cotas", resposta.json()["erros"]["processo"])

    def test_editar_e_trocar_de_processo_vai_para_ultima_coluna(self):
        self._criar(nome="A", processo="furacao")
        cota = CotaNominal.objects.get(nome="A")
        self._criar(nome="B")  # usinagem, coluna 1
        resposta = self._editar(cota, nome="A", nominal="10", tolerancia_inferior="0", tolerancia_superior="0,05")
        self.assertEqual(resposta.status_code, 200, resposta.content)
        cota.refresh_from_db()
        self.assertEqual((cota.processo, cota.ordem, cota.nominal), ("usinagem", 2, Decimal("10.000")))

    def test_editar_mantem_a_coluna(self):
        self._criar(nome="A")
        self._criar(nome="B")
        cota = CotaNominal.objects.get(nome="A")
        self._editar(cota, nome="A2", nominal="21", tolerancia_inferior="0", tolerancia_superior="0")
        cota.refresh_from_db()
        self.assertEqual((cota.nome, cota.ordem), ("A2", 1))

    def test_editar_sem_mudar_o_nome_nao_acusa_repetido(self):
        self._criar(nome="A")
        cota = CotaNominal.objects.get()
        resposta = self._editar(cota, nome="A", nominal="30", tolerancia_inferior="0", tolerancia_superior="0")
        self.assertEqual(resposta.status_code, 200, resposta.content)

    def test_excluir(self):
        self._criar()
        cota = CotaNominal.objects.get()
        resposta = self._post({"acao": "excluir", "item_id": cota.id})
        self.assertEqual(resposta.status_code, 200)
        self.assertFalse(CotaNominal.objects.exists())

    def test_lista_filtra_por_processo_e_busca(self):
        self._criar(nome="Furo")
        self._criar(nome="Aba", processo="estamparia", peca=self.outra.id)
        pagina = self.client.get(self.url)
        self.assertContains(pagina, "Cotas nominais")
        parcial = self.client.get(self.url, {"processo": "estamparia"}, HTTP_X_REQUESTED_WITH="fetch")
        self.assertContains(parcial, "040111")
        self.assertNotContains(parcial, "031520")
        busca = self.client.get(self.url, {"search": "furo"}, HTTP_X_REQUESTED_WITH="fetch")
        self.assertContains(busca, "031520")
        self.assertNotContains(busca, "040111")

    def test_api_cotas_da_peca(self):
        self._criar(nome="A")
        self._criar(nome="B", processo="estamparia")
        dados = self.client.get(reverse("inspecao:api-cotas-nominais-peca", args=[self.peca.id])).json()
        self.assertEqual([c["nome"] for c in dados["processos"]["usinagem"]], ["A"])
        self.assertEqual(dados["limites"]["estamparia"], 4)

    def test_exige_login(self):
        self.client.logout()
        resposta = self.client.get(self.url)
        self.assertEqual(resposta.status_code, 302)


class ApiCotasDaInspecaoTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="inspetor", password="123456")
        Profile.objects.create(user=self.user, tipo_acesso="inspetor")
        self.client.force_login(self.user)
        self.peca = Pecas.objects.create(codigo="031520", descricao="EIXO")
        self.inspecao = Inspecao.objects.create()

    def _cota(self, processo, nome, ordem, nominal="10"):
        return CotaNominal.objects.create(
            peca=self.peca, processo=processo, nome=nome, ordem=ordem,
            nominal=Decimal(nominal), tolerancia_inferior=Decimal("0.1"), tolerancia_superior=Decimal("0.2"),
        )

    def _url(self, inspecao_id=None):
        return reverse("inspecao:api-cotas-nominais-inspecao", args=[inspecao_id or self.inspecao.id])

    def test_agrupa_por_processo_na_ordem_das_colunas(self):
        self._cota("usinagem", "B", 2)
        self._cota("usinagem", "A", 1)
        self._cota("estamparia", "E", 1)
        with patch("inspecao.views.cotas_nominais._peca_da_inspecao", return_value=self.peca.id):
            dados = self.client.get(self._url()).json()
        self.assertEqual([c["nome"] for c in dados["processos"]["usinagem"]], ["A", "B"])
        self.assertEqual(dados["processos"]["estamparia"][0]["minimo"], 9.9)
        self.assertEqual(dados["processos"]["estamparia"][0]["maximo"], 10.2)
        self.assertEqual(dados["processos"]["serra"], [])

    def test_respeita_a_coluna_do_cadastro(self):
        self._cota("estamparia", "Largura", 2)
        self._cota("estamparia", "A", 9)   # passa do limite: vai para a 1ª livre
        self._cota("estamparia", "B", 2)   # coluna ocupada: vai para a próxima livre
        with patch("inspecao.views.cotas_nominais._peca_da_inspecao", return_value=self.peca.id):
            dados = self.client.get(self._url()).json()
        colunas = [(c["nome"], c["coluna"]) for c in dados["processos"]["estamparia"]]
        self.assertEqual(colunas, [("B", 1), ("Largura", 2), ("A", 3)])

    def test_peca_sem_cotas_vem_vazio(self):
        with patch("inspecao.views.cotas_nominais._peca_da_inspecao", return_value=self.peca.id):
            dados = self.client.get(self._url()).json()
        self.assertTrue(all(lista == [] for lista in dados["processos"].values()))

    def test_inspecao_inexistente(self):
        self.assertEqual(self.client.get(self._url(999999)).status_code, 404)
