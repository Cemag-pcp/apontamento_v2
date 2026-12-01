from django.urls import path

from . import views

app_name = 'visao'

urlpatterns = [
    path('api/contagens-maquinas/', views.api_contagens_maquinas, name='api_contagens_maquinas'),
    path('api/ordens/<int:ordem_id>/contagem/', views.api_contagem_ordem, name='api_contagem_ordem'),
    path('api/conferencia/', views.api_conferencia, name='api_conferencia'),
    path('api/ordens/<int:ordem_id>/linha-do-tempo/', views.api_linha_do_tempo, name='api_linha_do_tempo'),
    path('api/ordens/<int:ordem_id>/conferencia/', views.api_registrar_conferencia, name='api_registrar_conferencia'),
    path('api/maquinas/<int:maquina_id>/detalhe/', views.api_detalhe_maquina, name='api_detalhe_maquina'),
    path('api/pecas-sem-op/', views.api_pecas_sem_op_setor, name='api_pecas_sem_op_setor'),
    path('api/maquinas/<int:maquina_id>/pecas-sem-op/', views.api_pecas_sem_op_maquina, name='api_pecas_sem_op_maquina'),
    path('api/ordens/<int:ordem_id>/incluir-pecas-sem-op/', views.api_incluir_pecas_sem_op, name='api_incluir_pecas_sem_op'),
    path('videos/<int:video_id>/', views.assistir_video, name='assistir_video'),
]
