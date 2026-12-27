from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.backoffice.models import ExchangeRate, FreightMode, PricingSettings
from apps.catalogue.models import Product, ProductImage, ProductVariant
from apps.catalogue.services import TransitionError, change_status, validate_pending_price
from apps.journal.models import AuditLog

S = Product.Status


def _add_photo(product):
    ProductImage.objects.create(product=product, image=SimpleUploadedFile("a.jpg", b"x"))


@pytest.mark.django_db
def test_full_flow_from_proposal_to_publication(pricing_params, product, agent):
    _add_photo(product)
    change_status(product, S.IN_REVIEW, by=agent)
    change_status(product, S.PRICED, by=agent)
    assert product.price_xof == 16_600  # calcul poste par poste (cahier v2, § 5 ; voir test_pricing)
    change_status(product, S.PUBLISHED, by=agent)

    product.refresh_from_db()
    assert product.status == S.PUBLISHED
    assert product.reviewed_by == agent
    assert product.slug == "coque-de-telephone"
    assert product.reference.startswith("IF-") and str(product.pk) not in product.slug
    assert product.published_at is not None
    assert [log.to_status for log in product.status_logs.order_by("pk")] == [
        S.IN_REVIEW,
        S.PRICED,
        S.PUBLISHED,
    ]


@pytest.mark.django_db
def test_cannot_skip_review(pricing_params, product):
    with pytest.raises(TransitionError):
        change_status(product, S.PUBLISHED)


@pytest.mark.django_db
def test_publication_requires_a_photo(pricing_params, product):
    change_status(product, S.IN_REVIEW)
    change_status(product, S.PRICED)
    with pytest.raises(TransitionError, match="photo"):
        change_status(product, S.PUBLISHED)


@pytest.mark.django_db
def test_pricing_requires_a_category(pricing_params, product):
    product.category = None
    product.save()
    change_status(product, S.IN_REVIEW)
    with pytest.raises(TransitionError, match="catégorie"):
        change_status(product, S.PRICED)


@pytest.mark.django_db
def test_pricing_without_settings_is_refused(product):
    change_status(product, S.IN_REVIEW)
    with pytest.raises(TransitionError, match="back-office"):
        change_status(product, S.PRICED)
    product.refresh_from_db()
    assert product.status == S.IN_REVIEW


@pytest.mark.django_db
def test_variant_with_own_price_is_priced_separately(pricing_params, product):
    own = ProductVariant.objects.create(product=product, label_original="Gold", price_cny=Decimal("120"))
    same = ProductVariant.objects.create(product=product, label_original="Black")
    change_status(product, S.IN_REVIEW)
    change_status(product, S.PRICED)
    own.refresh_from_db()
    same.refresh_from_db()
    assert own.effective_price_xof > product.price_xof
    assert same.effective_price_xof == product.price_xof


@pytest.mark.django_db
def test_new_exchange_rate_reprices_and_flags_big_changes(
    pricing_params, product, agent, django_capture_on_commit_callbacks
):
    """RG-PRX-02 (cahier v2) : au-delà du seuil, le nouveau prix n'est plus appliqué d'office ;
    il attend la validation de l'entreprise (en v1, il était appliqué puis signalé)."""
    _add_photo(product)
    for status in (S.IN_REVIEW, S.PRICED, S.PUBLISHED):
        change_status(product, status)
    old_price = product.price_xof

    with django_capture_on_commit_callbacks(execute=True):
        ExchangeRate.objects.create(cny_to_xof=Decimal("100"))  # +17,6 % sur T

    product.refresh_from_db()
    assert product.price_xof == old_price and product.price_alert is True
    assert product.pending_pricing["price_xof"] > old_price
    validate_pending_price(product, agent)
    product.refresh_from_db()
    assert product.price_xof > old_price and not product.pending_pricing and product.price_alert is False


@pytest.mark.django_db
def test_small_rate_change_does_not_flag(pricing_params, product, django_capture_on_commit_callbacks):
    change_status(product, S.IN_REVIEW)
    change_status(product, S.PRICED)

    with django_capture_on_commit_callbacks(execute=True):
        ExchangeRate.objects.create(cny_to_xof=Decimal("86"))

    product.refresh_from_db()
    assert product.price_alert is False


