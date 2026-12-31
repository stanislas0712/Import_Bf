"""Espace fournisseur en anglais, le reste en français (cahier v2, § 10).

La langue découle du rôle, jamais du navigateur. Les catalogues (locale/*/LC_MESSAGES) sont
complets pour tout ce que voit le fournisseur, leurs .mo sont à jour et gardent les variables.
"""

import gettext
import re

import pytest
from django.conf import settings
from django.template import engines
from django.urls import reverse
from django.utils import translation

from apps.comptes.langue import language_of, speaking_to
from apps.comptes.models import User
from apps.comptes.traductions import compile_po, mo_bytes, read_po, supplier_strings

from .outils import client_verifie, entreprise, login_team

VARIABLE = re.compile(r"%\(\w+\)[sd]")
CATALOGS = sorted(settings.BASE_DIR.glob("locale/*/LC_MESSAGES/django.po"))


def _lang(response):
    return re.search(r'<html lang="([a-z-]+)"', response.content.decode()).group(1)


@pytest.fixture
def supplier(db):
    return User.objects.create_user(phone="+8613800900001", role=User.Role.SUPPLIER, first_name="Li")


# --- Langue selon le rôle ---------------------------------------------------------------------------


def test_supplier_space_is_in_english_whatever_the_browser(client, supplier):
    client.force_login(supplier)
    response = client.get(reverse("supplier:home"), HTTP_ACCEPT_LANGUAGE="fr-FR,fr;q=0.9")
    page = response.content.decode()
    assert _lang(response) == "en" and "Log out" in page and "Se déconnecter" not in page
    inbox = client.get(reverse("notifications:inbox")).content.decode()
    assert "Mark all as read" in inbox or "No messages" in inbox


@pytest.mark.django_db
def test_clients_company_and_visitors_stay_in_french_with_an_english_browser(client):
    english = {"HTTP_ACCEPT_LANGUAGE": "en-US,en;q=0.9"}
    assert _lang(client.get("/", **english)) == "fr"
    client.force_login(client_verifie("+22670900001"))
    page = client.get(reverse("notifications:inbox"), **english).content.decode()
    assert "Aucun message" in page
    login_team(client, entreprise("+22670900002"))
    response = client.get(reverse("company:dashboard"), **english)
    assert _lang(response) == "fr" and "Tableau de bord" in response.content.decode()


@pytest.mark.django_db
def test_messages_and_emails_follow_the_recipient(supplier):
    buyer = client_verifie("+22670900003")
    assert (language_of(supplier), language_of(buyer), language_of(None)) == ("en", "fr", "fr")
    with translation.override("fr"):  # même rédigé depuis une page en français…
        with speaking_to(supplier):  # … un texte pour le fournisseur est en anglais
            assert translation.gettext("Accueil") == "Home"
        with speaking_to(buyer):
            assert translation.gettext("Accueil") == "Accueil"


@pytest.mark.parametrize(
    ("language", "expected"),
    [("fr", ["0 preuve", "1 preuve", "2 preuves"]), ("en", ["0/2 proofs", "1/2 proofs", "2/2 proofs"])],
)
def test_plurals_follow_each_language(language, expected):
    """Français : 0 et 1 au singulier ; sans catalogue français, gettext aurait écrit « 0 preuves »."""
    template = engines["django"].from_string(
        "{% load i18n %}{% blocktranslate count n=k %}{{ n }} preuve sur 2{% plural %}"
        "{{ n }} preuves sur 2{% endblocktranslate %}"
    )
    with translation.override(language):
        assert [template.render({"k": k}).split(" sur")[0] for k in (0, 1, 2)] == expected


# --- Catalogues --------------------------------------------------------------------------------------


def test_every_text_of_the_supplier_space_has_its_english_translation():
    catalog = read_po(settings.BASE_DIR / "locale/en/LC_MESSAGES/django.po")
    missing = []
    for text, files in sorted(supplier_strings(settings.BASE_DIR).items(), key=str):
        if not catalog.get(text) or (isinstance(text, tuple) and not all(catalog[text])):
            missing.append(f"{text!r} ({', '.join(sorted(files))})")
    assert not missing, "Sans traduction anglaise :\n" + "\n".join(missing)


@pytest.mark.parametrize("po", CATALOGS, ids=lambda p: p.parent.parent.name)
def test_compiled_catalogs_are_up_to_date(po):
    assert po.with_suffix(".mo").read_bytes() == mo_bytes(read_po(po)), "manage.py compiler_traductions"


@pytest.mark.parametrize("po", CATALOGS, ids=lambda p: p.parent.parent.name)
def test_translations_keep_their_variables(po):
    for source, target in read_po(po).items():
        if source == "":
            continue
        sources = source if isinstance(source, tuple) else (source,)
        targets = target if isinstance(target, list) else [target]
        expected = set(VARIABLE.findall("".join(sources)))
        for text in targets:
            assert set(VARIABLE.findall(text)) == expected, (source, text)


def test_po_reader_and_mo_writer_match_gnu_gettext(tmp_path):
    po = tmp_path / "django.po"
    po.write_text(
        'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n'
        '"Plural-Forms: nplurals=2; plural=(n != 1);\\n"\n\n'
        'msgid "Bonjour"\nmsgstr "Hello"\n\n'
        'msgid ""\n"Ligne 1\\n"\n"Ligne « 2 »"\nmsgstr ""\n"Line 1\\n"\n"Line “2”"\n\n'
        '#, fuzzy\nmsgid "Douteux"\nmsgstr "Doubtful"\n\n'
        'msgid "Vide"\nmsgstr ""\n\n'
        'msgid "%(n)s colis"\nmsgid_plural "%(n)s colis"\n'
        'msgstr[0] "%(n)s parcel"\nmsgstr[1] "%(n)s parcels"\n',
        encoding="utf-8",
    )
    with compile_po(po).open("rb") as handle:
        catalog = gettext.GNUTranslations(handle)
    assert catalog.gettext("Bonjour") == "Hello"
    assert catalog.gettext("Ligne 1\nLigne « 2 »") == "Line 1\nLine “2”"
    assert catalog.gettext("Douteux") == "Douteux"  # « fuzzy » : ignoré, comme msgfmt
    assert catalog.gettext("Vide") == "Vide"  # sans traduction : le texte source
    assert [catalog.ngettext("%(n)s colis", "%(n)s colis", n) for n in (1, 2)] == [
        "%(n)s parcel",
        "%(n)s parcels",
    ]
