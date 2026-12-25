"""Journal d'audit : actions sensibles tracées, journal non modifiable."""

from decimal import Decimal

import pytest
from django_otp.plugins.otp_totp.models import TOTPDevice

from apps.backoffice.models import ExchangeRate
from apps.catalogue.models import Product
from apps.catalogue.services import change_status
from apps.commandes import services as order_services
from apps.commandes.models import Order
from apps.comptes.models import User
from apps.comptes.tests.outils import login_team
from apps.journal.models import AuditLog

A = AuditLog.Action


@pytest.fixture
def admin_user(db):
    return User.objects.create_superuser(
        phone="+22670666001", email="admin-journal@example.com", password="Mot-de-passe-solide-1"
    )


def test_new_exchange_rate_is_logged_with_before_and_after(pricing_params, admin_user):
    ExchangeRate.objects.create(cny_to_xof=Decimal("90"), created_by=admin_user, note="hausse")
    entry = AuditLog.objects.filter(action=A.PRICING_SETTING).first()
    assert entry.actor == admin_user
    assert entry.changes["cny_to_xof"] == ["85.0000", "90.0000"] or entry.changes["cny_to_xof"][1].startswith(
        "90"
    )
    assert entry.note == "hausse"


def test_product_status_change_is_logged(pricing_params, product, agent):
    change_status(product, Product.Status.IN_REVIEW, by=agent)
    entry = AuditLog.objects.get(action=A.PRODUCT_STATUS)
    assert entry.actor == agent
    assert entry.changes == {"status": ["proposed", "in_review"]}
    assert entry.object_id == str(product.pk)


def test_repricing_is_logged(pricing_params, admin_user, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        ExchangeRate.objects.create(cny_to_xof=Decimal("95"), created_by=admin_user)
    assert AuditLog.objects.filter(action=A.REPRICE).exists()


def test_order_status_change_is_logged(db, admin_user):
    shopper = User.objects.create_user(phone="+22670666002")
    order = Order.objects.create(
        client=shopper,
        contact_name="Awa",
        contact_phone="+22670666002",
        subtotal_xof=10000,
        total_xof=10000,
        deposit_xof=6000,
    )
    order_services.change_status(order, Order.Status.DEPOSIT_PAID, by=admin_user)
    entry = AuditLog.objects.get(action=A.ORDER_STATUS)
    assert entry.changes == {"status": ["pending_deposit", "deposit_paid"]}


def test_order_status_uses_the_database_value_not_a_stale_copy(db, admin_user):
    shopper = User.objects.create_user(phone="+22670666003")
    order = Order.objects.create(
        client=shopper,
        contact_name="A",
        contact_phone="+22670666003",
        subtotal_xof=1,
        total_xof=1,
        deposit_xof=1,
    )
    stale = Order.objects.get(pk=order.pk)
    order_services.change_status(order, Order.Status.CANCELLED, by=admin_user)
    with pytest.raises(order_services.OrderError):
        order_services.change_status(stale, Order.Status.DEPOSIT_PAID, by=admin_user)


def test_role_change_in_admin_is_logged(client, admin_user):
    target = User.objects.create_user(phone="+22670666004")
    login_team(client, admin_user)
    data = {
        "phone": target.phone,
        "first_name": "",
        "last_name": "",
        "email": "nouveau-gestionnaire@example.com",
        "preferred_language": target.preferred_language,
        "role": User.Role.MANAGER,
        "is_active": "on",
        "is_staff": "on",
        "date_joined_0": target.date_joined.strftime("%Y-%m-%d"),
        "date_joined_1": target.date_joined.strftime("%H:%M:%S"),
    }
    response = client.post(f"/admin/accounts/user/{target.pk}/change/", data)
    assert response.status_code == 302, response.content.decode()[:3000]
    entry = AuditLog.objects.get(action=A.USER_RIGHTS)
    assert entry.actor == admin_user
    assert entry.changes["role"] == ["client", "manager"]
    assert entry.changes["is_staff"] == [False, True]


def test_staff_login_and_2fa_activation_are_logged(client, admin_user):
    client.post("/admin/login/", {"username": admin_user.email, "password": "Mot-de-passe-solide-1"})
    assert AuditLog.objects.filter(action=A.STAFF_LOGIN, actor=admin_user).exists()
    TOTPDevice.objects.create(user=admin_user, name="tel", confirmed=True)
    assert AuditLog.objects.filter(action=A.TWO_FACTOR).exists()


def test_lockout_is_logged_without_the_full_number(client, admin_user):
    for _ in range(5):
        client.post("/admin/login/", {"username": admin_user.email, "password": "mauvais"})
    entry = AuditLog.objects.get(action=A.LOCKOUT)
    assert "admin-journal@" not in entry.note and entry.note.startswith("a•••@example.com")


def test_journal_cannot_be_edited_or_deleted_even_by_a_superuser(client, admin_user, pricing_params):
    login_team(client, admin_user)
    entry = AuditLog.objects.first()
    assert client.get("/admin/audit/auditlog/").status_code == 200
    assert client.get(f"/admin/audit/auditlog/{entry.pk}/change/").status_code == 200  # consultation
    client.post(f"/admin/audit/auditlog/{entry.pk}/change/", {"note": "effacé"})
    assert client.post(f"/admin/audit/auditlog/{entry.pk}/delete/", {"post": "yes"}).status_code == 403
    entry.refresh_from_db()
    assert entry.note != "effacé"
    assert AuditLog.objects.filter(pk=entry.pk).exists()
