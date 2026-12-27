"""Lot 3 : devis et prix figés (cahier v2, § 4 et § 5).

RG-DEV-01 commande directe si confirmé récemment ; RG-DEV-02 sinon devis ; RG-DEV-03 devis
valable 24 h, prix figés ; RG-DEV-04 expiré au-delà ; RG-DEV-05 choix pour un panier mixte ;
RG-DEV-06 durées paramétrables ; RG-PRX-03 un nouveau taux ne change aucun prix figé ;
RG-PRX-06 détail du calcul copié dans la ligne de commande.
"""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.backoffice.models import ExchangeRate, PricingSettings
from apps.catalogue.models import Product, ProductVariant
from apps.catalogue.services import reprice_products
from apps.commandes import devis, services
from apps.commandes.cart import CartLine
from apps.commandes.models import Order, Quotation
from apps.comptes.groupes import CATALOGUE, COMMANDES, LOGISTIQUE
from apps.comptes.tests.outils import client_verifie, entreprise, login_team

from .test_storefront import product  # noqa: F401  (fixture)

CHECKOUT = {"delivery_method": "pickup", "contact_name": "Awa", "contact_phone": "+22670000010"}


def _stale(item):
    """Plus confirmé depuis plus de 7 jours : à confirmer par le fournisseur."""
    Product.objects.filter(pk=item.pk).update(confirmed_at=timezone.now() - timedelta(days=8))
    item.refresh_from_db()
    return item


def _second_product(item):
    """Deuxième fiche publiée, confirmée à l'instant, au même prix."""
    other = Product.objects.get(pk=item.pk)
    other.pk = None
    other.reference = ""
    other.slug = ""
    other.legacy_slug = ""
    other.name = "Chargeur"
    other.save()
    return Product.objects.get(pk=other.pk)


def _client(client, phone="+22670000077"):
    user = client_verifie(phone)
    client.force_login(user)
    return user


def _requested(client, item, qty=2):
    user = _client(client)
    client.post("/panier/ajouter/", {"product": item.reference, "quantity": qty})
    client.post("/commande/", {**CHECKOUT, "action": "devis"})
    return user, Quotation.objects.get(client=user)


def _team():
    return entreprise("+22670000555", COMMANDES, email="equipe@exemple.test")


# --- RG-DEV-01 / 02 / 05 : passage en caisse -------------------------------------------------


def test_recently_confirmed_product_is_ordered_and_paid_directly(client, product):  # noqa: F811
    """RG-DEV-01."""
    _client(client)
    client.post("/panier/ajouter/", {"product": product.reference, "quantity": 2})
    page = client.get("/commande/").content.decode()
    assert "Confirmer la commande" in page and "Demander un devis" not in page
    client.post("/commande/", CHECKOUT)
    assert Order.objects.count() == 1 and not Quotation.objects.exists()


def test_product_page_offers_a_quote_when_not_recently_confirmed(client, product):  # noqa: F811
    """RG-DEV-02 : « Commander » devient « Demander un devis »."""
    assert "Commander maintenant" in client.get(f"/p/{product.slug}/").content.decode()
    _stale(product)
    page = client.get(f"/p/{product.slug}/").content.decode()
    assert "Demander un devis" in page and "Commander maintenant</button>" not in page


def test_unconfirmed_line_cannot_be_ordered_directly(product):  # noqa: F811
    """RG-DEV-01 : le contrôle est dans le service, pas seulement à l'écran."""
    _stale(product)
    line = CartLine(key="", product=product, variant=None, quantity=2)
    with pytest.raises(services.OrderError, match="à confirmer"):
        services.create_order(client=client_verifie("+22670000078"), lines=[line], **CHECKOUT)
    assert not Order.objects.exists()


def test_quote_request_asks_the_team_and_empties_the_cart(
    client,
    product,  # noqa: F811
    mailoutbox,
    django_capture_on_commit_callbacks,
):
    """RG-DEV-02 / RG-DEV-05 : devis pour tout le panier ; l'équipe est prévenue."""
    _stale(product)
    _team()
    _client(client)
    client.post("/panier/ajouter/", {"product": product.reference, "quantity": 2})
    page = client.get("/commande/").content.decode()
    assert "Demander un devis pour tout le panier" in page and "Confirmer la commande" not in page
    with django_capture_on_commit_callbacks(execute=True):
        response = client.post("/commande/", {**CHECKOUT, "action": "devis"})
    quotation = Quotation.objects.get()
    assert response.url == f"/compte/devis/{quotation.number}/"
    assert quotation.status == Quotation.Status.REQUESTED and quotation.total_xof is None
    assert [(line.product_id, line.quantity) for line in quotation.lines.all()] == [(product.pk, 2)]
    assert not Order.objects.exists()
    assert client.session.get("cart") == {}
    assert any(quotation.number in mail.subject for mail in mailoutbox)


