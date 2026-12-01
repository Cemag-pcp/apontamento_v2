"""Escuta o MQTT do sistema de visão e grava as contagens no banco.

Roda como processo separado do servidor web (cada worker do gunicorn abriria
a própria conexão e as peças seriam gravadas em dobro):

    python manage.py escutar_visao

A máquina precisa estar na VPN Tailscale da CEMAG: o broker só existe lá.
Reconecta sozinho se a VPN ou o broker caírem.
"""
import logging
import signal
import socket
import time

import paho.mqtt.client as mqtt
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections

from visao.services import registrar_mensagem

logger = logging.getLogger('visao')


class Command(BaseCommand):
    help = 'Escuta o MQTT do sistema de visão (vc/cemag/...) e grava as contagens no banco.'

    # Os checks padrão importam todas as URLs, inclusive módulos com efeito
    # colateral no import; o comando não depende deles.
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument(
            '--topico', action='append', dest='topicos',
            help='Tópico a assinar (pode repetir). Padrão: VISAO_MQTT_TOPICOS do .env.',
        )

    def handle(self, *args, **options):
        host = settings.VISAO_MQTT_HOST
        if not host:
            raise CommandError('Defina VISAO_MQTT_HOST (e usuário/senha) no .env.')
        topicos = options['topicos'] or settings.VISAO_MQTT_TOPICOS
        self.parar = False

        client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=f'cmgprod-visao-{socket.gethostname()}',
            clean_session=True,
        )
        client.username_pw_set(settings.VISAO_MQTT_USER, settings.VISAO_MQTT_PASS)
        client.reconnect_delay_set(min_delay=1, max_delay=30)

        def ao_conectar(cli, userdata, flags, reason_code, properties):
            if reason_code.is_failure:
                self.stderr.write(f'Broker recusou a conexão: {reason_code}')
                return
            self.stdout.write(f'Conectado a {host}:{settings.VISAO_MQTT_PORT}; assinando {", ".join(topicos)}')
            # QoS 1 na assinatura; o sistema publica em QoS 0, então a entrega fica em 0
            cli.subscribe([(topico, 1) for topico in topicos])

        def ao_desconectar(cli, userdata, flags, reason_code, properties):
            if not self.parar:
                self.stderr.write(f'Desconectado ({reason_code}); tentando reconectar...')

        def ao_receber(cli, userdata, msg):
            # Processo de longa duração: descarta conexões de banco vencidas
            close_old_connections()
            try:
                tipo, objeto, criado = registrar_mensagem(msg.topic, msg.payload)
            except Exception:
                logger.exception('visao: erro ao gravar mensagem de %s', msg.topic)
                close_old_connections()
                return
            if tipo == 'contagem' and criado:
                ordem = objeto.ordem.ordem if objeto.ordem else '-'
                self.stdout.write(
                    f'{objeto.centro.codigo} contagem={objeto.contagem} {objeto.tipo_sequencia} '
                    f'pecas=+{objeto.pecas} perdidas={objeto.pecas_perdidas} ordem={ordem}'
                )
            elif tipo == 'video' and criado:
                ligado = f'contagem={objeto.leitura.contagem}' if objeto.leitura else 'aguardando o data'
                self.stdout.write(f'{objeto.centro.codigo} vídeo recebido ({ligado})')

        client.on_connect = ao_conectar
        client.on_disconnect = ao_desconectar
        client.on_message = ao_receber

        def encerrar(signum, frame):
            self.parar = True
            client.disconnect()

        signal.signal(signal.SIGTERM, encerrar)
        signal.signal(signal.SIGINT, encerrar)

        # A primeira conexão também tenta de novo (VPN pode demorar a subir no boot)
        while not self.parar:
            try:
                client.connect(host, settings.VISAO_MQTT_PORT, keepalive=60)
                break
            except OSError as erro:
                self.stderr.write(f'Sem conexão com o broker ({erro}); nova tentativa em 5 s')
                time.sleep(5)
        if self.parar:
            return

        client.loop_forever(retry_first_connection=True)
        self.stdout.write('Encerrado.')
