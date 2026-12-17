from django.contrib import admin

from .models import EntradaNF, RegistroAcaoSolicitacaoAlmox


@admin.register(RegistroAcaoSolicitacaoAlmox)
class RegistroAcaoSolicitacaoAlmoxAdmin(admin.ModelAdmin):
    list_display = ("data_criacao", "tipo_solicitacao", "acao", "solicitacao_id_original", "usuario")
    list_filter = ("tipo_solicitacao", "acao", "data_criacao")
    search_fields = ("motivo", "solicitacao_id_original", "usuario__username")


@admin.register(EntradaNF)
class EntradaNFAdmin(admin.ModelAdmin):
    list_display = ("data", "numero_nf", "fornecedor", "tipo_material", "recebedor", "situacao_planilha", "linha_planilha", "criado_por")
    list_filter = ("situacao_planilha", "tipo_material", "data")
    search_fields = ("numero_nf", "fornecedor", "cnpj", "pedido")
