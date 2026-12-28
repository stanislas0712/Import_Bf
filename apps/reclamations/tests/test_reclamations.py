"""Lot 8a : remboursements à deux personnes, plafonds, réclamations, ruptures, clôture automatique.

Critère d'acceptation : impossible de rembourser plus que le montant payé (RG-REM-01) ; le
demandeur ne peut pas valider (RG-ACC-04).
"""

from datetime import timedelta

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from apps.achats.models import StockoutCase
from apps.backoffice.models import PricingSettings
from apps.commandes.models import CreditNote, Order, OrderStatusLog
from apps.comptes.groupes import ADMINISTRATION, CATALOGUE, COMMANDES, COMMERCIAL, COMPTABLE, LOGISTIQUE
from apps.comptes.groupes import declared_permissions as perms_of
from apps.comptes.models import User
from apps.comptes.tests.outils import login_team
from apps.journal.models import AuditLog
from apps.paiements import operations
from apps.paiements.models import Credit, ManualOperation
from apps.paiements.services import PaymentError
from apps.reclamations import services
from apps.reclamations.models import Claim

from .conftest import collected, paid_order, pictures

OS = Order.Status
OP = ManualOperation
W = Claim.Wish


def _claim(item, wish=W.REFUND, quantity=1, **extra):
    data = {"kind": Claim.Kind.DAMAGED, "quantity": quantity, "description": "Écran fissuré à l’arrivée."}
    data.update(extra)
    return services.open_claim(item.order.client, item, wish=wish, photos=pictures(), **data)


def _refund(order, by, amount, item=None, key="k1", mode="credit"):
    return operations.request_refund(
        order, amount=amount, mode=mode, reason="Article abîmé", by=by, key=key, order_item=item
    )


# --- Critère d'acceptation ----------------------------------------------------------------------


def test_never_more_than_what_was_paid_for_the_line(delivered, item, clerk, checker):
    """RG-REM-01 : 9 000 FCFA payés pour la ligne ; avoirs et remboursements compris."""
    with pytest.raises(PaymentError, match="remboursable pour"):
        _refund(delivered, clerk, 9_001, item=item)
    first = _refund(delivered, clerk, 6_000, item=item, key="a")
    # La somme demandée et pas encore validée est déjà réservée.
    with pytest.raises(PaymentError, match="3000 FCFA payés"):
        _refund(delivered, clerk, 3_001, item=item, key="b")
    operations.approve(first, by=checker)
    last = _refund(delivered, clerk, 3_000, item=item, key="c")
    operations.approve(last, by=checker)
    assert operations.line_refundable(item) == 0
    with pytest.raises(PaymentError, match="remboursable"):
        _refund(delivered, clerk, 1, item=item, key="d")
    assert Credit.balance(delivered.client) == 9_000


def test_never_more_than_what_the_order_holds(delivered, clerk):
    """Livraison comprise, la commande détient son total : rien au-delà, même sans ligne."""
    with pytest.raises(PaymentError, match="remboursable"):
        _refund(delivered, clerk, delivered.total_xof + 1)


def test_the_requester_never_validates(delivered, item, clerk, accountant, checker):
    """RG-ACC-04 : demander et valider sont deux droits, et deux personnes."""
    op = _refund(delivered, accountant, 2_000, item=item)
    assert op.status == OP.Status.REQUESTED and Credit.balance(delivered.client) == 0
    for person in (clerk, accountant):  # « Demande » et « E » : pas de validation
        with pytest.raises(PaymentError, match="droit de valider"):
            operations.approve(op, by=person)
    with pytest.raises(PaymentError, match="droit de demander"):
        _refund(delivered, checker, 1_000, key="v")  # « V » : valide sans demander
    operations.approve(op, by=checker)
    op.refresh_from_db()
    assert op.status == OP.Status.DONE and op.decided_by == checker
    admin = User.objects.create_superuser(phone="+22670800009", password="pw-solide-123")
    own = _refund(delivered, admin, 1_000, item=item, key="adm")
    with pytest.raises(PaymentError, match="autre personne"):
        operations.approve(own, by=admin)
    with transaction.atomic(), pytest.raises(IntegrityError):  # et la base le refuse aussi
        ManualOperation.objects.filter(pk=own.pk).update(decided_by=admin)


