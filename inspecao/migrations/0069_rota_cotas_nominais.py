from django.db import migrations

ROTA = 'inspecao/cotas-nominais'


def criar_rota_cotas_nominais(apps, schema_editor):
    RotaAcesso = apps.get_model('core', 'RotaAcesso')
    RotaAcesso.objects.get_or_create(
        nome=ROTA,
        defaults={
            'descricao': 'Cadastro de cotas nominais (inspeção)',
            'tipo_rota': 'template',
            'app': 'inspecao',
        },
    )


def remover_rota_cotas_nominais(apps, schema_editor):
    RotaAcesso = apps.get_model('core', 'RotaAcesso')
    RotaAcesso.objects.filter(nome=ROTA).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('inspecao', '0068_cotanominal'),
        ('core', '0082_rota_cadastro_tubos'),
    ]

    operations = [
        migrations.RunPython(criar_rota_cotas_nominais, remover_rota_cotas_nominais),
    ]
