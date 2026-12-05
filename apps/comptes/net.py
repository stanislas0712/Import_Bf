from django.conf import settings


def client_ip(request) -> str:
    """Adresse IP du visiteur, y compris derrière Nginx.

    Derrière un proxy, REMOTE_ADDR est l'adresse du proxy : tous les visiteurs
    auraient la même, et les limites par IP (envois d'OTP, connexions) bloqueraient
    tout le monde à la fois. Chaque proxy de confiance ajoute l'adresse qu'il voit à
    la fin de X-Forwarded-For ; on lit donc l'entrée placée par le dernier proxy de
    confiance (NUM_PROXIES). Les entrées plus à gauche, que le visiteur peut
    inventer, sont ignorées.
    """
    remote = request.META.get("REMOTE_ADDR", "")
    proxies = getattr(settings, "NUM_PROXIES", 0)
    if proxies <= 0:
        return remote
    forwarded = [part.strip() for part in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")]
    forwarded = [part for part in forwarded if part]
    if len(forwarded) >= proxies:
        return forwarded[-proxies]
    return remote
