"""Cahier des charges v2 : fonctions internes en groupes Django.

Les gestionnaires existants gardent leurs accès (fiches et suivi des commandes) : ils sont
placés dans les groupes Catalogue et Commandes. Les droits des groupes sont ajoutés après la
migration (apps.comptes.groupes.sync_groups, signal post_migrate). Les e-mails de l'équipe,
déjà utilisés pour se connecter, sont tenus pour vérifiés.
"""

from django.db import migrations
from django.db.models import F

FUNCTIONS = ["Catalogue", "Commandes", "Logistique", "Comptable", "Responsable commercial", "Administration"]


def forwards(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    User = apps.get_model("accounts", "User")
    groups = {name: Group.objects.get_or_create(name=name)[0] for name in FUNCTIONS}
    for user in User.objects.filter(role="manager"):
        user.groups.add(groups["Catalogue"], groups["Commandes"])
    User.objects.filter(role__in=["manager", "admin"], email_verified_at__isnull=True).exclude(email="").update(
        email_verified_at=F("date_joined")
    )


def backwards(apps, schema_editor):
    # Les groupes et les appartenances restent : rien ne se perd en revenant en arrière.
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0008_roles_v2_email_verifie"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
