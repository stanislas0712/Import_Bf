"""Catalogues de traduction en Python pur : lecture des .po, écriture des .mo, relevé des textes.

GNU gettext (msgfmt, xgettext) n'est pas toujours installé, sous Windows en particulier ; ce
module fait le même travail pour ce dont le projet a besoin : messages simples et pluriels,
sans contexte (msgctxt). Les .mo produits sont lus tels quels par Django.
"""

import ast
import re
import struct
from pathlib import Path

from django.utils.translation.template import templatize

GETTEXT_FUNCTIONS = {"gettext", "gettext_lazy", "_", "ngettext", "ngettext_lazy"}


class PoError(ValueError):
    pass


def _unquote(text: str, where: str) -> str:
    text = text.strip()
    if len(text) < 2 or not (text.startswith('"') and text.endswith('"')):
        raise PoError(f"{where} : chaîne attendue entre guillemets")
    return ast.literal_eval(text)


def read_po(path) -> dict:
    """Catalogue d'un .po : {msgid: msgstr}, ou {(msgid, msgid_plural): [msgstr0, msgstr1…]}.

    L'en-tête (msgid vide) est gardé sous la clé "". Les entrées marquées « fuzzy » sont ignorées,
    comme le fait msgfmt.
    """
    catalog, entry, key, fuzzy = {}, {}, None, False

    def flush():
        nonlocal entry, fuzzy
        if "msgid" in entry and not fuzzy:
            if "msgid_plural" in entry:
                forms = [entry[k] for k in sorted(k for k in entry if k.startswith("msgstr["))]
                catalog[(entry["msgid"], entry["msgid_plural"])] = forms
            else:
                catalog[entry["msgid"]] = entry.get("msgstr", "")
        entry, fuzzy = {}, False

    for number, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        where = f"{path}, ligne {number}"
        if not line:
            flush()
            key = None
        elif line.startswith("#"):
            if line.startswith("#,") and "fuzzy" in line:
                if "msgid" in entry:
                    flush()
                fuzzy = True
        elif line.startswith('"'):
            if key is None:
                raise PoError(f"{where} : suite de chaîne sans mot-clé")
            entry[key] += _unquote(line, where)
        else:
            word, _, rest = line.partition(" ")
            if word == "msgid" and "msgid" in entry:
                flush()
            if not (word in ("msgid", "msgid_plural", "msgstr") or re.fullmatch(r"msgstr\[\d\]", word)):
                raise PoError(f"{where} : mot-clé inconnu {word!r}")
            key = word
            entry[key] = _unquote(rest, where)
    flush()
    return catalog


def mo_bytes(catalog: dict) -> bytes:
    """Fichier .mo (format GNU, petit-boutiste) d'un catalogue lu par `read_po`.

    Les messages sans traduction sont omis : gettext rend alors le texte source.
    """
    pairs = {}
    for key, value in catalog.items():
        if isinstance(key, tuple):
            if not all(value):
                continue
            pairs["\0".join(key)] = "\0".join(value)
        elif value or key == "":
            pairs[key] = value
    ids = sorted(pairs)
    originals = [k.encode("utf-8") for k in ids]
    translations = [pairs[k].encode("utf-8") for k in ids]
    count = len(ids)
    header_size = 7 * 4
    table_size = count * 8
    offset = header_size + 2 * table_size
    original_table, translation_table, data = [], [], b""
    for text in originals:
        original_table.append((len(text), offset + len(data)))
        data += text + b"\0"
    for text in translations:
        translation_table.append((len(text), offset + len(data)))
        data += text + b"\0"
    output = struct.pack("<7I", 0x950412DE, 0, count, header_size, header_size + table_size, 0, 0)
    for length, start in original_table + translation_table:
        output += struct.pack("<2I", length, start)
    return output + data


def compile_po(path) -> Path:
    """Écrit le .mo à côté du .po et renvoie son chemin."""
    path = Path(path)
    target = path.with_suffix(".mo")
    target.write_bytes(mo_bytes(read_po(path)))
    return target


