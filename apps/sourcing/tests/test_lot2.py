"""Lot 2 du cahier des charges v2 : propositions, fiches, variantes, disponibilité, historique des prix.

Critère d'acceptation : une proposition devient une fiche sans ressaisie ; le fournisseur ne
voit ni client, ni prix de vente, ni marge (RG-ACC-02).
"""

# ruff: noqa: F811  (fixture « pricing_params » reprise du catalogue)

import importlib
import io
from decimal import Decimal

import pytest
from django.apps import apps as django_apps
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from openpyxl import Workbook
from PIL import Image

from apps.backoffice.models import PricingSettings
from apps.catalogue import disponibilite
from apps.catalogue.models import Category, PriceHistory, PriceHistoryLocked, Product, ProductVariant
from apps.catalogue.services import TransitionError, change_status, reprice_products
from apps.catalogue.tests.conftest import HS_TEST, pricing_params  # noqa: F401  (fixture)
from apps.comptes.groupes import CATALOGUE, COMMANDES, COMMERCIAL, COMPTABLE, LOGISTIQUE
from apps.comptes.models import User
from apps.comptes.tests.outils import entreprise, login_team
from apps.sourcing import services
from apps.sourcing.models import AvailabilityConfirmation, ProductProposal, ProposalPhoto, ProposalVariant

P = ProductProposal.Status
S = Product.Status
PR = AvailabilityConfirmation.PriceReview


@pytest.fixture(autouse=True)
def _media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


@pytest.fixture
def on_commit(django_capture_on_commit_callbacks):
    return lambda: django_capture_on_commit_callbacks(execute=True)


