"""Calcul poste par poste (cahier v2, § 5) : l'exemple du cahier, à reprendre comme test automatique."""

from decimal import Decimal

import pytest

from apps.backoffice.models import DutyRate, ExchangeRate, FreightMode, FreightRate, HSCode, PricingSettings
from apps.catalogue.pricing import PricingContext, PricingError, compute_price


@pytest.fixture
def example_params(db):
    """Hypothèses de l'exemple : taux 85 ; sécurité 3 % ; commission 5 % ; transfert 2 % ;
    transport en Chine 2 CNY ; 6 000 FCFA/kg ; assurance 1 % ; droits et taxes 30 % ;
    quote-part de transit 200 FCFA ; marge 20 % ; encaissement 2,5 % ; arrondi à 25 FCFA."""
    PricingSettings.objects.create(
        supplier_commission=Decimal("0.05"),
        transfer_fee=Decimal("0.02"),
        customs_rate=Decimal("0"),
        margin_rate=Decimal("0.20"),
        default_freight_mode=FreightMode.AIR,
        rounding_step_xof=25,
        exchange_safety_rate=Decimal("0.03"),
        china_transport_cny=Decimal("2"),
        insurance_rate=Decimal("0.01"),
        transit_share_xof=Decimal("200"),
        collection_fee_rate=Decimal("0.025"),
    )
    ExchangeRate.objects.create(cny_to_xof=Decimal("85"))
    FreightRate.objects.create(
        mode=FreightMode.AIR, price_per_kg_xof=6000, transit_days_min=7, transit_days_max=10
    )
    DutyRate.objects.create(
        hs_code=HSCode.objects.create(code="85183000", label="Écouteurs"), rate=Decimal("0.30")
    )
    return PricingContext.load()


def _example(ctx, **extra):
    # 0,4 kg ; sans dimensions : le poids retenu est le poids réel.
    return compute_price(
        price_cny=Decimal("50"),
        weight_kg=Decimal("0.4"),
        dimensions_cm=(None, None, None),
        category=None,
        ctx=ctx,
        hs_code="85183000",
        **extra,
    )


def test_the_example_of_the_specification_gives_exactly_11825(example_params):
    result = _example(example_params)
    postes = {p["code"]: p["xof"] for p in result.breakdown["postes"]}
    assert postes == {
        "goods": "4377.50",
        "commission": "218.88",
        "transfer": "91.93",
        "china_transport": "175.10",
        "freight": "2400.00",
        "insurance": "43.78",
        "duties": "2098.91",
        "transit": "200.00",
        "cost": "9606.09",
        "margin": "1921.22",
        "collection": "295.57",
        "raw_price": "11822.88",
    }
    assert result.breakdown["customs_value_xof"] == "6996.38"
    assert result.price_xof == 11825
    assert result.breakdown["customs_source"] == "hs_code"


def test_only_the_final_price_is_rounded(example_params):
    """Les postes intermédiaires gardent toutes leurs décimales : 9 606,09 exactement, et non la
    somme des montants affichés arrondis au centime (9 606,10)."""
    result = _example(example_params)
    shown = sum(Decimal(p["xof"]) for p in result.breakdown["postes"][:8])
    assert shown == Decimal("9606.10") and result.breakdown["cost_xof"] == "9606.09"


def test_product_china_transport_overrides_the_default(example_params):
    assert _example(example_params, china_transport_cny=Decimal("0")).breakdown["china_transport_cny"] == "0"


def test_hs_code_without_duty_rate_cannot_be_priced(example_params):
    with pytest.raises(PricingError, match="code SH 99999999"):
        compute_price(
            price_cny=Decimal("50"),
            weight_kg=Decimal("0.4"),
            dimensions_cm=(None, None, None),
            category=None,
            ctx=example_params,
            hs_code="99999999",
        )


# --- Écran « Prix et paramètres » (espace entreprise) -----------------------------------------


def _team(client, *functions, phone="+22670000700"):
    from apps.comptes.tests.outils import entreprise, login_team

    return login_team(client, entreprise(phone, *functions))


def test_pricing_screen_shows_current_values_and_refuses_without_rights(client, example_params):
    from apps.comptes.groupes import COMMANDES, COMPTABLE

    assert client.get("/entreprise/prix/").status_code == 302  # anonyme : connexion
    _team(client, COMMANDES)
    assert client.get("/entreprise/prix/").status_code == 403
    client.logout()
    _team(client, COMPTABLE, phone="+22670000701")  # « prix » en lecture
    page = client.get("/entreprise/prix/").content.decode()
    assert "85183000" in page and "30 %" in page
    response = client.post(
        "/entreprise/prix/", {"kind": "taux", "taux-cny_to_xof": "90", "taux-note": "Essai"}
    )
    assert response.status_code == 403
    assert ExchangeRate.objects.count() == 1


def test_new_rate_is_added_as_a_dated_version(client, example_params):
    """RG-PRX-01 : une nouvelle version, jamais une modification ; l'ancienne reste."""
    from apps.comptes.groupes import COMMERCIAL

    _team(client, COMMERCIAL)
    old = ExchangeRate.current()
    response = client.post("/entreprise/prix/", {"kind": "taux", "taux-cny_to_xof": "86", "taux-note": ""})
    assert response.status_code == 200 and ExchangeRate.objects.count() == 1  # motif obligatoire
    client.post("/entreprise/prix/", {"kind": "taux", "taux-cny_to_xof": "86", "taux-note": "Banque"})
    assert ExchangeRate.objects.count() == 2
    assert ExchangeRate.current().cny_to_xof == Decimal("86")
    old.refresh_from_db()
    assert old.cny_to_xof == Decimal("85")


def test_new_hs_code_comes_with_its_rate(client, example_params):
    from apps.comptes.groupes import COMMERCIAL

    _team(client, COMMERCIAL)
    client.post(
        "/entreprise/prix/",
        {"kind": "code_sh", "code_sh-code": "6403", "code_sh-label": "Chaussures", "code_sh-rate": "0.35"},
    )
    hs = HSCode.objects.get(code="6403")
    assert DutyRate.current(hs_code=hs).rate == Decimal("0.35")


def test_simulation_gives_the_example_price(client, example_params):
    from apps.comptes.groupes import COMPTABLE

    _team(client, COMPTABLE)
    hs = HSCode.objects.get(code="85183000")
    page = client.get(
        "/entreprise/prix/simulation/", {"price_cny": "50", "weight_kg": "0.4", "hs_code": hs.pk}
    ).content.decode()
    assert "11 825 FCFA" in page and "9 606,09 FCFA" in page
