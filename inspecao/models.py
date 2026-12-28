from django.conf import settings
from django.db import models
from django.utils import timezone
from core.models import Profile
from cadastro.models import PecasEstanqueidade, Operador
from storages.backends.s3boto3 import S3Boto3Storage
from decimal import Decimal

class Inspecao(models.Model):

    data_inspecao = models.DateTimeField(auto_now_add=True)

    # Chaves estrangeiras opcionais para cada setor
    pecas_ordem_pintura = models.ForeignKey(
        "apontamento_pintura.PecasOrdem",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )
    pecas_ordem_montagem = models.ForeignKey(
        "apontamento_montagem.PecasOrdem",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )
    pecas_ordem_estamparia = models.ForeignKey(
        "apontamento_estamparia.PecasOrdem",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )
    pecas_ordem_corte = models.ForeignKey(
        "apontamento_corte.PecasOrdem",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )

    pecas_ordem_serra = models.ForeignKey(
        "apontamento_serra.PecasOrdem",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )
    pecas_ordem_usinagem = models.ForeignKey(
        "apontamento_usinagem.PecasOrdem",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )
    # Máquina do processo inspecionado (serra/usinagem). A ordem da usinagem
    # passa por vários processos (ex.: torno -> furadeira) e muda de máquina;
    # cada processo tem a própria inspeção, que guarda onde foi aberta.
    maquina = models.ForeignKey(
        "cadastro.Maquina",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inspecoes",
    )

    estanqueidade = models.ForeignKey(
        "InspecaoEstanqueidade",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )

    def __str__(self):

        if self.pecas_ordem_pintura:
            setor_inspecao = f"Pintura - {self.pecas_ordem_pintura.id}"
        elif self.pecas_ordem_montagem:
            setor_inspecao = f"Montagem - {self.pecas_ordem_montagem.id}"
        elif self.pecas_ordem_serra:
            setor_inspecao = f"Serra - {self.pecas_ordem_serra.id}"
        elif self.pecas_ordem_usinagem:
            setor_inspecao = f"Usinagem - {self.pecas_ordem_usinagem.id}"
        elif self.pecas_ordem_corte:
            setor_inspecao = f"Corte - {self.pecas_ordem_corte.id}"
        elif self.estanqueidade:
            setor_inspecao = f"Tanque - {self.estanqueidade.id}"
        else:
            setor_inspecao = f"Estamparia - {self.pecas_ordem_estamparia.id}"

        return f"Inspeção {self.id} - {setor_inspecao}"


class DadosExecucaoInspecao(models.Model):

    inspecao = models.ForeignKey(
        Inspecao, on_delete=models.CASCADE, null=False, blank=False
    )
    inspetor = models.ForeignKey(
        Profile, on_delete=models.SET_NULL, null=True, blank=True
    )
    data_execucao = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    num_execucao = models.IntegerField(null=True, blank=True)
    conformidade = models.IntegerField(null=False, blank=False)
    nao_conformidade = models.IntegerField(null=False, blank=False)
    observacao = models.CharField(max_length=150, null=True, blank=True)

    def save(self, *args, **kwargs):
        # Verifica se o objeto já existe no banco de dados
        if self.pk is None:
            # Se não existe, busca o último num_execucao para o mesmo inspecao_estanqueidade
            ultima_execucao = (
                DadosExecucaoInspecao.objects.filter(inspecao=self.inspecao)
                .order_by("-num_execucao")
                .first()
            )

            # Se existir uma execução anterior, incrementa o num_execucao
            if ultima_execucao:
                self.num_execucao = ultima_execucao.num_execucao + 1
            else:
                # Se não existir, começa com 0
                self.num_execucao = 0

        # Chama o método save da superclasse para salvar o objeto
        super(DadosExecucaoInspecao, self).save(*args, **kwargs)


