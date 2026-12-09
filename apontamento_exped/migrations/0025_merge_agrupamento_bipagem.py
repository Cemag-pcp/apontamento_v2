from django.db import migrations


class Migration(migrations.Migration):
    """Junta as duas 0023 (bipagem, só na dev, e agrupamento, já na main)."""

    dependencies = [
        ('apontamento_exped', '0023_carga_agrupamento'),
        ('apontamento_exped', '0024_carga_stage_bipagem'),
    ]

    operations = []