def _png(name="photo.png"):
    buffer = io.BytesIO()
    Image.new("RGB", (900, 900), (200, 120, 40)).save(buffer, "PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


@pytest.fixture
def supplier(db):
    return User.objects.create_user(
        phone="+8613800200001", role=User.Role.SUPPLIER, email="li@fournisseur.test", first_name="Li"
    )


@pytest.fixture
def other_supplier(db):
    return User.objects.create_user(
        phone="+8613800200002", role=User.Role.SUPPLIER, email="wang@fournisseur.test"
    )


@pytest.fixture
def catalogue(db):
    return entreprise("+22670200001", CATALOGUE, email="catalogue@agence.test")


@pytest.fixture
def commercial(db):
    return entreprise("+22670200002", COMMERCIAL, email="commercial@agence.test")


@pytest.fixture
def category(pricing_params):  # noqa: F811
    return Category.objects.create(name="Accessoires", slug="accessoires")


PROPOSAL_FORM = {
    "name": "Écouteurs Bluetooth 5.3",
    "description": "Boîtier de charge, 24 h d'autonomie",
    "price_cny": "28.00",
    "weight_kg": "0.120",
    "length_cm": "9",
    "width_cm": "7",
    "height_cm": "4",
    "min_order_qty": "2",
    "stock": "300",
    "v-TOTAL_FORMS": "2",
    "v-INITIAL_FORMS": "0",
    "v-MIN_NUM_FORMS": "0",
    "v-MAX_NUM_FORMS": "30",
    "v-0-label": "Blanc",
    "v-0-price_cny": "",
    "v-0-weight_kg": "",
    "v-0-stock": "100",
    "v-1-label": "Noir",
    "v-1-price_cny": "30.00",
    "v-1-weight_kg": "0.130",
    "v-1-stock": "200",
}


def _propose(client, supplier, **overrides):
    client.force_login(supplier)
    response = client.post(
        "/fournisseur/propositions/nouvelle/", {**PROPOSAL_FORM, **overrides, "photos": [_png()]}
    )
    assert response.status_code == 302, response.content.decode()[:2000]
    return ProductProposal.objects.latest("pk")


def _proposal(supplier, **extra):
    proposal = ProductProposal.objects.create(
        supplier=supplier,
        name=extra.pop("name", "Coque"),
        price_cny=Decimal("10"),
        weight_kg=Decimal("0.2"),
        length_cm=10,
        width_cm=8,
        height_cm=2,
        stock=50,
        **extra,
    )
    ProposalPhoto.objects.create(proposal=proposal, image=_png())
    return proposal


def _published(supplier, category, *, variants=(), price_cny="100"):
    product = Product.objects.create(
        supplier=supplier,
        name_original="Phone case",
        name="Coque",
        price_cny=Decimal(price_cny),
        weight_kg=Decimal("0.5"),
        length_cm=20,
        width_cm=15,
        height_cm=10,
        stock=50,
        category=category,
        hs_code=HS_TEST,
    )
    for label in variants:
        ProductVariant.objects.create(product=product, label_original=label, label=label, stock=10)
    change_status(product, S.IN_REVIEW)
    change_status(product, S.PRICED)
    change_status(product, S.PUBLISHED, require_photo=False)
    return product


# --- Critère d'acceptation -----------------------------------------------------------------------


@pytest.mark.django_db
def test_a_proposal_becomes_a_product_without_retyping(client, supplier, catalogue, on_commit):
    with on_commit():
        proposal = _propose(client, supplier)
    assert proposal.status == P.PROPOSED and proposal.variants.count() == 2 and proposal.photos.count() == 1
    assert mail.outbox[0].to == ["catalogue@agence.test"]  # l'équipe est prévenue

    login_team(client, catalogue)
    with on_commit():
        response = client.post(f"/entreprise/propositions/{proposal.pk}/", {"action": "accepter"})
    proposal.refresh_from_db()
    product = proposal.product
    assert response.url == f"/entreprise/fiches/{product.pk}/"
    assert proposal.status == P.ACCEPTED
    assert product.status == S.IN_REVIEW and product.supplier == supplier
    assert (product.name_original, product.name) == ("Écouteurs Bluetooth 5.3", "Écouteurs Bluetooth 5.3")
    assert product.description == "Boîtier de charge, 24 h d'autonomie"
    assert (product.price_cny, product.weight_kg, product.min_order_qty, product.stock) == (
        Decimal("28.00"),
        Decimal("0.120"),
        2,
        300,
    )
    assert (product.length_cm, product.width_cm, product.height_cm) == (9, 7, 4)
    assert product.images.count() == 1 and product.confirmed_at is not None
    white, black = product.variants.order_by("pk")
    assert (white.label_original, white.price_cny, white.stock) == ("Blanc", None, 100)
    assert (black.label, black.price_cny, black.weight_kg, black.stock) == (
        "Noir",
        Decimal("30.00"),
        Decimal("0.130"),
        200,
    )
    # RG-CAT-04 : le prix d'achat d'origine est inscrit, avec le fournisseur pour auteur.
    assert set(product.price_history.values_list("variant", "price_cny", "source", "changed_by")) == {
        (None, Decimal("28.00"), "proposal", supplier.pk),
        (black.pk, Decimal("30.00"), "proposal", supplier.pk),
    }
    # E-mail rédigé dans la langue du fournisseur : anglais (cahier v2, § 10).
    assert "Proposal accepted" in mail.outbox[-1].subject and mail.outbox[-1].to == [supplier.email]


@pytest.mark.django_db
def test_supplier_never_sees_clients_sale_prices_or_margins(client, supplier, category, pricing_params):  # noqa: F811
    proposal = _proposal(supplier)
    product = services.accept_proposal(proposal, entreprise("+22670200010", CATALOGUE))
    product.category, product.hs_code = category, HS_TEST
    product.save()
    change_status(product, S.PRICED)
    change_status(product, S.PUBLISHED)
    product.refresh_from_db()
    assert product.price_xof

    client.force_login(supplier)
    pages = [
        "/fournisseur/",
        "/fournisseur/propositions/",
        f"/fournisseur/propositions/{proposal.pk}/",
        "/fournisseur/confirmations/",
    ]
    for url in pages:
        html = client.get(url).content.decode()
        assert "FCFA" not in html, url
        assert (
            f"{product.price_xof:,}".replace(",", " ") not in html and str(product.price_xof) not in html
        ), url
        assert "marge" not in html.lower() and "client" not in html.lower(), url
    # Espace fournisseur en anglais (cahier v2, § 10).
    assert "Online" in client.get(f"/fournisseur/propositions/{proposal.pk}/").content.decode()


# --- Accès (RG-ACC-02, RG-ACC-05) ----------------------------------------------------------------


@pytest.mark.django_db
def test_supplier_only_sees_their_own_proposals_and_products(client, supplier, other_supplier, category):
    mine, theirs = _proposal(supplier), _proposal(other_supplier, name="Autre")
    product = _published(other_supplier, category)
    client.force_login(supplier)
    assert client.get(f"/fournisseur/propositions/{theirs.pk}/").status_code == 404
    assert client.get(f"/fournisseur/propositions/{theirs.pk}/modifier/").status_code == 404
    assert (
        client.post(f"/fournisseur/produits/{product.pk}/disponibilite/", {"available": "0"}).status_code
        == 404
    )
    assert "Autre" not in client.get("/fournisseur/propositions/").content.decode()
    assert client.get(f"/fournisseur/propositions/{mine.pk}/").status_code == 200
    for url in ("/entreprise/propositions/", f"/entreprise/fiches/{product.pk}/", "/entreprise/fiches/"):
        assert client.get(url).status_code == 404


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url", ["/fournisseur/", "/fournisseur/propositions/nouvelle/", "/fournisseur/confirmations/"]
)
def test_supplier_space_is_closed_to_clients_and_team(client, catalogue, url):
    assert client.get(url).status_code == 302
    client.force_login(User.objects.create_user(phone="+22670200020"))
    assert client.get(url).status_code == 404
    login_team(client, catalogue)
    assert client.get(url).status_code == 404


