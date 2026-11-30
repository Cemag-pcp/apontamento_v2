import uuid

from django.contrib.auth.models import User
from django.db import models
from django.db.models.functions import Lower


class Inventario(models.Model):
    """Um inventário (ex.: "Inventário 2026"), no qual o usuário "entra"
    para trabalhar."""

    STATUS_CHOICES = [
        ('aberto', 'Aberto'),
        ('finalizado', 'Finalizado'),
    ]

    nome = models.CharField(max_length=100, unique=True)
    descricao = models.TextField(blank=True, default='')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='aberto')
    # Chave do link público da contagem (/inventario/contagem/<token>/),
    # que funciona sem login enquanto o inventário estiver aberto.
    token_contagem = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    criado_por = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inventarios_criados',
    )
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-criado_em']
        verbose_name = 'Inventário'
        verbose_name_plural = 'Inventários'

    @property
    def aberto(self):
        return self.status == 'aberto'

    def __str__(self):
        return self.nome


class CadastroInventario(models.Model):
    """Lista de contagem de um inventário: almoxarifado + lista + líder.
    Nas telas: Almoxarifado = setor, Lista = celula, Líder = responsavel (os
    nomes dos campos ficaram os antigos). Ex.: Almox Mont Carretas / MONT -
    CHASSI / Rafael. A combinação não se repete no mesmo inventário, sem
    diferenciar maiúsculas (os espaços extras são tirados ao salvar).

    numero = nº da lista (o mesmo em todas as linhas do mesmo almoxarifado +
    lista; não se repete entre listas diferentes do inventário).

    Responsável vazio = pendente: setor/célula criados pela importação da
    lista de contagem, esperando alguém definir o responsável."""

    inventario = models.ForeignKey(Inventario, on_delete=models.CASCADE, related_name='cadastros')
    setor = models.CharField(max_length=100)
    celula = models.CharField(max_length=100)
    responsavel = models.CharField(max_length=150, blank=True, default='')
    numero = models.PositiveIntegerField('Nº da lista', null=True, blank=True)
    criado_por = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='cadastros_inventario_criados',
    )
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = [models.F('numero').asc(nulls_last=True), 'setor', 'celula', 'responsavel']
        verbose_name = 'Cadastro do inventário'
        verbose_name_plural = 'Cadastros do inventário'
        constraints = [
            models.UniqueConstraint(
                'inventario', Lower('setor'), Lower('celula'), Lower('responsavel'),
                name='inventario_cadastro_setor_celula_responsavel_unico',
            ),
        ]

    @property
    def pendente(self):
        return not self.responsavel

    def __str__(self):
        return f'{self.setor} / {self.celula} / {self.responsavel or "(pendente)"}'


class ItemContagem(models.Model):
    """Linha da lista de contagem, importada por planilha:
    Lista | Almoxarifado | Código | Descrição | Etapa | Subdivisão
    (Lista = celula, Almoxarifado = setor). É onde as quantidades encontradas
    no inventário são lançadas. O mesmo código pode se repetir na mesma lista
    em etapa/subdivisão diferente (ex.: a mesma arruela em dois produtos);
    etapa e subdivisão podem ficar vazias."""

    inventario = models.ForeignKey(Inventario, on_delete=models.CASCADE, related_name='itens_contagem')
    setor = models.CharField(max_length=100)
    celula = models.CharField(max_length=100)
    codigo = models.CharField(max_length=60)
    descricao = models.CharField(max_length=255, blank=True, default='')
    etapa = models.CharField(max_length=100, blank=True, default='')
    subdivisao = models.CharField('Subdivisão', max_length=100, blank=True, default='')
    # Contagem feita pelo link público: só a quantidade e o horário
    # (gravado com fuso; exibido no horário de Brasília). Recontar substitui.
    quantidade = models.DecimalField(max_digits=14, decimal_places=3, null=True, blank=True)
    contado_em = models.DateTimeField(null=True, blank=True)
    # Peça achada na contagem que não estava na planilha (ex.: lote no pátio),
    # lançada pelo próprio link: o operador informa código, quantidade e onde
    # achou (observação). Fica sem célula, e cada lote é uma linha própria.
    fora_da_lista = models.BooleanField(default=False)
    # Recontagem: habilitada pelo painel para itens já contados. A primeira
    # contagem fica guardada; a recontagem vai nestes campos próprios.
    recontagem_habilitada = models.BooleanField(default=False)
    recontagem = models.DecimalField(max_digits=14, decimal_places=3, null=True, blank=True)
    recontado_em = models.DateTimeField(null=True, blank=True)
    observacao = models.CharField(max_length=255, blank=True, default='')
    # foto opcional do lote fora da lista (ajuda a identificar a peça)
    foto = models.ImageField(upload_to='inventario_fora_da_lista/', null=True, blank=True)
    importado_por = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='itens_contagem_importados',
    )
    importado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['setor', 'celula', 'etapa', 'subdivisao', 'codigo']
        verbose_name = 'Item da contagem'
        verbose_name_plural = 'Itens da contagem'
        constraints = [
            # vale só para a lista importada (fora da lista pode ter vários
            # lotes do mesmo código); o código se repete em etapa/subdivisão
            # diferente
            models.UniqueConstraint(
                'inventario', Lower('setor'), Lower('celula'), Lower('codigo'),
                Lower('etapa'), Lower('subdivisao'),
                condition=models.Q(fora_da_lista=False),
                name='inventario_item_lista_codigo_subdivisao_unico',
            ),
        ]

    def __str__(self):
        return f'{self.setor} / {self.celula} / {self.codigo}'


class SaldoEstoque(models.Model):
    """Saldo real do estoque (planilha do ERP) importado para o inventário,
    para cruzar com o que foi contado. Cada importação substitui o saldo
    anterior do inventário.

    Planilha: Depósito - Almoxarifado | Classe Recursos | Recursos (Código -
    Descrição) | Unid. Medida | Etapa | Saldo | Custo Total | Custo Médio.
    O cruzamento com a contagem é por almoxarifado + código + etapa."""

    inventario = models.ForeignKey(Inventario, on_delete=models.CASCADE, related_name='saldos')
    setor = models.CharField('Almoxarifado', max_length=100)
    classe = models.CharField(max_length=120, blank=True, default='')
    codigo = models.CharField(max_length=60)
    descricao = models.CharField(max_length=255, blank=True, default='')
    unidade = models.CharField(max_length=20, blank=True, default='')
    etapa = models.CharField(max_length=100, blank=True, default='')
    saldo = models.DecimalField(max_digits=16, decimal_places=4, default=0)
    custo_total = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    custo_medio = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    importado_por = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='saldos_estoque_importados',
    )
    importado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['setor', 'codigo', 'etapa']
        verbose_name = 'Saldo do estoque (ERP)'
        verbose_name_plural = 'Saldos do estoque (ERP)'
        indexes = [models.Index(fields=['inventario', 'setor', 'codigo'], name='inv_saldo_setor_codigo_idx')]

    def __str__(self):
        return f'{self.setor} / {self.codigo} / {self.saldo}'
