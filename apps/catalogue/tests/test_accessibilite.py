"""Accessibilité : repères nommés, noms qui reprennent le texte visible, focus contrasté,
libellés lisibles en mobile, cibles tactiles de 44 px, carrousel au clavier."""

import re
from pathlib import Path

import pytest
from django.conf import settings

from .test_interface import DARK, LIGHT, _contrast

BASE = Path(settings.BASE_DIR)
CSS = BASE / "interface/css"
COMPONENTS = (CSS / "components.css").read_text("utf8")


def _rule(css: str, selector: str) -> str:
    start = css.index(selector + " {")
    return css[css.index("{", start) + 1 : css.index("}", start)]


@pytest.mark.django_db
def test_landmarks_and_searches_are_named_and_distinct(client, pricing_params):
    html = client.get("/").content.decode()
    navs = re.findall(r"<nav\b[^>]*>", html)
    searches = re.findall(r'<form\b[^>]*role="search"[^>]*>', html)
    assert len(searches) == 2  # en-tête et bandeau d'accueil
    labels = [re.search(r'aria-label="([^"]+)"', tag) for tag in navs + searches]
    assert all(labels), [t for t, m in zip(navs + searches, labels, strict=True) if not m]
    names = [m.group(1) for m in labels]
    assert len(names) == len(set(names))
    assert '<aside class="topbar" aria-label="Informations pratiques">' in html


@pytest.mark.django_db
def test_accessible_names_contain_the_visible_text(client, pricing_params):
    html = client.get("/").content.decode()
    logo = re.search(r'<a class="logo"[^>]*>.*?</a>', html, re.S).group(0)
    assert "aria-label" not in logo and 'class="logo-mark" aria-hidden="true"' in logo
    assert '<span class="sr-only">, accueil</span>' in logo
    toggle = re.search(r'<button class="header-action theme-toggle"[^>]*>', html).group(0)
    assert 'aria-label="Thème sombre"' in toggle and ':aria-pressed="dark"' in toggle


@pytest.mark.django_db
def test_footer_headings_follow_the_page_outline(client, pricing_params):
    html = client.get("/produits/").content.decode()
    footer = html[html.index('<footer class="footer"') :]
    assert "<h4" not in footer and footer.count("<h2>") == 4


def test_icon_only_header_controls_keep_their_name_on_mobile():
    # En mobile, les libellés sont masqués à l'œil mais pas aux lecteurs d'écran.
    hidden = re.findall(r"([^{}]+)\{\s*display:\s*none;\s*\}", COMPONENTS)
    assert not [s for s in hidden if ".lbl" in s or ".search button span" in s]
    assert ".header-action span.lbl, .search button span { position: absolute;" in COMPONENTS


def test_focus_ring_contrasts_in_both_themes():
    # WCAG 1.4.11 : indicateur de focus à 3:1 au moins sur les fonds de la page.
    assert "outline: 2px solid var(--brand-text)" in _rule(
        (CSS / "base.css").read_text("utf8"), ":focus-visible"
    )
    for theme in (LIGHT, DARK):
        for bg in ("--bg", "--surface"):
            assert _contrast(theme["--brand-text"], theme[bg]) >= 3
    sources = [p.read_text("utf8") for p in CSS.rglob("*.css")]
    weak = [
        line
        for css in sources
        for line in css.splitlines()
        if "focus" in line and re.search(r"(outline: \dpx solid |border-color: )var\(--brand\)", line)
    ]
    assert weak == []
    assert "outline: 2px solid var(--brand-text)" in _rule(COMPONENTS, ".search:focus-within")


def test_whatsapp_button_text_is_readable():
    assert _contrast("#ffffff", LIGHT["--whatsapp"]) >= 4.5


def test_touch_targets_reach_44px_on_touch_screens():
    assert LIGHT["--tap"] == "44px"
    block = COMPONENTS[COMPONENTS.index("@media (pointer: coarse), (max-width: 640px)") :]
    for selector in (".btn, .btn-sm, .link-btn", ".pager a, .pager span", ".header-action"):
        assert selector + " {" in block and "var(--tap)" in _rule(block, selector)
    home = (CSS / "pages/accueil.css").read_text("utf8")
    assert "width: var(--tap); height: var(--tap)" in _rule(home, ".carousel-btn")
    assert "height: var(--tap)" in _rule(home, ".carousel-dots button")
    assert "min-height: var(--tap)" in (CSS / "pages/catalogue.css").read_text("utf8")


def test_hidden_slides_leave_the_keyboard_path():
    js = (BASE / "interface/js/accueil.js").read_text("utf8")
    assert "item.inert = i !== best" in js
    # Les cartes du carrousel restent opaques : seule la perspective varie.
    keyframes = re.search(
        r"@keyframes perspective \{(.*?)\n    \}", (CSS / "pages/accueil.css").read_text("utf8"), re.S
    )
    assert "opacity" not in keyframes.group(1)


@pytest.mark.django_db
def test_filters_panel_is_a_named_region_turning_into_a_dialog(client, pricing_params):
    html = client.get("/produits/").content.decode()
    assert '<div class="card filters" id="filtres" role="region" aria-label="Filtres"' in html
    js = (BASE / "interface/js/catalogue.js").read_text("utf8")
    assert 'panel.setAttribute("role", "dialog")' in js and 'panel.setAttribute("role", "region")' in js
