from django.conf import settings
from django.db import models
from django.utils.timezone import now

from cadastro.models import Pecas,Operador,Setor
from core.models import Ordem
from inspecao.models import DadosExecucaoInspecao, Causas, Inspecao

DESTINO_CHOICES=(('retrabalho','Retrabalho'),('sucata','Sucata'),('aprovacao','Aprovação'))

class PecasOrdem(models.Model):

    ordem=models.ForeignKey(Ordem, on_delete=models.CASCADE, related_name='ordem_pecas_estamparia')
    peca=models.ForeignKey(Pecas, on_delete=models.CASCADE, related_name='pecas_ordem_estamparia')
    qtd_planejada=models.FloatField()
    qtd_morta=models.FloatField(default=0)
    qtd_boa=models.FloatField(default=0)
    operador=models.ForeignKey(Operador, on_delete=models.CASCADE, related_name='operador_produzido_estamparia', blank=True, null=True)
    data = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    
    data_apontamento = models.DateTimeField(null=True, blank=True)
    resp_apontamento = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='apontamentos_estamparia_responsavel',
    )
    chave_apontamento = models.TextField(null=True, blank=True)
    apontado = models.BooleanField(default=False)
    tipo_apontamento = models.CharField(max_length=20, null=True, blank=True) # manual ou api
    erro_apontamento = models.TextField(null=True, blank=True)
    # O ERP demorou a responder: o apontamento pode ter entrado lá. Fica
    # bloqueado até alguém conferir (ver core/erp_apontamento.py).
    aguardando_confirmacao_erp = models.BooleanField(default=False)

class InfoAdicionaisInspecaoEstamparia(models.Model):

    dados_exec_inspecao = models.ForeignKey(DadosExecucaoInspecao, on_delete=models.CASCADE, null=False, blank=False)
    inspecao_completa = models.BooleanField(default=False, null=True, blank=True)
    autoinspecao_noturna = models.BooleanField(default=False)
    qtd_mortas = models.IntegerField(default=0, null=False, blank=False)
    qtd_mortas_inicio_operacao = models.IntegerField(default=0, null=False, blank=False)
    motivo_mortas = models.ManyToManyField(Causas, related_name='motivo_morta_estamparia', blank=True)
    ficha = models.ImageField(upload_to='ficha_estamparia/', null=True, blank=True)
    inspecao_finalizada = models.BooleanField(default=False, null=True, blank=True)

class MedidasInspecaoEstamparia(models.Model):

    informacoes_adicionais_estamparia = models.ForeignKey(InfoAdicionaisInspecaoEstamparia, on_delete=models.CASCADE, null=False, blank=False)

    cabecalho_medida_a = models.CharField(max_length=30, null=True, blank=True)
    medida_a = models.FloatField(null=True, blank=True)
    
    cabecalho_medida_b = models.CharField(max_length=30, null=True, blank=True)
    medida_b = models.FloatField(null=True, blank=True)

    cabecalho_medida_c = models.CharField(max_length=30, null=True, blank=True)
    medida_c = models.FloatField(null=True, blank=True)

    cabecalho_medida_d = models.CharField(max_length=30, null=True, blank=True)
    medida_d = models.FloatField(null=True, blank=True)

class DadosNaoConformidade(models.Model):

    informacoes_adicionais_estamparia = models.ForeignKey(InfoAdicionaisInspecaoEstamparia, on_delete=models.CASCADE, null=False, blank=False)
    qt_nao_conformidade = models.IntegerField(null=False, blank=False)
    destino = models.CharField(max_length=10, choices=DESTINO_CHOICES, null=False, blank=False)
    causas = models.ManyToManyField(Causas, related_name='causas_nao_conformidade_estamparia', blank=True)

class ImagemNaoConformidade(models.Model):
    nao_conformidade = models.ForeignKey(DadosNaoConformidade, on_delete=models.CASCADE, related_name='imagens')
    imagem = models.ImageField(upload_to='nao_conformidade_estamparia/')

class RascunhoInspecaoEstamparia(models.Model):
    """Inspeção salva parcialmente ("Salvar parcial"): o estado do formulário
    guardado no servidor, pra continuar em outro aparelho (PC/tablet). Some
    quando a inspeção é enviada. Fotos não entram (o navegador não deixa
    repreencher campo de arquivo)."""

    inspecao = models.OneToOneField(Inspecao, on_delete=models.CASCADE, related_name='rascunho_estamparia')
    dados = models.JSONField()
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    atualizado_em = models.DateTimeField(auto_now=True)
