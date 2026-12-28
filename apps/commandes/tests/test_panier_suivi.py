"""Page panier mise à jour par htmx, frise de suivi des 8 étapes, code SMS en 6 cases."""

from datetime import timedelta

from django.utils import timezone
from django.utils.formats import date_format

from apps.commandes import services
from apps.commandes.models import Order
from apps.comptes.tests.outils import client_verifie
from apps.comptes.views import SESSION_PHONE

from .test_storefront import product  # noqa: F401  (fixture)

HTMX = {"HTTP_HX_REQUEST": "true"}
S = Order.Status


def _cart_key(client, item, quantity):
    client.post("/panier/ajouter/", {"product": item.reference, "quantity": quantity})
    return next(iter(client.session["cart"]))


def test_cart_page_buttons_add_or_remove_one_piece(client, product):  # noqa: F811
    key = _cart_key(client, product, 3)
    client.post(f"/panier/{key}/", {"quantity": 3, "delta": "1"})
    assert client.session["cart"][key]["qty"] == 4
    client.post(f"/panier/{key}/", {"quantity": 4, "delta": "-1"})
    assert client.session["cart"][key]["qty"] == 3
    client.post(f"/panier/{key}/", {"quantity": 3, "delta": "99"})  # valeur inattendue : ignorée
    assert client.session["cart"][key]["qty"] == 3


def test_cart_page_updates_in_place_with_htmx(client, product):  # noqa: F811
    key = _cart_key(client, product, 3)
    response = client.post(f"/panier/{key}/", {"quantity": 5, "from": "panier"}, **HTMX)
    html = response.content.decode()
    ctx = response.context
    assert "<html" not in html and 'id="panier"' in html
    assert 'hx-swap-oob="outerHTML:.cart-badge"' in html and ">5<" in html
    assert 'hx-swap-oob="innerHTML:#annonce"' in html and "Panier mis à jour" in html
    assert ctx["subtotal"] == sum(line.line_total_xof for line in ctx["lines"])


def test_cart_page_still_redirects_without_javascript(client, product):  # noqa: F811
    key = _cart_key(client, product, 3)
    response = client.post(f"/panier/{key}/", {"quantity": 2, "delta": "1"})
    assert response.status_code == 302 and response["Location"] == "/panier/"


def _order(client, item):
    user = client_verifie("+22670000099")
    client.force_login(user)
    client.post("/panier/ajouter/", {"product": item.reference, "quantity": 2})
    client.post(
        "/commande/", {"delivery_method": "pickup", "contact_name": "A", "contact_phone": "70 00 00 11"}
    )
    return Order.objects.get(client=user)


def test_timeline_marks_the_current_step_and_explains_it(client, product):  # noqa: F811
    order = _order(client, product)
    html = client.get(f"/compte/commandes/{order.number}/").content.decode()
    assert html.count('<li class="step') == 5  # E3 : frise simplifiée
    assert html.count('aria-current="step"') == 1
    assert (
        "Étape 1 sur 5" in html and "Payez votre commande en une fois pour lancer l’achat en Chine." in html
    )
    assert "--progress: 0.000" in html


def test_timeline_shows_dates_and_the_expected_arrival(client, product):  # noqa: F811
    order = _order(client, product)
    Order.objects.filter(pk=order.pk).update(estimated_days_max=20)
    order.refresh_from_db()
    services.change_status(order, S.PAID)
    html = client.get(f"/compte/commandes/{order.number}/").content.decode()
    expected = timezone.localdate() + timedelta(days=20)
    assert "Étape 2 sur 5" in html and "<time datetime=" in html
    assert f"prévue vers le {date_format(expected, 'j F')}" in html
    assert "--progress: 0.250" in html  # 1 étape franchie sur 4


def test_processing_is_the_third_step_of_the_simplified_timeline(client, product):  # noqa: F811
    """E3 : frise en cinq étapes ; le détail de l'achat et du transport est donné par colis."""
    order = _order(client, product)
    for status in (S.PAID, S.PROCESSING):
        services.change_status(order, status)
    html = client.get(f"/compte/commandes/{order.number}/").content.decode()
    assert "Étape 3 sur 5" in html and "En traitement" in html
    assert "Le détail de chaque colis est ci-dessous." in html


def test_cancelled_order_has_no_timeline(client, product):  # noqa: F811
    order = _order(client, product)
    services.change_status(order, S.CANCELLED)
    html = client.get(f"/compte/commandes/{order.number}/").content.decode()
    assert 'class="timeline"' not in html and "Cette commande a été annulée." in html


def test_code_field_stays_a_single_input(client, db):
    session = client.session
    session[SESSION_PHONE] = "+22670000098"
    session.save()
    html = client.get("/connexion/code/").content.decode()
    # Un seul vrai champ (remplissage automatique du téléphone, collage) ; les 6 cases sont décoratives.
    assert html.count('name="code"') == 1 and 'autocomplete="one-time-code"' in html
    assert '<div class="otp-cells" aria-hidden="true">' + "<span></span>" * 6 in html
    assert "js/dist/compte.js" in html


def test_order_status_shows_an_icon_with_its_label(client, product):  # noqa: F811
    order = _order(client, product)
    for url in (f"/compte/commandes/{order.number}/", "/compte/commandes/"):
        html = client.get(url).content.decode()
        assert (
            '<span class="status pending_payment with-icon"><svg class="icon icon-sm" aria-hidden="true"'
            in html
        )
        assert "#ic-hourglass-half" in html and "En attente de paiement</span>" in html
