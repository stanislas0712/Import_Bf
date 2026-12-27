from decimal import Decimal

import pytest
from django.utils import timezone

from apps.catalogue.models import Category, Product, ProductVariant
from apps.catalogue.tests.conftest import HS_TEST, pricing_params  # noqa: F401  (fixture)
from apps.commandes.models import Order, OrderItem, OrderStatusLog
from apps.comptes.groupes import COMMANDES
from apps.comptes.models import User
from apps.comptes.tests.outils import client_verifie, entreprise


@pytest.fixture
def supplier(db):
    return User.objects.create_user(
        phone="+8613800300001", role=User.Role.SUPPLIER, email="li@fournisseur.test", first_name="Li"
    )


@pytest.fixture
def other_supplier(db):
    return User.objects.create_user(
        phone="+8613800300002", role=User.Role.SUPPLIER, email="wang@fournisseur.test"
    )


@pytest.fixture
def team(db):
    return entreprise("+22670300001", COMMANDES, email="commandes@agence.test")


def make_product(supplier, name="Coque", price_cny="20", **extra):
    category, _ = Category.objects.get_or_create(name="Accessoires", slug="accessoires")
    return Product.objects.create(
        supplier=supplier,
        name_original=f"{name} (origine)",
        name=name,
        price_cny=Decimal(price_cny),
        weight_kg=Decimal("0.2"),
        category=category,
        hs_code=HS_TEST,
        status=Product.Status.PUBLISHED,
        price_xof=3_000,
        **extra,
    )


@pytest.fixture
def product(supplier, pricing_params):  # noqa: F811
    return make_product(supplier)


@pytest.fixture
def variant(product):
    return ProductVariant.objects.create(product=product, label="Noir", label_original="Black")


_phones = iter(range(10_000, 99_999))


def paid_order(product, quantity, *, variant=None, status=Order.Status.PAID, client=None, when=None):
    """Commande payée (statut et trace « Payée »), sans passer par l'agrégateur."""
    client = client or client_verifie(f"+226700{next(_phones):05d}")
    order = Order.objects.create(
        client=client,
        contact_name="Awa",
        contact_phone=client.phone,
        subtotal_xof=3_000 * quantity,
        total_xof=3_000 * quantity,
        status=status,
    )
    OrderItem.objects.create(
        order=order,
        product=product,
        variant=variant,
        product_name=product.name,
        variant_label=str(variant) if variant else "",
        unit_price_xof=3_000,
        quantity=quantity,
    )
    if status != Order.Status.PENDING_PAYMENT:
        log = OrderStatusLog.objects.create(order=order, from_status="pending_payment", to_status="paid")
        if when is not None:
            OrderStatusLog.objects.filter(pk=log.pk).update(created_at=when)
    return order


@pytest.fixture
def tomorrow():
    return timezone.localdate() + timezone.timedelta(days=1)
