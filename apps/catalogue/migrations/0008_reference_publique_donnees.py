"""Référence publique produit (IF-XXXXXX) et slugs sans identifiant de base.

L'ancien slug (…-<id>) est gardé dans legacy_slug : la fiche y répond par une redirection 301.
"""

import secrets

from django.db import migrations
from django.utils.text import slugify

ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"


def _reference(taken):
    while True:
        ref = "IF-" + "".join(secrets.choice(ALPHABET) for _ in range(6))
        if ref not in taken:
            taken.add(ref)
            return ref


def forwards(apps, schema_editor):
    Product = apps.get_model("catalog", "Product")
    taken, slugs = set(), set()
    products = list(Product.objects.order_by("pk"))
    for product in products:
        product.reference = _reference(taken)
    for product in products:
        if not product.slug:
            continue
        product.legacy_slug = product.slug
        base = slugify(product.name)[:250] or "produit"
        slug = base if base not in slugs else f"{base}-{product.reference.lower()}"
        slugs.add(slug)
        product.slug = slug
    # Deux passes : libérer les anciens slugs avant d'écrire les nouveaux (contrainte d'unicité).
    Product.objects.bulk_update(products, ["reference", "legacy_slug"])
    Product.objects.filter(pk__in=[p.pk for p in products]).update(slug=None)
    Product.objects.bulk_update(products, ["slug"])


def backwards(apps, schema_editor):
    Product = apps.get_model("catalog", "Product")
    products = list(Product.objects.exclude(legacy_slug=None))
    Product.objects.filter(pk__in=[p.pk for p in products]).update(slug=None)
    for product in products:
        product.slug = product.legacy_slug
    Product.objects.bulk_update(products, ["slug"])


class Migration(migrations.Migration):
    dependencies = [("catalog", "0007_reference_publique")]

    operations = [migrations.RunPython(forwards, backwards)]