def test_matrix_of_refund_rights():
    """Matrice du cahier, ligne « Remboursements » : Commandes Demande, Comptable E, Commercial V."""
    ask, ok = "payments.peut_rembourser", "payments.peut_valider_remboursement"
    assert ask in perms_of(COMMANDES) and ok not in perms_of(COMMANDES)
    assert ask in perms_of(COMPTABLE) and ok not in perms_of(COMPTABLE)
    assert ok in perms_of(COMMERCIAL) and ask not in perms_of(COMMERCIAL)
    assert {ask, ok} <= perms_of(ADMINISTRATION)
    assert not {ask, ok} & (perms_of(CATALOGUE) | perms_of(LOGISTIQUE))
    assert "claims.change_claim" in perms_of(COMMANDES) and "claims.view_claim" in perms_of(LOGISTIQUE)


# --- Réclamations -------------------------------------------------------------------------------


def test_claim_refund_goes_through_a_second_person(delivered, item, clerk, checker):
    claim = _claim(item, wish=W.REFUND)
    assert claim.status == Claim.Status.OPEN and claim.photos.count() == 1
    services.decide(claim, clerk, accept=True, remedy=W.REFUND, amount="3 000", proof="OM-55", note="Désolés")
    claim.refresh_from_db()
    assert claim.status == Claim.Status.ACCEPTED and claim.operation.order_item == item
    assert claim.operation.status == OP.Status.REQUESTED
    operations.approve(claim.operation, by=checker)
    claim.refresh_from_db()
    assert claim.status == Claim.Status.RESOLVED and claim.resolved_at
    assert CreditNote.objects.get(invoice__order=delivered).amount_xof == 3_000
    assert AuditLog.objects.filter(action="claim").count() == 2  # ouverte, puis acceptée


def test_rejected_refund_can_be_requested_again(item, clerk, checker):
    claim = _claim(item, wish=W.CREDIT)
    services.decide(claim, clerk, accept=True, remedy=W.CREDIT, amount=3_000)
    claim.refresh_from_db()
    operations.reject(claim.operation, by=checker, reason="Montant à revoir")
    claim.refresh_from_db()
    assert claim.status == Claim.Status.ACCEPTED and claim.operation is None
    services.request_again(claim, clerk)
    claim.refresh_from_db()
    operations.approve(claim.operation, by=checker)
    assert Credit.balance(item.order.client) == 3_000


def test_credit_only_if_the_client_asked_for_it(item, clerk):
    """RG-REM-02 : l'entreprise ne peut pas imposer un avoir."""
    claim = _claim(item, wish=W.REFUND)
    with pytest.raises(services.ClaimError, match="accord du client"):
        services.decide(claim, clerk, accept=True, remedy=W.CREDIT, amount=1_000)
    with transaction.atomic(), pytest.raises(IntegrityError):
        Claim.objects.filter(pk=claim.pk).update(remedy=W.CREDIT)


def test_claim_amount_is_capped_by_the_line(item, clerk):
    claim = _claim(item)
    with pytest.raises(services.ClaimError, match="RG-REM-01"):
        services.decide(claim, clerk, accept=True, remedy=W.REFUND, amount=9_001)
    with pytest.raises(services.ClaimError, match="FCFA entiers"):
        services.decide(claim, clerk, accept=True, remedy=W.REFUND, amount="trois mille")


