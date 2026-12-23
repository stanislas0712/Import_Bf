from django.core.management.base import BaseCommand

from apps.catalogue.models import ProductImage


class Command(BaseCommand):
    help = "Crée les miniatures manquantes ; --all les refait toutes (après un changement de taille)."

    def add_arguments(self, parser):
        parser.add_argument("--all", action="store_true", help="Refait aussi les miniatures existantes.")

    def handle(self, *args, all=False, **options):
        images = ProductImage.objects.all() if all else ProductImage.objects.filter(thumbnail="")
        done = failed = 0
        for image in images.select_related("product").iterator():
            old = image.thumbnail.name
            image.thumbnail = ""
            image.save(update_fields=["thumbnail"])
            if image.thumbnail:
                done += 1
                if old and old != image.thumbnail.name:
                    image.thumbnail.storage.delete(old)
            else:
                failed += 1
                self.stderr.write(f"Photo illisible : {image.image.name}")
        self.stdout.write(self.style.SUCCESS(f"{done} miniature(s) créée(s), {failed} échec(s)."))
