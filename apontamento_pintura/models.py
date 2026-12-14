from django.db import models
from django.utils.timezone import now

from core.models import Ordem, Profile
from cadastro.models import Operador
from inspecao.models import Reinspecao

import uuid

class PecasOrdem(models.Model):
    ordem = models.ForeignKey(Ordem, on_delete=models.CASCADE, related_name='ordem_pecas_pintura')
    peca = models.CharField(max_length=255)
    qtd_planejada = models.FloatField()
    qtd_morta = models.FloatField(default=0)
    qtd_boa = models.FloatField(default=0)
    data = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    tipo = models.CharField(max_length=20)  # PÓ ou PU
    operador_fim=models.ForeignKey(Operador, on_delete=models.CASCADE, related_name='operador_fim_pintura', blank=True, null=True)

    def __str__(self):
        return f"{self.peca} - {self.qtd_boa}/{self.qtd_planejada}"

class Cambao(models.Model):

    """
    Model para escolher cambão
    Tipo PO so terá apenas 1 cambao
    Tipo PU poderá ter mais de 1 cambão
    """

    nome = models.CharField(max_length=20)
    cor = models.CharField(max_length=20)
    status = models.CharField(max_length=20, default='livre')  # 'livre', 'em uso', 'finalizado'
    tipo = models.CharField(max_length=20)  # PÓ ou PU
    ativo = models.BooleanField(default=True)

    def __str__(self):
        return f"Cambão {self.id} - {self.cor} ({self.status})"

class CambaoPecas(models.Model):
    
    identificador_lote = models.CharField(max_length=36, null=True, blank=True, default=None)
    cambao = models.ForeignKey(Cambao, on_delete=models.CASCADE, related_name='pecas_no_cambao')
    peca_ordem = models.ForeignKey(PecasOrdem, on_delete=models.CASCADE, related_name='cambao_peca_ordem_pintura', null=True)
    quantidade_pendurada = models.FloatField(default=0)
    data_pendura = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=20, default='pendurada')  # 'pendurada', 'finalizada', 'programada'
    data_fim = models.DateTimeField(null=True, blank=True)
    operador_inicio=models.ForeignKey(Operador, on_delete=models.CASCADE, related_name='operador_produzido_pintura', blank=True, null=True)
    # Cambão manual: ao finalizar o operador informa se a peça passou pelo
    # jateamento. None = não perguntado (cambões que não são manuais).
    passou_jateamento = models.BooleanField(null=True, blank=True, default=None)

    def __str__(self):
        return f"{self.peca_ordem.peca} - {self.quantidade_pendurada}"

class CambaoInterrupcao(models.Model):
    """
    Model para registrar interrupções de cambões.
    Guarda o histórico de todas as interrupções ocorridas.
    """
    cambao = models.ForeignKey(Cambao, on_delete=models.CASCADE, related_name='interrupcoes')
    motivo = models.TextField()
    data_inicio = models.DateTimeField(auto_now_add=True)
    data_fim = models.DateTimeField(null=True, blank=True)
    
    def __str__(self):
        return f"Interrupção Cambão #{self.cambao.nome} - {self.data_inicio.strftime('%d/%m/%Y %H:%M')}"
    
    class Meta:
        verbose_name = "Interrupção de Cambão"
        verbose_name_plural = "Interrupções de Cambões"
        ordering = ['-data_inicio']

class Retrabalho(models.Model):
    TIPO_CHOICES = (
        ("a retrabalhar", "A Retrabalhar"),
        ("em processo", "Em processo"),
        ("finalizado", "Finalizado"),
    )

    reinspecao = models.ForeignKey(Reinspecao, on_delete=models.CASCADE, null=False, blank=False)
    data_inicio = models.DateTimeField(null=True, blank=True)
    data_fim = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20,choices=TIPO_CHOICES, null=False, blank=False)
    # Lote de cor em que o retrabalho foi finalizado (consumo de tinta do lote)
    consumo_lote = models.ForeignKey(
        "ConsumoRetrabalhoPintura", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="retrabalhos",
    )

