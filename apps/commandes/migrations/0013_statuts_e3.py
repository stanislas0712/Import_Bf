"""Lot 6 (E3) : statuts de commande du cahier v2.

Les étapes d'achat, d'expédition et de douane passent à la mission et à l'expédition : la
commande est « En traitement ». « En cours de livraison » passe à la livraison : la commande
est « En attente de livraison ». Chaque reprise est inscrite dans l'historique ; les anciennes
lignes d'historique ne sont pas modifiées.
"""

from django.db import migrations, models

PROCESSING = (
    "purchase_pending",
    "purchase_confirmed",
    "preparing",
    "shipped",
    "in_transit",
    "arrived",
    "in_customs",
    "cleared",
)


def forwards(apps, schema_editor):
    Order = apps.get_model("orders", "Order")
    OrderStatusLog = apps.get_model("orders", "OrderStatusLog")
    mapping = [*((status, "processing") for status in PROCESSING), ("out_for_delivery", "awaiting_delivery")]
    for old, new in mapping:
        for order in Order.objects.filter(status=old):
            OrderStatusLog.objects.create(
                order=order, from_status=old, to_status=new, note="Reprise des statuts du cahier v2 (lot 6)"
            )
            order.status = new
            order.save(update_fields=["status"])


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0012_lots_de_vente'),
        ('shipments', '0002_reprise_codes_de_remise'),
    ]

    operations = [
        migrations.AlterField(
            model_name='order',
            name='status',
            field=models.CharField(choices=[('draft', 'Brouillon'), ('to_confirm', 'En attente de confirmation'), ('pending_payment', 'En attente de paiement'), ('paid', 'Payée'), ('processing', 'En traitement'), ('awaiting_delivery', 'En attente de livraison'), ('delivered', 'Livrée'), ('completed', 'Terminée'), ('cancelled', 'Annulée'), ('expired', 'Expirée'), ('disputed', 'En litige'), ('refunding', 'En remboursement'), ('refunded', 'Remboursée'), ('unavailable', 'Produit indisponible')], db_index=True, default='pending_payment', max_length=20, verbose_name='statut'),
        ),
        migrations.AlterField(
            model_name='orderstatuslog',
            name='from_status',
            field=models.CharField(blank=True, choices=[('draft', 'Brouillon'), ('to_confirm', 'En attente de confirmation'), ('pending_payment', 'En attente de paiement'), ('paid', 'Payée'), ('processing', 'En traitement'), ('awaiting_delivery', 'En attente de livraison'), ('delivered', 'Livrée'), ('completed', 'Terminée'), ('cancelled', 'Annulée'), ('expired', 'Expirée'), ('disputed', 'En litige'), ('refunding', 'En remboursement'), ('refunded', 'Remboursée'), ('unavailable', 'Produit indisponible'), ('purchase_pending', 'Achat en attente'), ('purchase_confirmed', 'Achat confirmé'), ('preparing', 'En préparation'), ('shipped', 'Expédiée'), ('in_transit', 'En transit'), ('arrived', 'Arrivée au Burkina Faso'), ('in_customs', 'En cours de dédouanement'), ('cleared', 'Dédouanée'), ('out_for_delivery', 'En cours de livraison')], max_length=20),
        ),
        migrations.AlterField(
            model_name='orderstatuslog',
            name='to_status',
            field=models.CharField(choices=[('draft', 'Brouillon'), ('to_confirm', 'En attente de confirmation'), ('pending_payment', 'En attente de paiement'), ('paid', 'Payée'), ('processing', 'En traitement'), ('awaiting_delivery', 'En attente de livraison'), ('delivered', 'Livrée'), ('completed', 'Terminée'), ('cancelled', 'Annulée'), ('expired', 'Expirée'), ('disputed', 'En litige'), ('refunding', 'En remboursement'), ('refunded', 'Remboursée'), ('unavailable', 'Produit indisponible'), ('purchase_pending', 'Achat en attente'), ('purchase_confirmed', 'Achat confirmé'), ('preparing', 'En préparation'), ('shipped', 'Expédiée'), ('in_transit', 'En transit'), ('arrived', 'Arrivée au Burkina Faso'), ('in_customs', 'En cours de dédouanement'), ('cleared', 'Dédouanée'), ('out_for_delivery', 'En cours de livraison')], max_length=20),
        ),
        migrations.RunPython(forwards, migrations.RunPython.noop),
        migrations.DeleteModel(
            name='HandoverCode',
        ),
    ]
