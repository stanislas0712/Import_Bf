# Image de production (Render) : service web et worker Celery.
# Docker plutôt que l'environnement Python de Render : les sauvegardes ont besoin de pg_dump,
# pg_restore et psql, dans la même version majeure que le serveur PostgreSQL (16).
FROM python:3.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DJANGO_SETTINGS_MODULE=config.reglages.prod

# Dépôt officiel PostgreSQL : Debian 12 ne fournit que la version 15.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates postgresql-common \
    && /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y \
    && apt-get install -y --no-install-recommends postgresql-client-16 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY dependances/base.txt dependances/base.txt
RUN pip install -r dependances/base.txt

COPY . .

# Valeurs factices, limitées à cette commande : collectstatic charge les réglages de production
# mais ne se connecte à rien.
RUN DJANGO_SECRET_KEY=construction \
    DATABASE_URL=postgres://x:x@localhost/x \
    S3_ACCESS_KEY=x S3_SECRET_KEY=x S3_PUBLIC_BUCKET=x S3_PRIVATE_BUCKET=y \
    python manage.py collectstatic --noinput

RUN useradd --create-home --uid 10001 app
USER app

# Render fournit PORT (10000 par défaut).
CMD ["sh", "-c", "exec gunicorn config.wsgi:application --bind 0.0.0.0:${PORT:-10000} --workers 2 --threads 4 --timeout 60 --worker-tmp-dir /dev/shm --access-logfile -"]
