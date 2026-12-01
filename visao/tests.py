import json
from datetime import datetime, timedelta, timezone as dt_timezone

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from cadastro.models import Maquina, Setor
from core.models import Ordem, OrdemProcesso, Profile

from .models import CentroVisao, EventoVisao, LeituraContagem, MensagemVisaoBruta
from apontamento_usinagem.models import PecasOrdem
from cadastro.models import Operador, Pecas

from .services import conferencia_ordem, conferencia_ordens_finalizadas, registrar_mensagem, resumo_ordem

TS = 1794241737  # 09/11/2026 16:28:57 UTC


def data(centro, contagem, ts, **extra):
    return f'vc/cemag/{centro}/data', json.dumps({'centro': centro, 'contagem': contagem, 'timestamp': ts, **extra})


def status(centro, contagem, ts, peca_id):
    mensagem = f'Peca ID {peca_id} chegou a SAIDA e foi contabilizada'
    return f'vc/cemag/{centro}/status', json.dumps(
        {'centro': centro, 'mensagem': mensagem, 'timestamp': ts, 'contagem': contagem}
    )


def momento(ts):
    return datetime.fromtimestamp(ts, tz=dt_timezone.utc)


class RegistroMensagensTests(TestCase):

    def test_contagem_cria_leitura_e_centro_sem_maquina(self):
        tipo, leitura, criada = registrar_mensagem(*data('centro5', 1, TS))

        self.assertEqual((tipo, criada), ('contagem', True))
        self.assertEqual(leitura.contagem, 1)
        self.assertEqual(leitura.momento, momento(TS))
        self.assertIsNone(leitura.maquina)
        self.assertIsNone(leitura.ordem)
        self.assertTrue(CentroVisao.objects.filter(codigo='centro5', maquina__isnull=True).exists())

    def test_mensagem_repetida_nao_vira_duas_pecas(self):
        registrar_mensagem(*data('centro5', 1, TS))
        tipo, _, criada = registrar_mensagem(*data('centro5', 1, TS))

        self.assertEqual((tipo, criada), ('contagem', False))
        self.assertEqual(LeituraContagem.objects.count(), 1)

    def test_payload_invalido_e_topico_estranho_viram_mensagem_bruta(self):
        self.assertEqual(registrar_mensagem('vc/cemag/centro5/data', b'nao e json')[0], 'bruta')
        self.assertEqual(registrar_mensagem('vc/cemag/centro5/data', '{"centro": "centro5"}')[0], 'bruta')
        self.assertEqual(registrar_mensagem('outro/topico', '{}')[0], 'bruta')
        self.assertEqual(MensagemVisaoBruta.objects.count(), 3)
        self.assertEqual(LeituraContagem.objects.count(), 0)

    def test_comando_cmd_e_ignorado(self):
        self.assertEqual(registrar_mensagem('vc/cemag/centro5/cmd', 'iniciar'), ('ignorada', None, False))
        self.assertEqual(MensagemVisaoBruta.objects.count(), 0)

    def test_status_depois_do_data_completa_peca_id(self):
        registrar_mensagem(*data('centro5', 3, TS))
        registrar_mensagem(*status('centro5', 3, TS, peca_id=68))

        self.assertEqual(LeituraContagem.objects.get().peca_id, 68)
        self.assertEqual(EventoVisao.objects.count(), 1)

    def test_status_antes_do_data_tambem_casa(self):
        registrar_mensagem(*status('centro5', 3, TS + 1, peca_id=68))
        _, leitura, _ = registrar_mensagem(*data('centro5', 3, TS))

        self.assertEqual(leitura.peca_id, 68)

    def test_ordem_producao_quando_vem_preenchida(self):
        _, leitura, _ = registrar_mensagem(*data('centro5', 3, TS, ordem_producao='OP-4412'))
        self.assertEqual(leitura.ordem_producao, 'OP-4412')


