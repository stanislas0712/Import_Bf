from django.core.management.base import BaseCommand, CommandError

from apps.sauvegardes import services


class Command(BaseCommand):
    help = "Restaure une sauvegarde dans une base temporaire, contrôle son contenu, puis supprime cette base."

    def add_arguments(self, parser):
        parser.add_argument(
            "nom", nargs="?", help="Fichier (base/importfaso-….dump.enc). Défaut : la plus récente."
        )
        parser.add_argument("--liste", action="store_true", help="Lister les copies disponibles.")

    def handle(self, *args, **options):
        if options["liste"]:
            for moment, name in services.database_backups():
                self.stdout.write(f"{moment:%d/%m/%Y %H:%M} UTC  {name}")
            return
        try:
            run = services.verify_latest(options["nom"])
        except services.BackupError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"Restauration réussie et contrôlée : {run.name}"))
        for table, count in run.details["restored"].items():
            self.stdout.write(f"  {table:<28} {count:>8} (attendu ≥ {run.details['expected'][table]})")