def test_replacement_and_refusal(item, clerk):
    claim = _claim(item, wish=W.REPLACEMENT)
    services.decide(claim, clerk, accept=True, remedy=W.REPLACEMENT)
    claim.refresh_from_db()
    assert claim.operation is None
    services.replacement_done(claim, clerk, note="Livré le 2 janvier")
    claim.refresh_from_db()
    assert claim.status == Claim.Status.RESOLVED
    other = _claim(item, wish=W.REFUND)
    with pytest.raises(services.ClaimError, match="pourquoi"):
        services.decide(other, clerk, accept=False)
    services.decide(other, clerk, accept=False, note="Le défaut n’est pas visible sur la photo.")
    other.refresh_from_db()
    assert other.status == Claim.Status.REJECTED
    with pytest.raises(services.ClaimError, match="déjà reçu"):
        services.decide(other, clerk, accept=True, remedy=W.REFUND, amount=1)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"quantity": 4}, "entre 1 et 3"),
        ({"quantity": 0}, "entre 1 et 3"),
        ({"description": "abîmé"}, "10 caractères"),
        ({"kind": "autre"}, "Choisissez le problème"),
        ({"wish": "argent"}, "Dites ce que vous souhaitez"),
        ({"photos": []}, "au moins une photo"),
        ({"photos": pictures(6)}, "5 photos"),
    ],
)
def test_claim_is_checked(item, change, message):
    data = {
        "kind": Claim.Kind.MISSING,
        "quantity": 1,
        "description": "Il manque une pièce.",
        "wish": W.REFUND,
        "photos": pictures(),
    }
    data.update(change)
    with pytest.raises(services.ClaimError, match=message):
        services.open_claim(item.order.client, item, **data)
    assert not Claim.objects.exists()


def test_photo_must_be_an_image(item):
    from django.core.files.uploadedfile import SimpleUploadedFile

    with pytest.raises(services.ClaimError, match="JPG"):
        services.open_claim(
            item.order.client,
            item,
            kind=Claim.Kind.DAMAGED,
            quantity=1,
            description="Écran fissuré à l’arrivée.",
            wish=W.REFUND,
            photos=[SimpleUploadedFile("x.html", b"<script>")],
        )


def test_claims_only_within_the_period_and_on_received_pieces(item, delivered, product):
    _claim(item, quantity=3)
    assert services.claimable(item) == 0  # déjà toutes signalées
    fresh = paid_order(product, 2).items.get()
    assert services.claimable(fresh) == 0  # rien reçu
    with pytest.raises(services.ClaimError, match="jours après la remise"):
        services.open_claim(
            fresh.order.client,
            fresh,
            kind="missing",
            quantity=1,
            description="Rien reçu du tout.",
            wish=W.REFUND,
            photos=pictures(),
        )
    PricingSettings.objects.update(claim_days=2)
    late = timezone.now() + timedelta(days=3)
    assert services.claimable(item, now=late) == 0


def test_nobody_claims_on_the_order_of_another(item, product):
    stranger = paid_order(product, 1).client
    with pytest.raises(services.ClaimError, match="pas la vôtre"):
        services.open_claim(
            stranger,
            item,
            kind="missing",
            quantity=1,
            description="Ce n’est pas ma commande.",
            wish=W.REFUND,
            photos=pictures(),
        )


# --- Ruptures -----------------------------------------------------------------------------------


def _partial_purchase(team, supplier, tomorrow, bought):
    """Mission envoyée, acceptée, achetée en partie : `bought` pièces sur ce qui est commandé."""
    from apps.achats import services as missions

    from .conftest import photo

    (mission,), _ = missions.propose_missions(team)
    missions.update_draft(mission, team, instructions="", deadline=tomorrow)
    missions.send_mission(mission, team)
    missions.accept_mission(mission, supplier)
    line = mission.lines.get()
    missions.report_price(line, supplier, line.reference_price_cny)
    missions.add_proof(mission, supplier, "invoice", pictures()[0])
    missions.add_proof(mission, supplier, "photo", photo())
    missions.confirm_purchase(mission, supplier, {line.pk: bought})
    return mission


