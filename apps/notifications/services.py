"""Envoi des SMS : file d'attente Celery, journal, textes du suivi de commande."""

from django.conf import settings
from django.db import transaction
from django.urls import reverse

from apps.catalogue.formats import fcfa_sms
from apps.comptes.confidentialite import mask_phone

from .models import SmsLog

# SMS envoyé au client à chaque étape clé de sa commande (paiement unique, § 9 du cahier).
ORDER_MESSAGES = {
    "paid": "paiement de {total} reçu pour la commande {number}. Nous lançons l'achat en Chine.",
    "purchase_confirmed": "commande {number} achetée en Chine. Nous vous prévenons dès l'expédition.",
    "shipped": "commande {number} expédiée vers le Burkina.",
    "in_transit": "commande {number} en transit vers le Burkina.",
    "arrived": (
        "commande {number} arrivée au Burkina, en dédouanement. Nous vous prévenons quand elle est prête."
    ),
    "out_for_delivery": "commande {number} en cours de livraison. Code de remise à donner au livreur.",
    "delivered": "commande {number} livrée. Merci pour votre confiance !",
    "unavailable": "commande {number} : un produit n'est plus disponible en Chine. Nous vous appelons. {url}",
    "refunding": "commande {number} : remboursement en cours. Détails : {url}",
    "refunded": "commande {number} remboursée. Votre facture d'avoir est dans votre espace : {url}",
    "cancelled": "commande {number} annulée. Détails : {url}",
    "expired": "commande {number} expirée, faute de paiement dans le délai. Repassez-la depuis le catalogue.",
}
CANCELLED_AFTER_PAYMENT = "commande {number} annulée. Le montant payé vous est rendu. Détails : {url}"
# Commande dédouanée et prête : envoyé avec le code de remise (voir send_handover_code).
READY = {
    "pickup": "commande {number} prête au retrait à l'agence de Ouagadougou.",
    "home": "commande {number} prête, nous vous la livrons bientôt.",
}
PAID_STATUSES = ("paid", "deposit_paid")


def queue_sms(phone: str, message: str, *, kind, user=None, order=None, sensitive=False) -> SmsLog:
    """Enregistre le SMS puis le confie à Celery une fois la transaction validée.

    `sensitive` : le texte contient un code, il n'est pas conservé dans le journal.
    """
    from .tasks import deliver_sms

    log = SmsLog.objects.create(
        user=user,
        phone_masked=mask_phone(phone),
        kind=kind,
        content="[contenu masqué : code]" if sensitive else message[:480],
        order=order,
        gateway=settings.SMS_GATEWAY,
    )
    transaction.on_commit(lambda: deliver_sms.delay(log.pk, phone, message))
    return log


def order_message(order, status) -> str | None:
    if status == "awaiting_delivery":
        template = READY.get(order.delivery_method)
    else:
        template = ORDER_MESSAGES.get(status)
    if template is None:
        return None
    if status == "cancelled" and order.status_logs.filter(to_status__in=PAID_STATUSES).exists():
        template = CANCELLED_AFTER_PAYMENT
    url = (
        settings.SITE_URL.rstrip("/") + reverse("orders:detail", args=[order.number])
        if settings.SITE_URL
        else ""
    )
    text = template.format(
        number=order.number,
        total=fcfa_sms(order.total_xof),
        url=url or "votre espace client",
    )
    return f"{settings.SITE_NAME} : {text}"


def send_handover_code(order, code: str) -> SmsLog:
    """Commande arrivée + code de remise. Toujours envoyé, même si le client a coupé les SMS."""
    message = (
        f"{order_message(order, 'awaiting_delivery')} Code de remise : {code}, à donner contre votre colis."
    )
    return queue_sms(
        order.client.phone,
        message,
        kind=SmsLog.Kind.HANDOVER,
        user=order.client,
        order=order,
        sensitive=True,
    )


def order_status_changed(order, status):
    """SMS de suivi au titulaire du compte (numéro vérifié par code), s'il ne les a pas désactivés."""
    message = order_message(order, status)
    if message is None:
        return None
    client = order.client
    if not client.sms_notifications:
        return SmsLog.objects.create(
            user=client,
            phone_masked=mask_phone(client.phone),
            kind=SmsLog.Kind.ORDER,
            content=message,
            order=order,
            status=SmsLog.Status.SKIPPED,
        )
    return queue_sms(client.phone, message, kind=SmsLog.Kind.ORDER, user=client, order=order)


# --- E-mails à l'équipe de l'agence ----------------------------------------------------------


def team_recipients(permission="orders.view_order") -> list[str]:
    """Adresses des membres actifs de l'équipe qui ont ce droit (par défaut : voir les commandes)."""
    from apps.comptes.models import User

    team = User.objects.filter(is_active=True, is_staff=True).exclude(email="").order_by("pk")
    return [user.email for user in team if user.has_perm(permission)]


def email_user(address: str, subject: str, body: str):
    """E-mail à une personne (lien de vérification, mot de passe oublié…), après validation de
    la transaction, par Celery avec reprises."""
    from .tasks import deliver_team_email

    if address:
        transaction.on_commit(lambda: deliver_team_email.delay(subject, body, [address]))


def email_team(subject: str, body: str, *, permission="orders.view_order"):
    """Envoie un e-mail à l'équipe après validation de la transaction (Celery, avec reprises).

    `permission` : seuls les membres qui ont ce droit le reçoivent."""
    from .tasks import deliver_team_email

    recipients = team_recipients(permission)
    if recipients:
        transaction.on_commit(lambda: deliver_team_email.delay(subject, body, recipients))


def _admin_url(order) -> str:
    path = reverse("admin:orders_order_change", args=[order.pk])
    return settings.SITE_URL.rstrip("/") + path if settings.SITE_URL else path


def order_paid_to_team(order):
    """Nouvelle commande payée : l'agence la traite (vérification, mission d'achat)."""
    email_team(
        f"Commande {order.number} payée : {fcfa_sms(order.total_xof)}",
        f"La commande {order.number} vient d'être payée ({fcfa_sms(order.total_xof)}, paiement unique).\n"
        f"Client : {order.contact_name} · {mask_phone(order.client.phone)}\n"
        f"Remise : {order.get_delivery_method_display()}\n\n"
        f"À traiter : vérifier la commande et lancer l'achat en Chine.\n{_admin_url(order)}",
    )


def payment_alert_to_team(alert):
    """Anomalie de paiement (montant incohérent, agrégateur injoignable…) : à vérifier sans attendre."""
    order = alert.payment.order if alert.payment_id else None
    about = f" : commande {order.number}" if order else ""
    link = _admin_url(order) if order else ""
    email_team(
        f"Anomalie de paiement{about}",
        f"{alert.get_kind_display()}{about}.\n{alert.message}\n\n"
        f"Voir le tableau de bord de l'agence. {link}".strip(),
    )
