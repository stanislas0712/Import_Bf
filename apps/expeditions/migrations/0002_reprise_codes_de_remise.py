"""Lot 6 (E3) : le code de remise passe de la commande à la livraison.

Chaque code déjà envoyé devient une livraison de toute la commande, avec le même haché,
la même échéance et les mêmes essais : le client garde le code qu'il a reçu.
"""

import secrets

from django.db import migrations


def forwards(apps, schema_editor):
    HandoverCode = apps.get_model("orders", "HandoverCode")
    Delivery = apps.get_model("shipments", "Delivery")
    DeliveryItem = apps.get_model("shipments", "DeliveryItem")
    for code in HandoverCode.objects.select_related("order"):
        order = code.order
        if order.status not in ("awaiting_delivery", "out_for_delivery"):
            continue  # commande déjà remise ou annulée : le code ne sert plus
        delivery = Delivery.objects.create(
            number=f"LV-{secrets.token_hex(4).upper()}",
            order=order,
            status="in_progress" if order.status == "out_for_delivery" else "pending",
            code_hash=code.code_hash,
            code_expires_at=code.expires_at,
            code_attempts=min(code.attempts, 5),
            note="Reprise du code de remise (lot 6)",
        )
        DeliveryItem.objects.bulk_create(
            DeliveryItem(delivery=delivery, order_item=item, quantity=item.quantity)
            for item in order.items.all()
        )


class Migration(migrations.Migration):
    dependencies = [
        ("shipments", "0001_initial"),
        ("orders", "0012_lots_de_vente"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