@pytest.fixture
def stockout(team, supplier, product, tomorrow):
    """3 pièces commandées et payées, 2 achetées : 1 pièce en rupture (3 000 FCFA)."""
    order = collected(paid_order(product, 3))
    _partial_purchase(team, supplier, tomorrow, 2)
    return StockoutCase.objects.get(order_item__order=order)


def test_stockout_settled_as_credit_with_the_client_agreement(stockout, clerk, checker):
    """RG-REM-02 : le choix du client vaut accord ; RG-ACC-04 : une seconde personne valide."""
    client = stockout.order_item.order.client
    assert stockout.amount_xof == 3_000
    with pytest.raises(services.ClaimError, match="choisir"):
        services.request_stockout(stockout, clerk)  # le client n'a pas encore choisi
    services.choose(stockout, client, "credit")
    op = services.request_stockout(stockout, clerk)
    with pytest.raises(services.ClaimError, match="ne peut plus changer"):
        services.choose(stockout, client, "refund")
    assert op.mode == OP.Mode.CREDIT and op.order_item == stockout.order_item
    assert Credit.balance(client) == 0
    operations.approve(op, by=checker)
    stockout.refresh_from_db()
    assert stockout.status == StockoutCase.Status.RESOLVED and Credit.balance(client) == 3_000


def test_stockout_refund_by_mobile_money_needs_its_reference(stockout, clerk, checker):
    services.choose(stockout, stockout.order_item.order.client, "refund")
    with pytest.raises(services.ClaimError, match="preuve"):
        services.request_stockout(stockout, clerk)
    op = services.request_stockout(stockout, clerk, proof="OM-REMB-12")
    operations.reject(op, by=checker, reason="Référence erronée")
    stockout.refresh_from_db()
    assert stockout.operation is None and stockout.status == StockoutCase.Status.OPEN  # à refaire
    operations.approve(services.request_stockout(stockout, clerk, proof="OM-REMB-13"), by=checker)
    stockout.refresh_from_db()
    assert stockout.status == StockoutCase.Status.RESOLVED


def test_only_the_client_chooses_for_his_stockout(client, stockout, product):
    stranger = paid_order(product, 1).client
    with pytest.raises(services.ClaimError, match="pas la vôtre"):
        services.choose(stockout, stranger, "credit")
    with pytest.raises(services.ClaimError, match="remboursement ou un avoir"):
        services.choose(stockout, stockout.order_item.order.client, "argent")
    order = stockout.order_item.order
    url = reverse("claims:stockout_choice", args=[order.number, stockout.pk])
    client.force_login(stranger)
    assert client.post(url, {"choice": "credit"}).status_code == 404
    client.force_login(order.client)
    page = client.get(reverse("orders:detail", args=[order.number])).content.decode()
    assert "Avoir sur une prochaine commande" in page
    client.post(url, {"choice": "credit"})
    stockout.refresh_from_db()
    assert stockout.choice == "credit"


# --- Clôture automatique (RG-CMD-05) ------------------------------------------------------------


def _age(order, days):
    OrderStatusLog.objects.filter(order=order, to_status=OS.DELIVERED).update(
        created_at=timezone.now() - timedelta(days=days)
    )


def test_delivered_order_completes_after_the_period_without_claim(delivered):
    assert services.complete_delivered_orders() == 0  # remise du jour
    _age(delivered, 8)
    assert services.complete_delivered_orders() == 1
    delivered.refresh_from_db()
    assert delivered.status == OS.COMPLETED
    assert services.claimable(delivered.items.get()) == 0  # plus de réclamation après « Terminée »