class Reinspecao(models.Model):

    inspecao = models.ForeignKey(
        Inspecao, on_delete=models.CASCADE, null=False, blank=False
    )
    data_reinspecao = models.DateTimeField(auto_now_add=True)
    reinspecionado = models.BooleanField(default=False)


class Causas(models.Model):

    SETOR_CHOICES = (
        ("pintura", "Pintura"),
        ("montagem", "Montagem"),
        ("estamparia", "Estamparia"),
        ("serra-usinagem", "Serra e Usinagem"),
        ("tubos cilindros", "Tubos e Cilindros"),
        ("corte", "Corte"),
        ("tanque", "Tanque"),
    )

    nome = models.CharField(max_length=40, null=False, blank=False)
    setor = models.CharField(
        max_length=40, choices=SETOR_CHOICES, null=False, blank=False
    )
    excluida = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.nome} - setor {self.setor}"

    class Meta:
        verbose_name = "Causa"


class CausasNaoConformidade(models.Model):

    DESTINO_CHOICES = (
        ("retrabalho", "Retrabalho"),
        ("sucata", "Sucata"),
        ("aprovacao", "Aprovação"),
    )

    dados_execucao = models.ForeignKey(
        DadosExecucaoInspecao, on_delete=models.CASCADE, null=False, blank=False
    )
    causa = models.ManyToManyField(
        Causas, related_name="causas_nao_conformidade", blank=True
    )
    quantidade = models.IntegerField(null=False, blank=False)
    destino = models.CharField(
        max_length=10, choices=DESTINO_CHOICES, null=True, blank=True, default=None
    )