@pytest.mark.django_db
def test_company_rights_follow_the_matrix(client, supplier, category):
    proposal = _proposal(supplier)
    product = _published(supplier, category)
    # Comptable : aucun accès aux propositions, lecture des prix.
    login_team(client, entreprise("+22670200030", COMPTABLE))
    assert client.get("/entreprise/propositions/").status_code == 403
    client.logout()
    # Commandes : propositions et fiches en lecture seulement, sans les prix.
    login_team(client, entreprise("+22670200031", COMMANDES))
    assert client.get(f"/entreprise/propositions/{proposal.pk}/").status_code == 200
    assert client.post(f"/entreprise/propositions/{proposal.pk}/", {"action": "accepter"}).status_code == 403
    html = client.get(f"/entreprise/fiches/{product.pk}/").content.decode()
    assert "FCFA" not in html and "Historique" not in html
    assert (
        client.post(f"/entreprise/fiches/{product.pk}/statut/", {"to_status": S.SUSPENDED}).status_code == 403
    )
    assert client.post(f"/entreprise/fiches/{product.pk}/confirmation/").status_code == 403
    client.logout()
    # Logistique : fiches en lecture.
    login_team(client, entreprise("+22670200032", LOGISTIQUE))
    assert client.get("/entreprise/fiches/").status_code == 200
    assert client.post(f"/entreprise/fiches/{product.pk}/", {"name": "x"}).status_code == 403
    proposal.refresh_from_db()
    product.refresh_from_db()
    assert proposal.status == P.PROPOSED and product.status == S.PUBLISHED


@pytest.mark.django_db
@pytest.mark.parametrize("url", ["/entreprise/propositions/", "/entreprise/fiches/"])
def test_company_catalogue_screens_send_anonymous_to_login(client, url):
    response = client.get(url)
    assert response.status_code == 302 and response.url.startswith("/connexion/")


# --- Circuit de la proposition -------------------------------------------------------------------


