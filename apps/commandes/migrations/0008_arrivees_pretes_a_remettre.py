"""Dédouanement : le code de remise part désormais à « En attente de livraison ».

Avant cette version, une commande « Arrivée au Burkina Faso » était prête à remettre et son
client avait déjà reçu son code. Elle passe « En attente de livraison », où ce code reste
valable ; le changement est inscrit dans son historique.
"""

from django.db import migrations

NOTE = "Reprise : commande arrivée et prête à remettre (statuts de dédouanement)"


def vers_attente_de_livraison(apps, schema_editor):
    Order = apps.get_model("orders", "Order")
    OrderStatusLog = apps.get_model("orders", "OrderStatusLog")
    for order in Order.objects.filter(status="arrived"):
        order.status = "awaiting_delivery"
        order.save(update_fields=["status"])
        OrderStatusLog.objects.create(
            order=order, from_status="arrived", to_status="awaiting_delivery", note=NOTE
        )


def retour(apps, schema_editor):
    Order = apps.get_model("orders", "Order")
    OrderStatusLog = apps.get_model("orders", "OrderStatusLog")
    repris = OrderStatusLog.objects.filter(note=NOTE).values_list("order_id", flat=True)
    Order.objects.filter(pk__in=list(repris), status="awaiting_delivery").update(status="arrived")
    OrderStatusLog.objects.filter(note=NOTE).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("orders", "0007_statuts_dedouanement_et_avoirs"),
    ]

    operations = [
        migrations.RunPython(vers_attente_de_livraison, retour),
    ]