class VinculoComOrdemTests(TestCase):

    def setUp(self):
        self.setor = Setor.objects.create(nome='usinagem')
        self.maquina = Maquina.objects.create(nome='CENTRO DE USINAGEM 5', setor=self.setor, tipo='maquina')
        CentroVisao.objects.create(codigo='centro5', maquina=self.maquina)
        self.ordem = Ordem.objects.create(grupo_maquina='usinagem', maquina=self.maquina, status_atual='iniciada')
        self.processo = OrdemProcesso.objects.create(
            ordem=self.ordem, status='iniciada', data_inicio=momento(TS) - timedelta(minutes=30)
        )

    def test_peca_vai_para_a_ordem_iniciada_na_maquina(self):
        _, leitura, _ = registrar_mensagem(*data('centro5', 1, TS))

        self.assertEqual(leitura.maquina, self.maquina)
        self.assertEqual(leitura.ordem, self.ordem)

    def test_peca_depois_do_fim_da_ordem_fica_sem_ordem(self):
        self.processo.data_fim = momento(TS) - timedelta(minutes=1)
        self.processo.save()

        _, leitura, _ = registrar_mensagem(*data('centro5', 1, TS))

        self.assertEqual(leitura.maquina, self.maquina)
        self.assertIsNone(leitura.ordem)

    def test_reinicio_da_contagem_continua_somando_pecas_da_ordem(self):
        # 15 -> parar/iniciar -> 1, 2: a contagem zera, mas são 3 peças na ordem
        for contagem, ts in [(15, TS), (1, TS + 60), (2, TS + 120)]:
            registrar_mensagem(*data('centro5', contagem, ts))

        self.assertEqual(resumo_ordem(self.ordem)['pecas'], 3)
        self.assertEqual(resumo_ordem(self.ordem)['reinicios'], 1)

    def test_pulo_soma_as_pecas_perdidas_na_ordem(self):
        for contagem, ts in [(3, TS), (4, TS + 60), (7, TS + 120)]:
            registrar_mensagem(*data('centro5', contagem, ts))

        resumo = resumo_ordem(self.ordem)
        self.assertEqual(resumo['pecas'], 5)  # 1 (primeira) + 1 + 3
        self.assertEqual(resumo['pecas_perdidas'], 2)
        self.assertEqual(resumo['leituras'], 3)


def tipos(centro='centro5'):
    return list(
        LeituraContagem.objects.filter(centro__codigo=centro)
        .order_by('timestamp')
        .values_list('contagem', 'tipo_sequencia', 'contagem_anterior', 'pecas', 'pecas_perdidas')
    )


class SequenciaContagemTests(TestCase):

    def registrar(self, *pares, centro='centro5'):
        for contagem, ts in pares:
            registrar_mensagem(*data(centro, contagem, ts))

    def test_sequencia_real_de_09_11(self):
        # Saída real da escuta de 09/11/2026 no centro5 (após parar/iniciar)
        self.registrar((1, 1794241737), (2, 1794241802), (3, 1794242106), (4, 1794242995), (5, 1794243170))

        self.assertEqual(tipos(), [
            (1, 'primeira', None, 1, 0),
            (2, 'sequencial', 1, 1, 0),
            (3, 'sequencial', 2, 1, 0),
            (4, 'sequencial', 3, 1, 0),
            (5, 'sequencial', 4, 1, 0),
        ])

    def test_pulo_recupera_pecas_pelo_valor_acumulado(self):
        self.registrar((3, TS), (4, TS + 60), (7, TS + 120))

        self.assertEqual(tipos()[-1], (7, 'pulo', 4, 3, 2))

    def test_servico_desligado_conta_pecas_do_intervalo(self):
        self.registrar((5, TS))
        # ... serviço fora do ar; volta e a próxima contagem já é 12
        self.registrar((12, TS + 3600))

        self.assertEqual(tipos()[-1], (12, 'pulo', 5, 7, 6))

    def test_reinicio_conta_pecas_desde_o_reinicio(self):
        self.registrar((15, TS), (1, TS + 60))
        self.assertEqual(tipos()[-1], (1, 'reinicio', 15, 1, 0))

    def test_reinicio_com_mensagens_perdidas_depois_dele(self):
        # Reiniciou e as contagens 1 e 2 se perderam
        self.registrar((15, TS), (3, TS + 60))
        self.assertEqual(tipos()[-1], (3, 'reinicio', 15, 3, 2))

    def test_mensagem_fora_de_ordem_nao_conta_duas_vezes(self):
        # A 4 chega depois da 5: o pulo da 5 já contou a peça 4
        self.registrar((3, TS), (5, TS + 120), (4, TS + 60))

        por_contagem = {linha[0]: linha for linha in tipos()}
        self.assertEqual(por_contagem[5], (5, 'pulo', 3, 2, 1))
        self.assertEqual(por_contagem[4], (4, 'fora_de_ordem', 3, 0, 0))
        self.assertEqual(sum(linha[3] for linha in tipos()), 3)  # 1 + 2 + 0

    def test_duplicata_nao_altera_a_sequencia(self):
        self.registrar((1, TS), (2, TS + 60), (2, TS + 60), (3, TS + 120))
        self.assertEqual([linha[1] for linha in tipos()], ['primeira', 'sequencial', 'sequencial'])

    def test_centros_tem_sequencias_independentes(self):
        self.registrar((10, TS), centro='centro4')
        self.registrar((1, TS + 10), centro='centro5')
        self.registrar((11, TS + 20), centro='centro4')

        self.assertEqual(tipos('centro4')[-1], (11, 'sequencial', 10, 1, 0))
        self.assertEqual(tipos('centro5')[-1], (1, 'primeira', None, 1, 0))


