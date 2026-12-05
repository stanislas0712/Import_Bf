"""
WSGI config for config project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/5.2/howto/deployment/wsgi/
"""

import os

from django.core.wsgi import get_wsgi_application

# Production par défaut : un oubli de DJANGO_SETTINGS_MODULE ne doit jamais
# servir le site en mode développement (DEBUG, code SMS affiché…).
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.reglages.prod")

application = get_wsgi_application()
