"""Lot 5 : écrans des missions, droits vérifiés côté serveur, cloisonnement fournisseur."""

from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.achats import services
from apps.achats.models import PurchaseMission
from apps.comptes.groupes import ADMINISTRATION, CATALOGUE, COMPTABLE
from apps.comptes.tests.outils import client_verifie, entreprise, login_team

from .conftest import paid_order

S = PurchaseMission.Status


@pytest.fixture
def mission(team, product, tomorrow):
    paid_order(product, 3, client=client_verifie("+22670300099", first_name="Awa", last_name="Ouédraogo"))
    (mission,), _ = services.propose_missions(team)
    services.update_draft(mission, team, instructions="Emballage individuel", deadline=tomorrow)
    return mission


@pytest.fixture
def sent(mission, team):
    return services.send_mission(mission, team)


# --- Espace entreprise ------------------------------------------------------------------


def test_team_sees_missions_and_what_to_buy(client, team, product):
    paid_order(product, 4)
    login_team(client, team)
    page = client.get(reverse("company:missions")).content.decode()
    assert "Proposer les missions" in page and "<b>4</b> pièce(s)" in page
    response = client.post(reverse("company:propose_missions"), follow=True)
    assert "1 mission(s) proposée(s)" in response.content.decode()
    assert PurchaseMission.objects.get().status == S.DRAFT


def test_missions_list_has_an_empty_state(client, team):
    login_team(client, team)
    assert "Aucune mission pour l’instant" in client.get(reverse("company:missions")).content.decode()


def test_team_sends_a_mission(client, team, mission):
    login_team(client, team)
    client.post(reverse("company:mission_action", args=[mission.pk]), {"action": "envoyer"})
    mission.refresh_from_db()
    assert mission.status == S.SENT


def test_team_edits_the_draft(client, team, mission):
    login_team(client, team)
    line = mission.lines.get()
    client.post(
        reverse("company:mission_line", args=[mission.pk, line.pk]),
        {"action": "modifier", "quantity": "5", "reference_price_cny": "18.50"},
    )
    line.refresh_from_db()
    assert (line.quantity, line.reference_price_cny) == (5, Decimal("18.50"))
    response = client.post(
        reverse("company:mission_line", args=[mission.pk, line.pk]),
        {"action": "modifier", "quantity": "1", "reference_price_cny": "18.50"},
        follow=True,
    )
    assert "Au moins 3" in response.content.decode()


def test_read_only_function_cannot_change_a_mission(client, mission):
    """COMPTABLE voit les missions (L) mais ne peut ni proposer, ni envoyer, ni annuler."""
    reader = entreprise("+22670300011", COMPTABLE)
    login_team(client, reader)
    assert client.get(reverse("company:mission", args=[mission.pk])).status_code == 200
    assert (
        client.post(reverse("company:mission_action", args=[mission.pk]), {"action": "envoyer"}).status_code
        == 403
    )
    assert client.post(reverse("company:propose_missions")).status_code == 403
    line = mission.lines.get()
    url = reverse("company:mission_line", args=[mission.pk, line.pk])
    assert client.post(url, {"action": "retirer"}).status_code == 403
    assert client.post(reverse("company:batch_action"), {"action": "ouvrir"}).status_code == 403
    mission.refresh_from_db()
    assert mission.status == S.DRAFT


def test_function_without_missions_gets_403(client, mission):
    login_team(client, entreprise("+22670300012", CATALOGUE))
    assert client.get(reverse("company:missions")).status_code == 403
    assert client.get(reverse("company:mission", args=[mission.pk])).status_code == 403


def test_client_and_supplier_get_404_on_company_screens(client, supplier, mission):
    client.force_login(client_verifie("+22670300013"))
    assert client.get(reverse("company:missions")).status_code == 404
    client.force_login(supplier)
    assert client.get(reverse("company:mission", args=[mission.pk])).status_code == 404


def test_price_over_tolerance_needs_validation_right(client, team, supplier, sent):
    """RG-MIS-02 : seule une fonction avec la validation (EV) accepte le prix."""
    services.accept_mission(sent, supplier)
    line = services.report_price(sent.lines.get(), supplier, Decimal("25"))
    url = reverse("company:mission_line", args=[sent.pk, line.pk])
    login_team(client, team)  # COMMANDES : E, sans validation
    assert client.post(url, {"action": "valider_prix"}).status_code == 403
    boss = entreprise("+22670300014", ADMINISTRATION)
    login_team(client, boss)
    page = client.get(reverse("company:mission", args=[sent.pk])).content.decode()
    assert "Accepter ce prix" in page
    client.post(url, {"action": "valider_prix"})
    line.refresh_from_db()
    assert line.price_review == "approved"


def test_open_and_close_a_batch(client, team):
    login_team(client, team)
    client.post(
        reverse("company:batch_action"),
        {"action": "ouvrir", "name": "Lot de mars", "closes_on": "2027-03-31"},
    )
    from apps.commandes.models import SalesBatch

    batch = SalesBatch.current()
    assert batch.name == "Lot de mars"
    client.post(reverse("company:batch_action"), {"action": "clore", "batch": batch.pk})
    batch.refresh_from_db()
    assert batch.status == SalesBatch.Status.CLOSED


# --- Espace fournisseur -----------------------------------------------------------------


def test_supplier_does_not_see_drafts(client, supplier, mission):
    client.force_login(supplier)
    assert client.get(reverse("supplier:mission", args=[mission.pk])).status_code == 404
    assert mission.number not in client.get(reverse("supplier:missions")).content.decode()


