"""Passage au paiement unique : les commandes et leur historique prennent les nouveaux statuts.

Les anciens statuts de l'acompte et du solde n'existent plus. Une commande au solde payé
attendait sa remise : elle devient « Arrivée au Burkina Faso », où le code de remise est valable.
"""

from django.db import migrations

ANCIENS_VERS_NOUVEAUX = {
    "pending_deposit": "pending_payment",
    "deposit_paid": "paid",
    "sent_to_supplier": "purchase_pending",
    "purchased": "purchase_confirmed",
    "balance_paid": "arrived",
}


def _renommer(apps, correspondance):
    Order = apps.get_model("orders", "Order")
    OrderStatusLog = apps.get_model("orders", "OrderStatusLog")
    for ancien, nouveau in correspondance.items():
        Order.objects.filter(status=ancien).update(status=nouveau)
        OrderStatusLog.objects.filter(from_status=ancien).update(from_status=nouveau)
        OrderStatusLog.objects.filter(to_status=ancien).update(to_status=nouveau)


def vers_paiement_unique(apps, schema_editor):
    _renommer(apps, ANCIENS_VERS_NOUVEAUX)


def retour(apps, schema_editor):
    # « Arrivée » existait déjà avant : on ne peut pas savoir si le solde avait été payé.
    _renommer(apps, {v: k for k, v in ANCIENS_VERS_NOUVEAUX.items() if k != "balance_paid"})


class Migration(migrations.Migration):
    dependencies = [
        ("orders", "0005_paiement_unique_et_factures"),
    ]

    operations = [
        migrations.RunPython(vers_paiement_unique, retour),
    ]
