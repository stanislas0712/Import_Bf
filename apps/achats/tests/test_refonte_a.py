"""Refonte A (maquettes A1 à A4) : les écrans expliquent ce qui manque, sans changer les règles.

La liste « il manque » et le bouton « Confirmer l'achat » reprennent les conditions de
confirm_purchase (RG-MIS-02 prix, RG-MIS-03 preuves) ; chaque bloc et chaque pastille du menu
ne montre que ce que la personne a le droit de voir.
"""

import re
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.achats import services
from apps.achats.models import MissionLine
from apps.backoffice.models import ExchangeRate
from apps.catalogue.templatetags.store import ecart, yuan
from apps.comptes.groupes import CATALOGUE
from apps.comptes.models import User
from apps.comptes.tests.outils import entreprise, login_team
from apps.expeditions.tests.conftest import photo
from apps.sourcing.models import AvailabilityConfirmation, ProductProposal

from .conftest import paid_order

PR = MissionLine.PriceReview


def _text(response):
    return response.content.decode().replace("\xa0", " ").replace(" ", " ")


@pytest.fixture
def accepted(team, supplier, product, tomorrow):
    paid_order(product, 12)
    (mission,), _ = services.propose_missions(team)
    services.update_draft(mission, team, instructions="Vérifier la couleur", deadline=tomorrow)
    services.send_mission(mission, team)
    return services.accept_mission(mission, supplier)


def _confirm_button(page):
    return re.search(r'<button class="btn btn-primary" form="achat" type="submit"( disabled)?>', page)


# --- Règles : la liste « il manque » suit confirm_purchase ---------------------------------------


def test_checklist_lists_what_blocks_the_purchase(accepted, supplier):
    line = accepted.lines.get()
    check = services.purchase_checklist(accepted)
    assert not check["ready"] and check["prices_done"] == 0 and check["proofs_done"] == 0
    assert check["missing"] == [
        "le prix de « Coque (origine) »",
        "la facture ou le reçu",
        "une photo ou une vidéo des articles",
    ]
    services.report_price(line, supplier, Decimal("25"))  # +25 % : au-delà des 3 % tolérés
    assert (
        services.purchase_checklist(accepted)["missing"][0]
        == "l’accord de l’entreprise pour « Coque (origine) »"
    )
    with pytest.raises(services.MissionError, match="accord"):
        services.confirm_purchase(accepted, supplier, {line.pk: 12})


def test_checklist_ready_means_the_purchase_goes_through(accepted, supplier):
    line = accepted.lines.get()
    services.report_price(line, supplier, Decimal("20"))
    services.add_proof(accepted, supplier, "invoice", SimpleUploadedFile("f.pdf", b"%PDF"))
    services.add_proof(accepted, supplier, "photo", photo())
    check = services.purchase_checklist(accepted)
    assert check["ready"] and check["missing"] == [] and check["proofs_done"] == 2
    services.confirm_purchase(accepted, supplier, {line.pk: 12})


def test_frieze_follows_the_history(accepted):
    steps = services.frieze(accepted)
    assert [s["label"] for s in steps] == [
        "Envoyée",
        "Acceptée",
        "Achat confirmé",
        "En préparation",
        "Remise au transporteur",
    ]
    assert [s["done"] for s in steps] == [True, True, False, False, False]
    assert steps[1]["current"] and steps[0]["at"] is not None


def test_price_gap_in_yuan_and_fcfa(accepted, supplier):
    line = services.report_price(accepted.lines.get(), supplier, Decimal("21"))
    rate = ExchangeRate.objects.create(cny_to_xof=Decimal("84.5"))
    gap = services.price_gap(line, rate)
    assert gap["pct"] == Decimal("0.05") and gap["extra_cny"] == Decimal("12")
    assert gap["extra_xof"] == 1014 and isinstance(gap["extra_xof"], int)  # FCFA entiers
    assert services.price_gap(line)["extra_xof"] is None  # sans taux, pas d'estimation inventée


def test_display_filters():
    assert yuan(Decimal("152")) == "¥ 152,00" and yuan(None) == "—"
    assert ecart(Decimal("7") / Decimal("145")) == "+4,8 %"
    assert ecart(Decimal("-0.02")) == "−2 %"


# --- A2 : mission du fournisseur -------------------------------------------------------------------


