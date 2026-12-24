"""Fondations du front : fichiers compilés, variables CSS, mode sombre, contrastes AA."""

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.staticfiles import finders

BASE = Path(settings.BASE_DIR)
TEMPLATES = [p for p in (BASE / "templates").rglob("*.html") if "admin" not in p.parts]
BASE_CSS = (BASE / "interface/css/base.css").read_text("utf8")


def _tokens(block: str) -> dict:
    return dict(re.findall(r"(--[\w-]+):\s*([^;]+);", block))


def _block(selector: str) -> str:
    start = BASE_CSS.index(selector)
    return BASE_CSS[BASE_CSS.index("{", start) + 1 : BASE_CSS.index("}", start)]


LIGHT = _tokens(_block(":root {"))
DARK = {**LIGHT, **_tokens(_block(':root[data-theme="dark"]'))}


def _luminance(hex_color: str) -> float:
    h = hex_color.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    channels = [int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_every_static_file_used_by_a_template_exists():
    refs = {r for p in TEMPLATES for r in re.findall(r"{% static '([^']+)' %}", p.read_text("utf8"))}
    assert refs and [r for r in refs if not finders.find(r)] == []


def test_template_comments_fit_on_one_line():
    # {# … #} ne couvre qu'une ligne : sur plusieurs, Django l'affiche en clair sur la page.
    broken = [
        f"{p.name}:{n}"
        for p in TEMPLATES
        for n, line in enumerate(p.read_text("utf8").splitlines(), 1)
        if "{#" in line and "#}" not in line[line.index("{#") :]
    ]
    assert broken == []


def test_old_stylesheet_and_scripts_are_gone():
    assert not (BASE / "static/css/store.css").exists()
    assert not (BASE / "static/js/site.js").exists()
    sources = "".join(p.read_text("utf8") for p in TEMPLATES)
    assert "css/store.css" not in sources and "js/photos.js" not in sources


def test_dark_mode_blocks_are_identical():
    media = BASE_CSS[BASE_CSS.index("@media (prefers-color-scheme: dark)") :]
    automatic = _tokens(media[media.index("{", media.index(":root:not")) + 1 : media.index("}")])
    explicit = _tokens(_block(':root[data-theme="dark"]'))
    assert automatic == explicit and len(explicit) > 20


def test_components_use_tokens_not_raw_colors():
    """Les couleurs vivent dans base.css ; ailleurs, seules quelques exceptions voulues."""
    # Blanc et noir fixes (logos, visionneuse), bandeau gestionnaire sombre, dégradé du héro.
    allowed = {"#fff", "#1a1a1a", "#222", "#1f1f1f", "#aaa", "#ddd", "#ff8a3d", "#0c6535"}
    allowed |= {
        "#a84300",
        "#c24e00",
        "#e86000",
        "#2d2018",
        "#5a2a00",
        "#3a2414",
        "#fff3eb",
        "#ffd6bd",
        "#6b6b6b",
    }
    found = set()
    for path in [BASE / "interface/css/components.css", *(BASE / "interface/css/pages").glob("*.css")]:
        found |= {c.lower() for c in re.findall(r"#[0-9a-fA-F]{3,6}\b", path.read_text("utf8"))}
    assert found - allowed == set()


@pytest.mark.parametrize("theme", [LIGHT, DARK], ids=["clair", "sombre"])
@pytest.mark.parametrize(
    ("text", "background"),
    [
        ("--text", "--bg"),
        ("--text", "--surface"),
        ("--text-2", "--surface"),
        ("--text-3", "--surface"),
        ("--text-3", "--bg"),
        ("--brand-text", "--surface"),
        ("--brand-text", "--brand-soft"),
        ("--on-brand", "--brand-strong"),
        ("--success", "--surface"),
        ("--success", "--success-soft"),
        ("--danger", "--surface"),
        ("--danger", "--danger-soft"),
        ("--warning", "--warning-soft"),
        ("--info", "--info-soft"),
        ("--toast-text", "--toast-bg"),
    ],
)
def test_text_contrast_is_aa(theme, text, background):
    assert _contrast(theme[text], theme[background]) >= 4.5


def test_brand_orange_never_carries_white_text():
    """#ff6a00 reste la couleur d'identité : le blanc dessus n'atteint pas 3:1."""
    assert _contrast("#fff", LIGHT["--brand"]) < 3
    assert _contrast("#fff", LIGHT["--brand-strong"]) >= 4.5
    assert _contrast("#fff", LIGHT["--success-strong"]) >= 4.5
    assert _contrast("#fff", DARK["--success-strong"]) >= 3  # badge « Publié », gras


@pytest.mark.django_db
def test_pages_load_common_and_page_stylesheets(client, pricing_params):
    html = client.get("/").content.decode()
    assert "/static/css/dist/site.css" in html and "/static/css/dist/pages/accueil.css" in html
    assert '<script src="/static/js/dist/theme.js"></script>' in html  # avant l'affichage, sans defer
    assert 'href="#contenu"' in html and '<main id="contenu">' in html


@pytest.mark.django_db
def test_theme_toggle_is_hidden_without_javascript(client, pricing_params):
    html = client.get("/").content.decode()
    toggle = re.search(r'<button class="header-action theme-toggle"[^>]*>', html).group(0)
    assert " hidden" in toggle and 'x-data="theme"' in toggle and 'x-on:click="toggle"' in toggle