@pytest.mark.django_db
def test_complement_and_refusal_need_a_reason_the_supplier_reads(client, supplier, catalogue, on_commit):
    proposal = _proposal(supplier)
    login_team(client, catalogue)
    client.post(f"/entreprise/propositions/{proposal.pk}/", {"action": "complement", "note": " "})
    proposal.refresh_from_db()
    assert proposal.status == P.PROPOSED
    with on_commit():
        client.post(
            f"/entreprise/propositions/{proposal.pk}/", {"action": "complement", "note": "Photo du carton"}
        )
    proposal.refresh_from_db()
    assert proposal.status == P.NEEDS_INFO and "Photo du carton" in mail.outbox[-1].body
    client.logout()

    client.force_login(supplier)
    assert "Photo du carton" in client.get(f"/fournisseur/propositions/{proposal.pk}/").content.decode()
    data = {**PROPOSAL_FORM, "name": "Coque corrigée", "v-TOTAL_FORMS": "0"}
    client.post(f"/fournisseur/propositions/{proposal.pk}/modifier/", data)
    proposal.refresh_from_db()
    assert proposal.status == P.PROPOSED and proposal.name == "Coque corrigée"
    assert list(proposal.events.values_list("to_status", flat=True)) == [P.PROPOSED, P.NEEDS_INFO]

    with pytest.raises(services.SourcingError, match="motif"):
        services.reject(proposal, catalogue, "")
    services.reject(proposal, catalogue, "Produit contrefait")
    proposal.refresh_from_db()
    assert proposal.status == P.REJECTED and proposal.review_note == "Produit contrefait"


@pytest.mark.django_db
def test_proposal_under_review_or_accepted_is_locked(client, supplier, catalogue):
    proposal = _proposal(supplier)
    services.start_review(proposal, catalogue)
    client.force_login(supplier)
    response = client.post(
        f"/fournisseur/propositions/{proposal.pk}/modifier/", {**PROPOSAL_FORM, "name": "X"}
    )
    assert response.url == f"/fournisseur/propositions/{proposal.pk}/"
    proposal.refresh_from_db()
    assert proposal.name == "Coque" and proposal.status == P.IN_REVIEW
    services.accept_proposal(proposal, catalogue)
    with pytest.raises(services.SourcingError):
        services.accept_proposal(proposal, catalogue)  # pas deux fiches pour une proposition
    assert Product.objects.count() == 1


@pytest.mark.django_db
def test_proposal_needs_a_real_photo(client, supplier, catalogue):
    client.force_login(supplier)
    response = client.post("/fournisseur/propositions/nouvelle/", PROPOSAL_FORM)
    # Espace fournisseur en anglais (cahier v2, § 10).
    assert "Add at least one real photo" in response.content.decode()
    assert not ProductProposal.objects.exists()
    bare = _proposal(supplier)
    bare.photos.all().delete()
    with pytest.raises(services.SourcingError, match="photo"):
        services.accept_proposal(bare, catalogue)


@pytest.mark.django_db
def test_excel_import_creates_proposals(client, supplier):
    wb = Workbook()
    ws = wb.active
    ws.append(["Nom", "Desc", "Prix", "Poids", "L", "l", "h", "Min", "Stock", "Options"])
    ws.append(["Sac à dos", "", 45, 0.8, 40, 30, 15, 1, 80, "Rouge; Bleu"])
    buffer = io.BytesIO()
    wb.save(buffer)
    client.force_login(supplier)
    upload = SimpleUploadedFile("p.xlsx", buffer.getvalue())
    response = client.post("/fournisseur/propositions/import/", {"file": upload})
    assert response.url == "/fournisseur/propositions/"
    proposal = ProductProposal.objects.get()
    assert (proposal.name, proposal.supplier, proposal.price_cny) == ("Sac à dos", supplier, Decimal("45"))
    assert list(ProposalVariant.objects.values_list("label", flat=True)) == ["Rouge", "Bleu"]
    assert client.get("/fournisseur/propositions/import/modele.xlsx").status_code == 200