def test_supplier_mission_explains_what_is_missing(client, accepted, supplier):
    client.force_login(supplier)
    url = reverse("supplier:mission", args=[accepted.pk])
    # Espace fournisseur en anglais (cahier v2, § 10).
    page = _text(client.get(url))
    assert "Before confirming, you still need:" in page and "the price of “Coque (origine)”" in page
    assert "0/1 prices" in page and "0/2 proofs" in page
    assert _confirm_button(page).group(1) == " disabled"
    assert "Approval needed above ¥ 20,60" in page  # 20 ¥ + 3 %

    line = accepted.lines.get()
    services.report_price(line, supplier, Decimal("20"))
    services.add_proof(accepted, supplier, "invoice", SimpleUploadedFile("f.pdf", b"%PDF"))
    services.add_proof(accepted, supplier, "photo", photo())
    page = _text(client.get(url))
    assert "Before confirming" not in page and "1/1 prices" in page and "2/2 proofs" in page
    assert _confirm_button(page).group(1) is None
    assert 'data-prix-ok="1"' in page and 'data-preuves="1"' in page


def test_supplier_mission_shows_the_pending_price(client, accepted, supplier):
    services.report_price(accepted.lines.get(), supplier, Decimal("25"))
    client.force_login(supplier)
    page = _text(client.get(reverse("supplier:mission", args=[accepted.pk])))
    # Espace fournisseur en anglais (cahier v2, § 10).
    assert "Awaiting the company's approval" in page and 'data-prix-ok="0"' in page


# --- A1 : accueil du fournisseur -------------------------------------------------------------------


def test_supplier_home_lists_his_tasks_only(client, accepted, supplier, other_supplier, product):
    ProductProposal.objects.create(
        supplier=supplier,
        name="Casque",
        price_cny=Decimal("10"),
        weight_kg=Decimal("0.2"),
        length_cm=10,
        width_cm=8,
        height_cm=2,
        stock=50,
        status=ProductProposal.Status.NEEDS_INFO,
        review_note="Photo du carton et poids exact",
    )
    AvailabilityConfirmation.objects.create(supplier=supplier, product=product)
    client.force_login(supplier)
    page = _text(client.get(reverse("supplier:home")))
    # Espace fournisseur en anglais (cahier v2, § 10).
    assert f"Mission {accepted.number} to buy" in page and "0/1 prices, 0/2 proofs" in page
    assert "1 availability check requested" in page and "Reply" in page
    assert "Proposal “Casque” to complete" in page and "“Photo du carton et poids exact”" in page
    assert re.search(r'esp-pastille">1<', page)  # pastilles : mission, confirmation, proposition
    client.force_login(other_supplier)
    page = _text(client.get(reverse("supplier:home")))
    assert accepted.number not in page and "Casque" not in page
    assert "Nothing to do for now." in page and "esp-pastille" not in page


# --- A4 : mission côté entreprise -----------------------------------------------------------------


def test_company_mission_price_box_needs_the_validation_right(client, accepted, supplier, team):
    services.report_price(accepted.lines.get(), supplier, Decimal("21"), "Hausse du fournisseur")
    ExchangeRate.objects.create(cny_to_xof=Decimal("84.5"))
    url = reverse("company:mission", args=[accepted.pk])
    login_team(client, team)  # Commandes : missions en écriture, sans validation (E, pas EV)
    page = _text(client.get(url))
    assert "Prix à valider" in page and "+5 %" in page and "environ 1 014 FCFA" in page
    assert "Accepter ce prix" not in page and "Une personne ayant le droit" in page
    assert "Hausse du fournisseur" in page and "ra-a-valider" in page
    line_url = reverse("company:mission_line", args=[accepted.pk, accepted.lines.get().pk])
    response = client.post(line_url, {"action": "valider_prix"})
    assert response.status_code == 403

    login_team(client, User.objects.create_superuser(phone="+22670300777", password="pw-solide-123"))
    page = _text(client.get(url))
    assert "Accepter ce prix" in page and "Motif (obligatoire pour refuser)" in page
    assert "Annuler la mission" in page and "Manquante" in page


# --- A3 : tableau de bord -------------------------------------------------------------------------


def test_dashboard_to_handle_follows_the_rights(client, accepted, supplier):
    services.report_price(accepted.lines.get(), supplier, Decimal("25"))
    login_team(client, User.objects.create_superuser(phone="+22670300778", password="pw-solide-123"))
    page = _text(client.get(reverse("company:dashboard")))
    for label in ("Prix d’achat à valider", "Mission en retard", "Rupture ouverte", "Alerte de paiement"):
        assert label in page
    assert "Encaissements" in page and "Activité récente" in page
    assert re.search(r'Missions d’achat</span><span class="esp-pastille">1<', page)  # prix à valider

    login_team(client, entreprise("+22670300779", CATALOGUE))
    page = _text(client.get(reverse("company:dashboard")))
    assert "Propositions à examiner" in page and "Prix recalculé à valider" in page  # 0 : au singulier
    for hidden in ("Prix d’achat à valider", "Rupture ouverte", "Encaissements", "Alerte de paiement"):
        assert hidden not in page