class ApiContagensTests(TestCase):

    def setUp(self):
        setor = Setor.objects.create(nome='usinagem')
        self.maquina = Maquina.objects.create(nome='CENTRO DE USINAGEM 5', setor=setor, tipo='maquina')
        CentroVisao.objects.create(codigo='centro5', maquina=self.maquina)
        self.ordem = Ordem.objects.create(grupo_maquina='usinagem', maquina=self.maquina, status_atual='iniciada')
        OrdemProcesso.objects.create(ordem=self.ordem, status='iniciada', data_inicio=momento(TS) - timedelta(hours=1))
        registrar_mensagem(*data('centro5', 1, TS))
        registrar_mensagem(*data('centro5', 2, TS + 60))

        self.usuario = User.objects.create_user(username='pcp-visao', password='senha')
        Profile.objects.create(user=self.usuario, tipo_acesso='pcp')
        self.url = reverse('visao:api_contagens_maquinas') + '?setor=usinagem'

    def test_exige_login(self):
        resposta = self.client.get(self.url)
        self.assertEqual(resposta.status_code, 302)

    def test_resume_pecas_da_ordem_por_maquina(self):
        self.client.force_login(self.usuario)
        resposta = self.client.get(self.url)

        self.assertEqual(resposta.status_code, 200)
        maquina = resposta.json()['maquinas'][0]
        self.assertEqual(maquina['maquina_id'], self.maquina.id)
        self.assertEqual(maquina['centro'], 'centro5')
        self.assertEqual(maquina['ordem'], self.ordem.ordem)
        self.assertEqual(maquina['pecas_na_ordem'], 2)
        self.assertEqual(maquina['ultima_contagem'], 2)

    def test_contagem_da_ordem(self):
        self.client.force_login(self.usuario)
        resposta = self.client.get(reverse('visao:api_contagem_ordem', args=[self.ordem.id]))

        self.assertEqual(resposta.json()['pecas'], 2)


