"""Consumo de retrabalho passa a ser por lote de cor.

Antes: um ConsumoRetrabalhoPintura por retrabalho (OneToOne) e peça.
Agora: o retrabalho aponta para o consumo do lote (Retrabalho.consumo_lote).
Os registros já existentes viram lotes de 1 peça, sem perder dados.
"""
import django.db.models.deletion
from django.db import migrations, models


def consumo_por_peca_para_lote(apps, schema_editor):
    Consumo = apps.get_model("apontamento_pintura", "ConsumoRetrabalhoPintura")
    Retrabalho = apps.get_model("apontamento_pintura", "Retrabalho")
    for consumo in Consumo.objects.exclude(retrabalho__isnull=True):
        Retrabalho.objects.filter(id=consumo.retrabalho_id).update(consumo_lote=consumo.id)


def lote_para_consumo_por_peca(apps, schema_editor):
    Consumo = apps.get_model("apontamento_pintura", "ConsumoRetrabalhoPintura")
    Retrabalho = apps.get_model("apontamento_pintura", "Retrabalho")
    for consumo in Consumo.objects.all():
        retrabalho = Retrabalho.objects.filter(consumo_lote=consumo.id).select_related(
            "reinspecao__inspecao"
        ).first()
        if retrabalho is None:
            continue
        consumo.retrabalho_id = retrabalho.id
        consumo.peca_ordem_id = retrabalho.reinspecao.inspecao.pecas_ordem_pintura_id
        consumo.save(update_fields=["retrabalho", "peca_ordem"])


class Migration(migrations.Migration):

    dependencies = [
        ("apontamento_pintura", "0033_cambaopecas_passou_jateamento"),
    ]

    operations = [
        migrations.AddField(
            model_name="retrabalho",
            name="consumo_lote",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="retrabalhos",
                to="apontamento_pintura.consumoretrabalhopintura",
            ),
        ),
        # Volta (reverse) precisa dos campos antigos aceitando nulo
        migrations.AlterField(
            model_name="consumoretrabalhopintura",
            name="retrabalho",
            field=models.OneToOneField(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="consumo",
                to="apontamento_pintura.retrabalho",
            ),
        ),
        migrations.AlterField(
            model_name="consumoretrabalhopintura",
            name="peca_ordem",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="consumos_retrabalho",
                to="apontamento_pintura.pecasordem",
            ),
        ),
        migrations.RunPython(consumo_por_peca_para_lote, lote_para_consumo_por_peca),
        migrations.RemoveField(model_name="consumoretrabalhopintura", name="retrabalho"),
        migrations.RemoveField(model_name="consumoretrabalhopintura", name="peca_ordem"),
    ]
