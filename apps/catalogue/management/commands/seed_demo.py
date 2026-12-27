"""Catalogue de démonstration (développement uniquement).

    python manage.py seed_demo

Crée les paramètres de prix, un gestionnaire (identifiants : DEMO_SUPPLIER_*),
les catégories de départ du cahier des charges (§ 9) et ~30 produits publiés, sans photo
(« Photo à venir ») tant que le gestionnaire n'a pas envoyé les vraies.
"""

import random
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.text import slugify

from apps.backoffice.models import DutyRate, ExchangeRate, FreightMode, FreightRate, HSCode, PricingSettings
from apps.catalogue.models import Category, Product, ProductImage, ProductPriceTier, ProductVariant
from apps.catalogue.services import change_status
from apps.comptes.models import User

CATEGORIES = [
    (
        "Accessoires de téléphone",
        "accessoires-telephone",
        "#e8f1ff",
        ["Écouteurs et audio", "Chargeurs et câbles", "Coques", "Supports"],
    ),
    ("Mode et chaussures", "mode-chaussures", "#fdeef3", ["Chaussures", "Sacs", "Montres"]),
    ("Cosmétiques et beauté", "cosmetiques-beaute", "#fff1e6", ["Soins", "Cheveux"]),
    ("Petit électroménager", "petit-electromenager", "#eaf7f0", ["Cuisine", "Ventilation"]),
    ("Pièces et accessoires moto", "pieces-moto", "#f1eefe", ["Casques", "Éclairage"]),
]

# Slug conservé quand une sous-catégorie est renommée (les liens existants restent valides).
SUBCATEGORY_SLUGS = {"Écouteurs et audio": "ecouteurs"}

