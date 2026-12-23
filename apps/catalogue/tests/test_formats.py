"""Formats partagés : montants (|fcfa, JS, SMS) et typographie française."""

from django.template import Context, Template

from apps.catalogue.formats import NBSP, NNBSP, fcfa, fcfa_sms, fr_typo, nombre


def test_fcfa_uses_non_breaking_spaces():
    assert fcfa(11350) == f"11{NNBSP}350{NBSP}FCFA"
    assert fcfa(1250000) == f"1{NNBSP}250{NNBSP}000{NBSP}FCFA"
    assert fcfa(950) == f"950{NBSP}FCFA"
    assert fcfa(None) == "—"


def test_amount_never_contains_a_breakable_space():
    assert " " not in fcfa(123456789)


def test_template_filter_matches_python():
    out = Template("{% load store %}{{ v|fcfa }}|{{ v|nombre }}").render(Context({"v": 11350}))
    assert out == f"{fcfa(11350)}|{nombre(11350)}"


def test_sms_amounts_stay_in_gsm_alphabet():
    assert fcfa_sms(11350) == "11 350 FCFA"
    assert fcfa_sms(11350).isascii()


def test_js_formatter_uses_the_same_separators():
    from pathlib import Path

    from django.conf import settings

    js = (Path(settings.BASE_DIR) / "interface/js/format.js").read_text("utf8")
    assert NNBSP in js and NBSP + "FCFA" in js


def test_fr_typo():
    assert fr_typo("Livraison: 15-23 jours ! C'est «rapide»") == (
        f"Livraison{NBSP}: 15–23 jours{NNBSP}! C’est «{NNBSP}rapide{NNBSP}»"
    )
    assert fr_typo("https://exemple.bf/a") == "https://exemple.bf/a"
    assert fr_typo("10:30") == "10:30"


def test_fr_typo_filter_escapes_html():
    out = Template("{% load store %}{{ v|fr_typo }}").render(Context({"v": "<b>l'eau</b>"}))
    assert out == "&lt;b&gt;l’eau&lt;/b&gt;"
