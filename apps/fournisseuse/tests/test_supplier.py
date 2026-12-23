import io
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook
from PIL import Image

from apps.catalogue.models import Product
from apps.comptes.models import User
from apps.fournisseuse import excel

S = Product.Status


def _photo(name="p.jpg"):
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), "orange").save(buf, "JPEG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/jpeg")


def _data(**extra):
    data = {
        "name_original": "Earbuds",
        "description_original": "BT 5.3",
        "price_cny": "28",
        "weight_kg": "0.12",
        "length_cm": "9",
        "width_cm": "7",
        "height_cm": "4",
        "min_order_qty": "1",
        "stock": "300",
        "v-TOTAL_FORMS": "1",
        "v-INITIAL_FORMS": "0",
        "v-0-label_original": "White",
        "v-0-stock": "10",
    }
    data.update(extra)
    return data


@pytest.fixture
def supplier(db):
    return User.objects.create_user(phone="+8613800000009", password="pw-12345678", role=User.Role.SUPPLIER)


@pytest.fixture
def sclient(client, supplier):
    client.force_login(supplier)
    return client


def test_client_role_is_refused(client, db):
    client.force_login(User.objects.create_user(phone="+22670000099"))
    assert client.get("/fournisseuse/").status_code == 403


def test_anonymous_redirected_to_login(client, db):
    assert client.get("/fournisseuse/").url.startswith("/fournisseuse/login/")


def test_client_cannot_log_in_to_supplier_space(client, db):
    User.objects.create_user(phone="+22670000098", password="pw-12345678")
    response = client.post("/fournisseuse/login/", {"username": "+22670000098", "password": "pw-12345678"})
    assert response.status_code == 200
    assert "_auth_user_id" not in client.session


def test_login_locked_after_failures(client, supplier):
    for _ in range(5):
        client.post("/fournisseuse/login/", {"username": supplier.phone, "password": "wrong"})
    response = client.post("/fournisseuse/login/", {"username": supplier.phone, "password": "pw-12345678"})
    assert "_auth_user_id" not in client.session
    assert "Too many attempts" in response.content.decode()


def test_create_product_with_photo_and_variant(sclient, supplier):
    response = sclient.post("/fournisseuse/products/new/", {**_data(), "photos": _photo()})
    assert response.status_code == 302
    product = Product.objects.get(supplier=supplier)
    assert product.status == S.PROPOSED
    assert product.images.get().image.name.endswith(".webp")
    assert product.variants.get().label_original == "White"


def test_photo_is_required(sclient, supplier):
    response = sclient.post("/fournisseuse/products/new/", _data())
    assert response.status_code == 200
    assert not Product.objects.exists()


def test_fake_image_is_refused(sclient):
    fake = SimpleUploadedFile("x.jpg", b"not an image", content_type="image/jpeg")
    sclient.post("/fournisseuse/products/new/", {**_data(), "photos": fake})
    assert not Product.objects.exists()


@pytest.fixture
def product(supplier):
    return Product.objects.create(
        supplier=supplier,
        name_original="Shoes",
        price_cny=Decimal("50"),
        weight_kg=Decimal("0.7"),
        price_xof=12345,
        estimated_cost_xof=9999,
    )


def test_supplier_never_sees_sale_price(sclient, product):
    for url in ("/fournisseuse/", f"/fournisseuse/products/{product.pk}/"):
        html = sclient.get(url).content.decode()
        assert "12345" not in html and "12 345" not in html and "9999" not in html


def test_cannot_touch_other_suppliers_product(client, product):
    other = User.objects.create_user(phone="+8613800000010", password="x", role=User.Role.SUPPLIER)
    client.force_login(other)
    assert client.get(f"/fournisseuse/products/{product.pk}/").status_code == 404
    assert client.post(f"/fournisseuse/products/{product.pk}/stock/", {"stock": 0}).status_code == 404


def test_published_product_not_editable_but_stock_is(sclient, product):
    product.status = S.PUBLISHED
    product.save()
    assert sclient.get(f"/fournisseuse/products/{product.pk}/edit/").status_code == 302
    sclient.post(f"/fournisseuse/products/{product.pk}/stock/", {"stock": "7"})
    product.refresh_from_db()
    assert product.stock == 7


