from django.contrib import admin

from .models import CentroVisao, EventoVisao, LeituraContagem, MensagemVisaoBruta


@admin.register(CentroVisao)
class CentroVisaoAdmin(admin.ModelAdmin):
    list_display = ('codigo', 'maquina', 'ativo', 'observacao', 'criado_em')
    list_editable = ('maquina', 'ativo')
    list_filter = ('ativo', 'maquina__setor')
    search_fields = ('codigo', 'maquina__nome')


@admin.register(LeituraContagem)
class LeituraContagemAdmin(admin.ModelAdmin):
    list_display = (
        'momento', 'centro', 'contagem', 'contagem_anterior', 'tipo_sequencia', 'pecas', 'pecas_perdidas',
        'peca_id', 'maquina', 'ordem', 'ordem_producao',
    )
    list_filter = ('tipo_sequencia', 'centro', 'maquina')
    search_fields = ('ordem__ordem', 'ordem_producao')
    date_hierarchy = 'momento'
    list_select_related = ('centro', 'maquina', 'ordem')
    readonly_fields = [f.name for f in LeituraContagem._meta.fields]

    def has_add_permission(self, request):
        return False


@admin.register(EventoVisao)
class EventoVisaoAdmin(admin.ModelAdmin):
    list_display = ('recebido_em', 'centro', 'contagem', 'mensagem')
    list_filter = ('centro',)
    readonly_fields = [f.name for f in EventoVisao._meta.fields]

    def has_add_permission(self, request):
        return False


@admin.register(MensagemVisaoBruta)
class MensagemVisaoBrutaAdmin(admin.ModelAdmin):
    list_display = ('recebido_em', 'topico', 'motivo', 'payload')
    readonly_fields = [f.name for f in MensagemVisaoBruta._meta.fields]

    def has_add_permission(self, request):
        return False