# (catégorie, nom, description, prix CNY, poids kg, dims cm, MOQ, paliers, variantes)
PRODUCTS = [
    (
        "Écouteurs et audio",
        "Écouteurs sans fil Bluetooth 5.3 avec boîtier de charge",
        "Autonomie 6 h (24 h avec le boîtier), réduction de bruit, commandes tactiles.",
        28,
        0.12,
        (9, 7, 4),
        1,
        [(10, "0.08"), (50, "0.15")],
        ["Blanc", "Noir"],
    ),
    (
        "Écouteurs et audio",
        "Casque audio pliable stéréo avec micro",
        "Son stéréo, coussinets confortables, câble jack 3,5 mm.",
        35,
        0.25,
        (20, 18, 8),
        1,
        [(10, "0.07")],
        ["Noir", "Bleu", "Rose"],
    ),
    (
        "Écouteurs et audio",
        "Enceinte Bluetooth portable étanche IPX6",
        "Batterie 2400 mAh, radio FM, lecteur carte TF.",
        42,
        0.45,
        (18, 8, 8),
        1,
        [(6, "0.06"), (24, "0.12")],
        [],
    ),
    (
        "Chargeurs et câbles",
        "Chargeur rapide 33 W USB-C + câble 1 m",
        "Compatible Android et iPhone, protection surchauffe.",
        14,
        0.09,
        (8, 6, 4),
        2,
        [(20, "0.10"), (100, "0.18")],
        [],
    ),
    (
        "Chargeurs et câbles",
        "Batterie externe 20 000 mAh charge rapide",
        "Deux sorties USB, une USB-C, affichage du niveau.",
        48,
        0.42,
        (14, 7, 3),
        1,
        [(10, "0.07"), (40, "0.12")],
        ["Noir", "Blanc"],
    ),
    (
        "Chargeurs et câbles",
        "Lot de 3 câbles USB-C tressés 2 m",
        "Nylon tressé résistant, charge 3 A.",
        9,
        0.15,
        (12, 10, 3),
        3,
        [(30, "0.10")],
        [],
    ),
    (
        "Coques",
        "Coque antichoc transparente pour smartphone",
        "Coins renforcés, bords surélevés pour l'écran.",
        4,
        0.04,
        (17, 9, 2),
        5,
        [(50, "0.15"), (200, "0.25")],
        ["iPhone 13", "iPhone 14", "Samsung A54"],
    ),
    (
        "Supports",
        "Support téléphone voiture et moto 360°",
        "Fixation guidon ou grille d'aération, rotation 360°.",
        12,
        0.18,
        (12, 10, 8),
        1,
        [(10, "0.10")],
        [],
    ),
    (
        "Chaussures",
        "Baskets homme légères respirantes",
        "Semelle EVA, maille respirante, idéales pour la marche.",
        58,
        0.75,
        (32, 21, 12),
        1,
        [(6, "0.06"), (12, "0.10")],
        ["40", "41", "42", "43", "44"],
    ),
    (
        "Chaussures",
        "Sandales femme à talon compensé",
        "Bride réglable, semelle antidérapante.",
        36,
        0.5,
        (28, 18, 9),
        1,
        [(6, "0.07"), (24, "0.12")],
        ["37", "38", "39", "40"],
    ),
    (
        "Chaussures",
        "Claquettes unisexes confort",
        "Matière souple et légère, séchage rapide.",
        12,
        0.3,
        (29, 12, 5),
        2,
        [(20, "0.12"), (60, "0.2")],
        ["39-40", "41-42", "43-44"],
    ),
    (
        "Sacs",
        "Sac à main femme en simili cuir",
        "Grande capacité, bandoulière amovible, fermeture zip.",
        55,
        0.6,
        (30, 12, 22),
        1,
        [(5, "0.06"), (20, "0.12")],
        ["Noir", "Beige", "Bordeaux"],
    ),
    (
        "Sacs",
        "Sac à dos ordinateur 15,6 pouces avec port USB",
        "Compartiment rembourré, tissu imperméable.",
        62,
        0.8,
        (45, 30, 15),
        1,
        [(10, "0.08")],
        [],
    ),
    (
        "Montres",
        "Montre connectée sport écran 1,8 pouce",
        "Appels Bluetooth, suivi cardiaque, 7 jours d'autonomie.",
        75,
        0.15,
        (10, 8, 6),
        1,
        [(5, "0.05"), (20, "0.10")],
        ["Noir", "Or rose"],
    ),
    (
        "Montres",
        "Montre homme quartz bracelet acier",
        "Étanche 3 ATM, verre minéral, date.",
        45,
        0.12,
        (10, 8, 6),
        1,
        [(10, "0.08")],
        [],
    ),
    (
        "Soins",
        "Sérum visage vitamine C 30 ml",
        "Éclat du teint, texture légère, pour tous types de peau.",
        16,
        0.08,
        (12, 4, 4),
        3,
        [(24, "0.12"), (96, "0.2")],
        [],
    ),
    (
        "Soins",
        "Set de 12 pinceaux de maquillage avec trousse",
        "Poils synthétiques doux, manche bois.",
        22,
        0.2,
        (20, 8, 4),
        1,
        [(10, "0.10"), (50, "0.18")],
        [],
    ),
    (
        "Soins",
        "Crème hydratante karité et aloe vera 250 ml",
        "Nourrit les peaux sèches, sans parabène.",
        13,
        0.3,
        (8, 8, 10),
        3,
        [(24, "0.10")],
        [],
    ),
    (
        "Cheveux",
        "Perruque lisse cheveux synthétiques 60 cm",
        "Fibre résistante à la chaleur, bonnet ajustable.",
        68,
        0.3,
        (25, 20, 6),
        1,
        [(5, "0.07"), (20, "0.12")],
        ["Noir naturel", "Brun"],
    ),
    (
        "Cheveux",
        "Sèche-cheveux ionique 2000 W",
        "3 températures, 2 vitesses, embout concentrateur.",
        52,
        0.65,
        (25, 22, 9),
        1,
        [(6, "0.06")],
        [],
    ),
    (
        "Cuisine",
        "Mixeur blender 1,5 L 350 W",
        "Bol en verre, 2 vitesses et fonction pulse, lames inox.",
        85,
        2.1,
        (22, 20, 38),
        1,
        [(4, "0.05")],
        [],
    ),
    (
        "Cuisine",
        "Bouilloire électrique inox 1,8 L",
        "Arrêt automatique, base 360°.",
        38,
        0.9,
        (22, 16, 24),
        1,
        [(6, "0.06"), (24, "0.1")],
        [],
    ),
    (
        "Cuisine",
        "Friteuse à air 4,5 L sans huile",
        "Écran tactile, 8 programmes, panier antiadhésif.",
        168,
        3.6,
        (32, 30, 33),
        1,
        [(3, "0.04")],
        [],
    ),
    (
        "Ventilation",
        "Ventilateur rechargeable solaire 16 pouces",
        "Batterie intégrée, port USB, panneau solaire fourni.",
        135,
        3.2,
        (45, 20, 45),
        1,
        [(4, "0.05")],
        [],
    ),
    (
        "Ventilation",
        "Mini ventilateur USB portable",
        "3 vitesses, batterie 1200 mAh, silencieux.",
        11,
        0.15,
        (12, 6, 18),
        2,
        [(20, "0.12"), (100, "0.2")],
        ["Blanc", "Rose", "Vert"],
    ),
    (
        "Casques",
        "Casque moto intégral homologué",
        "Visière anti-rayures, intérieur amovible lavable.",
        145,
        1.5,
        (38, 30, 30),
        1,
        [(4, "0.05"), (10, "0.08")],
        ["M", "L", "XL"],
    ),
    (
        "Casques",
        "Casque moto jet ouvert avec visière",
        "Léger, aéré, idéal pour la ville.",
        78,
        1.1,
        (32, 28, 26),
        1,
        [(5, "0.06"), (20, "0.1")],
        ["M", "L"],
    ),
    (
        "Éclairage",
        "Phares LED moto 12 V (paire)",
        "Faisceau puissant, étanche IP67, montage universel.",
        26,
        0.35,
        (12, 10, 10),
        1,
        [(10, "0.08"), (40, "0.14")],
        [],
    ),
    (
        "Éclairage",
        "Rétroviseurs moto universels (paire)",
        "Filetage 8 et 10 mm, verre convexe.",
        15,
        0.45,
        (25, 12, 8),
        2,
        [(20, "0.10")],
        [],
    ),
    (
        "Éclairage",
        "Antivol bloque-disque moto avec alarme",
        "Alarme 110 dB, acier trempé.",
        32,
        0.4,
        (12, 8, 6),
        1,
        [(10, "0.08")],
        [],
    ),
]

