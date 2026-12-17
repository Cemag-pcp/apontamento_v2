from django.urls import path
from . import views
from . import views_log_robo

urlpatterns = [
    path('solicitar/', views.criar_solicitacoes, name='criar_solicitacoes'),

    path('api/ajax/get-cc/', views.get_cc_by_matricula, name='get_cc_by_matricula'),
    path('api/ajax/get-unidade/', views.get_unidade_by_item, name='get_unidade_by_item'),
    path('api/ajax/carregar-classes/', views.carregar_classes, name='ajax_carregar_classes'),

    path('historico/requisicao/', views.historico_requisicao, name='historico_requisicao'),
    path('api/historico/processa-historico-requisicao/', views.solicitacao_data_requisicao, name='solicitacao_data_requisicao'),
    path('historico/requisicao/exportar-csv/', views.exportar_historico_requisicao_csv, name='exportar_historico_requisicao_csv'),
    
    path('historico/transferencia/', views.historico_transferencia, name='historico_transferencia'),
    path('api/historico/processa-historico-transferencia/', views.solicitacao_data_transferencia, name='solicitacao_data_transferencia'),
    path('historico/transferencia/exportar-csv/', views.exportar_historico_transferencia_csv, name='exportar_historico_transferencia_csv'),

    path('api/cadastrar-novo-item/', views.cadastro_novo_item, name='cadastro_novo_item'),
    path('api/cadastrar-nova-matricula/', views.cadastro_nova_matricula, name='cadastro_nova_matricula'),

    path('gerir-solicitacao-cadastro/', views.gerir_solicitacoes, name='gerir_solicitacoes'),
    
    path('api/cadastro-item/edit/<int:pk>/<str:tipo_cadastro>/', views.edit_solicitacao_cadastro_item, name='edit_solicitacao_cadastro_item'),
    path('api/cadastro-item/edit/<int:pk>', views.edit_solicitacao_cadastro_matricula, name='edit_solicitacao_cadastro_matricula'),

    path('api/editar/<str:tipo_solicitacao>/<int:requisicao_id>/', views.edit_solicitacao, name='edit_solicitacao'),

    path('erros/', views.home_erros, name='home_erros'),

    path('log-robo/', views_log_robo.log_robo, name='log_robo_almox'),
    path('api/log-robo/resumo/', views_log_robo.api_log_robo_resumo, name='api_log_robo_resumo'),
    path('api/log-robo/solicitacoes/', views_log_robo.api_log_robo_solicitacoes, name='api_log_robo_solicitacoes'),
    path('api/log-robo/exportar/', views_log_robo.api_log_robo_exportar, name='api_log_robo_exportar'),
    path('api/log-robo/solicitacao/<int:solicitacao_id>/tentativas/', views_log_robo.api_log_robo_tentativas, name='api_log_robo_tentativas'),
    path('api/log-robo/solicitacao/<int:solicitacao_id>/retornar-fila/', views_log_robo.api_log_robo_retornar_fila, name='api_log_robo_retornar_fila'),
    path('api/log-robo/solicitacao/<int:solicitacao_id>/confirmar-ok/', views_log_robo.api_log_robo_confirmar_ok, name='api_log_robo_confirmar_ok'),
    path('api/log-robo/solicitacao/<int:solicitacao_id>/editar/', views_log_robo.api_log_robo_editar, name='api_log_robo_editar'),
    path('api/log-robo/solicitacao/<int:solicitacao_id>/enviar-innovaro/', views_log_robo.api_log_robo_enviar_innovaro, name='api_log_robo_enviar_innovaro'),

    path('api/get-recursos/', views.get_recursos, name='get_recursos'),



    # teste
    path('api/receber-form-edit/', views.receberFormEdit, name='receberFormEdit'),

    path('api/criar-requisicao/', views.api_criar_requisicao, name='api_criar_requisicao'),

]


