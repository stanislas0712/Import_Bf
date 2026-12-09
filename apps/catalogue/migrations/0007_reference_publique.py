"""Référence publique produit et ancien slug : champs (remplis par 0008)."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("catalog", "0006_libelles_typographie")]

    operations = [
        migrations.AddField(
            model_name="product",
            name="reference",
            field=models.CharField(editable=False, max_length=12, null=True, verbose_name="référence"),
        ),
        migrations.AddField(
            model_name="product",
            name="legacy_slug",
            field=models.SlugField(
                blank=True, editable=False, max_length=280, null=True, unique=True, verbose_name="ancien slug"
            ),
        ),
    ]
