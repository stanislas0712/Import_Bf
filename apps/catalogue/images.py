"""Photos produits : vérification, redimensionnement et conversion en WebP (pages < 1,5 Mo en 3G).

Chaque photo existe en deux tailles :
- l'image principale, 1200 px max, pour la fiche produit ;
- une miniature de 600 px pour les grandes cartes carrées du catalogue, le panier et
  les commandes : nette sur les écrans de téléphone, bien plus légère que la photo.
"""

import io
import os

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

from .models import MAX_IMAGE_SIZE

MAX_SIDE = 1200
THUMB_SIDE = 600
WEBP_QUALITY = 80
THUMB_QUALITY = 72
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}

# Refuse les images aux dimensions démesurées (bombe de décompression) bien avant
# le seuil par défaut de Pillow (~179 Mpx) : 40 Mpx couvrent tous les appareils photo.
Image.MAX_IMAGE_PIXELS = 40_000_000


def _open(fileobj, name):
    if hasattr(fileobj, "seek"):
        fileobj.seek(0)
    try:
        img = Image.open(fileobj)
        if img.format not in ALLOWED_FORMATS:
            raise ValidationError(f"{name} : format accepté JPG, PNG ou WebP.")
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValidationError(f"{name} : fichier image illisible.") from exc
    return img


def _encode(img, side, quality, stem) -> ContentFile:
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((side, side))
    buffer = io.BytesIO()
    img.save(buffer, "WEBP", quality=quality)
    return ContentFile(buffer.getvalue(), name=f"{stem}.webp")


def _stem(name):
    return os.path.splitext(os.path.basename(name or ""))[0][:60] or "photo"


def to_webp(uploaded):
    """Renvoie la photo en WebP (1200 px max). Lève ValidationError si ce n'est pas une image valide.

    Une photo déjà en WebP et à la bonne taille est renvoyée telle quelle (pas de
    seconde compression).
    """
    if uploaded.size > MAX_IMAGE_SIZE:
        raise ValidationError(f"{uploaded.name} : image trop lourde (5 Mo maximum).")
    img = _open(uploaded, uploaded.name)
    if img.format == "WEBP" and max(img.size) <= MAX_SIDE:
        uploaded.seek(0)
        return uploaded
    return _encode(img, MAX_SIDE, WEBP_QUALITY, _stem(uploaded.name))


def make_thumbnail(fileobj, name) -> ContentFile:
    """Miniature WebP de 600 px. Lève ValidationError si l'image est illisible."""
    thumb = _encode(_open(fileobj, name), THUMB_SIDE, THUMB_QUALITY, _stem(name) + "-thumb")
    if hasattr(fileobj, "seek"):
        fileobj.seek(0)
    return thumb
