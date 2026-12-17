"""Entrega de requisição lançada direto no Innovaro (API criaBaixada).

O Innovaro é sempre simulado aqui (requests mockado): nenhum teste chega ao ERP.
"""
from datetime import timedelta
from unittest.mock import MagicMock, patch

import requests
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils.timezone import now

from cadastro_almox.models import (
    Cc, ClasseRequisicao, Funcionario, ItensSolicitacao, OperadorAlmox, RegraSlaAlmox,
)
from core.models import Profile
from core_almox.views import (
    CHAVE_CONFIRMADA_MANUAL, CHAVE_VERIFICAR, PREFIXO_ENVIANDO,
)
from solicitacao_almox import innovaro_requisicao
from solicitacao_almox.models import SolicitacaoRequisicao

API = "solicitacao_almox.innovaro_requisicao.requests"
LIGADA = dict(
    INNOVARO_REQUISICAO_URL="https://erp-teste.invalid/api/requisicao",
    INNOVARO_REQUISICAO_TOKEN="token-de-teste",
    INNOVARO_REQUISITANTE_SUBSTITUTOS="",
)


def _resposta(status=200, json_data=None, texto=None):
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = json_data if json_data is not None else {}
    resp.text = texto if texto is not None else str(json_data)
    return resp


NADA_ENCONTRADO = _resposta(400, {"message": "Nenhuma requisição obedece aos filtros"},
                            "Nenhuma requisição obedece aos filtros")


def _criada(chave=102537983):
    return _resposta(200, {"requisicoes": [{"chave": chave, "movimentacoes": [{"chave": chave + 1}]}]})


