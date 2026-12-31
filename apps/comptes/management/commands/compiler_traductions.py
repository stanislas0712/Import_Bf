"""Compile les traductions du projet (locale/*/LC_MESSAGES/django.po) en .mo, sans GNU gettext.

À lancer après chaque modification d'un .po ; les .mo sont suivis par git, comme les fichiers
construits de static/. Avec GNU gettext installé, `manage.py compilemessages` donne le même
résultat.
"""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.comptes.traductions import PoError, compile_po


class Command(BaseCommand):
    help = "Compile locale/*/LC_MESSAGES/django.po en .mo (Python pur, sans GNU gettext)."

    def handle(self, *args, **options):
        done = 0
        for folder in settings.LOCALE_PATHS:
            for po in sorted(folder.glob("*/LC_MESSAGES/django.po")):
                try:
                    target = compile_po(po)
                except PoError as exc:
                    raise CommandError(str(exc)) from exc
                done += 1
                self.stdout.write(f"{target.relative_to(settings.BASE_DIR)}")
        if not done:
            raise CommandError("Aucun fichier django.po trouvé dans LOCALE_PATHS.")