# Compte gestionnaire de démonstration (développement uniquement) : téléphone et mot de passe.
DEMO_SUPPLIER_PHONE = "+8613800000000"
DEMO_SUPPLIER_PASSWORD = "demo-fournisseuse-2026"


def _remove_generated_images():
    """Supprime les anciens visuels générés (media/products/…/demo-*.webp) et leurs lignes."""
    old = ProductImage.objects.filter(image__contains="/demo-")
    for image in old:
        image.image.delete(save=False)
        if image.thumbnail:
            image.thumbnail.delete(save=False)
    old.delete()


DEMO_HS_CODE = "0000"


class Command(BaseCommand):
    help = "Remplit la base avec un catalogue de démonstration (développement uniquement)."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Supprime d'abord les produits de démo.")

    @transaction.atomic
    def handle(self, *args, reset=False, **options):
        if not settings.DEBUG:
            raise CommandError("Commande réservée au développement (DEBUG=True).")

        supplier, _ = User.objects.get_or_create(
            phone=DEMO_SUPPLIER_PHONE, defaults={"role": User.Role.MANAGER, "first_name": "Fournisseuse"}
        )
        if not supplier.password or not supplier.has_usable_password():
            supplier.set_password(DEMO_SUPPLIER_PASSWORD)
            supplier.save(update_fields=["password"])
        _remove_generated_images()
        if reset:
            Product.objects.filter(supplier=supplier, order_items__isnull=True).delete()

        if PricingSettings.current() is None:
            PricingSettings.objects.create(
                supplier_commission=Decimal("0.05"),
                transfer_fee=Decimal("0.03"),
                customs_rate=Decimal("0.20"),
                margin_rate=Decimal("0.25"),
                default_freight_mode=FreightMode.AIR,
                rounding_step_xof=50,
                note="Valeurs de démonstration",
            )
        if ExchangeRate.current() is None:
            ExchangeRate.objects.create(cny_to_xof=Decimal("84.50"), source="démo")
        if FreightRate.current(mode=FreightMode.AIR) is None:
            FreightRate.objects.create(
                mode=FreightMode.AIR, price_per_kg_xof=7500, transit_days_min=10, transit_days_max=18
            )
        if FreightRate.current(mode=FreightMode.SEA) is None:
            FreightRate.objects.create(
                mode=FreightMode.SEA, price_per_cbm_xof=260000, transit_days_min=45, transit_days_max=70
            )

        # Code SH fictif (« 0000 ») : la publication exige un code SH et son taux (RG-PRX-05).
        # Ce n'est pas un vrai code ni un vrai taux : à remplacer par ceux du transitaire.
        demo_hs, _ = HSCode.objects.get_or_create(
            code=DEMO_HS_CODE, defaults={"label": "Code SH de démonstration – à remplacer"}
        )
        if DutyRate.current(hs_code=demo_hs) is None:
            DutyRate.objects.create(
                hs_code=demo_hs, rate=Decimal("0.20"), source="démo", note="Démonstration"
            )

        subcats = {}
        for position, (name, slug, _color, children) in enumerate(CATEGORIES):
            parent, _ = Category.objects.get_or_create(
                slug=slug, defaults={"name": name, "position": position}
            )
            for i, child in enumerate(children):
                sub, _ = Category.objects.update_or_create(
                    slug=f"{slug}-{SUBCATEGORY_SLUGS.get(child) or slugify(child)}",
                    defaults={"name": child, "parent": parent, "position": i},
                )
                subcats[child] = sub

        created = 0
        for cat, name, desc, cny, kg, dims, moq, tiers, variants in PRODUCTS:
            existing = Product.objects.filter(name=name).first()
            if existing:
                # Relance : on remet le produit dans sa catégorie (sous-catégories réorganisées).
                if existing.category_id != subcats[cat].pk:
                    existing.category = subcats[cat]
                    existing.save(update_fields=["category"])
                continue
            product = Product.objects.create(
                supplier=supplier,
                name_original=name,
                description_original=desc,
                name=name,
                description=desc,
                price_cny=Decimal(cny),
                weight_kg=Decimal(str(kg)),
                length_cm=dims[0],
                width_cm=dims[1],
                height_cm=dims[2],
                min_order_qty=moq,
                stock=random.Random(name).randint(40, 500),
                category=subcats[cat],
                hs_code=DEMO_HS_CODE,
            )
            for min_qty, discount in tiers:
                ProductPriceTier.objects.create(
                    product=product, min_qty=min_qty, discount_rate=Decimal(discount)
                )
            for label in variants:
                ProductVariant.objects.create(product=product, label_original=label, label=label, stock=50)
            # Pas de photo inventée : la fiche affiche « Photo à venir » jusqu'aux vraies photos
            # du gestionnaire. Publication sans photo réservée à la démo (DEBUG).
            change_status(product, Product.Status.IN_REVIEW)
            change_status(product, Product.Status.PRICED)
            change_status(product, Product.Status.PUBLISHED, require_photo=False)
            created += 1

        from django.core.cache import cache

        cache.delete("storefront:menu")
        self.stdout.write(self.style.SUCCESS(f"{created} produit(s) de démonstration publiés."))
