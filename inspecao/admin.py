from django.contrib import admin
from .models import (
    CotaNominal,
    Inspecao,
    DadosExecucaoInspecao,
    Reinspecao,
    CausasNaoConformidade,
    Causas,
    ArquivoCausa,
    InspecaoRecebimento,
    InspecaoRecebimentoItem,
    AnaliseBanhoEzinger,
    InspecaoEstanqueidade,
    ReinspecaoEstanqueidade,
    DadosExecucaoInspecaoEstanqueidade,
    InfoAdicionaisExecTubosCilindros,
    DetalhesPressaoTanque,
)
from core.admin import ProfilePermissionMixin, RestrictedAdmin


class InspecaoAdmin(ProfilePermissionMixin, admin.ModelAdmin):
    list_display = (
        "id",
        "data_inspecao",
        "pecas_ordem_pintura",
        "pecas_ordem_montagem",
        "pecas_ordem_estamparia",
        "pecas_ordem_serra",
        "pecas_ordem_usinagem",
        "estanqueidade",
    )
    list_display_links = ("data_inspecao",)


class DadosExecucaoInspecaoAdmin(ProfilePermissionMixin, admin.ModelAdmin):
    list_display = (
        "id",
        "inspetor",
        "data_execucao",
        "num_execucao",
        "conformidade",
        "nao_conformidade",
        "observacao",
    )
    list_display_links = ("data_execucao",)


class ReinspecaoAdmin(ProfilePermissionMixin, admin.ModelAdmin):
    list_display = ("id","data_reinspecao", "reinspecionado")
    list_display_links = ("data_reinspecao",)


class InspecaoEstanqueidadeAdmin(ProfilePermissionMixin, admin.ModelAdmin):
    list_display = ("id","data_inspecao", "peca", "data_carga")
    list_display_links = ("peca",)

class ReinspecaoEstanqueidadeAdmin(ProfilePermissionMixin, admin.ModelAdmin):
    list_display = ("id","inspecao", "data_reinsp")
    list_display_links = ("inspecao",)

class DadosExecucaoInspecaoEstanqueidadeAdmin(ProfilePermissionMixin, admin.ModelAdmin):
    list_display = ("id","inspecao_estanqueidade", "inspetor", "num_execucao", "data_exec")
    list_display_links = ("inspecao_estanqueidade",)

class DetalhesPressaoTanqueAdmin(ProfilePermissionMixin, admin.ModelAdmin):
    list_display = ("id","dados_exec_inspecao", "pressao_inicial", "pressao_final", "nao_conformidade", "tipo_teste", "tempo_execucao")
    list_display_links = ("id",)

class InfoAdicionaisExecTubosCilindrosAdmin(ProfilePermissionMixin, admin.ModelAdmin):
    list_display = ("id","dados_exec_inspecao", "nao_conformidade", "nao_conformidade_refugo", "qtd_inspecionada", "observacao", "ficha")
    list_display_links = ("dados_exec_inspecao",)

class InspecaoRecebimentoAdmin(ProfilePermissionMixin, admin.ModelAdmin):
    list_display = (
        "id",
        "data_inspecao",
        "inspetor",
        "item",
        "resultado",
        "planilha_id",
        "aba_nome",
        "linha_planilha",
        "excluido",
    )
    list_display_links = ("data_inspecao",)
    list_filter = ("excluido", "resultado")

class InspecaoRecebimentoItemAdmin(ProfilePermissionMixin, admin.ModelAdmin):
    list_display = (
        "id",
        "criado_em",
        "data_referencia",
        "status_h",
        "inspecionado",
        "excluido",
        "planilha_id",
        "aba_nome",
        "linha_planilha",
    )
    list_display_links = ("criado_em",)
    list_filter = ("excluido", "inspecionado")

class AnaliseBanhoEzingerAdmin(ProfilePermissionMixin, admin.ModelAdmin):
    list_display = (
        "id",
        "registrado_em",
        "tipo",
        "tanque",
        "pressao_bicos",
        "temperatura",
        "registrado_por",
        "adicao_registrada_em",
        "adicao_registrada_por",
        "observacao",
        "desengraxante_acumulado",
        "ak_l95_atual",
        "fosfatizante_acumulado",
        "m_fe_212_atual",
        "ak_l95_adicionar",
        "aditivo_adicionar",
        "m_fe_212_adicionar",
    )
    list_display_links = ("registrado_em",)
    list_filter = ("tipo", "tanque")

admin.site.register(Inspecao, InspecaoAdmin)
admin.site.register(DadosExecucaoInspecao, DadosExecucaoInspecaoAdmin)
admin.site.register(Reinspecao, ReinspecaoAdmin)
admin.site.register(ArquivoCausa, RestrictedAdmin)
admin.site.register(Causas, RestrictedAdmin)
admin.site.register(CausasNaoConformidade, RestrictedAdmin)

admin.site.register(InspecaoEstanqueidade, InspecaoEstanqueidadeAdmin)
admin.site.register(ReinspecaoEstanqueidade, ReinspecaoEstanqueidadeAdmin)
admin.site.register(DadosExecucaoInspecaoEstanqueidade, DadosExecucaoInspecaoEstanqueidadeAdmin)
admin.site.register(InfoAdicionaisExecTubosCilindros, InfoAdicionaisExecTubosCilindrosAdmin)
admin.site.register(DetalhesPressaoTanque, DetalhesPressaoTanqueAdmin)
admin.site.register(InspecaoRecebimento, InspecaoRecebimentoAdmin)
admin.site.register(InspecaoRecebimentoItem, InspecaoRecebimentoItemAdmin)
admin.site.register(AnaliseBanhoEzinger, AnaliseBanhoEzingerAdmin)


@admin.register(CotaNominal)
class CotaNominalAdmin(admin.ModelAdmin):
    list_display = ("peca", "processo", "ordem", "nome", "nominal", "tolerancia_inferior", "tolerancia_superior")
    list_filter = ("processo",)
    search_fields = ("peca__codigo", "peca__descricao", "nome")
    autocomplete_fields = ("peca",)
    readonly_fields = ("criado_por", "criado_em", "atualizado_em")