def test_open_claim_holds_the_order_and_the_period_is_a_setting(delivered, item, clerk):
    claim = _claim(item)
    _age(delivered, 8)
    assert services.complete_delivered_orders() == 0
    services.decide(claim, clerk, accept=False, note="Photo illisible, renvoyez-en une autre.")
    assert services.complete_delivered_orders() == 1
    other = delivered.__class__.objects.get(pk=delivered.pk)
    assert other.status == OS.COMPLETED
    PricingSettings.objects.update(claim_days=30)
    assert services.claim_days() == 30


def test_task_calls_the_service(monkeypatch):
    from apps.reclamations import tasks

    monkeypatch.setattr(services, "complete_delivered_orders", lambda: 4)
    assert tasks.complete_delivered_orders() == 4


# --- Écrans et droits ---------------------------------------------------------------------------


def test_client_opens_a_claim_from_his_order(client, delivered, item):
    client.force_login(delivered.client)
    page = client.get(reverse("orders:detail", args=[delivered.number])).content.decode()
    assert "Signaler un problème" in page
    url = reverse("claims:new", args=[delivered.number])
    assert client.get(url).status_code == 200
    data = {
        "line": item.pk,
        "kind": "damaged",
        "quantity": "1",
        "description": "La coque est cassée.",
        "wish": "refund",
        "photos": pictures(),
    }
    response = client.post(url, data, follow=True)
    assert "envoyée" in response.content.decode()
    claim = Claim.objects.get()
    page = client.get(reverse("orders:detail", args=[delivered.number])).content.decode()
    assert claim.number in page
    assert claim.number in client.get(reverse("claims:list")).content.decode()


def test_client_cannot_reach_the_order_of_another(client, delivered, product):
    client.force_login(paid_order(product, 1).client)
    assert client.get(reverse("claims:new", args=[delivered.number])).status_code == 404


def test_company_claim_screens_follow_the_rights(client, item, clerk, logistics, supplier):
    claim = _claim(item)
    urls = [
        reverse("company:claims"),
        reverse("company:claim", args=[claim.number]),
        reverse("company:claim_photo", args=[claim.number, claim.photos.get().pk]),
    ]
    login_team(client, clerk)
    assert all(client.get(url).status_code == 200 for url in urls)
    login_team(client, logistics)  # lecture seule
    assert all(client.get(url).status_code == 200 for url in urls)
    assert client.post(urls[1], {"action": "refuser", "note": "Non"}).status_code == 403
    from apps.comptes.tests.outils import entreprise

    login_team(client, entreprise("+22670800020", CATALOGUE))
    assert all(client.get(url).status_code == 403 for url in urls)
    client.force_login(supplier)
    assert all(client.get(url).status_code == 404 for url in urls)
    client.force_login(item.order.client)
    assert all(client.get(url).status_code == 404 for url in urls)


def test_refund_screen_separates_request_and_validation(client, delivered, item, clerk, checker):
    op = _refund(delivered, clerk, 1_000, item=item)
    page_url, action = reverse("company:refunds"), reverse("company:refund_action")
    login_team(client, clerk)
    assert "Une personne ayant le droit de valider" in client.get(page_url).content.decode()
    assert client.post(action, {"action": "valider", "operation": op.pk}).status_code == 403
    login_team(client, checker)
    page = client.get(page_url).content.decode()
    assert "Valider" in page and "Demander un remboursement" not in page
    assert client.post(action, {"action": "demander", "order": delivered.number}).status_code == 403
    client.post(action, {"action": "valider", "operation": op.pk})
    op.refresh_from_db()
    assert op.status == OP.Status.DONE


def test_dashboard_and_menu_show_what_waits(client, delivered, item, clerk, checker):
    _claim(item)
    _refund(delivered, clerk, 1_000, item=item)
    login_team(client, checker)
    page = client.get(reverse("company:dashboard")).content.decode()
    assert "Remboursement à valider" in page
    login_team(client, clerk)
    page = client.get(reverse("company:dashboard")).content.decode()
    assert "Réclamation à examiner" in page and "Remboursement à valider" not in page