class AprovacaoNaoConforme(models.Model):
    """Pedido de liberação de saída não conforme (destino "Aprovação").

    O inspetor escolhe o destino "Aprovação" numa não conformidade (ex.: saiu
    1 mm da cota) e ela fica pendente aqui até um gestor com o sub-acesso
    "<tela>#aprovar-nao-conforme" decidir. Aprovada: a peça segue (o destino
    continua "aprovacao"). Reprovada: o gestor escolhe sucata ou retrabalho e
    esse passa a ser o destino da não conformidade (retrabalho abre reinspeção).
    """

    SETOR_CHOICES = (
        ("estamparia", "Estamparia"),
        ("serra", "Serra"),
        ("usinagem", "Usinagem"),
    )
    STATUS_PENDENTE = "pendente"
    STATUS_APROVADO = "aprovado"
    STATUS_REPROVADO = "reprovado"
    STATUS_CHOICES = (
        (STATUS_PENDENTE, "Pendente"),
        (STATUS_APROVADO, "Aprovado"),
        (STATUS_REPROVADO, "Reprovado"),
    )
    DESTINO_REPROVADO_CHOICES = (
        ("sucata", "Sucata"),
        ("retrabalho", "Retrabalho"),
    )

    inspecao = models.ForeignKey(
        Inspecao, on_delete=models.CASCADE, related_name="aprovacoes_nao_conforme"
    )
    setor = models.CharField(max_length=20, choices=SETOR_CHOICES)
    # Uma das duas, conforme o setor (estamparia tem o próprio modelo de não conformidade)
    nc_estamparia = models.OneToOneField(
        "apontamento_estamparia.DadosNaoConformidade",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="aprovacao",
    )
    nc_serra_usinagem = models.OneToOneField(
        CausasNaoConformidade,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="aprovacao",
    )
    quantidade = models.PositiveIntegerField()
    status = models.CharField(
        max_length=10, choices=STATUS_CHOICES, default=STATUS_PENDENTE, db_index=True
    )
    solicitado_por = models.ForeignKey(
        Profile, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    criado_em = models.DateTimeField(auto_now_add=True, db_index=True)
    decidido_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    decidido_em = models.DateTimeField(null=True, blank=True)
    destino_reprovado = models.CharField(
        max_length=10, choices=DESTINO_REPROVADO_CHOICES, null=True, blank=True
    )
    observacao = models.TextField(blank=True, default="")

    class Meta:
        verbose_name = "Aprovação de saída não conforme"
        verbose_name_plural = "Aprovações de saída não conforme"

    def __str__(self):
        return f"Aprovação {self.id} - {self.get_setor_display()} - {self.get_status_display()}"


class ArquivoCausa(models.Model):
    causa_nao_conformidade = models.ForeignKey(
        CausasNaoConformidade, on_delete=models.CASCADE, related_name="arquivos"
    )
    arquivo = models.ImageField(
        upload_to="causas_nao_conformidade/", 
        null=True, 
        blank=True,
        storage=S3Boto3Storage(),
    )

class ArquivoConformidade(models.Model):
    """
    Armazena os arquivos/imagens quando uma inspeção/reinspeção
    resulta em 100% de conformidade.
    """
    dados_execucao = models.ForeignKey(
        DadosExecucaoInspecao, 
        on_delete=models.CASCADE, 
        related_name="arquivos_conformidade"
    )
    arquivo = models.ImageField(
        upload_to="conformidades_reinspecao/", 
        null=True, 
        blank=True,
        storage=S3Boto3Storage(), # Mantendo o mesmo storage que você usa
    )

    def __str__(self):
        return f"Arquivo para Execução de Inspeção ID {self.dados_execucao.id}"


class InspecaoRecebimento(models.Model):
    RESULTADO_CHOICES = (
        ("conforme", "Conforme"),
        ("nao_conforme", "Nao conforme"),
    )

    data_inspecao = models.DateTimeField(auto_now_add=True)
    inspetor = models.ForeignKey(
        Profile, on_delete=models.SET_NULL, null=True, blank=True
    )
    item = models.ForeignKey(
        "InspecaoRecebimentoItem",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inspecoes",
    )
    planilha_id = models.CharField(max_length=120)
    aba_nome = models.CharField(max_length=120)
    linha_planilha = models.IntegerField(null=True, blank=True)
    sheet_hash = models.CharField(max_length=64, unique=True)
    dados = models.JSONField()
    dados_inspecao = models.JSONField(null=True, blank=True)
    resultado = models.CharField(max_length=20, choices=RESULTADO_CHOICES)
    observacao = models.TextField(null=True, blank=True)  # junta as observações de todas as unidades: passa de 255
    excluido = models.BooleanField(default=False)

    def __str__(self):
        return f"Recebimento {self.id} - {self.resultado}"


class InspecaoRecebimentoItem(models.Model):
    criado_em = models.DateTimeField(auto_now_add=True)
    planilha_id = models.CharField(max_length=120)
    aba_nome = models.CharField(max_length=120)
    linha_planilha = models.IntegerField(null=True, blank=True)
    sheet_hash = models.CharField(max_length=64, unique=True)
    dados = models.JSONField()
    data_referencia = models.DateField()
    status_h = models.BooleanField(default=False)
    inspecionado = models.BooleanField(default=False)
    excluido = models.BooleanField(default=False)

    def __str__(self):
        return f"Recebimento Item {self.id}"


class AnaliseBanhoEzinger(models.Model):
    TIPO_ANALISE = "analise"
    TIPO_MEDICAO = "medicao"
    TIPO_CHOICES = [
        (TIPO_ANALISE, "Análise de banho"),
        (TIPO_MEDICAO, "Medição de banho"),
    ]
    TANQUE_CHOICES = [
        ("desengraxante", "Desengraxante"),
        ("fosfatizante", "Fosfatizante"),
        ("enxague_1", "Enxague 1"),
        ("enxague_2", "Enxague 2"),
        ("enxague_3", "Enxague 3"),
    ]

    # analise: amostras de desengraxante/fosfatizante e quanto adicionar;
    # medicao: coleta operacional de um tanque. Pressao dos bicos em todos;
    # temperatura so no desengraxante; pH nos demais tanques.
    tipo = models.CharField(max_length=10, choices=TIPO_CHOICES, default=TIPO_ANALISE)
    tanque = models.CharField(max_length=20, choices=TANQUE_CHOICES, null=True, blank=True)
    pressao_bicos = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    temperatura = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    ph = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)

    registrado_em = models.DateTimeField(default=timezone.now)
    registrado_por = models.ForeignKey(
        Profile, on_delete=models.SET_NULL, null=True, blank=True
    )
    adicao_registrada_por = models.ForeignKey(
        Profile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="banhos_ezinger_com_adicao_registrada",
    )
    observacao = models.CharField(max_length=255, null=True, blank=True)
    adicao_registrada_em = models.DateTimeField(null=True, blank=True)

    desengraxante_amostra_1 = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )
    desengraxante_amostra_2 = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )
    desengraxante_amostra_3 = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )
    desengraxante_media = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )
    desengraxante_acumulado = models.DecimalField(
        max_digits=8, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )
    ak_l95_atual = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )

    fosfatizante_amostra_1 = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )
    fosfatizante_amostra_2 = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )
    fosfatizante_amostra_3 = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )
    fosfatizante_media = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )
    fosfatizante_acumulado = models.DecimalField(
        max_digits=8, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )
    m_fe_212_atual = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00"), null=True, blank=True
    )

    ak_l95_adicionar = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True
    )
    aditivo_adicionar = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True
    )
    m_fe_212_adicionar = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True
    )

    class Meta:
        verbose_name = "Análise de Banho EZINGER"
        verbose_name_plural = "Análises de Banho EZINGER"
        ordering = ("-registrado_em",)

    def __str__(self):
        return f"Banho EZINGER {self.id} - {self.registrado_em:%d/%m/%Y %H:%M}"


