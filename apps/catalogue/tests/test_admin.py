import pytest

from apps.catalogue.models import Product
from apps.comptes.models import User
from apps.comptes.tests.outils import login_team


@pytest.fixture
def admin_client(client, db):
    admin = User.objects.create_superuser(phone="+22670000099", password="s3cret-pass")
    login_team(client, admin)
    return client


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url",
    [
        "/admin/catalog/product/",
        "/admin/catalog/product/add/",
        "/admin/catalog/category/add/",
        "/admin/backoffice/pricingsettings/add/",
        "/admin/backoffice/exchangerate/",
        "/admin/backoffice/freightrate/add/?mode=sea",
    ],
)
def test_admin_pages_render(admin_client, pricing_params, url):
    assert admin_client.get(url).status_code == 200


@pytest.mark.django_db
def test_admin_actions_move_product_through_workflow(admin_client, pricing_params, product):
    url = "/admin/catalog/product/"
    for action in ("to_in_review", "to_priced"):
        admin_client.post(url, {"action": action, "_selected_action": [product.pk]})
    product.refresh_from_db()
    assert product.status == Product.Status.PRICED
    assert admin_client.get(f"{url}{product.pk}/change/").status_code == 200


@pytest.mark.django_db
def test_settings_cannot_be_edited_in_place(admin_client, pricing_params):
    from apps.backoffice.models import PricingSettings

    pk = PricingSettings.current().pk
    response = admin_client.post(f"/admin/backoffice/pricingsettings/{pk}/change/", {"margin_rate": "0.9"})
    assert response.status_code == 403
    assert PricingSettings.current().margin_rate != 0.9
