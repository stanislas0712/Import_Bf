# Rapport de sécurité — Plateforme d'import Chine – Burkina

Branche : `securite/audit-complet` · Date : 5 décembre 2026 · Django 5.2 LTS

Audit du code de bout en bout, puis une correction par commit, chacune avec ses tests.
Résultat : **9 corrections, 0 faille connue restante dans le code audité**, 151 tests au vert.

## Résumé

| # | Gravité | Problème | État | Commit |
|---|---------|----------|------|--------|
| H1 | Haute | Un code SMS ouvrait aussi les comptes de l'équipe et de la fournisseuse | Corrigé | `859ae86` |
| H2 | Haute | PostgreSQL, Redis et MinIO de dev ouverts sur le réseau (Redis sans mot de passe + cache en pickle = exécution de code) | Corrigé | `d710897`, `443fd9b` |
| M1 | Moyenne | Un serveur démarré sans réglage tournait en mode développement (DEBUG, code SMS affiché) | Corrigé | `76212c6` |
| M2 | Moyenne | Admin et espace fournisseuse : pas de blocage après échecs côté admin, message qui confirmait le mot de passe d'un admin | Corrigé (2FA : voir « À faire ») | `2ba4d9e` |
| M3 | Moyenne | Envoi de SMS abusable (« SMS pumping ») : n'importe quel indicatif, adresses IPv6 tournantes, pas de plafond global | Corrigé | `24827c1`, `a681907` |
| L1 | Basse | HTMX chargé depuis un CDN, scripts en ligne, pas de Content-Security-Policy | Corrigé | `522d60f` |
| L2 | Basse | Import Excel : un fichier piégé (bombe de décompression) pouvait saturer la mémoire | Corrigé | `5a6463f` |
| C1 | Confidentialité | Numéros complets dans les journaux, pages privées gardées en cache, codes SMS conservés indéfiniment | Corrigé | `99e2406` |
| I1 | Hygiène | Pas d'analyse de sécurité automatique, actions GitHub non épinglées | Corrigé | `27bcffd` |

## Détail des corrections

### H1 — Connexion par SMS réservée aux clients
- **Où** : `apps/comptes/views.py` (`login_code`).
- **Attaque** : connaître le numéro d'un administrateur suffisait. On demandait un code SMS sur
  ce numéro ; si on l'interceptait (SIM swap, accès au téléphone, opérateur), on entrait dans
  l'administration sans mot de passe.