class ConferenciaTests(TestCase):
    """Câmera × operador: a câmera conta boas e mortas, o operador informa as duas."""

    def setUp(self):
        setor = Setor.objects.create(nome='usinagem')
        self.maquina = Maquina.objects.create(nome='CENTRO DE USINAGEM 5', setor=setor, tipo='maquina')
        CentroVisao.objects.create(codigo='centro5', maquina=self.maquina)
        self.peca = Pecas.objects.create(codigo='210345', descricao='FLANGE')
        self.operador = Operador.objects.create(matricula='1', nome='Maria', setor=setor)
        self.ordem = Ordem.objects.create(grupo_maquina='usinagem', maquina=self.maquina, status_atual='iniciada')
        PecasOrdem.objects.create(ordem=self.ordem, peca=self.peca, qtd_planejada=10)
        inicio = momento(TS) - timedelta(minutes=30)
        self.processo = OrdemProcesso.objects.create(ordem=self.ordem, status='iniciada', data_inicio=inicio)
        for contagem in range(1, 6):  # câmera: 5 peças
            registrar_mensagem(*data('centro5', contagem, TS + contagem * 60))

    def finalizar(self, boas, mortas):
        fim = momento(TS) + timedelta(hours=1)
        self.processo.data_fim = fim
        self.processo.save()
        OrdemProcesso.objects.create(ordem=self.ordem, status='finalizada', data_inicio=fim, data_fim=fim)
        PecasOrdem.objects.create(ordem=self.ordem, peca=self.peca, qtd_planejada=10,
                                  qtd_boa=boas, qtd_morta=mortas, operador=self.operador)
        self.ordem.status_atual = 'finalizada'
        self.ordem.operador_final = self.operador
        self.ordem.save()

    def test_em_andamento_nao_tem_diferenca(self):
        conf = conferencia_ordem(self.ordem)
        self.assertEqual((conf['situacao'], conf['pecas'], conf['diferenca']), ('em_andamento', 5, None))

    def test_boas_mais_mortas_igual_camera_e_ok(self):
        self.finalizar(boas=4, mortas=1)
        conf = conferencia_ordem(self.ordem)
        self.assertEqual((conf['situacao'], conf['apontado_total'], conf['diferenca']), ('ok', 5, 0))

    def test_operador_apontou_menos_que_a_camera(self):
        self.finalizar(boas=3, mortas=0)
        conf = conferencia_ordem(self.ordem)
        self.assertEqual((conf['situacao'], conf['diferenca']), ('divergente', -2))

    def test_tolerancia_configuravel(self):
        self.finalizar(boas=4, mortas=0)
        with self.settings(VISAO_TOLERANCIA_DIVERGENCIA=1):
            self.assertEqual(conferencia_ordem(self.ordem)['situacao'], 'ok')

    def test_maquina_sem_camera(self):
        CentroVisao.objects.update(maquina=None)
        self.assertEqual(conferencia_ordem(self.ordem)['situacao'], 'sem_visao')

    def test_lista_do_pcp_traz_finalizadas_com_divergentes_primeiro(self):
        self.finalizar(boas=3, mortas=0)
        lista = conferencia_ordens_finalizadas('usinagem', dias=3650)
        self.assertEqual(len(lista), 1)
        self.assertEqual((lista[0]['ordem'], lista[0]['operador'], lista[0]['situacao']),
                         (self.ordem.ordem, 'Maria', 'divergente'))

    def test_api_conferencia_exige_login_e_setor(self):
        url = reverse('visao:api_conferencia')
        self.assertEqual(self.client.get(url + '?setor=usinagem').status_code, 302)
        usuario = User.objects.create_user(username='pcp', password='x')
        Profile.objects.create(user=usuario, tipo_acesso='pcp')
        self.client.force_login(usuario)
        self.assertEqual(self.client.get(url).status_code, 400)
        self.assertEqual(self.client.get(url + '?setor=usinagem').json()['ordens'], [])


def video(centro, contagem, ts, url, **extra):
    return f'vc/cemag/{centro}/video', json.dumps(
        {'centro': centro, 'contagem': contagem, 'timestamp': ts, 'url': url, **extra}
    )


class VideoTests(TestCase):

    def test_video_depois_do_data_liga_na_leitura(self):
        _, leitura, _ = registrar_mensagem(*data('centro5', 3, TS))
        tipo, v, criado = registrar_mensagem(*video('centro5', 3, TS + 2, 's3://cemag-visao/c5/3.mp4', peca_id=68))
        self.assertEqual((tipo, criado, v.leitura_id, v.peca_id), ('video', True, leitura.id, 68))

    def test_video_antes_do_data_fica_pendente_e_liga_depois(self):
        registrar_mensagem(*video('centro5', 3, TS, 'https://x.s3.amazonaws.com/c5/3.mp4'))
        _, leitura, _ = registrar_mensagem(*data('centro5', 3, TS + 1))
        self.assertEqual(leitura.videos.count(), 1)

    def test_video_url_junto_do_data(self):
        topico, _ = data('centro5', 1, TS)
        payload = json.dumps({'centro': 'centro5', 'contagem': 1, 'timestamp': TS,
                              'video_url': 'https://x.s3.amazonaws.com/a.mp4'})
        _, leitura, _ = registrar_mensagem(topico, payload)
        self.assertEqual(leitura.videos.get().url, 'https://x.s3.amazonaws.com/a.mp4')

    def test_url_invalida_vira_bruta(self):
        self.assertEqual(registrar_mensagem(*video('centro5', 1, TS, 'javascript:alert(1)'))[0], 'bruta')
        self.assertEqual(registrar_mensagem(*video('centro5', 1, TS, 'http://inseguro/a.mp4'))[0], 'bruta')

    def test_mesmo_video_reentregue_nao_duplica(self):
        registrar_mensagem(*video('centro5', 1, TS, 's3://b/a.mp4'))
        self.assertFalse(registrar_mensagem(*video('centro5', 1, TS, 's3://b/a.mp4'))[2])

    def test_link_s3_sai_assinado(self):
        from .services import link_assistir_video
        _, v, _ = registrar_mensagem(*video('centro5', 1, TS, 's3://cemag-visao/c5/1.mp4'))
        with self.settings(VISAO_VIDEO_AWS_ACCESS_KEY_ID='AKIATESTE', VISAO_VIDEO_AWS_SECRET_ACCESS_KEY='x',
                           VISAO_VIDEO_AWS_REGION='us-east-1'):
            link = link_assistir_video(v)
        self.assertTrue(link.startswith('https://cemag-visao.s3'))
        self.assertIn('c5/1.mp4', link)
        self.assertIn('Signature', link)


