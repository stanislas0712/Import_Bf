from decimal import Decimal

import pytest

from apps.backoffice.models import FreightMode, FreightRate
from apps.catalogue.models import Category
from apps.catalogue.pricing import PricingContext, PricingError, compute_price, freight_per_unit


def _price(category, ctx, **kwargs):
    params = {"price_cny": Decimal("100"), "weight_kg": Decimal("0.5"), "dimensions_cm": (20, 15, 10)}
    params.update(kwargs)
    return compute_price(category=category, ctx=ctx, **params)


@pytest.mark.django_db
def test_formula_matches_hand_calculation(pricing_params, category):
    # goods = 100 × 1,05 × 85 × 1,02 = 9 103,50
    # F     = max(0,5 kg ; 3 000 cm³ / 6 000 = 0,5 kg) × 6 000 = 3 000
    # coût  = (9 103,50 + 3 000) × 1,10 = 13 313,85 → 13 314
    # prix  = 13 313,85 × 1,25 = 16 642,31 → arrondi à 50 au-dessus = 16 650
    result = _price(category, PricingContext.load())
    assert result.cost_xof == 13_314
    assert result.price_xof == 16_650
    assert (result.days_min, result.days_max) == (12, 15)
    assert result.breakdown["goods_xof"] == "9103.50"


@pytest.mark.django_db
def test_air_freight_uses_volumetric_weight_when_larger(pricing_params):
    rate = FreightRate.current(mode=FreightMode.AIR)
    # 40 × 30 × 20 = 24 000 cm³ → 4 kg volumétriques > 0,5 kg réels
    assert freight_per_unit(Decimal("0.5"), (40, 30, 20), rate) == Decimal("24000")


@pytest.mark.django_db
def test_air_freight_without_dimensions_uses_real_weight(pricing_params):
    rate = FreightRate.current(mode=FreightMode.AIR)
    assert freight_per_unit(Decimal("2"), (None, None, None), rate) == Decimal("12000")


@pytest.mark.django_db
def test_sea_freight_uses_volume(pricing_params):
    rate = FreightRate.current(mode=FreightMode.SEA)
    # 0,024 m³ × 300 000 = 7 200
    assert freight_per_unit(Decimal("0.5"), (40, 30, 20), rate) == Decimal("7200")


@pytest.mark.django_db
def test_sea_freight_requires_dimensions(pricing_params):
    rate = FreightRate.current(mode=FreightMode.SEA)
    with pytest.raises(PricingError):
        freight_per_unit(Decimal("0.5"), (None, 10, 10), rate)


@pytest.mark.django_db
def test_category_overrides_are_inherited(pricing_params):
    parent = Category.objects.create(name="Électronique", slug="electronique", customs_rate=Decimal("0.20"))
    child = Category.objects.create(name="Chargeurs", slug="chargeurs", parent=parent)
    result = _price(child, PricingContext.load())
    assert result.breakdown["d"] == "0.2000"
    assert result.breakdown["m"] == "0.2500"


@pytest.mark.django_db
def test_latest_version_of_settings_is_used(pricing_params, category):
    from apps.backoffice.models import ExchangeRate

    ExchangeRate.objects.create(cny_to_xof=Decimal("90"))
    assert _price(category, PricingContext.load()).breakdown["T"] == "90.0000"


@pytest.mark.django_db
def test_missing_settings_raise_clear_error(category):
    with pytest.raises(PricingError, match="paramètres de prix"):
        PricingContext.load()
