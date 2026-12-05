from django.core.management.base import BaseCommand

from apps.comptes.confidentialite import purge_expired_otps


class Command(BaseCommand):
    help = "Supprime les codes SMS de plus de 24 h (à lancer chaque jour, par cron ou Celery beat)."

    def handle(self, *args, **options):
        self.stdout.write(f"{purge_expired_otps()} code(s) SMS supprimé(s).")