@pytest.mark.django_db
def test_one_product_that_cannot_be_priced_does_not_block_the_others(
    pricing_params, product, supplier, category, django_capture_on_commit_callbacks
):
    """Passage au maritime : un produit sans dimensions garde son prix et est signalé."""
    others = [
        Product.objects.create(
            supplier=supplier, name_original="Sans dimensions", price_cny=10, weight_kg=1, category=category
        )
        for _ in range(2)
    ]
    for item in (product, *others):
        change_status(item, S.IN_REVIEW)
        change_status(item, S.PRICED)
    old_price, blocked_price = product.price_xof, others[0].price_xof
    current = PricingSettings.current()
    current.pk, current.default_freight_mode = None, FreightMode.SEA
    with django_capture_on_commit_callbacks(execute=True):
        current.save(force_insert=True)
    product.refresh_from_db()
    # Variation au-delà du seuil : nouveau prix calculé, en attente de validation (RG-PRX-02).
    assert product.pending_pricing["price_xof"] != old_price and product.price_xof == old_price
    for item in others:
        item.refresh_from_db()
        assert item.price_xof == blocked_price and item.price_alert is True


@pytest.mark.django_db
def test_journal_keeps_the_previous_price(pricing_params, product):
    change_status(product, S.IN_REVIEW)
    change_status(product, S.PRICED)
    first = product.price_xof
    change_status(product, S.IN_REVIEW)
    product.price_cny = Decimal("150")
    change_status(product, S.PRICED)
    assert AuditLog.objects.filter(changes__price_xof=[first, product.price_xof]).exists()


def test_product_without_hs_code_is_priced_but_cannot_be_published(pricing_params, product):
    """RG-PRX-05 : sans code SH, droits estimés ; le prix n'est pas définitif, la fiche ne se publie pas."""
    _add_photo(product)
    Product.objects.filter(pk=product.pk).update(hs_code="")
    product.refresh_from_db()
    change_status(product, S.IN_REVIEW)
    change_status(product, S.PRICED)
    product.refresh_from_db()
    assert product.price_xof and product.pricing_breakdown["customs_source"] != "hs_code"
    with pytest.raises(TransitionError, match="code SH"):
        change_status(product, S.PUBLISHED)


def test_pending_price_blocks_publication(pricing_params, product):
    """RG-PRX-05 : un nouveau prix en attente de validation empêche la publication."""
    _add_photo(product)
    change_status(product, S.IN_REVIEW)
    change_status(product, S.PRICED)
    Product.objects.filter(pk=product.pk).update(pending_pricing={"price_xof": 1})
    product.refresh_from_db()
    with pytest.raises(TransitionError, match="validation du nouveau prix"):
        change_status(product, S.PUBLISHED)


def test_pending_price_screen_validates_or_keeps(
    client, pricing_params, product, django_capture_on_commit_callbacks
):
    """RG-PRX-02 à l'écran : seul le domaine « prix » en écriture décide ; garder écarte le nouveau calcul."""
    from apps.comptes.groupes import CATALOGUE, COMMERCIAL
    from apps.comptes.tests.outils import entreprise, login_team

    _add_photo(product)
    for status in (S.IN_REVIEW, S.PRICED, S.PUBLISHED):
        change_status(product, status)
    old_price = product.price_xof
    with django_capture_on_commit_callbacks(execute=True):
        ExchangeRate.objects.create(cny_to_xof=Decimal("100"))
    url = f"/entreprise/fiches/{product.pk}/nouveau-prix/"
    login_team(client, entreprise("+22670000801", CATALOGUE))  # « prix » en lecture
    assert client.post(url, {"action": "valider"}).status_code == 403
    client.logout()
    login_team(client, entreprise("+22670000802", COMMERCIAL))
    page = client.get(f"/entreprise/fiches/{product.pk}/").content.decode()
    assert "Détail du calcul" in page and "Valider" in page
    client.post(url, {"action": "garder", "note": "Prix concurrent"})
    product.refresh_from_db()
    assert product.price_xof == old_price and not product.pending_pricing