@override_settings(**LIGADA)
class EntregaRequisicaoInnovaroTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="almox_req", password="123456")
        Profile.objects.create(user=self.user, tipo_acesso="admin")
        self.client.force_login(self.user)

        self.operador = OperadorAlmox.objects.create(matricula="0001", nome="SESMT")
        self.funcionario = Funcionario.objects.create(nome="Solicitante", matricula="4345")
        cc = Cc.objects.create(codigo="2000", nome="CC Adm Industrial")
        classe = ClasseRequisicao.objects.create(nome="Req p Produção")
        item = ItensSolicitacao.objects.create(codigo="702100", nome="Luva")
        self.sol = SolicitacaoRequisicao.objects.create(
            funcionario=self.funcionario, cc=cc, item=item, classe_requisicao=classe,
            quantidade=1, obs="Requisição automática SESMT",
        )
        self.url = reverse("lista_solicitacoes")

    def _entregar(self, sol=None):
        return self.client.post(self.url, {
            "entregar": "1", "solicitacao_id": (sol or self.sol).id, "tipo_solicitacao": "requisicao",
            "matricula": self.operador.matricula, "data_entrega": "2026-12-17T10:00",
        })

    def _verificacao(self, acao, chave=""):
        return self.client.post(self.url, {
            acao: "1", "tipo_solicitacao": "requisicao", "solicitacao_id": self.sol.id,
            "matricula": self.operador.matricula, "data_entrega": "2026-12-17T10:00",
            "chave_innovaro": chave,
        })

    def _lista(self):
        return self.client.post(self.url, {"type_sol": "requisicao", "draw": 1, "start": 0, "length": 10})

    @patch("core_almox.views.busca_saldo_recurso_central", return_value=({}, ""))
    def test_lista_tem_caixa_de_selecao_e_fila(self, _saldo):
        dados = self._lista().json()
        self.assertEqual(dados["verificacao_manual"], [])
        self.assertEqual([r["id"] for r in dados["requisicoes"]], [self.sol.id])

    @patch(f"{API}.post")
    @patch(f"{API}.get")
    def test_sucesso_lanca_e_entrega(self, get, post):
        get.return_value = NADA_ENCONTRADO
        post.return_value = _criada()

        resposta = self._entregar()

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.json()["chave"], "102537983")
        corpo = post.call_args.kwargs["json"]
        self.assertEqual(corpo["deposito"], "Almox Central")
        req = corpo["requisicoes"][0]
        self.assertEqual(req["classe"], "Req p Produção")
        self.assertEqual(req["recurso"], "702100")
        self.assertEqual(req["requisitan"], "4345")
        self.assertEqual(req["ccustres"], "CC Adm Industrial")
        self.assertTrue(req["observacao"].startswith(f"[CMGPROD#{self.sol.id}]"))
        self.sol.refresh_from_db()
        self.assertEqual(self.sol.entregue_por, self.operador)
        self.assertIsNotNone(self.sol.data_entrega)
        self.assertEqual(self.sol.chave_innovaro, "102537983")
        self.assertEqual(self.sol.rpa, "OK")  # o robô ignora

    @patch(f"{API}.post")
    @patch(f"{API}.get")
    def test_recusa_libera_para_tentar_de_novo(self, get, post):
        get.return_value = NADA_ENCONTRADO
        post.return_value = _resposta(400, {"message": "Recurso não encontrado"})

        resposta = self._entregar()

        self.assertEqual(resposta.status_code, 502)
        self.assertIn("Recurso não encontrado", resposta.json()["mensagem"])
        self.assertFalse(resposta.json()["verificar"])
        self.sol.refresh_from_db()
        self.assertIsNone(self.sol.chave_innovaro)
        self.assertIsNone(self.sol.entregue_por)
        self.assertIsNone(self.sol.data_entrega)  # sem data o robô não pega
        self.assertTrue(self.sol.rpa.startswith("ERRO:"))

    @patch(f"{API}.post", side_effect=requests.exceptions.ReadTimeout("Read timed out"))
    @patch(f"{API}.get")
    def test_demora_vai_para_verificacao_manual(self, get, post):
        get.return_value = NADA_ENCONTRADO

        resposta = self._entregar()

        self.assertEqual(resposta.status_code, 502)
        self.assertTrue(resposta.json()["verificar"])
        self.assertIn("verificação manual", resposta.json()["mensagem"])
        self.sol.refresh_from_db()
        self.assertEqual(self.sol.chave_innovaro, CHAVE_VERIFICAR)
        self.assertIsNone(self.sol.entregue_por)
        self.assertIsNone(self.sol.data_entrega)
        self.assertTrue(self.sol.rpa.startswith("VERIFICAR"))  # o robô ignora
        self.assertEqual(get.call_count, 2)  # procurou a marca depois do timeout

        # Entregar de novo não chama o Innovaro
        resposta = self._entregar()
        self.assertEqual(resposta.status_code, 409)
        self.assertEqual(post.call_count, 1)

        # sai da tabela normal e aparece na fila
        with patch("core_almox.views.busca_saldo_recurso_central", return_value=({}, "")):
            dados = self._lista().json()
        self.assertEqual(dados["requisicoes"], [])
        self.assertEqual([r["id"] for r in dados["verificacao_manual"]], [self.sol.id])

    @patch(f"{API}.post", side_effect=requests.exceptions.ReadTimeout("Read timed out"))
    @patch(f"{API}.get")
    def test_resposta_perdida_mas_gravou(self, get, post):
        get.side_effect = [NADA_ENCONTRADO, _resposta(200, {"requisicoes": [
            {"chave": 777, "observacao": f"[CMGPROD#{self.sol.id}] obs"},
        ]})]

        resposta = self._entregar()

        self.assertEqual(resposta.status_code, 200)
        self.sol.refresh_from_db()
        self.assertEqual(self.sol.chave_innovaro, "777")
        self.assertEqual(self.sol.rpa, "OK")

    @patch(f"{API}.post")
    @patch(f"{API}.get", side_effect=requests.exceptions.ConnectTimeout("fora do ar"))
    def test_innovaro_fora_do_ar_nao_envia(self, get, post):
        resposta = self._entregar()
        self.assertEqual(resposta.status_code, 502)
        post.assert_not_called()
        self.sol.refresh_from_db()
        self.assertIsNone(self.sol.chave_innovaro)

    @patch(f"{API}.post", side_effect=requests.exceptions.ReadTimeout("x"))
    @patch(f"{API}.get", return_value=NADA_ENCONTRADO)
    def test_confirmar_que_ja_esta_no_innovaro(self, get, post):
        self._entregar()
        resposta = self._verificacao("verificacao_confirmar")
        self.assertEqual(resposta.status_code, 200)
        self.sol.refresh_from_db()
        self.assertEqual(self.sol.entregue_por, self.operador)
        self.assertEqual(self.sol.chave_innovaro, CHAVE_CONFIRMADA_MANUAL)
        self.assertEqual(self.sol.rpa, "OK")
        self.assertEqual(post.call_count, 1)

        # resolver de novo é recusado
        self.assertEqual(self._verificacao("verificacao_reenviar").status_code, 409)

    def test_lancar_de_novo_acha_a_que_ja_existe(self):
        with patch(f"{API}.get", return_value=NADA_ENCONTRADO), \
                patch(f"{API}.post", side_effect=requests.exceptions.ReadTimeout("x")):
            self._entregar()

        achou = _resposta(200, {"requisicoes": [{"chave": 555, "observacao": f"[CMGPROD#{self.sol.id}]"}]})
        with patch(f"{API}.get", return_value=achou), patch(f"{API}.post") as post:
            resposta = self._verificacao("verificacao_reenviar")

        self.assertEqual(resposta.status_code, 200)
        post.assert_not_called()  # não baixou duas vezes
        self.sol.refresh_from_db()
        self.assertEqual(self.sol.chave_innovaro, "555")
        self.assertEqual(self.sol.entregue_por, self.operador)

    @patch("core_almox.views.busca_saldo_recurso_central", return_value=({}, ""))
    def test_envio_que_morreu_no_meio_vai_para_a_fila(self, _saldo):
        velho = (now() - timedelta(minutes=5)).isoformat()
        SolicitacaoRequisicao.objects.filter(id=self.sol.id).update(
            chave_innovaro="PROCESSANDO", rpa=PREFIXO_ENVIANDO + velho)
        recente = SolicitacaoRequisicao.objects.create(
            funcionario=self.funcionario, cc=self.sol.cc, item=self.sol.item,
            classe_requisicao=self.sol.classe_requisicao, quantidade=2,
            chave_innovaro="PROCESSANDO", rpa=PREFIXO_ENVIANDO + now().isoformat(),
        )

        dados = self._lista().json()

        self.assertEqual([r["id"] for r in dados["verificacao_manual"]], [self.sol.id])
        recente.refresh_from_db()
        self.assertEqual(recente.chave_innovaro, "PROCESSANDO")  # ainda dentro do prazo

    def test_varias_seguidas_uma_falha_nao_para_as_outras(self):
        outra = SolicitacaoRequisicao.objects.create(
            funcionario=self.funcionario, cc=self.sol.cc, item=self.sol.item,
            classe_requisicao=self.sol.classe_requisicao, quantidade=3,
        )
        with patch(f"{API}.get", return_value=NADA_ENCONTRADO), \
                patch(f"{API}.post", side_effect=[_resposta(400, {"message": "Sem saldo"}), _criada(900)]):
            self.assertEqual(self._entregar(self.sol).status_code, 502)
            self.assertEqual(self._entregar(outra).status_code, 200)
        outra.refresh_from_db()
        self.assertEqual(outra.chave_innovaro, "900")

    @override_settings(INNOVARO_REQUISICAO_TOKEN="")
    @patch(f"{API}.post")
    def test_sem_api_mantem_o_fluxo_do_robo(self, post):
        resposta = self._entregar()
        self.assertEqual(resposta.status_code, 200)
        post.assert_not_called()
        self.sol.refresh_from_db()
        self.assertEqual(self.sol.entregue_por, self.operador)
        self.assertIsNone(self.sol.rpa)

    @override_settings(INNOVARO_REQUISITANTE_SUBSTITUTOS="4607:SUBST1, 9999:X")
    def test_substituto_do_requisitante(self):
        self.assertEqual(innovaro_requisicao.requisitante("4607"), "SUBST1")
        self.assertEqual(innovaro_requisicao.requisitante("4345"), "4345")