#### Inspecao Estanqueidade ####


class InspecaoEstanqueidade(models.Model):

    data_inspecao = models.DateTimeField(null=False, blank=False)
    peca = models.ForeignKey(
        PecasEstanqueidade, on_delete=models.CASCADE, null=False, blank=False
    )
    data_carga = models.DateField(null=True, blank=True)

    def __str__(self):
        return f"{self.peca} - {self.data_inspecao}"


class DadosExecucaoInspecaoEstanqueidade(models.Model):

    inspecao_estanqueidade = models.ForeignKey(
        InspecaoEstanqueidade, on_delete=models.CASCADE, null=False, blank=False
    )
    inspetor = models.ForeignKey(
        Profile, on_delete=models.SET_NULL, null=True, blank=True
    )
    # Inspeção feita pelo próprio operador na montagem (célula CILINDRO), sem usuário inspetor
    operador = models.ForeignKey(
        Operador, on_delete=models.SET_NULL, null=True, blank=True
    )
    num_execucao = models.IntegerField(null=True, blank=True)
    data_exec = models.DateTimeField()

    def save(self, *args, **kwargs):
        # Verifica se o objeto já existe no banco de dados
        if self.pk is None:
            # Se não existe, busca o último num_execucao para o mesmo inspecao_estanqueidade
            ultima_execucao = (
                DadosExecucaoInspecaoEstanqueidade.objects.filter(
                    inspecao_estanqueidade=self.inspecao_estanqueidade
                )
                .order_by("-num_execucao")
                .first()
            )

            # Se existir uma execução anterior, incrementa o num_execucao
            if ultima_execucao:
                self.num_execucao = ultima_execucao.num_execucao + 1
            else:
                # Se não existir, começa com 0
                self.num_execucao = 0

        # Chama o método save da superclasse para salvar o objeto
        super(DadosExecucaoInspecaoEstanqueidade, self).save(*args, **kwargs)


class ReinspecaoEstanqueidade(models.Model):

    inspecao = models.ForeignKey(
        InspecaoEstanqueidade,
        on_delete=models.CASCADE,
        null=False,
        blank=False,
    )
    data_reinsp = models.DateTimeField(auto_now_add=True)
    reinspecionado = models.BooleanField(default=False)


