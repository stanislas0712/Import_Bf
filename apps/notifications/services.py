"""Envoi des SMS, e-mails et messages dans l'espace : file d'attente Celery, journal, textes du suivi.

Lot 8 : chaque e-mail adressé à un client ou à un fournisseur (devis, mission, rupture…) laisse
aussi un message dans son espace (Notification), sauf les e-mails du compte (vérification, mot de
passe), envoyés sans `user`. Chaque étape de la commande part par e-mail et dans l'espace ; le SMS reste
réservé aux étapes importantes (cahier v2, § 8).
"""

import re
from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils.translation import gettext

from apps.catalogue.formats import fcfa_sms
from apps.comptes.confidentialite import mask_phone

from .models import Notification, SmsLog

# SMS envoyé au client à chaque étape clé de sa commande (paiement unique, § 9 du cahier).
ORDER_MESSAGES = {
    "paid": "paiement de {total} reçu pour la commande {number}. Nous lançons l'achat en Chine.",
    "processing": "commande {number} : notre partenaire en Chine achète vos produits.",
    "delivered": "commande {number} livrée. Merci pour votre confiance !",
    "unavailable": "commande {number} : un produit n'est plus disponible en Chine. Nous vous appelons. {url}",
    "refunding": "commande {number} : remboursement en cours. Détails : {url}",
    "refunded": "commande {number} remboursée. Votre facture d'avoir est dans votre espace : {url}",
    "cancelled": "commande {number} annulée. Détails : {url}",
    "expired": "commande {number} expirée, faute de paiement dans le délai. Repassez-la depuis le catalogue.",
}
CANCELLED_AFTER_PAYMENT = "commande {number} annulée. Le montant payé vous est rendu. Détails : {url}"
# Commande dédouanée et prête : envoyé avec le code de remise (voir send_delivery_code).
READY = {
    "pickup": "commande {number} prête au retrait à l'agence de Ouagadougou.",
    "home": "commande {number} prête, nous vous la livrons bientôt.",
}
PAID_STATUSES = ("paid", "deposit_paid")
# Lot 8 : chaque étape part aussi par e-mail et dans l'espace du client (titre, texte).
ORDER_INBOX = {
    "paid": (
        "Paiement reçu",
        "Nous avons reçu {total} pour la commande {number}. Nous lançons l'achat en Chine.",
    ),
    "processing": ("Achat en cours", "Commande {number} : notre partenaire en Chine achète vos produits."),
    "delivered": (
        "Commande livrée",
        "Commande {number} remise. Un article pose problème ? Signalez-le depuis la commande, avec une "
        "photo. Vous pouvez aussi noter vos articles.",
    ),
    "unavailable": ("Produit indisponible", "Commande {number} : un produit n'est plus disponible en Chine."),
    "refunding": (
        "Remboursement en cours",
        "Commande {number} : le remboursement est en cours de validation.",
    ),
    "refunded": (
        "Commande remboursée",
        "Commande {number} remboursée. La facture d'avoir est dans votre espace.",
    ),
    "cancelled": ("Commande annulée", "Commande {number} annulée."),
    "expired": (
        "Commande expirée",
        "Commande {number} expirée, faute de paiement dans le délai. Repassez-la depuis le catalogue.",
    ),
}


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


def send_delivery_code(delivery, code: str) -> SmsLog:
    """Livraison prête + son code de remise. Toujours envoyé, même si le client a coupé les SMS.

    Une commande remise en plusieurs fois reçoit un code par livraison (RG-LIV-01).
    """
    order = delivery.order
    # Remise en plusieurs fois : le SMS dit de quelle livraison il s'agit.
    part = "" if order.deliveries.count() == 1 else f" en partie (livraison {delivery.number})"
    ready = order_message(order, "awaiting_delivery").rstrip(".")
    message = f"{ready}{part}. Code de remise : {code}, à donner contre vos articles."
    # E-mail et espace : jamais le code, qui ne part que par SMS (RG-LIV-01).
    where = "au retrait à l'agence" if order.delivery_method == "pickup" else "à la livraison"
    order_inbox(
        order,
        "Commande prête",
        f"Commande {order.number} prête{part}. Présentez le code de remise reçu par SMS {where}.",
    )
    return queue_sms(
        order.client.phone,
        message,
        kind=SmsLog.Kind.HANDOVER,
        user=order.client,
        order=order,
        sensitive=True,
    )


def order_inbox(order, title, text):
    """E-mail et message dans l'espace du client, sur une commande (sans SMS)."""
    client = order.client
    notify(client, title, text, url=reverse("orders:detail", args=[order.number]))


