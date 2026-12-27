"""Reprise des prix existants dans l'historique (RG-CAT-04), à la date du dernier calcul."""

from django.db import migrations


def forwards(apps, schema_editor):
    Product = apps.get_model("catalog", "Product")
    PriceHistory = apps.get_model("catalog", "PriceHistory")
    for product in Product.objects.prefetch_related("variants"):
        date = product.priced_at or product.created_at
        rows = [(None, product.price_cny, product.price_xof)]
        rows += [
            (v, v.price_cny, v.price_xof)
            for v in product.variants.all()
            if v.price_cny is not None or v.price_xof is not None
        ]
        for variant, cny, xof in rows:
            if cny is None and xof is None:
                continue
            entry = PriceHistory.objects.create(
                product=product, variant=variant, price_cny=cny, price_xof=xof, source="import"
            )
            PriceHistory.objects.filter(pk=entry.pk).update(created_at=date)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0012_catalogue_v2")]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