class DetalhesPressaoTanque(models.Model):

    TIPO_TESTE = (
        ("ctpi", "Corpo do tanque parte inferior"),
        ("ctl", "Corpo do tanque + longarinas"),
        ("ct", "Corpo do tanque"),
        ("ctc", "Corpo do tanque + chassi"),
    )

    dados_exec_inspecao = models.ForeignKey(
        DadosExecucaoInspecaoEstanqueidade,
        on_delete=models.CASCADE,
        null=False,
        blank=False,
    )
    pressao_inicial = models.FloatField(null=False, blank=False)
    pressao_final = models.FloatField(null=False, blank=False)
    nao_conformidade = models.BooleanField(default=False)
    tipo_teste = models.CharField(
        max_length=5, choices=TIPO_TESTE, null=False, blank=False
    )
    tempo_execucao = models.TimeField(null=False, blank=False)


class InfoAdicionaisExecTubosCilindros(models.Model):

    dados_exec_inspecao = models.ForeignKey(
        DadosExecucaoInspecaoEstanqueidade,
        on_delete=models.CASCADE,
        null=False,
        blank=False,
    )
    nao_conformidade = models.IntegerField(null=False, blank=False)
    nao_conformidade_refugo = models.IntegerField(null=False, blank=False)
    qtd_inspecionada = models.IntegerField(null=False, blank=False)
    observacao = models.CharField(max_length=100, null=True, blank=True)
    ficha = models.ImageField(
        upload_to="ficha_tubos_cilindros/", 
        null=True, 
        blank=True, 
        storage=S3Boto3Storage(),
    )


class CausasNaoConformidadeEstanqueidade(models.Model):

    info_tubos_cilindros = models.ForeignKey(
        InfoAdicionaisExecTubosCilindros,
        on_delete=models.CASCADE,
        null=False,
        blank=False,
    )
    causa = models.ManyToManyField(
        Causas, related_name="causas_nao_conformidade_estanqueidade", blank=True
    )
    quantidade = models.IntegerField(null=False, blank=False)


class ArquivoCausaEstanqueidade(models.Model):
    causa_nao_conformidade = models.ForeignKey(
        CausasNaoConformidadeEstanqueidade,
        on_delete=models.CASCADE,
        related_name="arquivos_estanqueidade",
    )
    arquivos = models.ImageField(
        upload_to="causas_nao_conformidade_estanqueidade/",
        null=True,
        blank=True,
        storage=S3Boto3Storage(),
    )


class RascunhoInspecao(models.Model):
    """Inspeção salva parcialmente ("Salvar parcial") no servidor: na pintura o
    lote pode chegar aos poucos, e o inspetor continua de qualquer aparelho.
    `dados` guarda as respostas do checklist; as fotos ficam em
    RascunhoInspecaoFoto. Some quando a inspeção é enviada."""

    inspecao = models.OneToOneField(Inspecao, on_delete=models.CASCADE, related_name="rascunho")
    dados = models.JSONField(default=dict)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    atualizado_em = models.DateTimeField(auto_now=True)


class RascunhoInspecaoFoto(models.Model):
    """Foto de não conformidade já tirada no rascunho. Mesmo storage/pasta do
    ArquivoCausa: no envio final o arquivo é reaproveitado, sem novo upload."""

    rascunho = models.ForeignKey(RascunhoInspecao, on_delete=models.CASCADE, related_name="fotos")
    # item do checklist: "<unidade>-<id da causa>" ou "<unidade>-outros"
    chave = models.CharField(max_length=60)
    arquivo = models.ImageField(upload_to="causas_nao_conformidade/", storage=S3Boto3Storage())


