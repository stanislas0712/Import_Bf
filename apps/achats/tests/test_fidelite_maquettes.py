"""Écrans de la refonte A : détails demandés par les maquettes du dossier « Design »."""

from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.achats import services
from apps.comptes.models import User
from apps.comptes.tests.outils import login_team

from .test_refonte_a import _text, accepted  # noqa: F401 (fixture)


def test_a_price_awaiting_approval_counts_as_announced(accepted, supplier, team):  # noqa: F811
    line = services.report_price(accepted.lines.get(), supplier, Decimal("25"))
    check = services.purchase_checklist(accepted)
    assert check["prices_done"] == 1 and not check["ready"]
    services.review_price(line, team, approve=False, note="Trop cher")
    assert services.purchase_checklist(accepted)["prices_done"] == 0  # refusé : à annoncer de nouveau


def test_history_shows_prices_and_proofs(client, accepted, supplier):  # noqa: F811
    services.report_price(accepted.lines.get(), supplier, Decimal("20"))
    services.add_proof(accepted, supplier, "invoice", SimpleUploadedFile("recu.pdf", b"%PDF"))
    rows = services.history(accepted, services.named_proofs(accepted))
    assert [r["label"].replace("\xa0", " ") for r in rows][:4] == [
        "Preuve ajoutée : facture ou reçu",
        "Prix réel annoncé « Coque (origine) » : ¥ 20,00",
        "Acceptée",
        "Envoyée",
    ]
    login_team(client, User.objects.create_superuser(phone="+22670888010", password="pw-solide-123"))
    page = _text(client.get(reverse("company:mission", args=[accepted.pk])))
    assert "Prix réel annoncé" in page and ">recu" in page


def test_supplier_adds_a_file_with_one_button(client, accepted, supplier):  # noqa: F811
    services.add_proof(accepted, supplier, "invoice", SimpleUploadedFile("recu.pdf", b"%PDF"))
    client.force_login(supplier)
    page = _text(client.get(reverse("supplier:mission", args=[accepted.pk])))
    assert page.count("data-envoi-direct") == 2 and ">recu" in page


def test_dashboard_folds_the_empty_queues(client, db):
    login_team(client, User.objects.create_superuser(phone="+22670888011", password="pw-solide-123"))
    page = _text(client.get(reverse("company:dashboard")))
    assert "Rien à traiter pour l’instant." in page and "Voir les files vides" in page


def test_only_the_administrator_sees_the_administration_link(client, db):
    link = f'href="{reverse("admin:index")}"'
    manager = User.objects.create_user(phone="+22670888012", password="pw-solide-123", role=User.Role.MANAGER)
    login_team(client, manager)
    assert link not in client.get(reverse("company:dashboard")).content.decode()
    login_team(client, User.objects.create_superuser(phone="+22670888013", password="pw-solide-123"))
    assert link in client.get(reverse("company:dashboard")).content.decode()
