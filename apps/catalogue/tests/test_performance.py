"""Performance : budget JS + CSS, mode léger, images (srcset, priorité), animations sobres."""

import gzip
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.staticfiles import finders

from apps.catalogue.models import ProductImage

from .test_images import _upload

BUDGET = 100 * 1024  # octets gzip de JS + CSS par page (hors images et polices)
BASE = Path(settings.BASE_DIR)


def _weight(html: str) -> int:
    assets = re.findall(r'<(?:script|link)[^>]+(?:src|href)="/static/([^"]+\.(?:js|css))"', html)
    assert assets
    return sum(len(gzip.compress(Path(finders.find(a)).read_bytes(), 9)) for a in assets)


@pytest.mark.django_db
@pytest.mark.parametrize("url", ["/", "/produits/"])
def test_home_and_catalogue_stay_under_the_budget(client, pricing_params, product, url):
    assert _weight(client.get(url).content.decode()) <= BUDGET


def test_lite_mode_is_detected_before_the_page_is_drawn():
    theme = (BASE / "interface/js/theme.js").read_text("utf8")
    assert "saveData" in theme and "effectiveType" in theme and "deviceMemory" in theme
    assert "skipTransition" in theme  # pas de transition entre les pages en mode léger
    css = (BASE / "interface/css/components.css").read_text("utf8")
    assert ":root[data-lite] *" in css and "animation: none !important" in css


def test_page_scripts_respect_lite_mode():
    for name in ("accueil.js", "panier.js"):
        assert 'from "./leger.js"' in (BASE / "interface/js" / name).read_text("utf8"), name
    assert "data-lite" in (BASE / "interface/js/photos.js").read_text("utf8")


def test_infinite_animations_only_move_transform_or_opacity():
    # Une animation infinie sur box-shadow, width… redessine la page en continu.
    for path in (BASE / "interface/css").rglob("*.css"):
        css = path.read_text("utf8")
        for name in re.findall(r"animation:\s*([\w-]+)[^;]*infinite", css):
            frames = re.search(rf"@keyframes {name}\s*{{(.*?)}}\s*}}", css, re.S)
            body = frames.group(1) if frames else ""
            assert not re.search(r"box-shadow|width|height|margin|top:|left:", body), (path.name, name)


@pytest.mark.django_db
def test_product_photo_has_srcset_and_high_priority(client, pricing_params, product):
    from apps.catalogue.services import change_status

    for i in range(2):
        ProductImage.objects.create(product=product, image=_upload(f"{i}.png", (900, 900), "PNG"), position=i)
    for status in (product.Status.IN_REVIEW, product.Status.PRICED, product.Status.PUBLISHED):
        change_status(product, status)
    page = client.get(f"/p/{product.slug}/").content.decode()
    main = re.search(r'<img id="main-img"[^>]+>', page).group(0)
    assert "600w" in main and "1200w" in main and 'fetchpriority="high"' in main
    assert page.count("data-srcset=") == 2  # la galerie garde le srcset à jour
    listing = client.get("/produits/").content.decode()
    assert listing.count('fetchpriority="high"') == 1 and 'loading="eager"' in listing


def test_carousel_track_keeps_the_lcp_measurable():
    # scroll-snap + scroll-behavior: smooth : Chrome joue l'aimantation initiale comme un
    # défilement et n'enregistre plus le LCP (Lighthouse : NO_LCP). Le JS défile en douceur.
    css = (BASE / "interface/css/pages/accueil.css").read_text("utf8")
    track = re.search(r"\.carousel-track \{([^}]*)\}", css).group(1)
    assert "scroll-snap-type" in track and not re.search(r"(^|[\s;])scroll-behavior", track)
    assert 'behavior: calm ? "auto" : "smooth"' in (BASE / "interface/js/accueil.js").read_text("utf8")


def test_layouts_that_need_javascript_apply_from_the_first_paint():
    # La classe vient de theme.js, lu dans <head> : le tiroir des filtres ne sort pas du flux
    # après coup (CLS de 0,70 en mobile quand la classe était posée par Alpine).
    assert 'document.documentElement.classList.add("js")' in (BASE / "interface/js/theme.js").read_text(
        "utf8"
    )
    css = (BASE / "interface/css/pages/catalogue.css").read_text("utf8")
    assert ".has-js" not in css and ".js .listing .filters { position: fixed;" in css
