from django.db import migrations

# Sub-acesso "Criar inventário" na tela de acessos (padrão de core/permissoes.py:
# tipo_rota "acao", nome "<tela>#<acao>"). PCP e admin podem sempre.
CRIAR = 'inventario#criar'


def criar_subacesso(apps, schema_editor):
    RotaAcesso = apps.get_model('core', 'RotaAcesso')
    Profile = apps.get_model('core', 'Profile')
    Inventario = apps.get_model('inventario', 'Inventario')

    criar, criado = RotaAcesso.objects.get_or_create(
        nome=CRIAR,
        defaults={'descricao': 'Criar inventário', 'tipo_rota': 'acao', 'app': 'inventario'},
    )
    # Quem já criou inventário continua podendo criar; os demais passam a
    # depender da liberação na tela de acessos.
    if criado:
        criadores = Inventario.objects.exclude(criado_por=None).values_list('criado_por_id', flat=True)
        for profile in Profile.objects.filter(user_id__in=set(criadores)):
            profile.permissoes.add(criar)


def remover_subacesso(apps, schema_editor):
    RotaAcesso = apps.get_model('core', 'RotaAcesso')
    RotaAcesso.objects.filter(nome=CRIAR).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('inventario', '0007_recontagem'),
    ]

    operations = [
        migrations.RunPython(criar_subacesso, remover_subacesso),
    ]
