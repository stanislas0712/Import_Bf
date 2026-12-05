"""Renvoi et refus d'une fiche : motif obligatoire, visible par la fournisseuse."""

import pytest

from apps.catalogue.models import Product
from apps.catalogue.services import TransitionError, change_status
from apps.comptes.models import User
from apps.comptes.tests.outils import login_team

S = Product.Status
URL = "/admin/catalog/product/"


@pytest.fixture
def team(client, db):
    return login_team(client, User.objects.create_superuser(phone="+22670777001", password="pw-solide-123"))


@pytest.mark.parametrize("to_status", [S.PROPOSED, S.REJECTED])
def test_service_refuses_a_send_back_or_rejection_without_reason(product, agent, to_status):
    change_status(product, S.IN_REVIEW, by=agent)
    with pytest.raises(TransitionError, match="motif"):
        change_status(product, to_status, by=agent, note="   ")
    product.refresh_from_db()
    assert product.status == S.IN_REVIEW


def test_admin_action_asks_for_the_reason_first(team, product):
    change_status(product, S.IN_REVIEW)
    response = team.post(URL, {"action": "to_proposed_with_reason", "_selected_action": [product.pk]})
    assert response.status_code == 200
    assert "Motif" in response.content.decode()
    product.refresh_from_db()
    assert product.status == S.IN_REVIEW


def test_empty_reason_is_refused(team, product):
    change_status(product, S.IN_REVIEW)
    data = {"action": "to_rejected_with_reason", "_selected_action": [product.pk], "apply": "1", "reason": ""}
    response = team.post(URL, data)
    assert response.status_code == 200
    product.refresh_from_db()
    assert product.status == S.IN_REVIEW


def test_send_back_with_reason_is_shown_to_the_supplier(team, product, supplier, client):
    change_status(product, S.IN_REVIEW)
    data = {
        "action": "to_proposed_with_reason",
        "_selected_action": [product.pk],
        "apply": "1",
        "reason": "Photos floues, merci d'en envoyer de nettes.",
    }
    assert team.post(URL, data).status_code == 302
    product.refresh_from_db()
    assert product.status == S.PROPOSED
    assert product.status_reason == "Photos floues, merci d'en envoyer de nettes."
    assert product.status_logs.latest("created_at").note == product.status_reason
    client.force_login(supplier)
    page = client.get(f"/fournisseuse/products/{product.pk}/").content.decode()
    assert "Photos floues" in page