class ConferenciaPcpTests(ConferenciaTests):
    """Linha do tempo e registro da conferência (reaproveita o cenário: câmera 5 peças)."""

    def logar(self):
        usuario = User.objects.create_user(username='pcp2', password='x')
        Profile.objects.create(user=usuario, tipo_acesso='pcp')
        self.client.force_login(usuario)
        return usuario

    def test_linha_do_tempo_marca_pulo_e_parada(self):
        registrar_mensagem(*data('centro5', 8, TS + 5 * 60 + 20 * 60))  # pulo de 5 -> 8, 20 min depois
        self.logar()
        pecas = self.client.get(reverse('visao:api_linha_do_tempo', args=[self.ordem.id])).json()['pecas']
        ultima = pecas[-1]
        self.assertEqual((ultima['contagem'], ultima['tipo'], ultima['pecas']), (8, 'pulo', 3))
        self.assertTrue(any('pulo' in a for a in ultima['alertas']))
        self.assertTrue(any('min sem peça' in a for a in ultima['alertas']))

    def test_registrar_conferencia_e_sai_dos_pendentes(self):
        self.finalizar(boas=3, mortas=0)
        usuario = self.logar()
        url = reverse('visao:api_registrar_conferencia', args=[self.ordem.id])
        r = self.client.post(url, json.dumps({'resultado': 'camera_certa', 'observacao': 'vi no vídeo'}),
                             content_type='application/json')
        self.assertEqual(r.status_code, 200)
        conf = conferencia_ordem(self.ordem)['conferencia']
        self.assertEqual((conf['resultado'], conf['pecas_camera'], conf['pecas_apontadas']), ('camera_certa', 5, 3))
        self.assertEqual(conf['conferido_por'], usuario.username)

    def test_resultado_outro_exige_observacao(self):
        self.logar()
        url = reverse('visao:api_registrar_conferencia', args=[self.ordem.id])
        r = self.client.post(url, json.dumps({'resultado': 'outro'}), content_type='application/json')
        self.assertEqual(r.status_code, 400)
        r = self.client.post(url, json.dumps({'resultado': 'qualquer'}), content_type='application/json')
        self.assertEqual(r.status_code, 400)

    def test_video_exige_login(self):
        _, v, _ = registrar_mensagem(*video('centro5', 1, TS, 'https://exemplo.com/a.mp4'))
        url = reverse('visao:assistir_video', args=[v.id])
        self.assertEqual(self.client.get(url).status_code, 302)
        self.assertNotIn('exemplo.com', self.client.get(url)['Location'])
        self.logar()
        self.assertEqual(self.client.get(url)['Location'], 'https://exemplo.com/a.mp4')