# --- Disponibilité (RG-CAT-03, RG-CAT-05, RG-DEV-01, RG-DEV-02, RG-DEV-06) -----------------------


@pytest.mark.django_db
def test_confirmation_is_requested_once_and_answered_by_the_supplier(
    client, supplier, catalogue, category, on_commit
):
    product = _published(supplier, category, variants=["Rouge", "Bleu"])
    red = product.variants.get(label="Rouge")
    login_team(client, catalogue)
    with on_commit():
        client.post(f"/entreprise/fiches/{product.pk}/confirmation/", {"variant": red.pk})
        client.post(f"/entreprise/fiches/{product.pk}/confirmation/", {"variant": red.pk})
    assert AvailabilityConfirmation.objects.filter(status="pending").count() == 1
    assert mail.outbox[0].to == [supplier.email] and len(mail.outbox) == 1
    client.logout()

    client.force_login(supplier)
    assert "Phone case – Rouge" in client.get("/fournisseur/confirmations/").content.decode()
    client.post(
        f"/fournisseur/produits/{product.pk}/disponibilite/",
        {"variant": red.pk, "available": "1", "stock": "42", "back": "confirmations"},
    )
    red.refresh_from_db()
    confirmation = AvailabilityConfirmation.objects.get()
    assert confirmation.status == "available" and confirmation.answered_at and confirmation.price_review == ""
    assert red.stock == 42 and disponibilite.is_recent(red.confirmed_at)


@pytest.mark.django_db
def test_confirmation_validity_is_a_parameter(pricing_params):  # noqa: F811
    eight_days_ago = timezone.now() - timezone.timedelta(days=8)
    assert disponibilite.valid_days() == 7 and not disponibilite.is_recent(eight_days_ago)
    current = PricingSettings.current()
    current.pk = None
    current.availability_days = 10
    current.save()
    assert disponibilite.valid_days() == 10 and disponibilite.is_recent(eight_days_ago)
    assert not disponibilite.is_recent(None)


@pytest.mark.django_db
def test_out_of_stock_stops_the_sale_of_the_variant_at_once(client, supplier, catalogue, category, on_commit):
    product = _published(supplier, category, variants=["Rouge", "Bleu"])
    red, blue = product.variants.order_by("pk")
    client.force_login(supplier)
    with on_commit():
        client.post(
            f"/fournisseur/produits/{product.pk}/disponibilite/", {"variant": red.pk, "available": "0"}
        )
    red.refresh_from_db()
    product.refresh_from_db()
    assert red.out_of_stock and red.stock == 0 and product.status == S.PUBLISHED
    assert "Rupture" in mail.outbox[-1].subject
    client.logout()
    response = client.post(
        "/panier/ajouter/", {"product": product.reference, "variant": red.pk, "quantity": 1}
    )
    assert response.status_code == 404
    assert (
        client.post("/panier/ajouter/", {"product": product.reference, "variant": blue.pk}).status_code == 302
    )
    # Dernière option vendable en rupture : la fiche est suspendue.
    services.confirm_availability(product, blue, supplier, available=False)
    product.refresh_from_db()
    assert product.status == S.SUSPENDED and "Rupture" in product.status_reason
    # Le fournisseur confirme de nouveau : l'option revient ;
    # la remise en ligne de la fiche reste à l'entreprise (RG-CAT-01).
    services.confirm_availability(product, red, supplier, available=True, stock=5)
    red.refresh_from_db()
    product.refresh_from_db()
    assert not red.out_of_stock and product.status == S.SUSPENDED


@pytest.mark.django_db
def test_out_of_stock_without_variants_suspends_the_product(supplier, category):
    product = _published(supplier, category)
    services.confirm_availability(product, None, supplier, available=False)
    product.refresh_from_db()
    assert product.status == S.SUSPENDED and product.stock == 0


