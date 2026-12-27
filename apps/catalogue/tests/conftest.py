from decimal import Decimal

import pytest

from apps.backoffice.models import ExchangeRate, FreightMode, FreightRate, PricingSettings
from apps.catalogue.models import Category, Product
from apps.comptes.groupes import CATALOGUE
from apps.comptes.models import User
from apps.comptes.tests.outils import entreprise


@pytest.fixture(autouse=True)
def _media_root(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


@pytest.fixture
def pricing_params(db):
    """c = 5 %, t = 2 %, d = 10 %, m = 25 %, 1 CNY = 85 FCFA, aérien 6 000 FCFA/kg."""
    PricingSettings.objects.create(
        supplier_commission=Decimal("0.05"),
        transfer_fee=Decimal("0.02"),
        customs_rate=Decimal("0.10"),
        margin_rate=Decimal("0.25"),
        default_freight_mode=FreightMode.AIR,
        rounding_step_xof=50,
        processing_days=5,
    )
    ExchangeRate.objects.create(cny_to_xof=Decimal("85"))
    FreightRate.objects.create(
        mode=FreightMode.AIR, price_per_kg_xof=6000, transit_days_min=7, transit_days_max=10
    )
    FreightRate.objects.create(
        mode=FreightMode.SEA, price_per_cbm_xof=300_000, transit_days_min=45, transit_days_max=60
    )


@pytest.fixture
def supplier(db):
    return entreprise("+8613800000000", CATALOGUE)


@pytest.fixture
def agent(db):
    # Vérifie et publie les fiches : l'administrateur.
    return User.objects.create_user(phone="+22670000010", role=User.Role.ADMIN)


@pytest.fixture
def category(db):
    return Category.objects.create(name="Accessoires de téléphone", slug="accessoires-telephone")


@pytest.fixture
def product(supplier, category):
    return Product.objects.create(
        supplier=supplier,
        name_original="Phone case",
        price_cny=Decimal("100"),
        weight_kg=Decimal("0.5"),
        length_cm=20,
        width_cm=15,
        height_cm=10,
        stock=50,
        name="Coque de téléphone",
        category=category,
    )