class RegistroLimpezaPintura(models.Model):
    """Inspeção de limpeza antes da pintura (Inspeções > Pintura > Registro de
    limpeza). Um registro vale para um ou mais materiais (peças), em
    RegistroLimpezaPinturaMaterial; ordem/peca/cor/data_carga daqui guardam o
    primeiro material (compatibilidade) e quantidade = nº de materiais."""

    PROCESSO_CHOICES = (
        ("deltec", "Deltec"),
        ("manual", "Manual"),
    )

    inspetor = models.ForeignKey(Profile, on_delete=models.SET_NULL, null=True, blank=True)
    data = models.DateTimeField(default=timezone.now)
    processo = models.CharField(max_length=10, choices=PROCESSO_CHOICES)
    # peça escolhida das peças da pintura (finalizadas ou não), ligada à ordem
    # da pintura em que está programada. Cor e data de carga ficam copiadas da
    # ordem no momento do registro (histórico não muda se a ordem mudar)
    ordem = models.ForeignKey(
        "core.Ordem", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="registros_limpeza_pintura",
    )
    peca = models.CharField(max_length=255)
    cor = models.CharField(max_length=50, null=True, blank=True)
    data_carga = models.DateField(null=True, blank=True)
    quantidade = models.PositiveIntegerField(default=1)
    # resultado da primeira inspeção (vazio enquanto não respondida, no parcial)
    conforme = models.BooleanField(null=True, blank=True)
    # False = salvo parcialmente ("Em andamento"), continua depois
    finalizado = models.BooleanField(default=False)
    # resumo das etapas (RegistroLimpezaPinturaEtapa), para análise:
    # resultado da última etapa (ao finalizar) e quantas reinspeções houve
    conforme_final = models.BooleanField(null=True, blank=True)
    total_reinspecoes = models.PositiveSmallIntegerField(default=0)
    registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)


class RegistroLimpezaPinturaMaterial(models.Model):
    """Material (peça + ordem da pintura) de um registro de limpeza. Cor e
    data de carga copiadas da ordem no momento do registro."""

    registro = models.ForeignKey(
        RegistroLimpezaPintura, on_delete=models.CASCADE, related_name="materiais"
    )
    ordem = models.ForeignKey(
        "core.Ordem", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="materiais_limpeza_pintura",
    )
    peca = models.CharField(max_length=255)
    cor = models.CharField(max_length=50, null=True, blank=True)
    data_carga = models.DateField(null=True, blank=True)
    posicao = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["posicao", "id"]


class RegistroLimpezaPinturaEtapa(models.Model):
    """Cada rodada do registro de limpeza: 0 = inspeção, 1, 2... =
    reinspeções. Não conforme pede a foto dos trapos e se volta para nova
    limpeza (Sim = próxima reinspeção); a reinspeção conforme pede a foto dos
    trapos conformes e encerra."""

    registro = models.ForeignKey(
        RegistroLimpezaPintura, on_delete=models.CASCADE, related_name="etapas"
    )
    numero = models.PositiveSmallIntegerField()
    conforme = models.BooleanField(null=True, blank=True)
    imagem = models.ImageField(
        upload_to="registro_limpeza_pintura/", null=True, blank=True, storage=S3Boto3Storage()
    )
    # só na não conformidade: Sim = direcionada para nova limpeza
    nova_limpeza = models.BooleanField(null=True, blank=True)
    # quem respondeu a etapa e quando (a reinspeção pode ser outro dia)
    inspetor = models.ForeignKey(Profile, on_delete=models.SET_NULL, null=True, blank=True)
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["numero"]
        unique_together = [("registro", "numero")]


