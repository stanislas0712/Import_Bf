"""Tâches planifiées des sauvegardes (horaires : CELERY_BEAT_SCHEDULE)."""

from celery import shared_task

from . import services


@shared_task(name="backups.nightly")
def nightly_backup():
    """Sauvegarde de la base, puis des documents, puis rotation. Un échec n'empêche pas la suite :
    chaque étape est tracée et signalée par e-mail à l'équipe."""
    report = {}
    for step in (services.backup_database, services.backup_documents, services.prune):
        try:
            run = step()
            report[run.kind] = run.status
        except services.BackupError as exc:
            report[step.__name__] = f"échec : {exc}"
    return report


@shared_task(name="backups.verify")
def verify_backup():
    try:
        return services.verify_latest().status
    except services.BackupError as exc:
        return f"échec : {exc}"


@shared_task(name="backups.check_freshness")
def check_freshness():
    return services.check_freshness()
