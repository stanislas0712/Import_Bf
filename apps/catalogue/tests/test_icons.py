import re
from pathlib import Path

import pytest
from django.conf import settings
from django.template import Context, Template, TemplateSyntaxError

from apps.catalogue.templatetags.store import CATEGORY_ICONS, DEFAULT_CATEGORY_ICON, available_icons

TEMPLATES = list((Path(settings.BASE_DIR) / "templates").rglob("*.html"))
EMOJI = re.compile(r"[\U0001F000-\U0001FAFF☀-➿⬀-⯿⌀-⏿]")


def test_no_emoji_left_as_icon():
    offenders = [
        f"{path.name}: {char}" for path in TEMPLATES for char in EMOJI.findall(path.read_text("utf8"))
    ]
    assert offenders == []


def test_every_icon_used_exists_in_the_sprite():
    used = {name for path in TEMPLATES for name in re.findall(r'{% icon "([a-z-]+)"', path.read_text("utf8"))}
    used |= set(CATEGORY_ICONS.values()) | {DEFAULT_CATEGORY_ICON, "check"}
    assert used - available_icons() == set()


def test_icon_tag_renders_sprite_reference():
    html = Template('{% load store %}{% icon "shopping-cart" "icon-sm" %}').render(Context())
    assert 'class="icon icon-sm"' in html
    assert 'aria-hidden="true"' in html
    assert "icones/sprite.svg#shopping-cart" in html


def test_icon_with_label_is_announced():
    html = Template('{% load store %}{% icon "check" label="En stock" %}').render(Context())
    assert 'role="img" aria-label="En stock"' in html


def test_unknown_icon_is_refused():
    with pytest.raises(TemplateSyntaxError, match="Icône inconnue"):
        Template('{% load store %}{% icon "licorne" %}').render(Context())
