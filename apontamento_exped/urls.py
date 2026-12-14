from django.urls import include, path
from . import views

app_name = 'expedicao'

urlpatterns = [

    # API mobile (app Android, autenticacao por token)
    path('api/mobile/', include('apontamento_exped.urls_mobile')),

    #templates
    path('', views.planejamento, name='planejamento'),
    path('relatorios/', views.relatorios, name='relatorios'),
    path('relatorios/impressao/', views.relatorios_impressao, name='relatorios_impressao'),

    #apis
    path('api/cargas_disponiveis/', views.cargas, name='cargas'),
    path('api/relatorios-clientes/', views.relatorios_clientes_api, name='relatorios_clientes'),
    path('api/carretas_disponiveis/', views.carretas, name='carretas'),
    path('api/clientes_disponiveis/', views.clientes, name='clientes'),
    path('api/criar-caixa/', views.criar_caixa, name='criar_caixa'),
    path('api/buscar-cargas/', views.buscar_cargas, name='buscar_cargas'),
    path('api/agrupar-cargas/', views.agrupar_cargas_view, name='agrupar_cargas'),
    path('api/excluir-carga/<int:id>/', views.excluir_carga, name='excluir_carga'),
    path('api/pacotes/deletar/<int:id>/', views.deletar_pacote, name='deletar_pacote'),
    path('api/pacotes/itens/<int:item_id>/deletar/', views.deletar_item_pacote, name='deletar_item_pacote'),
    path('api/pacotes/itens/<int:item_id>/atualizar-quantidade/', views.atualizar_quantidade_item, name='atualizar_quantidade_item'),
    path('api/pacotes/duplicar/<int:id>/', views.duplicar_pacote, name='duplicar_pacote'),
    path('api/guardar-pacote/', views.guardar_pacotes, name='guardar_pacotes'),
    path('api/buscar-pacote/<int:id>/', views.buscar_pacotes_carga, name='buscar_pacotes_carga'),
    path('api/pacotes/sugerir/<int:id>/', views.sugerir_pacote, name='sugerir_pacote'),
    path('api/alterar-stage/<int:id>/', views.alterar_stage, name='alterar_stage'),
    path('api/confirmar-pacote/<int:id>/', views.confirmar_pacote, name='confirmar_pacote'),
    path('api/pacotes/mover-item/', views.mover_item, name='mover_item'),
    path('api/impressao/', views.impressao_pacote, name='impressao_pacote'),
    path('api/salvar-foto/', views.salvar_foto, name='salvar_foto'),
    path('api/buscar-fotos/<int:pacote_id>/', views.buscar_fotos, name='buscar_fotos'),
    path('api/excluir-foto/<int:foto_id>/', views.excluir_foto, name='excluir_foto'),
    path('api/pendencias/<int:carregamento_id>/', views.mostrar_pendencias, name='mostrar_pendencias'),
    path('api/pendencias/item/<int:pendencia_id>/excluir/', views.excluir_pendencia, name='excluir_pendencia'),
    path('api/verificar-pendencias/<int:carregamento_id>/', views.verificar_pendencias, name='verificar_pendencias'),
    path('api/comparar-carretas-geradas/<int:carga_id>/', views.comparar_carretas_geradas, name='comparar_carretas_geradas'),
    path('api/reprocessar-carretas-faltantes/<int:carga_id>/', views.reatualizar_carretas_faltantes, name='reatualizar_carretas_faltantes'),
    path('api/qt-pendente-carretas/<int:carga_id>/', views.quantidade_pendente_carretas, name='quantidade_pendente_carretas'),
    path('api/listar-pacotes-criados/<int:id>/', views.listar_pacotes_criados, name='listar_pacotes_criados'),
    path('api/salvar-fornecedores/<int:carga_id>/', views.salvar_fornecedores, name='salvar_fornecedores'),

]