def order_status_changed(order, status):
    """SMS de suivi au titulaire du compte (numéro vérifié par code), s'il ne les a pas désactivés ;
    e-mail et message dans l'espace pour chaque étape (lot 8)."""
    if status in ORDER_INBOX:
        title, text = ORDER_INBOX[status]
        order_inbox(order, title, text.format(number=order.number, total=fcfa_sms(order.total_xof)))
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


def team_members(permission="orders.view_order") -> list:
    """Membres actifs de l'équipe qui ont ce droit (par défaut : voir les commandes)."""
    from apps.comptes.models import User

    team = User.objects.filter(is_active=True, is_staff=True).exclude(email="").order_by("pk")
    return [user for user in team if user.has_perm(permission)]


def team_recipients(permission="orders.view_order") -> list[str]:
    """Adresses des membres actifs de l'équipe qui ont ce droit."""
    return [user.email for user in team_members(permission)]


def email_user(address: str, subject: str, body: str, *, user=None):
    """E-mail à une personne, après validation de la transaction, par Celery avec reprises.

    `user` : laisse aussi le message dans son espace (lot 8). Les e-mails du compte (vérification,
    mot de passe oublié) n'en passent pas : ils n'ont rien à faire dans la boîte de l'espace."""
    from .tasks import deliver_team_email

    if address:
        transaction.on_commit(lambda: deliver_team_email.delay(subject, body, [address]))
    if user is not None:
        post(user, subject, body)


# --- Messages dans l'espace --------------------------------------------------------------------

_LINK = re.compile(r"(https?://\S+|(?<!\S)/[\w\-/.%?=&]+)")


def _internal_path(link: str) -> str:
    """Chemin interne d'un lien de l'e-mail ; rien pour une adresse d'un autre site."""
    parts = urlsplit(link)
    if parts.scheme:
        own = urlsplit(settings.SITE_URL or "")
        if not own.netloc or parts.netloc != own.netloc:
            return ""
    path = parts.path + (f"?{parts.query}" if parts.query else "")
    return path if path.startswith("/") and not path.startswith("//") else ""


def post(user, subject: str, body: str = "", url: str = "") -> Notification:
    """Message dans l'espace : titre sans le nom du site, texte sans salutation ni signature."""
    title = subject.replace(f" – {settings.SITE_NAME}", "").strip()
    lines = [line.strip() for line in body.splitlines()]
    links = [m.group(0) for line in lines for m in _LINK.finditer(line)]
    if not url and links:
        url = _internal_path(links[-1])
    kept = []
    for line in lines:
        bare = _LINK.sub("", line).strip()
        if bare != line and bare.endswith(":"):  # « Voir la proposition : <lien> »
            bare = ""
        # Salutation de l'e-mail : en français, ou dans la langue du destinataire (§ 10).
        if bare and not bare.startswith(("Bonjour", gettext("Bonjour"))) and bare != settings.SITE_NAME:
            kept.append(bare)
    return Notification.objects.create(
        user=user, title=title[:200], body="\n".join(kept)[:2000], url=_internal_path(url) if url else ""
    )


def notify(user, subject: str, body: str, *, url: str = ""):
    """Prévient une personne par e-mail et dans son espace (le SMS reste à `order_status_changed`)."""
    link = (settings.SITE_URL.rstrip("/") + url) if (url and settings.SITE_URL) else url
    text = f"Bonjour {user.get_short_name()},\n\n{body}" + (f"\n\n{link}" if link else "")
    if user.email:
        from .tasks import deliver_team_email

        address = user.email
        full = f"{subject} – {settings.SITE_NAME}"
        transaction.on_commit(
            lambda: deliver_team_email.delay(full, f"{text}\n\n{settings.SITE_NAME}", [address])
        )
    post(user, subject, body, url=url)


def unread(user) -> int:
    return Notification.objects.filter(user=user, read_at__isnull=True).count()


def email_team(subject: str, body: str, *, permission="orders.view_order"):
    """Envoie un e-mail à l'équipe après validation de la transaction (Celery, avec reprises).

    `permission` : seuls les membres qui ont ce droit le reçoivent."""
    from .tasks import deliver_team_email

    members = team_members(permission)
    recipients = [user.email for user in members]
    if recipients:
        transaction.on_commit(lambda: deliver_team_email.delay(subject, body, recipients))
    for user in members:  # lot 8 : le même message dans l'espace entreprise
        post(user, subject, body)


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
