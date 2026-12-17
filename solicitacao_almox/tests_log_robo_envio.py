"""Envio ao Innovaro (API) pela tela Log do robô.

O Innovaro é sempre simulado (lancar mockado) e a linha da tabela também
(_linha_por_id usa SQL só do Postgres).
"""
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from cadastro_almox.models import Cc, ClasseRequisicao, Funcionario, ItensSolicitacao
from core.models import Profile
from core_almox.models import RegistroAcaoSolicitacaoAlmox
from solicitacao_almox import innovaro_requisicao, views_log_robo
from solicitacao_almox.models import SolicitacaoRequisicao

LIGADA = dict(
    INNOVARO_REQUISICAO_URL="https://erp-teste.invalid/api/requisicao",
    INNOVARO_REQUISICAO_TOKEN="token-de-teste",
    INNOVARO_REQUISITANTE_SUBSTITUTOS="",
)
LANCAR = "solicitacao_almox.views_log_robo.innovaro_requisicao.lancar"
LINHA = "solicitacao_almox.views_log_robo._linha_por_id"


@override_settings(**LIGADA)
@patch(LINHA, lambda sid: {"id": sid})
class EnvioInnovaroLogRoboTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="almox", password="123456")
        Profile.objects.create(user=self.user, tipo_acesso="admin")
        self.client.force_login(self.user)
        self.base = dict(
            funcionario=Funcionario.objects.create(nome="Solicitante", matricula="4345"),
            cc=Cc.objects.create(codigo="2000", nome="CC Adm Industrial"),
            item=ItensSolicitacao.objects.create(codigo="702100", nome="Luva"),
            classe_requisicao=ClasseRequisicao.objects.create(nome="Req p Produção"),
            quantidade=1,
            data_entrega=timezone.now(),
        )

    def _sol(self, **campos):
        return SolicitacaoRequisicao.objects.create(**{**self.base, **campos})

    def _enviar(self, sol):
        return self.client.post(
            reverse("api_log_robo_enviar_innovaro", args=[sol.id]), "{}", content_type="application/json"
        )

    def test_pendente_lancada_com_sucesso(self):
        sol = self._sol(rpa=None)
        with patch(LANCAR, return_value=102537999) as lancar:
            resposta = self._enviar(sol)
        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertEqual(resposta.json()["chave"], "102537999")
        lancar.assert_called_once()
        sol.refresh_from_db()
        self.assertEqual((sol.rpa, sol.chave_innovaro), ("OK", "102537999"))
        self.assertTrue(RegistroAcaoSolicitacaoAlmox.objects.filter(
            acao="envio_api", solicitacao_id_original=sol.id).exists())

    def test_erro_do_robo_pode_ser_reenviado(self):
        sol = self._sol(rpa="ERRO: Saldo insuficiente")
        with patch(LANCAR, return_value=1):
            self.assertEqual(self._enviar(sol).status_code, 200)

    def test_innovaro_recusa_volta_para_erro(self):
        sol = self._sol(rpa=None)
        with patch(LANCAR, side_effect=innovaro_requisicao.RequisicaoRecusada("Regra contábil não encontrada")):
            resposta = self._enviar(sol)
        self.assertEqual(resposta.status_code, 502)
        self.assertEqual(resposta.json()["situacao"], "erro")
        sol.refresh_from_db()
        self.assertEqual(sol.rpa, "ERRO: Regra contábil não encontrada")
        self.assertIsNone(sol.chave_innovaro)

    def test_sem_resposta_vai_para_verificar(self):
        sol = self._sol(rpa=None)
        with patch(LANCAR, side_effect=innovaro_requisicao.ResultadoIncerto("timeout")):
            resposta = self._enviar(sol)
        self.assertEqual(resposta.json()["situacao"], "verificar")
        sol.refresh_from_db()
        self.assertTrue(sol.rpa.startswith("VERIFICAR NO INNOVARO:"))
        self.assertIsNone(sol.chave_innovaro)

    def test_nao_envia_o_que_ja_esta_ok_ou_em_verificar(self):
        ok = self._sol(rpa="OK", chave_innovaro="123")
        verificar = self._sol(rpa="VERIFICAR: sem confirmação")
        with patch(LANCAR) as lancar:
            self.assertEqual(self._enviar(ok).status_code, 409)
            self.assertEqual(self._enviar(verificar).status_code, 409)
        lancar.assert_not_called()

    def test_nao_envia_requisicao_nao_entregue(self):
        sol = self._sol(rpa=None, data_entrega=None)
        with patch(LANCAR) as lancar:
            self.assertEqual(self._enviar(sol).status_code, 409)
        lancar.assert_not_called()

    def test_enviando_por_outro_usuario(self):
        sol = self._sol(
            rpa=views_log_robo.PREFIXO_ENVIANDO_TELA + timezone.now().isoformat(), chave_innovaro="PROCESSANDO",
        )
        with patch(LANCAR) as lancar:
            resposta = self._enviar(sol)
        self.assertEqual(resposta.status_code, 409)
        self.assertIn("outro usuário", resposta.json()["mensagem"])
        lancar.assert_not_called()

    def test_durante_o_envio_o_robo_nao_pega(self):
        """Enquanto envia, o retorno começa com VERIFICAR (o robô ignora)."""
        sol = self._sol(rpa=None)
        visto = {}

        def lancar(s):
            visto["rpa"] = SolicitacaoRequisicao.objects.get(pk=s.pk).rpa
            return 5

        with patch(LANCAR, side_effect=lancar):
            self._enviar(sol)
        self.assertTrue(visto["rpa"].upper().startswith("VERIFICAR"))

    @override_settings(INNOVARO_REQUISICAO_URL="", INNOVARO_REQUISICAO_TOKEN="")
    def test_api_desligada(self):
        sol = self._sol(rpa=None)
        self.assertEqual(self._enviar(sol).status_code, 400)