class ControlePintura(models.Model):
    data = models.DateField(null=True, blank=True)
    fornecedor = models.CharField(max_length=120, blank=True)
    cor = models.CharField(max_length=80, blank=True)
    lote = models.CharField(max_length=80, blank=True)
    quantidade_tinta = models.CharField(max_length=80, blank=True)
    catalizador = models.CharField(max_length=80, blank=True)
    diluente = models.CharField(max_length=80, blank=True)
    viscosidade = models.CharField(max_length=40, blank=True)
    pintor = models.CharField(max_length=120, blank=True)
    pistola = models.CharField(max_length=80, blank=True)
    qnt_demaos = models.CharField(max_length=40, blank=True)
    pressao_ar_1 = models.CharField(max_length=40, blank=True)
    pressao_ar_2 = models.CharField(max_length=40, blank=True)
    pressao_ar_3 = models.CharField(max_length=40, blank=True)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Controle de Pintura"
        verbose_name_plural = "Controles de Pintura"
        ordering = ["-data_criacao"]

    def __str__(self):
        return f"{self.data or 'Sem data'} - {self.fornecedor} - {self.cor}"

class ConsumoRetrabalhoPintura(models.Model):
    """Consumo de tinta/insumos de um lote de retrabalho da pintura.

    O retrabalho é finalizado por lote de cor: todas as peças em processo de
    uma cor são finalizadas juntas e a tinta é informada uma vez para o lote.
    Mesmos campos do ControlePintura; as peças do lote ficam em
    Retrabalho.consumo_lote (related_name "retrabalhos").
    """
    usuario = models.ForeignKey(
        "auth.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="consumos_retrabalho_pintura",
    )

    data = models.DateField(null=True, blank=True)
    fornecedor = models.CharField(max_length=120, blank=True)
    cor = models.CharField(max_length=80, blank=True)
    lote = models.CharField(max_length=80, blank=True)
    quantidade_tinta = models.CharField(max_length=80, blank=True)
    catalizador = models.CharField(max_length=80, blank=True)
    diluente = models.CharField(max_length=80, blank=True)
    viscosidade = models.CharField(max_length=40, blank=True)
    pintor = models.CharField(max_length=120, blank=True)
    pistola = models.CharField(max_length=80, blank=True)
    qnt_demaos = models.CharField(max_length=40, blank=True)
    pressao_ar_1 = models.CharField(max_length=40, blank=True)
    pressao_ar_2 = models.CharField(max_length=40, blank=True)
    pressao_ar_3 = models.CharField(max_length=40, blank=True)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Consumo de Retrabalho (Pintura)"
        verbose_name_plural = "Consumos de Retrabalho (Pintura)"
        ordering = ["-data_criacao"]

    def __str__(self):
        return f"Lote de retrabalho #{self.id} - {self.cor} - {self.quantidade_tinta} L"

class TesteFuncional(models.Model):
    STATUS_CHOICES = (
        ("pendente","Pendente"),
        ("aprovado","Aprovado"),
        ("reprovado","Reprovado"),
    )

    peca_ordem = models.ForeignKey(PecasOrdem, on_delete=models.CASCADE, related_name='teste_funcional_peca_ordem_pintura')
    polimerizacao = models.BooleanField(null=True, blank=True) # apenas para PÓ
    aderencia = models.BooleanField(null=True, blank=True)
    espessura_camada_1 = models.FloatField(null=True, blank=True)
    espessura_camada_2 = models.FloatField(null=True, blank=True)
    espessura_camada_3 = models.FloatField(null=True, blank=True)
    meta_espessura_camada = models.CharField(max_length=20, null=True, blank=True)
    imagem = models.ImageField(upload_to='imagens_verificacao_funcional/', null=True, blank=True)
    tonalidade = models.BooleanField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pendente')
    observacao = models.TextField(null=True, blank=True)
    data_inicial = models.DateTimeField(auto_now_add=True,null=True, blank=True)
    data_atualizacao = models.DateTimeField(auto_now=True,null=True, blank=True)
    inspetor = models.ForeignKey(Profile, on_delete=models.SET_NULL, null=True, blank=True)

class Programa(models.Model):

    num_programa = models.IntegerField()
    prioridade = models.CharField(max_length=10, null=True, blank=True) # deve ser "alto", "médio", "baixo"
    tipo_tinta = models.CharField(max_length=20)  # PÓ ou PU
    cor = models.CharField(max_length=20)
    data_planejada = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, default='programada')  # 'programada', 'finalizada'

    data_created = models.DateTimeField(auto_now_add=True)

class Programacao(models.Model):
    programa = models.ForeignKey(Programa, on_delete=models.CASCADE, related_name='programacao_pintura')
    peca_ordem = models.ForeignKey(PecasOrdem, on_delete=models.CASCADE, related_name='programacao_peca_ordem_pintura', null=True)
    qtd_programacao = models.FloatField(default=0)
    data_created = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.peca_ordem.peca} - {self.qtd_programacao}"

