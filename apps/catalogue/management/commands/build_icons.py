"""Construit static/icones/sprite.svg à partir du paquet officiel Bootstrap Icons.

    python manage.py build_icons

Reproductible : version épinglée, archive npm vérifiée par son empreinte SHA-512, et le
sprite ne contient que les icônes réellement utilisées (templates, code Python, catégories).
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

VERSION = "1.13.1"
TARBALL = f"https://registry.npmjs.org/bootstrap-icons/-/bootstrap-icons-{VERSION}.tgz"
INTEGRITY = "sha512-ijombt4v6bv5CLeXvRWKy7CuM3TRTuPEuGaGKvTV5cz65rQSY8RQ2JcHt6b90cBBAC7s8fsf2EkQDldzCoXUjw=="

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
        raise CommandError("Empreinte de l'archive Bootstrap Icons inattendue : construction annulée.")
    return data


def symbol(name: str, svg: str) -> str:
    view_box = re.search(r'viewBox="([^"]+)"', svg).group(1)
    inner = re.search(r"<svg[^>]*>(.*)</svg>", svg, re.S).group(1).strip()
    inner = re.sub(r"\s*\n\s*", "", inner)
    return f'<symbol id="{PREFIX}{name}" viewBox="{view_box}">{inner}</symbol>'


class Command(BaseCommand):
    help = "Construit le sprite SVG des icônes Bootstrap Icons utilisées par le site."

    def handle(self, *args, **options):
        base_dir = Path(settings.BASE_DIR)
        names = sorted(icons_needed(base_dir))
        with tarfile.open(fileobj=io.BytesIO(download()), mode="r:gz") as archive:
            files = {m.name: m for m in archive.getmembers() if m.isfile()}

            def read(member: str) -> str:
                return archive.extractfile(files[member]).read().decode("utf8")

            missing = [n for n in names if f"package/icons/{n}.svg" not in files]
            if missing:
                raise CommandError(f"Absentes de Bootstrap Icons {VERSION} : {', '.join(missing)}")
            symbols = [symbol(n, read(f"package/icons/{n}.svg")) for n in names]
            license_text = read("package/LICENSE")

        out = base_dir / "static" / "icones"
        out.mkdir(parents=True, exist_ok=True)
        header = f"<!-- Bootstrap Icons {VERSION} (MIT, voir LICENSE-bootstrap-icons.txt). "
        header += "Généré par `manage.py build_icons` : ne pas modifier à la main. -->"
        (out / "sprite.svg").write_text(
            header
            + '\n<svg xmlns="http://www.w3.org/2000/svg" style="display:none">\n'
            + "\n".join(symbols)
            + "\n</svg>\n",
            "utf8",
            newline="\n",
        )
        (out / "LICENSE-bootstrap-icons.txt").write_text(license_text, "utf8", newline="\n")
        self.stdout.write(self.style.SUCCESS(f"{len(names)} icônes écrites dans static/icones/sprite.svg"))