@pytest.mark.django_db
def test_legacy_product_without_supplier_space_cannot_be_confirmed(category, catalogue):
    product = _published(entreprise("+22670200040", CATALOGUE), category)
    with pytest.raises(services.SourcingError, match="fournisseur"):
        services.request_confirmation(product, None, catalogue)


# --- Prix d'achat du fournisseur (RG-CAT-02) et historique (RG-CAT-04) ---------------------------


@pytest.mark.django_db
def test_new_supplier_price_does_not_change_the_product_until_accepted(
    client,
    supplier,
    catalogue,
    commercial,
    category,
    pricing_params,
    on_commit,  # noqa: F811
):
    product = _published(supplier, category)
    old_sale = product.price_xof
    client.force_login(supplier)
    with on_commit():
        client.post(
            f"/fournisseur/produits/{product.pk}/disponibilite/",
            {"available": "1", "stock": "30", "price_cny": "120.00"},
        )
    product.refresh_from_db()
    confirmation = AvailabilityConfirmation.objects.get()
    assert product.price_cny == Decimal("100") and product.price_xof == old_sale
    assert confirmation.price_review == PR.PENDING and "120.00 CNY" in mail.outbox[-1].body
    client.logout()

    # Catalogue (prix en lecture) voit l'alerte mais ne peut pas l'adopter.
    login_team(client, catalogue)
    assert "Nouveau prix d'achat annoncé" in client.get(f"/entreprise/fiches/{product.pk}/").content.decode()
    url = f"/entreprise/fiches/{product.pk}/prix-fournisseur/{confirmation.pk}/"
    assert client.post(url, {"action": "accepter"}).status_code == 403
    client.logout()

    login_team(client, commercial)
    client.post(url, {"action": "accepter"})
    product.refresh_from_db()
    confirmation.refresh_from_db()
    assert product.price_cny == Decimal("120.00") and product.price_xof > old_sale
    assert confirmation.price_review == PR.ACCEPTED and confirmation.price_reviewed_by == commercial
    latest = list(product.price_history.order_by("-pk").values_list("source", "price_cny", "changed_by")[:2])
    assert latest == [
        ("calculation", Decimal("120.00"), commercial.pk),
        ("supplier", Decimal("120.00"), commercial.pk),
    ]
    assert client.post(url, {"action": "accepter"}).status_code == 404  # déjà traité


@pytest.mark.django_db
def test_dismissed_supplier_price_keeps_the_product_price(supplier, commercial, category):
    product = _published(supplier, category)
    confirmation = services.confirm_availability(
        product, None, supplier, available=True, stock=3, price_cny=Decimal("90")
    )
    services.dismiss_supplier_price(confirmation, commercial)
    product.refresh_from_db()
    confirmation.refresh_from_db()
    assert product.price_cny == Decimal("100") and confirmation.price_review == PR.DISMISSED
    with pytest.raises(services.SourcingError):
        services.accept_supplier_price(confirmation, commercial)


@pytest.mark.django_db
def test_every_sale_price_is_kept_with_date_and_author(supplier, catalogue, category, pricing_params):  # noqa: F811
    product = Product.objects.create(
        supplier=supplier,
        name_original="Case",
        name="Coque",
        price_cny=Decimal("100"),
        weight_kg=Decimal("0.5"),
        length_cm=20,
        width_cm=15,
        height_cm=10,
        category=category,
    )
    heavy = ProductVariant.objects.create(product=product, label_original="XL", weight_kg=Decimal("1.5"))
    change_status(product, S.IN_REVIEW)
    change_status(product, S.PRICED, by=catalogue)
    heavy.refresh_from_db()
    assert heavy.price_xof > product.price_xof  # poids propre de la variante (RG-CAT-03)
    entries = list(product.price_history.values_list("variant", "source", "changed_by"))
    assert sorted(entries, key=str) == sorted(
        [(None, "calculation", catalogue.pk), (heavy.pk, "calculation", catalogue.pk)], key=str
    )
    # Recalcul automatique après un petit changement de taux : nouvelle ligne, sans auteur
    # (au-delà du seuil de variation, le prix attend une validation : RG-PRX-02, lot 3).
    from apps.backoffice.models import ExchangeRate

    ExchangeRate.objects.create(cny_to_xof=Decimal("86"))
    reprice_products()
    assert product.price_history.filter(changed_by__isnull=True, source="calculation").count() == 2
    entry = product.price_history.first()
    entry.note = "réécrit"
    with pytest.raises(PriceHistoryLocked):
        entry.save()
    with pytest.raises(PriceHistoryLocked):
        entry.delete()


