import ipaddress
import logging
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.commandes.models import Order
from apps.comptes.net import client_ip

from . import alerts, providers, services
from .models import Payment

logger = logging.getLogger(__name__)


def _absolute(path):
    """Adresse absolue donnée à l'agrégateur : toujours depuis SITE_URL, jamais depuis l'en-tête
    Host ni un paramètre (sinon un en-tête forgé détournerait notifications et retours)."""
    base = settings.SITE_URL.rstrip("/")
    if not base:
        raise ImproperlyConfigured("SITE_URL est requis pour les paiements (ex. https://importfaso.bf).")
    return f"{base}{path}"


def _urls_for(payment):
    return {
        "notify": _absolute(reverse("payments:notify", args=[payment.provider])),
        "return": _absolute(reverse("payments:status", args=[payment.reference])),
    }


IDEMPOTENCY_TTL = 3600


@login_required
@require_POST
def start(request, number):
    """Lance le paiement de l'étape en cours. Seuls la commande, l'opérateur et la clé du
    formulaire sont lus : un montant envoyé par le navigateur est ignoré."""
    order = get_object_or_404(Order, number=number, client=request.user)
    key = request.POST.get("cle", "")
    if not key or len(key) > 64:
        messages.error(
            request, "Formulaire expiré : vérifiez le montant puis cliquez à nouveau sur « Payer »."
        )
        return redirect("orders:detail", number=number)
    # Clé d'idempotence : un même formulaire envoyé deux fois ne lance qu'un paiement.
    cache_key = f"paiement-cle:{request.user.pk}:{key}"
    if not cache.add(cache_key, "", IDEMPOTENCY_TTL):
        active = order.payments.filter(status__in=Payment.ACTIVE).exclude(checkout_url="").first()
        if active:
            return redirect(active.checkout_url)
        messages.info(request, "Votre paiement est déjà en préparation.")
        return redirect("orders:detail", number=number)

    try:
        payment, url = services.start_payment(
            order, operator=request.POST.get("operator", ""), by=request.user, urls_for=_urls_for
        )
    except services.PaymentError as exc:
        cache.delete(cache_key)  # le client peut corriger et réessayer avec le même formulaire
        messages.error(request, str(exc))
        return redirect("orders:detail", number=number)
    if payment is None:
        messages.success(request, "Payé avec votre avoir. Merci !")
        return redirect("orders:detail", number=number)
    return redirect(url)


POLL_MINUTES = 10  # au-delà, la page ne se rafraîchit plus seule (bouton « Vérifier »)
CHECK_EVERY_SECONDS = 15  # vérification à la demande auprès de l'agrégateur, au plus


def _status_context(payment):
    age = timezone.now() - payment.created_at
    return {
        "payment": payment,
        "order": payment.order,
        "poll": not payment.is_final and age < timedelta(minutes=POLL_MINUTES),
    }


@csrf_exempt  # l'agrégateur peut revenir ici en POST ; la page ne fait que lire
def status(request, reference):
    """Page de retour « paiement en cours ». Lit le statut en base et n'écrit rien : les
    paramètres ajoutés par l'agrégateur (?status=success…) sont ignorés."""
    if request.method == "POST":
        # Retour en POST depuis le site de l'agrégateur : le cookie de session (SameSite=Lax)
        # n'est pas envoyé. On repasse en GET, qui, lui, le porte.
        return redirect(request.path, permanent=False)
    if not request.user.is_authenticated:
        return redirect(f"{reverse('accounts:login')}?next={request.path}")
    payment = get_object_or_404(
        Payment.objects.select_related("order"), reference=reference, order__client=request.user
    )
    template = "paiements/_statut.html" if request.htmx else "paiements/statut.html"
    return render(request, template, _status_context(payment))


@login_required
@require_POST
def check_now(request, reference):
    """« Vérifier maintenant » : même service que la notification, fréquence limitée."""
    payment = get_object_or_404(
        Payment.objects.select_related("order"), reference=reference, order__client=request.user
    )
    if not payment.is_final and cache.add(f"paiement-verif:{payment.pk}", 1, CHECK_EVERY_SECONDS):
        try:
            payment = services.confirm_payment(reference, source="vérification par le client")
        except providers.ProviderError:
            messages.warning(request, "Le service de paiement ne répond pas. Réessayez dans un instant.")
    if request.htmx:
        return render(request, "paiements/_statut.html", _status_context(payment))
    return redirect("payments:status", reference=reference)