@override_settings(**LIGADA)
class RequisicaoDoOperadorTests(TestCase):
    """Operador do almox pedindo para si: a requisição já sai entregue."""

    def setUp(self):
        self.user = User.objects.create_user(username="op", password="123456")
        Profile.objects.create(user=self.user, tipo_acesso="admin")
        self.client.force_login(self.user)
        OperadorAlmox.objects.create(matricula="4345", nome="Operador")
        self.funcionario = Funcionario.objects.create(nome="Operador", matricula="4345")
        self.cc = Cc.objects.create(codigo="2000", nome="CC Adm Industrial")
        self.funcionario.cc.add(self.cc)
        self.classe = ClasseRequisicao.objects.create(nome="Req p Consumo")
        self.item = ItensSolicitacao.objects.create(codigo="702100", nome="Luva")
        self.item.classe_requisicao.add(self.classe)
        self.status = RegraSlaAlmox.objects.create(prioridade="Alto", minutos_limite=30)

    def _criar(self):
        return self.client.post(reverse("criar_solicitacoes"), {
            "form_type": "requisicao",
            "requisicao-funcionario": self.funcionario.id,
            "requisicao-cc": self.cc.id,
            "requisicao-item": self.item.id,
            "requisicao-classe_requisicao": self.classe.id,
            "requisicao-quantidade": "1",
            "requisicao-status": self.status.id,
        }, HTTP_X_REQUESTED_WITH="fetch")

    @patch(f"{API}.post", return_value=_criada(4242))
    @patch(f"{API}.get", return_value=NADA_ENCONTRADO)
    def test_operador_lanca_na_hora(self, get, post):
        resposta = self._criar()
        self.assertEqual(resposta.status_code, 201, resposta.content)
        sol = SolicitacaoRequisicao.objects.get()
        self.assertEqual(sol.chave_innovaro, "4242")
        self.assertEqual(sol.rpa, "OK")
        self.assertIsNotNone(sol.entregue_por)

    @patch(f"{API}.post", side_effect=requests.exceptions.ReadTimeout("x"))
    @patch(f"{API}.get", return_value=NADA_ENCONTRADO)
    def test_operador_sem_resposta_fica_para_verificar(self, get, post):
        resposta = self._criar()
        self.assertEqual(resposta.status_code, 201)
        self.assertTrue(resposta.json().get("aviso"))
        sol = SolicitacaoRequisicao.objects.get()
        self.assertEqual(sol.chave_innovaro, CHAVE_VERIFICAR)
        self.assertIsNone(sol.entregue_por)