def test_unconfirmed_line_with_nothing_available_asks_for_a_quote(client, product):  # noqa: F811
    _stale(product)
    _client(client)
    client.post("/panier/ajouter/", {"product": product.reference, "quantity": 2})
    response = client.post("/commande/", {**CHECKOUT, "action": "disponibles"})
    assert "demandez un devis" in response.content.decode()
    assert not Order.objects.exists()


def test_mixed_cart_can_pay_only_the_available_lines(client, product):  # noqa: F811
    """RG-DEV-05 : paiement immédiat des seuls articles disponibles ; les autres restent au panier."""
    other = _second_product(product)
    _stale(product)
    _client(client)
    client.post("/panier/ajouter/", {"product": product.reference, "quantity": 2})
    client.post("/panier/ajouter/", {"product": other.reference, "quantity": 3})
    page = client.get("/commande/").content.decode()
    assert "Payer seulement les articles disponibles" in page and "À confirmer par le fournisseur" in page
    client.post("/commande/", {**CHECKOUT, "action": "disponibles"})
    order = Order.objects.get()
    assert [(i.product_id, i.quantity) for i in order.items.all()] == [(other.pk, 3)]
    assert [line["product"] for line in client.session["cart"].values()] == [product.pk]


def test_out_of_stock_variant_is_never_available(product):  # noqa: F811
    variant = ProductVariant.objects.create(
        product=product, label="Noir", label_original="Black", confirmed_at=timezone.now()
    )
    assert devis.is_available_now(product, variant)
    variant.out_of_stock = True
    assert not devis.is_available_now(product, variant)


# --- RG-DEV-03 / 04 / 06 : envoi, validité, expiration --------------------------------------


def test_quote_cannot_be_sent_before_confirmation(client, product):  # noqa: F811
    _stale(product)
    _, quotation = _requested(client, product)
    with pytest.raises(devis.QuotationError, match="n'est pas confirmé"):
        devis.price_and_send(quotation, _team())
    quotation.refresh_from_db()
    assert quotation.status == Quotation.Status.REQUESTED


def test_sent_quote_freezes_prices_for_24_hours(client, product):  # noqa: F811
    """RG-DEV-03 : prix, taux et quantités figés ; valable 24 heures."""
    _stale(product)
    _, quotation = _requested(client, product, qty=2)
    Product.objects.filter(pk=product.pk).update(confirmed_at=timezone.now())  # le fournisseur confirme
    now = timezone.now()
    devis.price_and_send(quotation, _team(), now=now)
    quotation.refresh_from_db()
    line = quotation.lines.get()
    assert quotation.status == Quotation.Status.SENT
    assert quotation.expires_at == now + timedelta(hours=24)
    assert line.unit_price_xof == product.price_xof and quotation.total_xof == 2 * product.price_xof
    assert line.pricing_detail["breakdown"] == product.pricing_breakdown
    assert quotation.pricing_snapshot["exchange_rate"]["cny_to_xof"] == "84.5000"


def test_validity_is_a_parameter(client, product):  # noqa: F811
    """RG-DEV-06 : la durée de 24 heures est un paramètre."""
    settings_ = PricingSettings.current()
    settings_.pk = None
    settings_.quote_validity_hours = 48
    settings_.save()
    _, quotation = _requested(client, product)
    now = timezone.now()
    devis.price_and_send(quotation, _team(), now=now)
    quotation.refresh_from_db()
    assert quotation.expires_at == now + timedelta(hours=48)


def test_quote_expires_after_24_hours(client, product):  # noqa: F811
    """RG-DEV-04 : passé 24 heures, le devis expire et ne peut plus être accepté."""
    user, quotation = _requested(client, product)
    sent = timezone.now() - timedelta(hours=24, seconds=1)
    devis.price_and_send(quotation, _team(), now=sent)
    with pytest.raises(devis.QuotationError, match="expiré"):
        devis.accept(quotation, user)
    assert not Order.objects.exists()
    assert devis.expire_quotations() == 1
    quotation.refresh_from_db()
    assert quotation.status == Quotation.Status.EXPIRED
    assert devis.expire_quotations() == 0  # une seule fois


def test_quote_is_still_valid_just_before_24_hours(client, product):  # noqa: F811
    user, quotation = _requested(client, product)
    devis.price_and_send(quotation, _team(), now=timezone.now() - timedelta(hours=23, minutes=59))
    assert devis.expire_quotations() == 0
    order = devis.accept(quotation, user)
    assert order.total_xof == Quotation.objects.get(pk=quotation.pk).total_xof


def test_client_accepts_from_the_quote_page(client, product):  # noqa: F811
    """RG-DEV-04 : accepter crée la commande à payer, aux prix du devis."""
    _, quotation = _requested(client, product)
    devis.price_and_send(quotation, _team())
    page = client.get(f"/compte/devis/{quotation.number}/").content.decode()
    assert "Accepter et payer" in page
    response = client.post(f"/compte/devis/{quotation.number}/", {"action": "accepter"})
    order = Order.objects.get()
    assert response.url == f"/compte/commandes/{order.number}/"
    assert order.status == Order.Status.PENDING_PAYMENT
    quotation.refresh_from_db()
    assert quotation.status == Quotation.Status.ACCEPTED and quotation.order == order
    with pytest.raises(devis.QuotationError):
        devis.accept(quotation, order.client)  # une seule commande par devis