- **Correction** : `_can_use_sms_login` — seul un compte `client` sans droit staff peut se connecter
  par SMS ; sinon « Code incorrect. » (même message, rien n'est révélé).
- **Test** : `apps/comptes/tests/test_sms_login_roles.py` (admin, agent catalogue, logistique,
  fournisseuse, client marqué staff : tous refusés).

### H2 — Services Docker liés à la machine locale
- **Où** : `docker-compose.yml`.
- **Attaque** : sur un Wi-Fi partagé, n'importe qui pouvait joindre Redis (sans mot de passe). Le cache
  Django stocke des objets Python (pickle) : écrire une valeur piégée = exécuter du code sur le serveur.
- **Correction** : ports publiés sur `127.0.0.1` uniquement ; adresses `127.0.0.1` dans `.env`.
- **Test** : `apps/backoffice/tests/test_configuration.py`.

### M1 — Réglages de production par défaut
- **Où** : `config/wsgi.py`, `config/asgi.py`, `config/reglages/dev.py`, `prod.py`.
- **Correction** : gunicorn/uvicorn démarrent avec `config.reglages.prod` ; les réglages de dev refusent
  un nom de domaine public ; le code SMS n'est jamais affiché en production (`OTP_SHOW_CODE=False`).
- **Test** : `apps/backoffice/tests/test_configuration.py`.

### M2 — Connexions par mot de passe (admin, fournisseuse)
- **Où** : `config/reglages/base.py` (django-axes), `config/urls.py`, `apps/fournisseuse/forms.py`.
- **Attaque** : essais de mots de passe illimités sur `/admin/` ; sur `/fournisseuse/login/`, un compte
  admin avec le bon mot de passe affichait « réservé à la fournisseuse » — ce qui confirmait le mot de passe.
- **Correction** :
  - 5 échecs pour un même compte depuis une même adresse → 30 min de blocage (page 429 FR/EN/ZH) ;
  - adresse de l'admin réglable par `ADMIN_URL` (un chemin secret en production) ;
  - message unique « Wrong phone or password » ;
  - journaux avec numéro masqué, aucun registre des connexions réussies.
- **Test** : `apps/comptes/tests/test_connexion_mot_de_passe.py`, `apps/fournisseuse/tests/test_supplier.py`.
- **Limite** : le blocage vise le couple compte + adresse, pour qu'un inconnu ne puisse pas bloquer la
  fournisseuse à distance. Contre un attaquant disposant de nombreuses adresses, la vraie parade est la
  double authentification (TOTP), prévue avec la partie admin.

### M3 — Numéros réels et limites d'envoi de SMS
- **Où** : `apps/comptes/telephone.py`, `apps/comptes/otp.py`, `apps/commandes/views.py`.
- **Attaque** : un robot demande des codes vers des numéros surtaxés d'autres pays ; chaque SMS est
  facturé à la plateforme.
- **Correction** :
  - numéros vérifiés par `phonenumbers` (base libphonenumber de Google) : indicatif, longueur et préfixes
    réellement attribués. Pays acceptés : Burkina Faso, Côte d'Ivoire (+225, 10 chiffres), Mali, Togo,
    Niger, Bénin, Ghana — réglable par `PHONE_ALLOWED_REGIONS` ;
  - mobiles uniquement (le code part par SMS) ; choix du pays sur le formulaire de connexion ;
  - téléphone du destinataire vérifié aussi à la commande ;
  - limite par adresse IPv6 regroupée par réseau /64 ; plafond global `OTP_GLOBAL_HOURLY_MAX` (300/h)
    avec alerte dans les journaux ; limites existantes conservées (3 codes / 10 min par numéro et par
    adresse, 5 essais par code, code valable 5 min).
- **Test** : `apps/comptes/tests/test_telephone.py`, `test_sms_pumping.py`, `test_otp_limits.py`.

### L1 — Content-Security-Policy
- **Où** : `config/securite.py`, `static/js/site.js`, `static/js/vendor/htmx.min.js`.
- **Correction** : HTMX servi par le site, plus aucun script en ligne ni attribut `onclick`, CSP
  `script-src 'self'`, `frame-ancestors 'none'`, Permissions-Policy (caméra, micro, localisation coupés).
- **Test** : `apps/backoffice/tests/test_entetes.py`.

### L2 — Import Excel
- **Où** : `apps/fournisseuse/excel.py` (`_check_archive`).
- **Correction** : refus d'un fichier qui dépasse 50 Mo une fois décompressé ou 200 éléments internes.
- **Test** : `apps/fournisseuse/tests/test_supplier.py`.

### C1 — Confidentialité des clients et de la fournisseuse
- **Où** : `apps/comptes/confidentialite.py`, `apps/comptes/tasks.py`.
- **Correction** :
  - numéros toujours masqués dans les journaux (« +226 •• •• •• 56 ») ; contenu du SMS jamais journalisé
    en production ;
  - pages personnelles (compte, commandes, panier, connexion, fournisseuse, admin) et toute page d'un
    utilisateur connecté : `Cache-Control: no-store` et `noindex` (téléphones et cybercafés partagés) ;
  - codes SMS supprimés après 24 h (`purger_codes_sms` / tâche Celery `purge_otps`).
- **Déjà en place** : la fournisseuse ne voit ni les clients ni les prix de vente ; un client ne voit
  que ses commandes (404 sinon) ; mots de passe en Argon2 ; codes SMS stockés hachés (HMAC).
- **Test** : `apps/comptes/tests/test_confidentialite.py`.

### I1 — Contrôles automatiques
- **Où** : `.github/workflows/ci.yml`, `.github/dependabot.yml`.
- **Correction** : job `securite` (pip-audit, bandit, gitleaks sur tout l'historique), actions épinglées
  par SHA, jeton en lecture seule, Dependabot hebdomadaire.

## Protection des adresses

| Adresse | Accès | Protection |
|---------|-------|-----------|
| `/`, `/produits/`, `/c/…`, `/p/…` | Public | Produits publiés uniquement (404 sinon) |
| `/panier/…` | Public | Session, POST + CSRF, pas de cache |
| `/connexion/`, `/connexion/code/` | Public | Numéro vérifié, limites d'envoi, 5 essais, clients seulement |
| `/deconnexion/` | Connecté | POST + CSRF |
| `/commande/` | Client connecté | `login_required`, téléphone vérifié |
| `/compte/commandes/<n°>/` | Propriétaire | Filtre sur le client (404 pour un autre) |
| `/paiement/simulation/<réf>/` | Propriétaire | Désactivé hors DEBUG (404), refusé au démarrage en production |
| `/fournisseuse/login/` | Public | django-axes, message unique |
| `/fournisseuse/…` | Fournisseuse | `supplier_required` (403 pour un autre rôle), ses produits seulement |
| `ADMIN_URL` (`/admin/` par défaut) | Équipe | Adresse réglable, django-axes, permissions Django |
| `/health/` | Public | Ne renvoie que `{"status": "ok"}` |

## Secrets et dépendances
- Historique git : aucun secret réel. Valeurs de test ou de CI uniquement ; mot de passe de la
  fournisseuse de démonstration (`seed_demo`) utilisable seulement avec DEBUG=True.
- Jamais publiés : `.env`, cahier des charges (`.docx`), `SECURITY_PROMPT.md`, `.claude/launch.json`.
- `pip-audit -r dependances/base.txt` : **aucune faille connue**.
- `bandit -ll` : 1 faux positif annoté (`mark_safe` d'un texte constant).
  Le futur `apps/backoffice/exchange.py` (taux de change, en cours dans une autre session) sera signalé
  (B310 `urlopen`) : URL fixes en https, donc ajouter `# nosec B310` à côté du `noqa` existant.

## À faire par vous
1. **Production** : définir `ADMIN_URL` (chemin difficile à deviner), `DJANGO_SECRET_KEY`, `NUM_PROXIES=1`
   derrière Nginx, `PHONE_ALLOWED_REGIONS` si la liste de pays change.
2. **Fournisseur SMS** : activer aussi chez lui un plafond de dépenses et la restriction aux pays servis.
3. **Lancer `celery -A config beat`** en production : la purge des codes SMS (`purge_otps`) y est planifiée chaque nuit.
4. **GitHub** : activer Dependabot alerts et le secret scanning du dépôt public.

## Partie admin (branche `admin/back-office`)
- Double authentification (TOTP) obligatoire pour l'équipe dans toute l'administration ; session de
  4 heures (`STAFF_SESSION_SECONDS`). Tests : `apps/comptes/tests/test_deux_facteurs.py`.
- Journal d'audit en lecture seule : réglages de prix, recalculs, statuts, droits des comptes,
  connexions de l'équipe, blocages, double authentification. Tests : `apps/catalogue/tests/test_journal.py`.
- Changement de statut d'une commande transactionnel, avec verrou sur la ligne.
- Pages 404 / 500 sans détail technique. Tests : `apps/backoffice/tests/test_pages_erreur.py`.
- Limite connue : à sa toute première connexion, un membre de l'équipe associe lui-même son
  application. Créer les comptes de l'équipe et faire associer l'application aussitôt.

## Couverture
Revu : toutes les vues, formulaires, modèles, réglages, middlewares, templates (échappement, scripts),
import Excel, envoi de SMS, Docker, CI, historique git. Non couvert : paiement Orange Money / Moov Money
(pas encore branché — à auditer à l'intégration : signature des notifications, montants, rejouabilité),
configuration Nginx et serveur de production (pas encore écrits).