# --- Relevé des textes marqués --------------------------------------------------------------------


def _calls(tree):
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        if name not in GETTEXT_FUNCTIONS:
            continue
        args = [
            a.value if isinstance(a, ast.Constant) and isinstance(a.value, str) else None for a in node.args
        ]
        if name.startswith("ngettext"):
            if len(args) >= 2 and args[0] is not None and args[1] is not None:
                yield (args[0], args[1])
        elif args and args[0] is not None:
            yield args[0]


def python_strings(path) -> set:
    """Textes passés à gettext, gettext_lazy, _ ou ngettext dans un module Python."""
    return set(_calls(ast.parse(Path(path).read_text(encoding="utf-8"))))


def template_strings(path) -> set:
    """Textes de {% translate %}, {% blocktranslate %} et _("…") dans un gabarit Django."""
    source = templatize(Path(path).read_text(encoding="utf-8"))
    # templatize rend un pseudo-Python où les textes à traduire deviennent des appels gettext ;
    # le reste du gabarit devient des X, que l'on ne cherche pas à analyser.
    found = set()
    for line in source.splitlines():
        line = line.strip()
        if "gettext(" not in line and "_(" not in line:
            continue
        for statement in re.findall(
            r"(?:n?gettext|_)\((?:[^()'\"]|'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\")*\)", line
        ):
            try:
                found |= set(_calls(ast.parse(statement)))
            except SyntaxError:
                continue
    return found


# --- Textes de l'espace fournisseur ---------------------------------------------------------------

# Ce que voit le fournisseur : ses gabarits, les morceaux partagés qu'il affiche, le code qui lui
# parle (pages, e-mails, messages) et les statuts des objets qu'il suit. Un fichier ajouté à son
# espace s'ajoute ici : test_traductions vérifie que chaque texte relevé a sa traduction anglaise.
SUPPLIER_TEMPLATES = (
    "templates/fournisseur/*.html",
    "templates/espaces/base.html",
    "templates/espaces/_pastille.html",
    "templates/espaces/_tuiles.html",
    "templates/entreprise/_pages.html",
    "templates/notifications/messages.html",
)
SUPPLIER_CODE = (
    "apps/sourcing/views.py",
    "apps/sourcing/forms.py",
    "apps/sourcing/excel.py",
    "apps/sourcing/services.py",
    "apps/achats/fournisseur.py",
    "apps/achats/services.py",
    "apps/expeditions/fournisseur.py",
    "apps/expeditions/services.py",
    "apps/gestionnaire/excel.py",
    "apps/gestionnaire/forms.py",
    "apps/gestionnaire/views.py",
    "apps/notifications/services.py",
    "apps/notifications/views.py",
)
# Modèles : seuls les libellés de choix et les textes des méthodes, pas les noms de champs.
SUPPLIER_MODELS = (
    "apps/achats/models.py",
    "apps/comptes/models.py",  # rôle affiché sous le nom
    "apps/expeditions/models.py",
    "apps/sourcing/models.py",
)


def _model_strings(path) -> set:
    found = set()
    for node in ast.walk(ast.parse(Path(path).read_text(encoding="utf-8"))):
        is_choices = isinstance(node, ast.ClassDef) and any(
            getattr(base, "attr", getattr(base, "id", "")) == "TextChoices" for base in node.bases
        )
        if is_choices or isinstance(node, ast.FunctionDef):
            found |= set(_calls(node))
    return found


def supplier_strings(root) -> dict:
    """{texte: fichiers} pour tout ce que l'espace fournisseur affiche ou envoie."""
    root = Path(root)
    found = {}

    def add(strings, path):
        for text in strings:
            found.setdefault(text, set()).add(path.relative_to(root).as_posix())

    for pattern in SUPPLIER_TEMPLATES:
        for path in sorted(root.glob(pattern)):
            add(template_strings(path), path)
    for name in SUPPLIER_CODE:
        add(python_strings(root / name), root / name)
    for name in SUPPLIER_MODELS:
        add(_model_strings(root / name), root / name)
    return found