class ItemGarantia(models.Model):
    """Peça de reposição em garantia a ser enviada ao cliente: linha da
    planilha de cargas (RQ AV-002-000, aba "Importar Dados") com a coluna
    Carga = "GARANTIA". Sincronizada pela tela de inspeção de garantia;
    continua aqui depois que sai da planilha (faturada)."""

    cod_unico = models.CharField(max_length=80, unique=True)  # COD_UNICO = pedido + código
    pedido = models.CharField(max_length=30, blank=True, default="")
    cliente = models.CharField(max_length=120, blank=True, default="")
    cidade = models.CharField(max_length=120, blank=True, default="")
    uf = models.CharField(max_length=5, blank=True, default="")
    codigo = models.CharField(max_length=60, blank=True, default="")
    descricao = models.TextField(blank=True, default="")
    classe = models.CharField(max_length=120, blank=True, default="")
    quantidade = models.FloatField(default=0)
    numero_serie = models.CharField(max_length=120, blank=True, default="")
    data_emissao = models.DateField(null=True, blank=True)
    data_programacao = models.DateField(null=True, blank=True)
    dados = models.JSONField(default=dict, blank=True)  # linha completa da planilha
    linha_planilha = models.IntegerField(null=True, blank=True)
    na_planilha = models.BooleanField(default=True)
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Item de garantia"
        verbose_name_plural = "Itens de garantia"

    def __str__(self):
        return f"{self.pedido} - {self.codigo} ({self.cliente})"


class InspecaoGarantia(models.Model):
    """Cada inspeção de um item de garantia. Reprovado volta para
    reinspeção, quantas vezes for preciso, até ser aprovado: `numero` é a
    ordem da inspeção no item (1ª, 2ª, ...)."""

    item = models.ForeignKey(ItemGarantia, on_delete=models.CASCADE, related_name="inspecoes")
    numero = models.PositiveIntegerField()
    data_inspecao = models.DateField()
    # chamado de garantia no Ploomes (Funil de Chamados) vinculado à inspeção
    numero_garantia = models.CharField(max_length=60)  # Id do chamado (negociação) no Ploomes
    garantia_titulo = models.CharField(max_length=255, blank=True, default="")
    garantia_etapa = models.CharField(max_length=120, blank=True, default="")
    garantia_dados = models.JSONField(default=dict, blank=True)  # seções do chamado no momento da inspeção
    verificado = models.TextField()  # o que foi verificado na inspeção
    aprovado = models.BooleanField()
    inspetor = models.ForeignKey(
        Profile, on_delete=models.SET_NULL, null=True, blank=True, related_name="inspecoes_garantia"
    )
    registrado_por = models.ForeignKey(
        Profile, on_delete=models.SET_NULL, null=True, blank=True, related_name="inspecoes_garantia_registradas"
    )
    registrado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Inspeção de garantia"
        verbose_name_plural = "Inspeções de garantia"
        ordering = ["item", "numero"]
        constraints = [
            models.UniqueConstraint(fields=["item", "numero"], name="unique_inspecao_garantia_numero"),
        ]

    @property
    def link_ploomes(self):
        return f"https://app10.ploomes.com/deal/{self.numero_garantia}" if self.numero_garantia.isdigit() else ""

    def __str__(self):
        return f"{self.item} - {self.numero}ª inspeção ({'aprovado' if self.aprovado else 'reprovado'})"


class FotoInspecaoGarantia(models.Model):
    inspecao = models.ForeignKey(InspecaoGarantia, on_delete=models.CASCADE, related_name="fotos")
    arquivo = models.ImageField(upload_to="inspecao_garantia/", storage=S3Boto3Storage())


class SincronizacaoGarantia(models.Model):
    """Registro de cada leitura bem-sucedida da planilha de garantia, pela
    tela ou pelo agendamento diário: a tela mostra a última ao usuário."""

    ORIGEM_CHOICES = (
        ("tela", "Tela"),
        ("agendamento", "Agendamento diário"),
    )

    data = models.DateTimeField(auto_now_add=True, db_index=True)
    origem = models.CharField(max_length=20, choices=ORIGEM_CHOICES, default="tela")
    itens_na_planilha = models.IntegerField(default=0)
    novos = models.IntegerField(default=0)
    atualizados = models.IntegerField(default=0)

    class Meta:
        verbose_name = "Sincronização de garantia"
        verbose_name_plural = "Sincronizações de garantia"

    def __str__(self):
        from django.utils import timezone
        return f"{timezone.localtime(self.data):%d/%m/%Y %H:%M} ({self.get_origem_display()})"