def test_out_of_stock_suspends(sclient, product):
    product.status = S.PUBLISHED
    product.save()
    sclient.post(f"/fournisseuse/products/{product.pk}/out-of-stock/")
    product.refresh_from_db()
    assert product.status == S.SUSPENDED and product.stock == 0


def test_rejected_product_resubmitted_on_save(sclient, product):
    product.status = S.REJECTED
    product.status_reason = "Photos floues"
    product.save()
    product.images.create(image=SimpleUploadedFile("a.webp", b"x"))
    sclient.post(f"/fournisseuse/products/{product.pk}/edit/", _data(**{"v-TOTAL_FORMS": "0"}))
    product.refresh_from_db()
    assert product.status == S.PROPOSED and product.status_reason == ""


def test_product_sent_back_then_corrected_is_no_longer_to_fix(sclient, product):
    product.status_reason = "Photos floues"
    product.save()
    product.images.create(image=SimpleUploadedFile("a.webp", b"x"))
    assert sclient.get("/fournisseuse/").context["to_fix"] == 1
    sclient.post(f"/fournisseuse/products/{product.pk}/edit/", _data(**{"v-TOTAL_FORMS": "0"}))
    assert sclient.get("/fournisseuse/").context["to_fix"] == 0


def _xlsx(rows):
    wb = Workbook()
    ws = wb.active
    ws.append([label for _, label in excel.COLUMNS])
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return SimpleUploadedFile("p.xlsx", buf.getvalue())


def test_excel_template_downloads(sclient):
    response = sclient.get("/fournisseuse/products/import/template.xlsx")
    assert response.status_code == 200 and response.content[:2] == b"PK"


def test_excel_import_creates_proposals(sclient, supplier):
    file = _xlsx([excel.EXAMPLE, ["Cap", "", 10, 0.1, 20, 20, 10, 5, 100, None]])
    response = sclient.post("/fournisseuse/products/import/", {"file": file})
    assert response.status_code == 302
    assert Product.objects.filter(supplier=supplier, status=S.PROPOSED).count() == 2
    assert Product.objects.get(name_original=excel.EXAMPLE[0]).variants.count() == 2


def test_excel_import_is_all_or_nothing(sclient):
    file = _xlsx([excel.EXAMPLE, ["Bad row", "", "abc", 0.1, 20, 20, 10, 5, 100, None]])
    response = sclient.post("/fournisseuse/products/import/", {"file": file})
    assert response.status_code == 200
    assert "Row 3" in response.content.decode()
    assert not Product.objects.exists()


@pytest.mark.parametrize(
    ("back", "expected"),
    [
        ("https://evil.example.com/phish", "/fournisseuse/"),
        ("//evil.example.com/phish", "/fournisseuse/"),
        ("/fournisseuse/products/{pk}/", "/fournisseuse/products/{pk}/"),
    ],
)
def test_stock_update_only_redirects_within_the_site(sclient, supplier, back, expected):
    product = Product.objects.create(
        supplier=supplier, name_original="Case", price_cny=Decimal("10"), weight_kg=Decimal("0.1")
    )
    response = sclient.post(
        f"/fournisseuse/products/{product.pk}/stock/", {"stock": "5", "back": back.format(pk=product.pk)}
    )
    assert response.status_code == 302
    assert response.url == expected.format(pk=product.pk)


def _zip_bomb():
    """Archive minuscule qui se décompresse en 60 Mo (au-delà de la limite de 50 Mo)."""
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/sharedStrings.xml", b"A" * (60 * 1024 * 1024))
    return SimpleUploadedFile("bomb.xlsx", buffer.getvalue())


def test_excel_zip_bomb_is_refused_before_opening(supplier):
    """Audit L2 : la taille décompressée est contrôlée avant openpyxl."""
    upload = _zip_bomb()
    assert upload.size < 1024 * 1024
    with pytest.raises(excel.ImportError_, match="too large once unzipped"):
        excel.import_products(upload, supplier)
    assert not Product.objects.filter(supplier=supplier).exists()


def test_excel_not_a_zip_is_refused(supplier):
    with pytest.raises(excel.ImportError_, match="Unreadable"):
        excel.import_products(SimpleUploadedFile("x.xlsx", b"not a zip"), supplier)
