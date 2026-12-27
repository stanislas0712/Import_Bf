from django.core.management.base import BaseCommand

from apps.sauvegardes import chiffrement


class Command(BaseCommand):
    help = "Génère une clé de chiffrement des sauvegardes (à mettre dans BACKUP_ENCRYPTION_KEY)."

    def handle(self, *args, **options):
        self.stdout.write(chiffrement.new_key())
        self.stderr.write(
            "Conservez cette clé hors du serveur et hors des sauvegardes (gestionnaire de mots de passe, "
            "copie papier au coffre). Sans elle, les sauvegardes sont illisibles."
        )
