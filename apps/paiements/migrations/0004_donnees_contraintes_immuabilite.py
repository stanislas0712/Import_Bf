"""Remise à niveau des paiements existants, contraintes en base et écritures immuables.

1. Les paiements déjà convertis en avoir sont marqués « credited », les tentatives en double
   encore actives sont expirées (sauf la plus récente) : les contraintes peuvent ensuite être
   posées sans conflit.
2. Les écritures comptables sont reconstituées depuis les paiements et les avoirs existants.
3. Des déclencheurs PostgreSQL refusent toute modification ou suppression des écritures
   comptables et des mouvements d'avoir, même hors de Django (shell SQL, script).
"""

from django.db import migrations, models

IMMUTABLE_SQL = """
CREATE OR REPLACE FUNCTION importfaso_refuse_modification() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Ligne comptable immuable (%): modification ou suppression interdite', TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER payments_ledgerentry_immuable
    BEFORE UPDATE OR DELETE ON payments_ledgerentry
    FOR EACH ROW EXECUTE FUNCTION importfaso_refuse_modification();

CREATE TRIGGER payments_credit_immuable
    BEFORE UPDATE OR DELETE ON payments_credit
    FOR EACH ROW EXECUTE FUNCTION importfaso_refuse_modification();
"""

REVERSE_SQL = """
DROP TRIGGER IF EXISTS payments_ledgerentry_immuable ON payments_ledgerentry;
DROP TRIGGER IF EXISTS payments_credit_immuable ON payments_credit;
DROP FUNCTION IF EXISTS importfaso_refuse_modification();
"""


def backfill(apps, schema_editor):
    Payment = apps.get_model("payments", "Payment")
    Credit = apps.get_model("payments", "Credit")
    LedgerEntry = apps.get_model("payments", "LedgerEntry")

    # Paiements dont l'argent est devenu un avoir (ancien comportement : Credit lié au paiement).
    converted = set(
        Credit.objects.filter(payment__isnull=False, step="", reason__contains="converti en avoir").values_list(
            "payment_id", flat=True
        )
    )
    Payment.objects.filter(pk__in=converted).update(credited=True)

    # Une seule tentative active par commande et par étape : les plus anciennes expirent.
    seen = set()
    for payment in Payment.objects.filter(status__in=["initiated", "pending"]).order_by("-created_at"):
        key = (payment.order_id, payment.kind)
        if key in seen:
            Payment.objects.filter(pk=payment.pk).update(status="expired", failure_reason="Tentative en double")
        seen.add(key)

    entries = []
    for p in Payment.objects.filter(status__in=["succeeded", "partly_refunded", "refunded"]):
        if p.kind == "refund":
            entries.append(LedgerEntry(order_id=p.order_id, kind="refund", amount_xof=-p.amount_xof, payment_id=p.pk))
        elif p.pk in converted:
            entries.append(LedgerEntry(order_id=p.order_id, kind="collection", amount_xof=p.amount_xof, payment_id=p.pk))
        else:
            entries.append(
                LedgerEntry(order_id=p.order_id, kind="collection", step=p.kind, amount_xof=p.amount_xof, payment_id=p.pk)
            )
    for c in Credit.objects.filter(order__isnull=False):
        if c.step:  # avoir utilisé (négatif côté client) ou rendu (positif côté client)
            kind = "credit_use" if c.amount_xof < 0 else "credit_return"
            entries.append(LedgerEntry(order_id=c.order_id, kind=kind, step=c.step, amount_xof=-c.amount_xof))
        elif c.amount_xof > 0:  # paiement converti ou remboursement en avoir : l'argent quitte la commande
            entries.append(
                LedgerEntry(order_id=c.order_id, kind="to_credit", amount_xof=-c.amount_xof, payment_id=c.payment_id)
            )
    LedgerEntry.objects.bulk_create([e for e in entries if e.amount_xof])


class Migration(migrations.Migration):
    dependencies = [("payments", "0003_registre_comptable_et_controles")]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="payment",
            constraint=models.CheckConstraint(condition=models.Q(("amount_xof__gt", 0)), name="paiement_montant_positif"),
        ),
        migrations.AddConstraint(
            model_name="payment",
            constraint=models.UniqueConstraint(
                condition=models.Q(("credited", False), ("status", "succeeded"), models.Q(("kind", "refund"), _negated=True)),
                fields=("order", "kind"),
                name="un_paiement_reussi_par_etape",
            ),
        ),
        migrations.AddConstraint(
            model_name="payment",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status__in", ["initiated", "pending"])),
                fields=("order", "kind"),
                name="une_tentative_active_par_etape",
            ),
        ),
        migrations.RunSQL(IMMUTABLE_SQL, REVERSE_SQL),
    ]
