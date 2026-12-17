from django.conf import settings
from django.db import models


class RegistroAcaoSolicitacaoAlmox(models.Model):
    ACAO_CHOICES = [
        ("edicao", "Edicao"),
        ("exclusao", "Exclusao"),
    ]

    TIPO_CHOICES = [
        ("requisicao", "Requisicao"),
        ("transferencia", "Transferencia"),
    ]

    tipo_solicitacao = models.CharField(max_length=20, choices=TIPO_CHOICES)
    acao = models.CharField(max_length=20, choices=ACAO_CHOICES)
    solicitacao_id_original = models.PositiveIntegerField()
    motivo = models.TextField()
    payload = models.JSONField(default=dict, blank=True)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="registros_acao_almox",
    )
    data_criacao = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-data_criacao"]
        verbose_name = "Registro de acao do almoxarifado"
        verbose_name_plural = "Registros de acoes do almoxarifado"

    def __str__(self):
        return f"{self.tipo_solicitacao} #{self.solicitacao_id_original} - {self.acao}"


class EntradaNF(models.Model):
    """Entrada de nota fiscal lançada na tela "Controle de entrada de NF".

    O banco é gravado primeiro; a linha na planilha AL-005 vem em seguida
    (core_almox/entrada_nf.py). Se a planilha falhar, a entrada fica pendente
    e pode ser reenviada.
    """

    PLANILHA_CHOICES = [
        ("pendente", "Pendente na planilha"),
        ("gravada", "Gravada na planilha"),
    ]

    data = models.DateField()
    numero_nf = models.CharField(max_length=20, db_index=True)
    pedido = models.CharField(max_length=50, blank=True, default="")
    cnpj = models.CharField(max_length=18, blank=True, default="", db_index=True)  # formatado, como na planilha
    fornecedor = models.CharField(max_length=255, blank=True, default="")
    tipo_material = models.CharField(max_length=40)
    mat_conforme = models.CharField(max_length=10)
    emb_conforme = models.CharField(max_length=10)
    pedido_conforme = models.CharField(max_length=10)
    observacao = models.CharField(max_length=500, blank=True, default="")
    recebedor = models.CharField(max_length=50)
    visto = models.BooleanField(default=False)
    chave_acesso = models.CharField(max_length=44, blank=True, default="")

    situacao_planilha = models.CharField(max_length=10, choices=PLANILHA_CHOICES, default="pendente")
    linha_planilha = models.PositiveIntegerField(null=True, blank=True)
    erro_planilha = models.CharField(max_length=255, blank=True, default="")
    tentativas_planilha = models.PositiveIntegerField(default=0)
    gravado_planilha_em = models.DateTimeField(null=True, blank=True)

    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="entradas_nf",
    )
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        verbose_name = "Entrada de NF"
        verbose_name_plural = "Entradas de NF"

    def __str__(self):
        return f"NF {self.numero_nf} - {self.fornecedor or self.cnpj or 'sem fornecedor'}"
