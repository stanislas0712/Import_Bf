from django.core.management.base import BaseCommand, CommandError

from apps.sauvegardes import services


class Command(BaseCommand):
    help = (
        "Restaure une sauvegarde dans une base PostgreSQL du serveur de l'application. "
        "Par défaut, la base cible doit être vide (créée pour l'occasion)."
    )

    def add_arguments(self, parser):
        parser.add_argument("nom", help="Fichier à restaurer (voir verifier_sauvegarde --liste).")
        parser.add_argument("--base", required=True, help="Nom de la base PostgreSQL cible.")
        parser.add_argument(
            "--remplacer",
            action="store_true",
            help="Remplacer le contenu d'une base non vide (en une transaction). À utiliser avec prudence.",
        )

    def handle(self, *args, **options):
        if options["remplacer"]:
            answer = input(
                f"Le contenu actuel de la base « {options['base']} » sera remplacé. Taper son nom : "
            )
            if answer.strip() != options["base"]:
                raise CommandError("Restauration annulée.")
        try:
            manifest = services.restore(options["nom"], options["base"], replace=options["remplacer"])
        except services.BackupError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            self.style.SUCCESS(
                f"Base « {options['base']} » restaurée depuis la copie du {manifest['created_at']}."
            )
        )