# --- Notification de l'agrégateur -------------------------------------------------------

security_log = logging.getLogger("apps.paiements.securite")
MAX_NOTIFICATION_BYTES = 16 * 1024


def _rejected():
    """Même réponse quel que soit le motif : un tiers n'apprend rien (le détail est journalisé)."""
    return HttpResponse("Refusé", status=400, content_type="text/plain")


def _count(key, window):
    cache.add(key, 0, window)
    try:
        return cache.incr(key)
    except ValueError:  # expiré entre-temps
        cache.set(key, 1, window)
        return 1


def _ip_allowed(ip: str) -> bool:
    allowed = settings.PAYMENT_NOTIFY_IPS
    if not allowed:
        return True
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(address in ipaddress.ip_network(net, strict=False) for net in allowed)


def _reject(provider, ip, reason, *, signature=False):
    security_log.warning("Notification de paiement refusée (%s, %s) : %s", provider, ip, reason)
    if signature:
        # Pic de signatures invalides : quelqu'un tente de forger des notifications.
        hits = _count("paiement-signatures-invalides", 600)
        if hits >= settings.PAYMENT_BAD_SIGNATURE_ALERT:
            alerts.raise_alert(
                alerts.Kind.BAD_SIGNATURE,
                f"{hits} notifications à signature invalide en 10 minutes (dernière : {ip}).",
                dedupe=True,
            )
    return _rejected()


@csrf_exempt  # appel de serveur à serveur ; exempté de CSRF et de rien d'autre
def notify(request, provider):
    """Notification de l'agrégateur. Elle ne fait que désigner un paiement : c'est
    l'interrogation de l'API de l'agrégateur (confirm_payment) qui fait foi."""
    if request.method == "GET":
        return HttpResponse("OK")  # test de disponibilité de l'adresse
    if request.method != "POST":
        return HttpResponse(status=405)
    ip = client_ip(request)
    if _count(f"paiement-notif-ip:{ip}", 60) > settings.PAYMENT_NOTIFY_RATE_PER_MINUTE:
        security_log.warning("Notifications de paiement trop nombreuses depuis %s.", ip)
        return HttpResponse("Trop de requêtes", status=429, content_type="text/plain")
    if not _ip_allowed(ip):
        return _reject(provider, ip, "adresse IP non autorisée")
    try:
        length = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = MAX_NOTIFICATION_BYTES + 1
    if length > MAX_NOTIFICATION_BYTES or len(request.body) > MAX_NOTIFICATION_BYTES:
        return _reject(provider, ip, "corps trop volumineux")
    try:
        gateway = providers.get_provider(provider)
    except ImproperlyConfigured:
        return _reject(provider, ip, "agrégateur inconnu ou désactivé")
    try:
        reference = gateway.notification_reference(request)
    except providers.NotificationRejected as exc:
        return _reject(provider, ip, str(exc), signature=True)
    if not Payment.objects.filter(reference=reference, provider=provider).exists():
        return _reject(provider, ip, "paiement inconnu")
    try:
        services.confirm_payment(reference, source=f"notification {provider}")
    except providers.ProviderError:
        # L'agrégateur renverra sa notification ; la réconciliation prendra le relais sinon.
        alerts.raise_alert(
            alerts.Kind.PROVIDER_DOWN,
            f"Vérification de {reference} impossible : agrégateur injoignable.",
            dedupe=True,
        )
        return HttpResponse("Réessayer", status=503, content_type="text/plain")
    return HttpResponse("OK")


@login_required
def simulated(request, reference):
    """Page de l'agrégateur factice (développement)."""
    if not (settings.DEBUG or getattr(settings, "PAYMENT_ALLOW_SIMULATED", False)):
        raise Http404
    payment = get_object_or_404(
        Payment, reference=reference, provider="simulated", order__client=request.user
    )
    if request.method == "POST" and not payment.is_final:
        outcome = providers.ACCEPTED if request.POST.get("decision") == "accept" else providers.REFUSED
        providers.SimulatedProvider.set_outcome(payment, outcome)
        services.confirm_payment(reference, source="notification simulated")
        return redirect("payments:status", reference=reference)
    return render(request, "paiements/simulation.html", {"payment": payment})
