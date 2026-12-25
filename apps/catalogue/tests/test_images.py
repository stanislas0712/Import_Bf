import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from PIL import Image

from apps.catalogue.images import to_webp
from apps.catalogue.models import ProductImage


def _upload(name, size, fmt):
    buffer = io.BytesIO()
    Image.new("RGB", size, (200, 80, 20)).save(buffer, fmt)
    return SimpleUploadedFile(name, buffer.getvalue())


def _dimensions(field):
    field.open("rb")
    try:
        return Image.open(field).size
    finally:
        field.close()


@pytest.mark.django_db
def test_admin_upload_is_converted_and_gets_a_thumbnail(product):
    """Une photo ajoutée hors espace gestionnaire (admin) est aussi convertie."""
    image = ProductImage.objects.create(product=product, image=_upload("big.png", (2400, 1800), "PNG"))
    assert image.image.name.endswith(".webp")
    assert max(_dimensions(image.image)) == 1200
    assert max(_dimensions(image.thumbnail)) == 600
    assert "/thumbs/" in image.thumb_url


@pytest.mark.django_db
def test_supplier_webp_is_not_compressed_twice(product):
    converted = to_webp(_upload("photo.jpg", (2000, 1000), "JPEG"))
    original = converted.read()
    image = ProductImage.objects.create(product=product, image=converted)
    image.image.open("rb")
    assert image.image.read() == original
    image.image.close()


@pytest.mark.django_db
def test_unreadable_photo_is_kept_without_thumbnail(product):
    image = ProductImage.objects.create(product=product, image=SimpleUploadedFile("a.jpg", b"x"))
    assert not image.thumbnail
    assert image.thumb_url == image.image.url


@pytest.mark.django_db
def test_backfill_command_creates_missing_thumbnails(product):
    image = ProductImage.objects.create(product=product, image=_upload("a.png", (800, 800), "PNG"))
    ProductImage.objects.filter(pk=image.pk).update(thumbnail="")
    call_command("make_thumbnails")
    image.refresh_from_db()
    assert image.thumbnail and max(_dimensions(image.thumbnail)) == 600


@pytest.mark.django_db
def test_catalog_cards_use_thumbnails(client, pricing_params, product):
    from apps.catalogue.models import Product
    from apps.catalogue.services import change_status

    ProductImage.objects.create(product=product, image=_upload("a.png", (1600, 1600), "PNG"))
    for status in (Product.Status.IN_REVIEW, Product.Status.PRICED, Product.Status.PUBLISHED):
        change_status(product, status)
    html = client.get("/produits/").content.decode()
    assert "/thumbs/" in html


# --- Aucune image générée : emplacement neutre tant que le gestionnaire n'a pas envoyé de photo --


@pytest.mark.django_db
def test_publishing_still_requires_a_photo(pricing_params, product):
    from apps.catalogue.services import TransitionError, change_status

    change_status(product, product.Status.IN_REVIEW)
    change_status(product, product.Status.PRICED)
    with pytest.raises(TransitionError, match="au moins une photo"):
        change_status(product, product.Status.PUBLISHED)


@pytest.mark.django_db
def test_product_without_photo_shows_placeholder(client, pricing_params, product):
    from apps.catalogue.services import change_status

    change_status(product, product.Status.IN_REVIEW)
    change_status(product, product.Status.PRICED)
    change_status(product, product.Status.PUBLISHED, require_photo=False)
    for url in ("/produits/", f"/p/{product.slug}/"):
        html = client.get(url).content.decode()
        assert "Photo à venir" in html
        assert "#ic-image" in html


@pytest.mark.django_db
def test_seed_demo_creates_no_image(settings):
    settings.DEBUG = True
    call_command("seed_demo")
    assert ProductImage.objects.count() == 0


# --- Cartes et galerie : photos carrées qui défilent --------------------------------------


@pytest.mark.django_db
def test_card_slides_through_the_photos_but_loads_only_the_first(client, pricing_params, product):
    from apps.catalogue.services import change_status

    for i in range(6):
        ProductImage.objects.create(product=product, image=_upload(f"{i}.png", (900, 900), "PNG"), position=i)
    for status in (product.Status.IN_REVIEW, product.Status.PRICED, product.Status.PUBLISHED):
        change_status(product, status)
    html = client.get("/produits/").content.decode()
    assert html.count("data-src=") == 3  # 4 photos au plus, les 3 suivantes chargées à la demande
    page = client.get(f"/p/{product.slug}/").content.decode()
    assert (
        page.count('aria-label="Photo ') == 6 + 3 + 2
    )  # 6 vignettes, précédente, suivante, plein écran ; flèches de la visionneuse


@pytest.mark.django_db
def test_thumbnails_can_be_rebuilt_after_a_size_change(product):
    image = ProductImage.objects.create(product=product, image=_upload("a.png", (900, 900), "PNG"))
    old = image.thumbnail.name
    call_command("make_thumbnails", "--all")
    image.refresh_from_db()
    assert max(_dimensions(image.thumbnail)) == 600
    assert image.thumbnail.name == old or not image.thumbnail.storage.exists(old)
