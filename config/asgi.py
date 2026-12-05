"""
ASGI config for config project.

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/5.2/howto/deployment/asgi/
"""

import os

from django.core.asgi import get_asgi_application

# Production par défaut : un oubli de DJANGO_SETTINGS_MODULE ne doit jamais
# servir le site en mode développement (DEBUG, code SMS affiché…).
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.reglages.prod")

application = get_asgi_application()
