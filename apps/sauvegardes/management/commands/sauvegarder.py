from django.core.management.base import BaseCommand, CommandError

from apps.sauvegardes import services


class Command(BaseCommand):
    help = "Sauvegarde chiffrée de la base (et des documents), puis rotation des anciennes copies."

    def add_arguments(self, parser):
        parser.add_argument("--base-seulement", action="store_true", help="Ne pas copier les documents.")
        parser.add_argument(
            "--sans-rotation", action="store_true", help="Ne supprimer aucune ancienne copie."
        )

    def handle(self, *args, **options):
        try:
            run = services.backup_database()
            self.stdout.write(self.style.SUCCESS(f"Base sauvegardée : {run.name} ({run.size_bytes} octets)."))
            if not options["base_seulement"]:
                docs = services.backup_documents()
                self.stdout.write(self.style.SUCCESS(f"Documents : {docs.details}."))
            if not options["sans_rotation"]:
                pruned = services.prune()
                self.stdout.write(f"Rotation : {len(pruned.details['removed'])} copie(s) supprimée(s).")
        except services.BackupError as exc:
            raise CommandError(str(exc)) from exc
