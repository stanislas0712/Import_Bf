from django.core.management.base import BaseCommand

from apps.catalogue.models import ProductImage


class Command(BaseCommand):
    help = "Crée les miniatures 400 px manquantes (photos ajoutées avant leur mise en place)."

    def handle(self, *args, **options):
        done = failed = 0
        for image in ProductImage.objects.filter(thumbnail="").select_related("product").iterator():
            image.save(update_fields=["thumbnail"])
            if image.thumbnail:
                done += 1
            else:
                failed += 1
                self.stderr.write(f"Photo illisible : {image.image.name}")
        self.stdout.write(self.style.SUCCESS(f"{done} miniature(s) créée(s), {failed} échec(s)."))