# --- RG-PRX-03 / RG-PRX-06 : prix figés -------------------------------------------------------


def test_new_exchange_rate_changes_no_frozen_price(client, product):  # noqa: F811
    """RG-PRX-03 : un nouveau taux recalcule le catalogue, pas les devis ni les commandes."""
    user, quotation = _requested(client, product)
    devis.price_and_send(quotation, _team())
    client.post("/panier/ajouter/", {"product": product.reference, "quantity": 2})
    client.post("/commande/", CHECKOUT)
    order = Order.objects.get()
    frozen_unit = order.items.get().unit_price_xof
    quote_total = Quotation.objects.get(pk=quotation.pk).total_xof

    ExchangeRate.objects.create(cny_to_xof=Decimal("86"))  # +1,8 % : sous le seuil, appliqué
    reprice_products()
    product.refresh_from_db()
    assert product.price_xof != frozen_unit  # le catalogue a bougé

    order.refresh_from_db()
    assert order.items.get().unit_price_xof == frozen_unit
    accepted = devis.accept(quotation, user)
    assert accepted.total_xof == quote_total
    assert accepted.items.get().unit_price_xof == frozen_unit


def test_order_line_keeps_the_detail_of_its_calculation(client, product):  # noqa: F811
    """RG-PRX-06 : prix d'achat, taux, paramètres et résultat dans la ligne de commande."""
    _client(client)
    client.post("/panier/ajouter/", {"product": product.reference, "quantity": 2})
    client.post("/commande/", CHECKOUT)
    detail = Order.objects.get().items.get().pricing_detail
    assert detail["price_cny"] == "28.00" and detail["unit_price_xof"] == product.price_xof
    assert detail["breakdown"]["T"] == "84.5000"
    assert detail["breakdown"]["price_xof"] == product.price_xof


# --- Droits : chaque refus est vérifié côté serveur ------------------------------------------


def test_client_cannot_see_or_accept_someone_elses_quote(client, product):  # noqa: F811
    _, quotation = _requested(client, product)
    devis.price_and_send(quotation, _team())
    _client(client, "+22670000088")
    assert client.get(f"/compte/devis/{quotation.number}/").status_code == 404
    assert client.post(f"/compte/devis/{quotation.number}/", {"action": "accepter"}).status_code == 404
    assert not Order.objects.exists()


def test_quote_pages_require_login(client, product):  # noqa: F811
    assert client.get("/compte/devis/").status_code == 302


def test_company_quote_screens_are_refused_without_rights(client, product):  # noqa: F811
    _, quotation = _requested(client, product)
    url = f"/entreprise/devis/{quotation.number}/"
    assert client.get("/entreprise/devis/").status_code == 404  # un client ne voit pas l'espace
    client.logout()
    login_team(client, entreprise("+22670000601", CATALOGUE))
    assert client.get("/entreprise/devis/").status_code == 403
    assert client.get(url).status_code == 403


def test_reader_cannot_send_a_quote(client, product):  # noqa: F811
    """« Logistique » lit les commandes et les devis, mais ne les envoie pas."""
    _, quotation = _requested(client, product)
    client.logout()
    login_team(client, entreprise("+22670000602", LOGISTIQUE))
    assert client.get(f"/entreprise/devis/{quotation.number}/").status_code == 200
    response = client.post(f"/entreprise/devis/{quotation.number}/action/", {"action": "envoyer"})
    assert response.status_code == 403
    quotation.refresh_from_db()
    assert quotation.status == Quotation.Status.REQUESTED


def test_team_sends_and_cancels_from_the_company_space(client, product):  # noqa: F811
    _, quotation = _requested(client, product)
    client.logout()
    login_team(client, _team())
    assert "Devis à envoyer" in client.get("/entreprise/").content.decode()
    assert quotation.number in client.get("/entreprise/devis/").content.decode()
    client.post(f"/entreprise/devis/{quotation.number}/action/", {"action": "envoyer"})
    quotation.refresh_from_db()
    assert quotation.status == Quotation.Status.SENT
    client.post(f"/entreprise/devis/{quotation.number}/action/", {"action": "annuler", "reason": ""})
    quotation.refresh_from_db()
    assert quotation.status == Quotation.Status.SENT  # motif obligatoire
    client.post(f"/entreprise/devis/{quotation.number}/action/", {"action": "annuler", "reason": "Rupture"})
    quotation.refresh_from_db()
    assert quotation.status == Quotation.Status.CANCELLED and quotation.cancel_reason == "Rupture"
