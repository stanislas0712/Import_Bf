from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("catalog", "0008_reference_publique_donnees")]

    operations = [
        migrations.AlterField(
            model_name="product",
            name="reference",
            field=models.CharField(editable=False, max_length=12, unique=True, verbose_name="référence"),
        ),
    ]