class VideoDemoTests(ConferenciaPcpTests):
    """Modo demonstração: peça sem vídeo real mostra clipe de exemplo marcado."""

    def pecas(self):
        self.logar()
        return self.client.get(reverse('visao:api_linha_do_tempo', args=[self.ordem.id])).json()

    def test_desligado_nao_inventa_video(self):
        with self.settings(VISAO_VIDEO_DEMO=False):
            dados = self.pecas()
        self.assertTrue(all(not p['videos'] for p in dados['pecas']))
        self.assertFalse(dados['resumo']['video_demo'])

    def test_ligado_toda_peca_tem_video_de_demonstracao(self):
        with self.settings(VISAO_VIDEO_DEMO=True, VISAO_VIDEO_DEMO_URLS=['https://exemplo.com/a.mp4']):
            dados = self.pecas()
        self.assertTrue(all(p['videos'][0] == {'id': None, 'url': 'https://exemplo.com/a.mp4', 'demo': True}
                            for p in dados['pecas']))

    def test_video_real_tem_prioridade_sobre_demonstracao(self):
        registrar_mensagem(*video('centro5', 1, TS + 60, 's3://b/real.mp4'))
        with self.settings(VISAO_VIDEO_DEMO=True):
            primeira = self.pecas()['pecas'][0]
        self.assertFalse(primeira['videos'][0]['demo'])


class PecasSemOpTests(TestCase):
    """Câmera contou sem OP iniciada: avisa o operador e pergunta ao iniciar a próxima OP."""

    def setUp(self):
        from django.utils import timezone
        setor = Setor.objects.create(nome='usinagem')
        self.maquina = Maquina.objects.create(nome='CENTRO DE USINAGEM 5', setor=setor, tipo='maquina')
        CentroVisao.objects.create(codigo='centro5', maquina=self.maquina)
        self.agora = timezone.now()
        self.ts = int(self.agora.timestamp())
        self.usuario = User.objects.create_user(username='op-visao', password='senha')
        Profile.objects.create(user=self.usuario, tipo_acesso='pcp')
        self.client.force_login(self.usuario)

    def contar(self, contagem, minutos_atras):
        registrar_mensagem(*data('centro5', contagem, self.ts - minutos_atras * 60))

    def ordem_rodou(self, inicio_min, fim_min=None):
        """OP na máquina que começou/terminou N minutos atrás (fim None = ainda rodando)."""
        ordem = Ordem.objects.create(grupo_maquina='usinagem', maquina=self.maquina,
                                     status_atual='iniciada' if fim_min is None else 'finalizada')
        OrdemProcesso.objects.create(
            ordem=ordem, status='iniciada',
            data_inicio=self.agora - timedelta(minutes=inicio_min),
            data_fim=None if fim_min is None else self.agora - timedelta(minutes=fim_min),
        )
        return ordem

    def pendentes(self):
        return self.client.get(reverse('visao:api_pecas_sem_op_maquina', args=[self.maquina.id])).json()

    def test_pecas_sem_op_aparecem_no_aviso(self):
        for c, atras in [(1, 10), (2, 8), (3, 6), (4, 4)]:
            self.contar(c, atras)
        aviso = self.client.get(reverse('visao:api_pecas_sem_op_setor') + '?setor=usinagem').json()
        self.assertEqual(len(aviso['maquinas']), 1)
        self.assertEqual(aviso['maquinas'][0]['pecas'], 4)
        self.assertEqual(aviso['maquinas'][0]['maquina'], 'CENTRO DE USINAGEM 5')

    def test_nao_pega_pecas_da_op_anterior(self):
        self.ordem_rodou(inicio_min=60, fim_min=20)
        self.contar(1, 30)
        # Mesmo sem OP ligada, uma peça de antes do fim da OP anterior não é pendência
        LeituraContagem.objects.update(ordem=None)
        self.contar(2, 10)
        self.contar(3, 5)
        self.assertEqual(self.pendentes()['pecas'], 2)

    def test_com_op_rodando_nao_ha_pendencia(self):
        self.contar(1, 10)
        self.ordem_rodou(inicio_min=5)
        self.assertEqual(self.pendentes()['pecas'], 0)

    def test_respeita_janela_de_horas(self):
        self.contar(1, 13 * 60)
        self.contar(2, 10)
        self.assertEqual(self.pendentes()['pecas'], 1)

    def test_incluir_passa_as_pecas_para_a_op_iniciada(self):
        for c, atras in [(1, 10), (2, 8), (3, 6)]:
            self.contar(c, atras)
        ordem = self.ordem_rodou(inicio_min=1)
        self.contar(4, 0)  # depois do início: já entra sozinha

        resposta = self.client.post(reverse('visao:api_incluir_pecas_sem_op', args=[ordem.id]))
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.json()['pecas'], 3)
        self.assertEqual(resumo_ordem(ordem)['pecas'], 4)
        self.assertFalse(LeituraContagem.objects.filter(ordem__isnull=True).exists())

    def test_responder_nao_deixa_sem_op_mas_some_do_aviso(self):
        self.contar(1, 10)
        self.ordem_rodou(inicio_min=1)
        self.assertEqual(self.pendentes()['pecas'], 0)
        self.assertEqual(LeituraContagem.objects.filter(ordem__isnull=True).count(), 1)

    def test_pcp_ve_pecas_sem_op_de_hoje(self):
        from django.utils import timezone
        if timezone.localtime(self.agora).hour == 0 and timezone.localtime(self.agora).minute < 15:
            self.skipTest('perto da meia-noite')
        self.contar(1, 10)
        self.ordem_rodou(inicio_min=1)  # operador respondeu "Não"
        conf = self.client.get(reverse('visao:api_conferencia') + '?setor=usinagem').json()
        self.assertEqual(conf['sem_op_hoje'][0]['pecas'], 1)
        self.assertEqual(conf['sem_op_hoje'][0]['pendentes'], 0)  # não dá mais para incluir

    def test_pcp_ve_quantas_ainda_podem_ir_para_a_op(self):
        from django.utils import timezone
        if timezone.localtime(self.agora).hour == 0 and timezone.localtime(self.agora).minute < 15:
            self.skipTest('perto da meia-noite')
        self.contar(1, 10)
        self.contar(2, 5)
        conf = self.client.get(reverse('visao:api_conferencia') + '?setor=usinagem').json()
        self.assertEqual((conf['sem_op_hoje'][0]['pecas'], conf['sem_op_hoje'][0]['pendentes']), (2, 2))

    def test_incluir_exige_op_iniciada(self):
        ordem = self.ordem_rodou(inicio_min=60, fim_min=30)
        resposta = self.client.post(reverse('visao:api_incluir_pecas_sem_op', args=[ordem.id]))
        self.assertEqual(resposta.status_code, 400)


