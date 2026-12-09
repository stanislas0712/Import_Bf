"""Icônes : Bootstrap Icons uniquement, via le sprite construit par `build_icons`."""

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.template import Context, Template, TemplateSyntaxError

from apps.catalogue.management.commands.build_icons import icons_needed
from apps.catalogue.templatetags.store import CATEGORY_ICONS, available_icons

TEMPLATES = list((Path(settings.BASE_DIR) / "templates").rglob("*.html"))
EMOJI = re.compile(r"[\U0001F000-\U0001FAFF☀-➿⬀-⯿⌀-⏿]")


def test_no_emoji_left_as_icon():
    offenders = [
        f"{path.name}: {char}" for path in TEMPLATES for char in EMOJI.findall(path.read_text("utf8"))
    ]
    assert offenders == []


def test_every_icon_used_exists_in_the_sprite():
    assert icons_needed(Path(settings.BASE_DIR)) - available_icons() == set()


def test_sprite_is_bootstrap_icons_only():
    sprite = (Path(settings.BASE_DIR) / "static/icones/sprite.svg").read_text("utf8")
    assert "Bootstrap Icons" in sprite
    ids = re.findall(r'<symbol id="([^"]+)"', sprite)
    assert ids and all(i.startswith("bi-") for i in ids)
    assert not (Path(settings.BASE_DIR) / "static/icones/LICENSE-lucide.txt").exists()
    assert (Path(settings.BASE_DIR) / "static/icones/LICENSE-bootstrap-icons.txt").exists()


def test_icon_tag_renders_sprite_reference():
    html = Template('{% load store %}{% icon "cart3" "icon-sm" %}').render(Context())
    assert html == (
        '<svg class="icon icon-sm" aria-hidden="true" focusable="false">'
        '<use href="/static/icones/sprite.svg#bi-cart3"></use></svg>'
    )


def test_icon_with_label_is_announced():
    html = Template('{% load store %}{% icon "check-lg" label="En stock" %}').render(Context())
    assert 'role="img" aria-label="En stock"' in html


def test_unknown_icon_is_refused_in_test():
    with pytest.raises(TemplateSyntaxError, match="Icône inconnue"):
        Template('{% load store %}{% icon "licorne" %}').render(Context())


def test_unknown_icon_falls_back_in_production(settings, caplog):
    settings.ICONS_STRICT = False
    html = Template('{% load store %}{% icon "licorne" %}').render(Context())
    assert "#bi-square" in html
    assert "Icône inconnue : licorne" in caplog.text


@pytest.mark.django_db
@pytest.mark.parametrize("url", ["/", "/produits/", "/c/accessoires-telephone/"])
def test_no_icon_name_shown_as_text(client, url, pricing_params, supplier, category):
    from django.core.files.uploadedfile import SimpleUploadedFile

    from apps.catalogue.models import Product, ProductImage
    from apps.catalogue.services import change_status

    product = Product.objects.create(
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
    names = set(CATEGORY_ICONS.values()) - {"phone", "watch", "stars", "bag"}  # aussi des mots courants
    assert names & words == set()
