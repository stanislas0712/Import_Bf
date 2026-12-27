"""Icônes : pack Vecteezy (et logo WhatsApp), via le sprite construit par `build_icons`."""

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.template import Context, Template, TemplateSyntaxError

from apps.catalogue.management.commands.build_icons import icons_needed
from apps.catalogue.templatetags.store import CATEGORY_ICONS, available_icons
from apps.catalogue.tests.outils import code_sh_de_test

TEMPLATES = list((Path(settings.BASE_DIR) / "templates").rglob("*.html"))
EMOJI = re.compile(r"[\U0001F000-\U0001FAFF☀-➿⬀-⯿⌀-⏿]")


def test_no_emoji_left_as_icon():
    offenders = [
        f"{path.name}: {char}" for path in TEMPLATES for char in EMOJI.findall(path.read_text("utf8"))
    ]
    assert offenders == []


def test_every_icon_used_exists_in_the_sprite():
    assert icons_needed(Path(settings.BASE_DIR)) - available_icons() == set()


def test_sprite_comes_from_the_vecteezy_pack():
    sprite = (Path(settings.BASE_DIR) / "static/icones/sprite.svg").read_text("utf8")
    assert "Asep Hendrayana / Vecteezy.com" in sprite
    ids = re.findall(r'<symbol id="([^"]+)"', sprite)
    assert ids and all(i.startswith("ic-") for i in ids)
    # Une seule famille d'icônes : même grille partout, sauf le logo de marque.
    boxes = dict(re.findall(r'<symbol id="ic-([^"]+)" viewBox="([^"]+)"', sprite))
    assert {name for name, box in boxes.items() if box != "0 0 24 24"} == {"whatsapp"}


@pytest.mark.django_db
def test_vecteezy_credit_is_shown(client):
    """La licence gratuite impose de citer l'auteur sur le site."""
    html = client.get("/").content.decode()
    assert "Asep Hendrayana / Vecteezy.com" in html and "https://www.vecteezy.com/" in html


def test_icon_tag_renders_sprite_reference():
    html = Template('{% load store %}{% icon "cart-shopping" "icon-sm" %}').render(Context())
    assert html == (
        '<svg class="icon icon-sm" aria-hidden="true" focusable="false">'
        '<use href="/static/icones/sprite.svg#ic-cart-shopping"></use></svg>'
    )


def test_icon_with_label_is_announced():
    html = Template('{% load store %}{% icon "check" label="En stock" %}').render(Context())
    assert 'role="img" aria-label="En stock"' in html


def test_unknown_icon_is_refused_in_test():
    with pytest.raises(TemplateSyntaxError, match="Icône inconnue"):
        Template('{% load store %}{% icon "licorne" %}').render(Context())


def test_unknown_icon_falls_back_in_production(settings, caplog):
    settings.ICONS_STRICT = False
    html = Template('{% load store %}{% icon "licorne" %}').render(Context())
    assert "#ic-tag" in html
    assert "Icône inconnue : licorne" in caplog.text


@pytest.mark.django_db
@pytest.mark.parametrize("url", ["/", "/produits/", "/c/accessoires-telephone/"])
def test_no_icon_name_shown_as_text(client, url, pricing_params, supplier, category):
    from django.core.files.uploadedfile import SimpleUploadedFile

    from apps.catalogue.models import Product, ProductImage
    from apps.catalogue.services import change_status

    product = Product.objects.create(
        hs_code=code_sh_de_test(),
        supplier=supplier,
        name_original="Case",
        name="Coque",
        price_cny=10,
        weight_kg=0.2,
        length_cm=10,
        width_cm=8,
        height_cm=2,
        stock=10,
        category=category,
    )
    ProductImage.objects.create(product=product, image=SimpleUploadedFile("a.jpg", b"x"))
    for status in (Product.Status.IN_REVIEW, Product.Status.PRICED, Product.Status.PUBLISHED):
        change_status(product, status)
    html = client.get(url).content.decode()
    visible = re.sub(r"<svg.*?</svg>|<[^>]+>", " ", html, flags=re.S)
    words = set(re.findall(r"[a-z0-9-]+", visible))
    names = set(CATEGORY_ICONS.values()) - {"clock"}  # aussi des mots courants
    assert names & words == set()