class DetalheMaquinaTests(TestCase):
    """Clique na máquina do painel: OP atual, tempo rodando, ritmo e últimas leituras."""

    # Mesmo cenário das peças sem OP, sem repetir aqueles testes
    setUp = PecasSemOpTests.setUp
    contar = PecasSemOpTests.contar
    ordem_rodou = PecasSemOpTests.ordem_rodou

    def detalhe(self):
        resposta = self.client.get(reverse('visao:api_detalhe_maquina', args=[self.maquina.id]))
        self.assertEqual(resposta.status_code, 200)
        return resposta.json()

    def test_op_rodando_com_ritmo(self):
        ordem = self.ordem_rodou(inicio_min=120)
        peca = Pecas.objects.create(codigo='211277', descricao='BUCHA')
        PecasOrdem.objects.create(ordem=ordem, peca=peca, qtd_planejada=40)
        for c, atras in [(1, 90), (2, 60), (3, 30), (4, 20)]:
            self.contar(c, atras)

        d = self.detalhe()
        self.assertEqual(d['ordem']['ordem'], ordem.ordem)
        self.assertEqual(d['ordem']['pecas_camera'], 4)
        self.assertEqual(d['ordem']['planejada'], 40)
        self.assertEqual(d['ordem']['peca'], '211277 - BUCHA')
        self.assertAlmostEqual(d['ordem']['segundos_produzindo'], 7200, delta=5)
        self.assertEqual(d['ordem']['pecas_por_hora'], 2.0)
        self.assertEqual(d['minutos_sem_peca'], 20)
        self.assertEqual([l['contagem'] for l in d['ultimas_leituras']], [4, 3, 2, 1])

    def test_livre_com_pecas_sem_op(self):
        self.contar(1, 10)
        d = self.detalhe()
        self.assertIsNone(d['ordem'])
        self.assertEqual(d['sem_op']['pecas'], 1)
        self.assertIsNone(d['ultimas_leituras'][0]['ordem'])

    def test_maquina_sem_camera(self):
        torno = Maquina.objects.create(nome='TORNO', setor=self.maquina.setor, tipo='maquina')
        d = self.client.get(reverse('visao:api_detalhe_maquina', args=[torno.id])).json()
        self.assertFalse(d['tem_camera'])
        self.assertEqual(d['ultimas_leituras'], [])
