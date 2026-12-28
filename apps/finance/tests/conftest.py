from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.comptes.groupes import COMPTABLE
from apps.comptes.tests.outils import entreprise
from apps.expeditions.tests.conftest import (  # noqa: F401  (fixtures et outils)
    bought_mission,
    logistics,
    make_product,
    other_supplier,
    pack,
    paid_order,
    photo,
    pricing_params,
    product,
    ship_and_clear,
    supplier,
    team,
    tomorrow,
)


def receipt(name="facture.pdf"):
    return SimpleUploadedFile(name, b"%PDF-1.4 facture")


def detail(**postes):
    """Détail figé d'une ligne (RG-PRX-06), par unité : postes prévus en FCFA."""
    return {
        "version": 2,
        "postes": [{"code": code, "label": code, "xof": str(Decimal(v))} for code, v in postes.items()],
    }


@pytest.fixture
def accountant(db):
    return entreprise("+22670700001", COMPTABLE, email="compta@agence.test")
