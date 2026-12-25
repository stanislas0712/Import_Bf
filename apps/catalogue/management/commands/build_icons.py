"""Construit static/icones/sprite.svg : pack « 325 Outline Icon » (Vecteezy) et logo WhatsApp.

    python manage.py build_icons

Les icônes viennent de icones-vecteezy/<nom>.svg, dossier local jamais publié : la licence
Vecteezy interdit de rediffuser les fichiers sources. Sans ce dossier (autre poste, CI), celles
déjà présentes dans le sprite sont reprises telles quelles. Le logo WhatsApp, absent du pack,
vient de Font Awesome Free (archive npm vérifiée par son empreinte SHA-512).
Le sprite ne contient que les icônes réellement utilisées (templates, code Python, catégories).
"""

import base64
import hashlib
import io
import re
import tarfile
import urllib.request
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.catalogue.templatetags.store import (
    CATEGORY_ICONS,
    DEFAULT_CATEGORY_ICON,
    EXTRA_ICONS,
    FALLBACK_ICON,
    PREFIX,
)

VERSION = "7.3.1"
TARBALL = f"https://registry.npmjs.org/@fortawesome/fontawesome-free/-/fontawesome-free-{VERSION}.tgz"
INTEGRITY = "sha512-wmglKKPDIkgV3aWlZzWECCPoGIkYCulzBwxG9+w7rc5BGapZ6cPMpoPOT8k36J0Ni7PPX6c/rsoMWfS4d1MUMg=="
# Logos de marques, absents du pack Vecteezy.
FONT_AWESOME_BRANDS = {"whatsapp"}
SOURCES = "icones-vecteezy"
CREDIT = "Asep Hendrayana / Vecteezy.com"

TEMPLATE_USE = re.compile(r'{% icon "([a-z0-9-]+)"')
PYTHON_USE = re.compile(r'\bicon\("([a-z0-9-]+)"')


def icons_needed(base_dir: Path) -> set[str]:
    names = set(CATEGORY_ICONS.values()) | EXTRA_ICONS | {DEFAULT_CATEGORY_ICON, FALLBACK_ICON}
    for path in (base_dir / "templates").rglob("*.html"):
        names |= set(TEMPLATE_USE.findall(path.read_text("utf8")))
    for path in (base_dir / "apps").rglob("*.py"):
        if "tests" not in path.parts:
            names |= set(PYTHON_USE.findall(path.read_text("utf8")))
    return names


def download() -> bytes:
    with urllib.request.urlopen(TARBALL, timeout=30) as response:  # nosec B310 (URL constante en https)
        data = response.read()
    digest = "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()
    if digest != INTEGRITY:
        raise CommandError("Empreinte de l'archive Font Awesome inattendue : construction annulée.")
    return data


def symbol(name: str, svg: str) -> str:
    view_box = re.search(r'viewBox="([^"]+)"', svg).group(1)
    inner = re.search(r"<svg[^>]*>(.*)</svg>", svg, re.S).group(1).strip()
    inner = re.sub(r"<!--.*?-->", "", inner, flags=re.S)  # licence : en tête du sprite
    inner = re.sub(r"\s*\n\s*", "", inner)
    return f'<symbol id="{PREFIX}{name}" viewBox="{view_box}">{inner}</symbol>'


def existing_symbols(sprite: Path) -> dict[str, str]:
    if not sprite.exists():
        return {}
    found = re.findall(rf'(<symbol id="{PREFIX}([^"]+)".*?</symbol>)', sprite.read_text("utf8"), re.S)
    return {name: markup for markup, name in found}


class Command(BaseCommand):
    help = "Construit le sprite SVG des icônes utilisées par le site."

    def handle(self, *args, **options):
        base_dir = Path(settings.BASE_DIR)
        out = base_dir / "static" / "icones"
        out.mkdir(parents=True, exist_ok=True)
        sprite = out / "sprite.svg"
        current = existing_symbols(sprite)
        names = sorted(icons_needed(base_dir))
        symbols, missing = {}, []
        for name in names:
            source = base_dir / SOURCES / f"{name}.svg"
            if source.exists():
                symbols[name] = symbol(name, source.read_text("utf8"))
            elif name in current:
                symbols[name] = current[name]
            elif name not in FONT_AWESOME_BRANDS:
                missing.append(name)
        if missing:
            raise CommandError(f"Icônes à ajouter dans {SOURCES}/ : {', '.join(missing)}")
        if len(symbols) < len(names):
            with tarfile.open(fileobj=io.BytesIO(download()), mode="r:gz") as archive:
                for name in set(names) - set(symbols):
                    svg = archive.extractfile(f"package/svgs/brands/{name}.svg").read().decode("utf8")
                    symbols[name] = symbol(name, svg)
                license_text = archive.extractfile("package/LICENSE.txt").read().decode("utf8")
            (out / "LICENSE-font-awesome.txt").write_text(license_text, "utf8", newline="\n")

        header = f"<!-- Icônes : {CREDIT} (licence gratuite, voir LICENSE-vecteezy.txt). "
        header += f"Logo WhatsApp : Font Awesome Free {VERSION} (CC BY 4.0). "
        header += "Généré par `manage.py build_icons` : ne pas modifier à la main. -->"
        sprite.write_text(
            header
            + '\n<svg xmlns="http://www.w3.org/2000/svg" style="display:none">\n'
            + "\n".join(symbols[name] for name in names)
            + "\n</svg>\n",
            "utf8",
            newline="\n",
        )
        self.stdout.write(self.style.SUCCESS(f"{len(names)} icônes écrites dans static/icones/sprite.svg"))