def formatar_numero_cota(valor):
    """Decimal em pt-BR, sem zeros à direita: 20.500 -> "20,5"; 20 -> "20"."""
    if valor is None:
        return ""
    texto = format(Decimal(valor).normalize(), "f")
    if "." in texto:
        texto = texto.rstrip("0").rstrip(".")
    return texto.replace(".", ",")


class CotaNominal(models.Model):
    """Cota nominal de uma peça, por processo. Na inspeção, as cotas da peça
    preenchem (e travam) os cabeçalhos da tabela de medições, na ordem
    cadastrada; sem cotas, a tabela vem vazia como antes."""

    PROCESSO_CHOICES = [
        ("serra", "Serra"),
        ("usinagem", "Usinagem"),
        ("furacao", "Furação"),
        ("estamparia", "Estamparia"),
    ]
    # colunas de medida que cada tabela de inspeção tem
    LIMITE_POR_PROCESSO = {"serra": 8, "usinagem": 8, "furacao": 8, "estamparia": 4}
    # o cabeçalho vai para DetalheMedidaSerraUsinagem / MedidasInspecaoEstamparia (max_length=30)
    MAX_CABECALHO = 30

    peca = models.ForeignKey(
        "cadastro.Pecas", on_delete=models.CASCADE, related_name="cotas_nominais"
    )
    processo = models.CharField(max_length=12, choices=PROCESSO_CHOICES)
    nome = models.CharField(max_length=20)
    nominal = models.DecimalField(max_digits=10, decimal_places=3)
    tolerancia_inferior = models.DecimalField(
        max_digits=10, decimal_places=3, default=Decimal("0"),
        help_text="Quanto a medida pode ficar abaixo do nominal.",
    )
    tolerancia_superior = models.DecimalField(
        max_digits=10, decimal_places=3, default=Decimal("0"),
        help_text="Quanto a medida pode ficar acima do nominal.",
    )
    ordem = models.PositiveSmallIntegerField(default=1)
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="cotas_nominais_criadas",
    )
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["peca__codigo", "processo", "ordem", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["peca", "processo", "nome"], name="unique_cota_nominal_peca_processo_nome"
            ),
        ]
        verbose_name = "Cota nominal"
        verbose_name_plural = "Cotas nominais"

    @property
    def minimo(self):
        return self.nominal - self.tolerancia_inferior

    @property
    def maximo(self):
        return self.nominal + self.tolerancia_superior

    @property
    def nominal_fmt(self):
        return formatar_numero_cota(self.nominal)

    @property
    def tolerancia_inferior_fmt(self):
        return formatar_numero_cota(self.tolerancia_inferior)

    @property
    def tolerancia_superior_fmt(self):
        return formatar_numero_cota(self.tolerancia_superior)

    @property
    def faixa(self):
        return f"{formatar_numero_cota(self.minimo)} a {formatar_numero_cota(self.maximo)}"

    @property
    def cabecalho(self):
        return f"{self.nome} \u00b7 {formatar_numero_cota(self.nominal)}"

    def como_dict(self):
        return {
            "id": self.id,
            "processo": self.processo,
            "nome": self.nome,
            "nominal": float(self.nominal),
            "tolerancia_inferior": float(self.tolerancia_inferior),
            "tolerancia_superior": float(self.tolerancia_superior),
            "minimo": float(self.minimo),
            "maximo": float(self.maximo),
            "cabecalho": self.cabecalho,
            "faixa": self.faixa,
            "ordem": self.ordem,
        }

    def __str__(self):
        return f"{self.peca.codigo} - {self.get_processo_display()} - {self.cabecalho}"