@pytest.mark.django_db
def test_existing_prices_are_taken_over_in_the_history(supplier, category):
    product = _published(supplier, category)
    PriceHistory.objects.all()._raw_delete(PriceHistory.objects.db)
    migration = importlib.import_module("apps.catalogue.migrations.0013_reprise_historique_prix")
    migration.forwards(django_apps, None)
    entry = PriceHistory.objects.get()
    assert (entry.product, entry.price_cny, entry.price_xof, entry.source) == (
        product,
        product.price_cny,
        product.price_xof,
        "import",
    )


# --- Fiche côté entreprise -----------------------------------------------------------------------


@pytest.mark.django_db
def test_company_completes_and_publishes_the_product(client, supplier, catalogue, category, pricing_params):  # noqa: F811
    product = services.accept_proposal(_proposal(supplier), catalogue)
    login_team(client, catalogue)
    client.post(
        f"/entreprise/fiches/{product.pk}/",
        {
            "name": "Coque antichoc",
            "description": "Protège le téléphone",
            "category": category.pk,
            "hs_code": HS_TEST,
            "v-TOTAL_FORMS": "0",
            "v-INITIAL_FORMS": "0",
        },
    )
    product.refresh_from_db()
    assert (product.name, product.category, product.hs_code) == ("Coque antichoc", category, HS_TEST)
    client.post(f"/entreprise/fiches/{product.pk}/statut/", {"to_status": S.PRICED})
    client.post(f"/entreprise/fiches/{product.pk}/statut/", {"to_status": S.PUBLISHED})
    product.refresh_from_db()
    assert product.status == S.PUBLISHED and product.price_xof
    response = client.post(
        f"/entreprise/fiches/{product.pk}/",
        {"name": "x", "hs_code": "12.34", "v-TOTAL_FORMS": "0", "v-INITIAL_FORMS": "0"},
    )
    assert "De 4 à 10 chiffres" in response.content.decode()


@pytest.mark.django_db
def test_withdrawing_needs_a_reason_and_hides_the_product(client, supplier, catalogue, category):
    product = _published(supplier, category)
    with pytest.raises(TransitionError, match="motif"):
        change_status(product, S.WITHDRAWN, by=catalogue)
    change_status(product, S.WITHDRAWN, by=catalogue, note="Fin de série")
    product.refresh_from_db()
    assert product.status == S.WITHDRAWN and product.status_reason == "Fin de série"
    assert client.get(f"/produits/{product.slug}/").status_code == 404


@pytest.mark.django_db
def test_lists_explain_empty_states_and_dashboard_counts_work(client, catalogue, supplier):
    login_team(client, catalogue)
    assert "Aucune proposition à examiner" in client.get("/entreprise/propositions/").content.decode()
    assert "Aucune fiche ne correspond" in client.get("/entreprise/fiches/?q=rien").content.decode()
    _proposal(supplier)
    html = client.get("/entreprise/").content.decode()
    assert "Propositions à examiner" in html
    client.force_login(supplier)
    html = client.get("/fournisseur/confirmations/").content.decode()
    # Espace fournisseur en anglais (cahier v2, § 10).
    assert "No checks requested" in html