def test_supplier_sees_his_mission_without_client_data(client, supplier, sent):
    """RG-MIS-01 / RG-ACC-02 : ni nom, ni téléphone, ni prix de vente du client."""
    client.force_login(supplier)
    page = client.get(reverse("supplier:mission", args=[sent.pk])).content.decode().replace("\xa0", " ")
    assert sent.number in page
    assert "Emballage individuel" in page and "¥ 20,00" in page  # refonte A : prix au centime
    for secret in (
        "Ouédraogo",
        "Awa",
        "+22670300099",
        "3 000",
        "FCFA",
        sent.lines.get().allocations.get().order_item.order.number,
    ):
        assert secret not in page
    assert sent.number in client.get(reverse("supplier:missions")).content.decode()


def test_supplier_cannot_open_another_suppliers_mission(client, other_supplier, sent):
    client.force_login(other_supplier)
    assert client.get(reverse("supplier:mission", args=[sent.pk])).status_code == 404
    response = client.post(reverse("supplier:mission_action", args=[sent.pk]), {"action": "accepter"})
    assert response.status_code == 404
    sent.refresh_from_db()
    assert sent.status == S.SENT


def test_team_member_and_client_get_404_on_supplier_screens(client, team, sent):
    login_team(client, team)
    assert client.get(reverse("supplier:mission", args=[sent.pk])).status_code == 404
    client.force_login(client_verifie("+22670300015"))
    assert client.get(reverse("supplier:missions")).status_code == 404


def test_supplier_runs_the_whole_mission(client, supplier, sent):
    client.force_login(supplier)
    url = reverse("supplier:mission_action", args=[sent.pk])
    client.post(url, {"action": "accepter"})
    line = sent.lines.get()
    client.post(url, {"action": "prix", "line": line.pk, "real_price_cny": "20,40"})
    client.post(url, {"action": "preuve", "kind": "invoice", "file": SimpleUploadedFile("f.pdf", b"%PDF")})
    client.post(url, {"action": "preuve", "kind": "photo", "file": SimpleUploadedFile("p.jpg", b"\xff\xd8")})
    response = client.post(url, {"action": "achat", f"qty-{line.pk}": "2"}, follow=True)
    # Espace fournisseur en anglais (cahier v2, § 10).
    assert "Purchase confirmed" in response.content.decode()
    line.refresh_from_db()
    assert (line.real_price_cny, line.quantity_purchased) == (Decimal("20.40"), 2)
    client.post(url, {"action": "preparation"})
    client.post(url, {"action": "remise", "note": "Transitaire de Canton"})
    sent.refresh_from_db()
    assert sent.status == S.HANDED_OVER


def test_supplier_refusal_needs_a_reason(client, supplier, sent):
    client.force_login(supplier)
    url = reverse("supplier:mission_action", args=[sent.pk])
    response = client.post(url, {"action": "refuser", "reason": " "}, follow=True)
    # Espace fournisseur en anglais (cahier v2, § 10).
    assert "Explain why you are declining" in response.content.decode()
    client.post(url, {"action": "refuser", "reason": "Rupture chez l'usine"})
    sent.refresh_from_db()
    assert sent.status == S.REFUSED


def test_proofs_are_served_only_to_allowed_people(client, team, supplier, other_supplier, sent):
    services.accept_mission(sent, supplier)
    proof = services.add_proof(sent, supplier, "invoice", SimpleUploadedFile("f.pdf", b"%PDF-1.4 test"))
    client.force_login(supplier)
    response = client.get(reverse("supplier:mission_proof", args=[sent.pk, proof.pk]))
    assert response.status_code == 200 and b"".join(response.streaming_content) == b"%PDF-1.4 test"
    client.force_login(other_supplier)
    assert client.get(reverse("supplier:mission_proof", args=[sent.pk, proof.pk])).status_code == 404
    login_team(client, entreprise("+22670300016", CATALOGUE))
    assert client.get(reverse("company:mission_proof", args=[sent.pk, proof.pk])).status_code == 403
    login_team(client, team)
    assert client.get(reverse("company:mission_proof", args=[sent.pk, proof.pk])).status_code == 200


# --- Côté client ------------------------------------------------------------------------


def test_product_page_shows_the_open_batch(client, team, product):
    """RG-CMD-01 : date de clôture du lot et nombre de commandes payées."""
    from datetime import timedelta

    from django.utils import timezone

    product.slug = "coque"
    product.save(update_fields=["slug"])
    assert "Achat groupé" not in client.get("/p/coque/").content.decode()
    batch = services.open_batch("Lot d’avril", timezone.now() + timedelta(days=5), team)
    order = paid_order(product, 1)
    order.batch = batch
    order.save(update_fields=["batch"])
    page = client.get("/p/coque/").content.decode()
    assert "Achat groupé « Lot d’avril »" in page and "1 commande déjà payée" in page


def test_client_sees_the_stockout_on_his_order(client, team, supplier, product, tomorrow):
    """RG-MIS-04 : le client voit ce qui manque et la suite proposée."""
    order = paid_order(product, 3)
    (mission,), _ = services.propose_missions(team)
    services.update_draft(mission, team, instructions="", deadline=tomorrow)
    services.send_mission(mission, team)
    services.accept_mission(mission, supplier)
    line = services.report_price(mission.lines.get(), supplier, Decimal("20"))
    services.add_proof(mission, supplier, "invoice", SimpleUploadedFile("f.pdf", b"%PDF"))
    services.add_proof(mission, supplier, "photo", SimpleUploadedFile("p.jpg", b"\xff\xd8"))
    services.confirm_purchase(mission, supplier, {line.pk: 2})
    client.force_login(order.client)
    page = client.get(reverse("orders:detail", args=[order.number])).content.decode()
    from apps.catalogue.formats import fcfa

    assert (
        "<b>1</b> pièce introuvable" in page and fcfa(3_000) in page and "remboursement ou un avoir" in page
    )
