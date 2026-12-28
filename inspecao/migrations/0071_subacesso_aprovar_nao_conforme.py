from django.db import migrations

# Sub-acessos (padrão core/permissoes.py: tipo_rota "acao", nome "<tela>#<acao>")
# que liberam aprovar/reprovar saída não conforme na aba "Aprovação".
# Ninguém recebe no deploy: PCP e admin já podem tudo; os demais o admin
# libera na tela de acessos.
SUBACESSOS = {
    'inspecao/estamparia#aprovar-nao-conforme': 'Aprovar saída não conforme (estamparia)',
    'inspecao/serra-usinagem#aprovar-nao-conforme': 'Aprovar saída não conforme (serra e usinagem)',
}


def criar_subacessos(apps, schema_editor):
    RotaAcesso = apps.get_model('core', 'RotaAcesso')
    for nome, descricao in SUBACESSOS.items():
        RotaAcesso.objects.get_or_create(
            nome=nome,
            defaults={'descricao': descricao, 'tipo_rota': 'acao', 'app': 'inspecao'},
        )


def remover_subacessos(apps, schema_editor):
    RotaAcesso = apps.get_model('core', 'RotaAcesso')
    RotaAcesso.objects.filter(nome__in=list(SUBACESSOS)).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('inspecao', '0070_destino_aprovacao'),
        ('core', '0082_rota_cadastro_tubos'),
    ]

    operations = [
        migrations.RunPython(criar_subacessos, remover_subacessos),
    ]