class CentroCustoInnovaroTests(TestCase):
    def test_prefixo_cc(self):
        f = innovaro_requisicao.centro_custo_innovaro
        self.assertEqual(f("Corte/Estamparia"), "CC Corte/Estamparia")
        self.assertEqual(f("Depto. Pessoal"), "CC Depto. Pessoal")
        self.assertEqual(f("CC Adm Industrial"), "CC Adm Industrial")
        self.assertEqual(f("VERIF CC PROTOTIPOS"), "VERIF CC PROTOTIPOS")
        self.assertEqual(f("  cc   Solda "), "cc Solda")

    @override_settings(**LIGADA)
    def test_lancar_envia_nome_do_innovaro_e_explica_recusa(self):
        sol = SolicitacaoRequisicao.objects.create(
            funcionario=Funcionario.objects.create(nome="Op", matricula="4322"),
            cc=Cc.objects.create(codigo="2213", nome="Corte/Estamparia"),
            item=ItensSolicitacao.objects.create(codigo="507124", nome="Item"),
            classe_requisicao=ClasseRequisicao.objects.create(nome="Req p Consumo"),
            quantidade=4,
        )
        recusa = _resposta(400, {"message": "Não existe(m) requisição(ões) a ser(em) aprovada(s)."},
                           "Não existe(m) requisição(ões) a ser(em) aprovada(s).")
        with patch(API) as req:
            req.get.return_value = NADA_ENCONTRADO
            req.post.return_value = recusa
            req.RequestException = requests.RequestException
            req.ConnectTimeout = requests.ConnectTimeout
            with self.assertRaises(innovaro_requisicao.RequisicaoRecusada) as erro:
                innovaro_requisicao.lancar(sol)
        corpo = req.post.call_args.kwargs["json"]["requisicoes"][0]
        self.assertEqual(corpo["ccustres"], "CC Corte/Estamparia")
        self.assertIn("centro de custo", str(erro.exception))
