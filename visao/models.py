from django.db import models

from cadastro.models import Maquina
from core.models import Ordem


class CentroVisao(models.Model):
    """Centro de produção monitorado pelo sistema de visão (ex.: centro5).

    O vínculo com a máquina é feito no admin: é ele que diz de qual ordem é
    cada peça contada (a ordem iniciada naquela máquina no momento da peça).
    Centros novos que aparecem no MQTT são criados sem máquina.
    """

    codigo = models.CharField(max_length=50, unique=True)  # como vem no tópico: vc/cemag/<codigo>/data
    maquina = models.ForeignKey(
        Maquina,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='centros_visao',
    )
    ativo = models.BooleanField(default=True)
    observacao = models.CharField(max_length=255, blank=True, default='')
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['codigo']
        verbose_name = 'Centro da visão'
        verbose_name_plural = 'Centros da visão'

    def __str__(self):
        return f'{self.codigo} -> {self.maquina}' if self.maquina else f'{self.codigo} (sem máquina)'


class LeituraContagem(models.Model):
    """Uma mensagem do tópico .../data.

    A contagem é acumulada e zera quando o centro é reiniciado. Cada leitura é
    comparada com a anterior do mesmo centro: `pecas` é quanto ela acrescenta
    (1 no caso normal, mais de 1 quando mensagens se perderam). O total de peças
    de uma ordem é a soma de `pecas`, nunca a soma de `contagem`.
    """

    SEQUENCIA_CHOICES = (
        ('primeira', 'Primeira leitura do centro'),
        ('sequencial', 'Sequencial'),
        ('pulo', 'Pulo (mensagens perdidas)'),
        ('reinicio', 'Reinício da contagem'),
        ('fora_de_ordem', 'Chegou fora de ordem'),
    )

    centro = models.ForeignKey(CentroVisao, on_delete=models.CASCADE, related_name='leituras')
    contagem = models.IntegerField()
    contagem_anterior = models.IntegerField(null=True, blank=True)
    tipo_sequencia = models.CharField(max_length=20, choices=SEQUENCIA_CHOICES, default='primeira')
    pecas = models.PositiveIntegerField(default=1)  # peças que esta leitura acrescenta
    pecas_perdidas = models.PositiveIntegerField(default=0)  # recuperadas pelo valor num pulo
    timestamp = models.BigIntegerField()  # unix epoch (s, UTC), como vem da visão
    momento = models.DateTimeField()  # o mesmo timestamp, convertido
    ordem_producao = models.CharField(max_length=50, blank=True, default='')
    peca_id = models.IntegerField(null=True, blank=True)  # do texto do status casado ("Peca ID 65 ...")

    # Contexto no momento da peça (fica gravado mesmo que o vínculo mude depois)
    maquina = models.ForeignKey(
        Maquina, on_delete=models.SET_NULL, null=True, blank=True, related_name='leituras_visao'
    )
    ordem = models.ForeignKey(
        Ordem, on_delete=models.SET_NULL, null=True, blank=True, related_name='leituras_visao'
    )

    raw = models.TextField(blank=True, default='')
    recebido_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-momento']
        verbose_name = 'Leitura de contagem'
        verbose_name_plural = 'Leituras de contagem'
        constraints = [
            # A mesma mensagem reentregue não vira duas peças
            models.UniqueConstraint(fields=['centro', 'timestamp', 'contagem'], name='unique_leitura_visao'),
        ]
        indexes = [
            models.Index(fields=['maquina', 'momento']),
        ]

    def __str__(self):
        return f'{self.centro.codigo} contagem={self.contagem} em {self.momento:%d/%m/%Y %H:%M:%S}'


class EventoVisao(models.Model):
    """Uma mensagem do tópico .../status (texto para diagnóstico)."""

    centro = models.ForeignKey(CentroVisao, on_delete=models.CASCADE, related_name='eventos')
    mensagem = models.TextField(blank=True, default='')
    contagem = models.IntegerField(null=True, blank=True)
    timestamp = models.BigIntegerField(null=True, blank=True)
    raw = models.TextField(blank=True, default='')
    recebido_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-recebido_em']
        verbose_name = 'Evento da visão'
        verbose_name_plural = 'Eventos da visão'

    def __str__(self):
        return f'{self.centro.codigo}: {self.mensagem[:60]}'


class MensagemVisaoBruta(models.Model):
    """Mensagem que não seguiu o formato esperado. Guardada para não perder nada."""

    topico = models.CharField(max_length=255)
    payload = models.TextField(blank=True, default='')
    motivo = models.CharField(max_length=255, blank=True, default='')
    recebido_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-recebido_em']
        verbose_name = 'Mensagem bruta da visão'
        verbose_name_plural = 'Mensagens brutas da visão'

    def __str__(self):
        return f'{self.topico}: {self.payload[:60]}'


class VideoVisao(models.Model):
    """Vídeo (link) de uma peça contada, publicado pelo sistema de visão.

    Pode chegar no tópico .../video ou junto do data/status (chave video_url).
    É casado com a leitura pelo centro + contagem + timestamp (mesma janela do
    status); se chegar antes do data, fica pendente e é ligado quando ele chegar.
    """

    centro = models.ForeignKey(CentroVisao, on_delete=models.CASCADE, related_name='videos')
    leitura = models.ForeignKey(
        LeituraContagem, on_delete=models.SET_NULL, null=True, blank=True, related_name='videos'
    )
    contagem = models.IntegerField(null=True, blank=True)
    timestamp = models.BigIntegerField(null=True, blank=True)
    peca_id = models.IntegerField(null=True, blank=True)
    url = models.TextField()  # https://... ou s3://bucket/chave
    raw = models.TextField(blank=True, default='')
    recebido_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-recebido_em']
        verbose_name = 'Vídeo da visão'
        verbose_name_plural = 'Vídeos da visão'
        constraints = [
            models.UniqueConstraint(fields=['centro', 'url'], name='unique_video_visao'),
        ]

    def __str__(self):
        return f'{self.centro.codigo} contagem={self.contagem}: {self.url[:60]}'


class ConferenciaOrdem(models.Model):
    """Resultado da conferência do PCP numa OP com divergência câmera × operador."""

    RESULTADO_CHOICES = (
        ('camera_certa', 'Câmera certa (apontamento errado)'),
        ('operador_certo', 'Operador certo (erro da câmera)'),
        ('apontamento_corrigido', 'Apontamento corrigido'),
        ('outro', 'Outro'),
    )

    ordem = models.OneToOneField(Ordem, on_delete=models.CASCADE, related_name='conferencia_visao')
    resultado = models.CharField(max_length=30, choices=RESULTADO_CHOICES)
    observacao = models.TextField(blank=True, default='')
    pecas_camera = models.IntegerField()  # números no momento da conferência
    pecas_apontadas = models.IntegerField()
    conferido_por = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='conferencias_visao'
    )
    conferido_em = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Conferência câmera × operador'
        verbose_name_plural = 'Conferências câmera × operador'

    def __str__(self):
        return f'OP {self.ordem.ordem}: {self.get_resultado_display()}'
