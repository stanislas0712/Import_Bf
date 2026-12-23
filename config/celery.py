import os

from celery import Celery

# Production par défaut, comme wsgi.py et asgi.py. Ce module est importé avant eux (par
# config/__init__.py) : une autre valeur ici l'emporterait sur la leur.
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.reglages.prod")

app = Celery("config")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
