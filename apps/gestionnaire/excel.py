"""Import Excel des propositions (option B du cahier des charges, en secours de la saisie).

Une ligne = un produit. Chaque ligne est validée avec le même formulaire que la
saisie à l'écran ; si une seule ligne est invalide, rien n'est importé.
Les photos s'ajoutent ensuite produit par produit.
"""

import io
import zipfile

from django.db import transaction
from django.utils.translation import gettext, gettext_lazy
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils.exceptions import InvalidFileException

from apps.catalogue.models import Product, ProductStatusLog, ProductVariant

from .forms import ProductForm

MAX_ROWS = 500
MAX_UNCOMPRESSED_SIZE = 50 * 1024 * 1024  # 50 Mo une fois décompressé
MAX_ARCHIVE_ENTRIES = 200

COLUMNS = [
    # Lues par position, jamais par intitulé : le modèle se traduit sans casser l'import.
    ("name_original", gettext_lazy("Nom du produit *")),
    ("description_original", gettext_lazy("Description")),
    ("price_cny", gettext_lazy("Prix d'achat CNY *")),
    ("weight_kg", gettext_lazy("Poids kg *")),
    ("length_cm", gettext_lazy("Longueur cm *")),
    ("width_cm", gettext_lazy("Largeur cm *")),
    ("height_cm", gettext_lazy("Hauteur cm *")),
    ("min_order_qty", gettext_lazy("Commande minimum *")),
    ("stock", gettext_lazy("Stock *")),
    ("variants", gettext_lazy("Options, séparées par ;")),
]

EXAMPLE = [
    "Écouteurs sans fil Bluetooth 5.3",
    "Boîtier de charge, 24 h d'autonomie",
    28,
    0.12,
    9,
    7,
    4,
    1,
    300,
    "Blanc; Noir",
]


class ImportError_(Exception):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = errors


def template_workbook() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = gettext("Produits")
    ws.append([str(label) for _key, label in COLUMNS])
    ws.append(EXAMPLE)
    header_fill = PatternFill("solid", fgColor="FF6A00")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
    for col, width in zip("ABCDEFGHIJ", [38, 40, 16, 16, 12, 12, 12, 14, 12, 34], strict=True):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "A2"
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _check_archive(uploaded):
    """Refuse une archive .xlsx piégée avant de l'ouvrir (bombe de décompression).

    Un .xlsx est un zip : 5 Mo compressés peuvent se décompresser en plusieurs Go,
    qu'openpyxl chargerait en mémoire (table des textes partagés).
    """
    try:
        with zipfile.ZipFile(uploaded) as archive:
            entries = archive.infolist()
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise ImportError_([gettext("Fichier Excel illisible.")]) from exc
    finally:
        uploaded.seek(0)
    if len(entries) > MAX_ARCHIVE_ENTRIES or sum(e.file_size for e in entries) > MAX_UNCOMPRESSED_SIZE:
        raise ImportError_([gettext("Fichier Excel trop lourd une fois décompressé.")])


def parse_rows(uploaded):
    _check_archive(uploaded)
    try:
        wb = load_workbook(uploaded, read_only=True, data_only=True)
    except (InvalidFileException, KeyError, OSError, ValueError) as exc:
        raise ImportError_([gettext("Fichier Excel illisible.")]) from exc
    ws = wb.worksheets[0]
    rows = []
    for index, values in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        values = list(values or [])[: len(COLUMNS)]
        if not any(v not in (None, "") for v in values):
            continue
        values += [None] * (len(COLUMNS) - len(values))
        rows.append((index, {key: _cell(v) for (key, _), v in zip(COLUMNS, values, strict=True)}))
        if len(rows) > MAX_ROWS:
            raise ImportError_([gettext("Trop de lignes (%(max)s au maximum).") % {"max": MAX_ROWS}])
    wb.close()
    if not rows:
        raise ImportError_([gettext("Le fichier ne contient aucune ligne de produit.")])
    return rows


@transaction.atomic
def import_products(uploaded, supplier):
    """Crée les propositions. Renvoie la liste des produits créés ou lève ImportError_."""
    rows = parse_rows(uploaded)
    forms, errors = [], []
    for index, data in rows:
        form = ProductForm(data=data)
        if form.is_valid():
            forms.append((form, data["variants"]))
        else:
            for field, messages in form.errors.items():
                label = form.fields[field].label if field in form.fields else field
                errors.append(f"Ligne {index} — {label} : {' '.join(messages)}")
    if errors:
        raise ImportError_(errors)

    created = []
    for form, variants in forms:
        product = form.save(commit=False)
        product.supplier = supplier
        product.status = Product.Status.PROPOSED
        product.save()
        for label in [v.strip() for v in variants.replace("；", ";").split(";") if v.strip()][:30]:
            ProductVariant.objects.create(product=product, label_original=label[:120], stock=product.stock)
        ProductStatusLog.objects.create(
            product=product, to_status=product.status, changed_by=supplier, note="Import Excel"
        )
        created.append(product)
    return created
