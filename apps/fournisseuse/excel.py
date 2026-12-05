"""Import Excel des propositions (option B du cahier des charges, en secours de la saisie).

Une ligne = un produit. Chaque ligne est validée avec le même formulaire que la
saisie à l'écran ; si une seule ligne est invalide, rien n'est importé.
Les photos s'ajoutent ensuite produit par produit.
"""

import io
import zipfile

from django.db import transaction
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils.exceptions import InvalidFileException

from apps.catalogue.models import Product, ProductStatusLog, ProductVariant

from .forms import ProductForm

MAX_ROWS = 500
MAX_UNCOMPRESSED_SIZE = 50 * 1024 * 1024  # 50 Mo une fois décompressé
MAX_ARCHIVE_ENTRIES = 200

COLUMNS = [
    ("name_original", "Product name · 产品名称 *"),
    ("description_original", "Description · 产品描述"),
    ("price_cny", "Price CNY · 采购价（元）*"),
    ("weight_kg", "Weight kg · 重量（公斤）*"),
    ("length_cm", "Length cm · 长 *"),
    ("width_cm", "Width cm · 宽 *"),
    ("height_cm", "Height cm · 高 *"),
    ("min_order_qty", "Min order · 起订量 *"),
    ("stock", "Stock · 库存 *"),
    ("variants", "Options, separated by ; · 规格（用 ; 分隔）"),
]

EXAMPLE = [
    "Wireless earbuds Bluetooth 5.3",
    "Charging case, 24 h battery",
    28,
    0.12,
    9,
    7,
    4,
    1,
    300,
    "White; Black",
]


class ImportError_(Exception):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = errors


def template_workbook() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Products"
    ws.append([label for _, label in COLUMNS])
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
        raise ImportError_(["Unreadable Excel file. · 无法读取 Excel 文件。"]) from exc
    finally:
        uploaded.seek(0)
    if len(entries) > MAX_ARCHIVE_ENTRIES or sum(e.file_size for e in entries) > MAX_UNCOMPRESSED_SIZE:
        raise ImportError_(["Excel file too large once unzipped. · Excel 文件解压后过大。"])


def parse_rows(uploaded):
    _check_archive(uploaded)
    try:
        wb = load_workbook(uploaded, read_only=True, data_only=True)
    except (InvalidFileException, KeyError, OSError, ValueError) as exc:
        raise ImportError_(["Unreadable Excel file. · 无法读取 Excel 文件。"]) from exc
    ws = wb.worksheets[0]
    rows = []
    for index, values in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        values = list(values or [])[: len(COLUMNS)]
        if not any(v not in (None, "") for v in values):
            continue
        values += [None] * (len(COLUMNS) - len(values))
        rows.append((index, {key: _cell(v) for (key, _), v in zip(COLUMNS, values, strict=True)}))
        if len(rows) > MAX_ROWS:
            raise ImportError_([f"Too many rows ({MAX_ROWS} max). · 行数过多（最多 {MAX_ROWS} 行）。"])
    wb.close()
    if not rows:
        raise ImportError_(["The file has no product rows. · 文件中没有产品。"])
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
                errors.append(f"Row {index} · 第 {index} 行 — {label}: {' '.join(messages)}")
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
            product=product, to_status=product.status, changed_by=supplier, note="Excel import"
        )
        created.append(product)
    return created
