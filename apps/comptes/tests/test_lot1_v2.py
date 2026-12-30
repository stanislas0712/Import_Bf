"""Lot 1 du cahier des charges v2 : comptes, quatre rôles, fonctions internes, audit.

Critère d'acceptation : un client ne peut ouvrir ni l'espace entreprise ni la commande d'un autre.
"""

# ruff: noqa: F811  (fixture « product » reprise des tests de la vitrine)

import importlib
import re
from datetime import timedelta
from html import unescape

import pytest
from django.apps import apps as django_apps
from django.contrib.auth.models import Group
from django.core import mail, signing
from django.core.cache import cache
from django.utils import timezone

from apps.commandes.models import Order
from apps.commandes.tests.test_storefront import product  # noqa: F401  (fixture)
from apps.comptes import verification
from apps.comptes.groupes import (
    ADMINISTRATION,
    CATALOGUE,
    COMMANDES,
    COMMERCIAL,
    COMPTABLE,
    FUNCTIONS,
    LOGISTIQUE,
    sync_groups,
)
from apps.comptes.models import User
from apps.comptes.tests.outils import client_verifie, entreprise, login_team
from apps.journal.models import AuditLog, AuditLogLocked

PASSWORD = "Un-mot-de-passe-solide-42"
R = User.Role

COMPANY_URLS = [
    "/entreprise/",
    "/entreprise/utilisateurs/",
    "/entreprise/utilisateurs/nouveau/",
    "/entreprise/journal/",
]


@pytest.fixture(autouse=True)
def _cache():
    cache.clear()


@pytest.fixture
def on_commit(django_capture_on_commit_callbacks):
    """Exécute les e-mails programmés après validation de la transaction."""
    return lambda: django_capture_on_commit_callbacks(execute=True)


@pytest.fixture
def boss(db):
    return User.objects.create_superuser(phone="+22670100001", password=PASSWORD, email="patron@agence.test")


@pytest.fixture
def chef(db):
    """Membre de l'entreprise, fonction Administration (sans être super-utilisateur)."""
    return entreprise("+22670100002", ADMINISTRATION, email="chef@agence.test", password=PASSWORD)


def _link(message):
    return re.search(r"https?://\S+", message.body).group(0).split("testserver")[-1]


# --- Critère d'acceptation et RG-ACC-03 ---------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("url", COMPANY_URLS + ["/entreprise/utilisateurs/1/"])
def test_client_cannot_open_the_company_space(client, url):
    client.force_login(client_verifie("+22670100010"))
    assert client.get(url).status_code == 404


@pytest.mark.django_db
@pytest.mark.parametrize("url", COMPANY_URLS)
def test_supplier_cannot_open_the_company_space(client, url):
    client.force_login(User.objects.create_user(phone="+8613800100011", role=R.SUPPLIER))
    assert client.get(url).status_code == 404


@pytest.mark.django_db
@pytest.mark.parametrize("url", COMPANY_URLS)
def test_anonymous_is_sent_to_the_login_page(client, url):
    response = client.get(url)
    assert response.status_code == 302 and response.url.startswith("/connexion/?next=")


@pytest.mark.django_db
def test_client_cannot_open_another_clients_order(client):
    """RG-ACC-03 : la commande d'un autre renvoie une 404."""
    owner = client_verifie("+22670100012")
    order = Order.objects.create(
        client=owner, contact_name="A", contact_phone=owner.phone, subtotal_xof=1000, total_xof=1000
    )
    client.force_login(client_verifie("+22670100013"))
    assert client.get(f"/compte/commandes/{order.number}/").status_code == 404


@pytest.mark.django_db
def test_supplier_cannot_open_the_admin_nor_the_manager_space(client):
    client.force_login(User.objects.create_user(phone="+8613800100014", role=R.SUPPLIER))
    assert client.get("/admin/").status_code == 404
    assert client.get("/gestionnaire/").status_code == 403
    assert client.get("/fournisseur/").status_code == 200


@pytest.mark.django_db
def test_supplier_space_is_closed_to_others(client, chef):
    assert client.get("/fournisseur/").status_code == 302
    client.force_login(client_verifie("+22670100015"))
    assert client.get("/fournisseur/").status_code == 404
    login_team(client, chef)
    assert client.get("/fournisseur/").status_code == 404


@pytest.mark.django_db
def test_team_member_without_the_function_gets_403(client):
    login_team(client, entreprise("+22670100016", CATALOGUE))
    assert client.get("/entreprise/missions/").status_code == 403


@pytest.mark.django_db
def test_administration_function_opens_the_company_space_but_not_the_accounts(client, chef):
    login_team(client, chef)
    assert client.get("/entreprise/").status_code == 200
    assert "Activité récente" not in client.get("/entreprise/").content.decode()
    for url in (
        "/entreprise/journal/",
        "/entreprise/utilisateurs/",
        "/entreprise/utilisateurs/nouveau/",
        "/admin/",
    ):
        assert client.get(url).status_code == 404


@pytest.mark.django_db
def test_only_the_administrator_reaches_accounts_and_the_admin(client, chef, boss):
    """Utilisateurs et administration : ni lien ni accès pour l'équipe, quelle que soit la fonction."""
    member = entreprise("+22670100017", CATALOGUE, email="m@agence.test")
    links = ('href="/entreprise/utilisateurs/"', 'href="/entreprise/journal/"', 'href="/admin/')
    login_team(client, chef)
    html = client.get("/entreprise/").content.decode()
    assert not any(link in html for link in links)
    page = f"/entreprise/utilisateurs/{member.pk}/"
    assert client.get(page).status_code == 404
    assert client.post(page, {"role": R.MANAGER, "is_active": "on"}).status_code == 404
    assert (
        _create(client).status_code == 404 and not User.objects.filter(email="li@fournisseur.test").exists()
    )
    for url in (
        "/admin/accounts/user/",
        "/admin/orders/order/",
        "/admin/tableau-de-bord/",
        "/admin/inconnue/",
    ):
        assert client.get(url).status_code == 404, url
    login_team(client, boss)
    html = client.get("/entreprise/").content.decode()
    assert all(link in html for link in links)
    assert client.get(page).status_code == client.get("/admin/accounts/user/").status_code == 200


@pytest.mark.django_db
def test_company_space_requires_the_second_factor_when_enabled(client, chef, settings):
    settings.ADMIN_2FA = True
    client.force_login(chef)  # mot de passe seul, sans code
    response = client.get("/entreprise/")
    assert response.status_code == 302 and "/securite/" in response.url


# --- RG-ACC-01 et RG-ACC-02 : rôles et droits --------------------------------------------------


@pytest.mark.django_db
def test_groups_never_give_rights_to_a_client_or_a_supplier():
    admin_group = Group.objects.get(name=ADMINISTRATION)
    for role, phone in ((R.CLIENT, "+22670100020"), (R.SUPPLIER, "+8613800100021")):
        user = User.objects.create_user(phone=phone, role=role)
        user.groups.add(admin_group)
        user = User.objects.get(pk=user.pk)  # sans cache de droits
        assert not user.has_perm("accounts.view_user") and not user.get_all_permissions()
        assert not user.is_staff


@pytest.mark.django_db
def test_functions_follow_the_matrix():
    rights = {
        CATALOGUE: (
            {"catalog.change_product", "backoffice.view_pricingsettings"},
            {"payments.view_payment", "orders.view_order"},
        ),
        # Lot 6 (matrice du cahier v2) : Commandes lit la logistique (L) mais ne remet plus.
        COMMANDES: (
            {"orders.change_order", "catalog.view_product", "shipments.view_delivery"},
            {
                "payments.view_payment",
                "catalog.change_product",
                "orders.peut_remettre",
                "shipments.change_delivery",
            },
        ),
        LOGISTIQUE: (
            {
                "orders.peut_remettre",
                "orders.view_order",
                "shipments.change_shipment",
                "shipments.change_delivery",
            },
            {"orders.change_order", "payments.view_payment"},
        ),
        COMPTABLE: (
            {"payments.view_payment", "payments.peut_rembourser"},
            {"catalog.change_product", "accounts.view_user"},
        ),
        COMMERCIAL: (
            {"backoffice.add_pricingsettings", "catalog.change_product", "orders.change_order"},
            {"accounts.view_user", "audit.view_auditlog"},
        ),
        ADMINISTRATION: ({"accounts.add_user", "audit.view_auditlog", "payments.peut_rembourser"}, set()),
    }
    for i, (function, (allowed, refused)) in enumerate(rights.items()):
        user = entreprise(f"+2267010003{i}", function)
        for perm in allowed:
            assert user.has_perm(perm), (function, perm)
        for perm in refused:
            assert not user.has_perm(perm), (function, perm)


@pytest.mark.django_db
def test_group_sync_is_idempotent_and_keeps_manual_rights():
    group = Group.objects.get(name=CATALOGUE)
    extra = Group.objects.get(name=COMPTABLE).permissions.get(codename="view_payment")
    group.permissions.add(extra)
    count = group.permissions.count()
    sync_groups()
    sync_groups()
    assert set(Group.objects.filter(name__in=FUNCTIONS).values_list("name", flat=True)) == set(FUNCTIONS)
    assert group.permissions.count() == count  # rien d'ajouté en double, rien de retiré


@pytest.mark.django_db
def test_existing_managers_keep_catalogue_and_orders():
    migration = importlib.import_module("apps.comptes.migrations.0009_groupes_et_reprise_v2")
    manager = User.objects.create_user(phone="+22670100040", role=R.MANAGER, email="ancien@agence.test")
    migration.forwards(django_apps, None)
    manager.refresh_from_db()
    assert set(manager.groups.values_list("name", flat=True)) == {CATALOGUE, COMMANDES}
    assert manager.email_verified_at is not None


@pytest.mark.django_db
def test_signup_cannot_choose_a_role(client):
    client.post(
        "/inscription/",
        {
            "first_name": "Awa",
            "last_name": "Ouédraogo",
            "email": "awa@exemple.test",
            "country": "BF",
            "phone": "70 10 00 50",
            "password1": PASSWORD,
            "password2": PASSWORD,
            "role": "admin",
            "is_staff": "on",
        },
    )
    user = User.objects.get(email="awa@exemple.test")
    assert user.role == R.CLIENT and not user.is_staff and not user.is_superuser


# --- Connexion, inscription, vérification de l'e-mail -------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("role", "landing"),
    [(R.CLIENT, "/"), (R.SUPPLIER, "/fournisseur/"), (R.MANAGER, "/entreprise/"), (R.ADMIN, "/entreprise/")],
)
def test_email_login_lands_in_the_space_of_the_role(client, role, landing):
    User.objects.create_user(phone="+22670100060", role=role, email="compte@exemple.test", password=PASSWORD)
    response = client.post("/connexion/", {"username": "COMPTE@exemple.test", "password": PASSWORD})
    assert response.status_code == 302 and response.url == landing


@pytest.mark.django_db
def test_login_keeps_a_local_next_page_only(client):
    User.objects.create_user(phone="+22670100061", email="c@exemple.test", password=PASSWORD)
    response = client.post(
        "/connexion/", {"username": "c@exemple.test", "password": PASSWORD, "next": "https://evil.example/"}
    )
    assert response.url == "/"


@pytest.mark.django_db
@pytest.mark.parametrize("email", ["c@exemple.test", "inconnu@exemple.test"])
def test_wrong_password_gives_the_same_neutral_message(client, email):
    User.objects.create_user(phone="+22670100062", email="c@exemple.test", password=PASSWORD)
    response = client.post("/connexion/", {"username": email, "password": "mauvais"})
    assert "E-mail ou mot de passe incorrect" in response.content.decode()
    assert "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_disabled_account_cannot_log_in(client):
    User.objects.create_user(phone="+22670100063", email="c@exemple.test", password=PASSWORD, is_active=False)
    client.post("/connexion/", {"username": "c@exemple.test", "password": PASSWORD})
    assert "_auth_user_id" not in client.session


def _signup(client, **overrides):
    data = {
        "first_name": "Awa",
        "last_name": "Ouédraogo",
        "email": "awa@exemple.test",
        "country": "BF",
        "phone": "70 10 00 70",
        "password1": PASSWORD,
        "password2": PASSWORD,
        **overrides,
    }
    return client.post("/inscription/", data)


@pytest.mark.django_db
def test_signup_logs_in_and_sends_the_confirmation_link(client, on_commit):
    with on_commit():
        response = _signup(client)
    assert response.status_code == 302
    user = User.objects.get(email="awa@exemple.test")
    assert user.phone == "+22670100070" and user.has_usable_password() and not user.email_verified
    assert client.session["_auth_user_id"] == str(user.pk)
    assert len(mail.outbox) == 1 and mail.outbox[0].to == ["awa@exemple.test"]
    client.get(_link(mail.outbox[0]))
    user.refresh_from_db()
    assert user.email_verified


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"email": "PRIS@exemple.test"}, "Cet e-mail est déjà utilisé"),
        ({"phone": "70 10 00 71"}, "Ce numéro est déjà associé"),
        ({"password2": "autre-chose-99"}, "Les deux mots de passe sont différents"),
        ({"password1": "12345678", "password2": "12345678"}, "trop courant"),
        ({"phone": "10 12 34 56"}, "existe pas"),
    ],
)
def test_signup_errors_say_what_to_do(client, overrides, message):
    User.objects.create_user(phone="+22670100071", email="pris@exemple.test")
    response = _signup(client, **overrides)
    assert response.status_code == 200
    assert message in response.content.decode()
    assert User.objects.count() == 1


@pytest.mark.django_db
def test_order_requires_a_confirmed_email(client, product):
    """Cahier v2, § 2 : e-mail vérifié avant la première commande."""
    shopper = User.objects.create_user(phone="+22670100080", email="a@exemple.test", password=PASSWORD)
    client.force_login(shopper)
    client.post("/panier/ajouter/", {"product": product.reference, "quantity": 10})
    form = {"delivery_method": "pickup", "contact_name": "A", "contact_phone": "70 10 00 80"}
    response = client.post("/commande/", form)
    assert "Confirmez d'abord votre adresse e-mail" in unescape(response.content.decode())
    assert not Order.objects.exists()
    shopper.email_verified_at = timezone.now()
    shopper.save()
    assert client.post("/commande/", form).status_code == 302
    assert Order.objects.count() == 1


@pytest.mark.django_db
def test_confirmation_link_expires_and_dies_with_an_email_change(client, settings):
    user = User.objects.create_user(phone="+22670100081", email="a@exemple.test")
    token = verification.make_token(user)
    settings.EMAIL_VERIFICATION_MAX_AGE = -1
    client.get(f"/compte/verifier-email/{token}/")
    user.refresh_from_db()
    assert not user.email_verified
    settings.EMAIL_VERIFICATION_MAX_AGE = 3600
    User.objects.filter(pk=user.pk).update(email="b@exemple.test")
    client.get(f"/compte/verifier-email/{token}/")
    user.refresh_from_db()
    assert not user.email_verified
    forged = signing.dumps({"u": user.pk, "e": "b@exemple.test"}, salt="autre-sel")
    client.get(f"/compte/verifier-email/{forged}/")
    user.refresh_from_db()
    assert not user.email_verified


@pytest.mark.django_db
def test_confirmation_link_can_be_resent_once_a_minute(client, on_commit):
    user = User.objects.create_user(phone="+22670100082", email="a@exemple.test")
    client.force_login(user)
    with on_commit():
        client.post("/compte/verifier-email/")
        client.post("/compte/verifier-email/")
    assert len(mail.outbox) == 1


@pytest.mark.django_db
def test_changing_the_email_asks_for_a_new_confirmation(client, on_commit):
    user = client_verifie("+22670100083", first_name="Awa")
    client.force_login(user)
    form = {
        "first_name": "Awa",
        "last_name": "O",
        "email": "nouveau@exemple.test",
        "country": "BF",
        "phone": "70 10 00 83",
    }
    with on_commit():
        client.post("/compte/profil/", form)
    user.refresh_from_db()
    assert user.email == "nouveau@exemple.test" and not user.email_verified
    assert mail.outbox[0].to == ["nouveau@exemple.test"]


@pytest.mark.django_db
def test_profile_refuses_a_phone_used_by_another_account(client):
    User.objects.create_user(phone="+22670100085")
    user = client_verifie("+22670100084", first_name="Awa")
    client.force_login(user)
    form = {
        "first_name": "Awa",
        "last_name": "O",
        "email": user.email,
        "country": "BF",
        "phone": "70 10 00 85",
    }
    response = client.post("/compte/profil/", form)
    assert "Ce numéro est déjà associé" in response.content.decode()
    user.refresh_from_db()
    assert user.phone == "+22670100084"


# --- Mot de passe oublié -------------------------------------------------------------------------


@pytest.mark.django_db
def test_password_reset_link_works_once_and_confirms_the_email(client, on_commit):
    user = User.objects.create_user(phone="+22670100090", email="a@exemple.test", password=PASSWORD)
    with on_commit():
        response = client.post("/mot-de-passe-oublie/", {"email": "A@exemple.test"})
    assert response.url == "/mot-de-passe-oublie/envoye/"
    link = _link(mail.outbox[0])
    page = client.get(link, follow=True)
    new = "Encore-un-mot-de-passe-77"
    client.post(page.redirect_chain[-1][0], {"new_password1": new, "new_password2": new})
    user.refresh_from_db()
    assert user.check_password(new) and user.email_verified
    assert "Lien expiré" in client.get(link, follow=True).content.decode()


@pytest.mark.django_db
def test_password_reset_does_not_reveal_unknown_emails(client, on_commit):
    with on_commit():
        response = client.post("/mot-de-passe-oublie/", {"email": "inconnu@exemple.test"})
    assert response.url == "/mot-de-passe-oublie/envoye/" and not mail.outbox


# --- Espace entreprise : comptes et droits (RG-ACC-01) ------------------------------------------


def _create(client, **overrides):
    data = {
        "first_name": "Li",
        "last_name": "Wei",
        "email": "li@fournisseur.test",
        "country": "BF",
        "phone": "70 10 01 00",
        "role": R.SUPPLIER,
        **overrides,
    }
    return client.post("/entreprise/utilisateurs/nouveau/", data)


@pytest.mark.django_db
def test_administration_creates_a_supplier_who_chooses_a_password(client, boss, on_commit):
    login_team(client, boss)
    with on_commit():
        response = _create(client)
    supplier = User.objects.get(email="li@fournisseur.test")
    assert response.url == f"/entreprise/utilisateurs/{supplier.pk}/"
    assert supplier.role == R.SUPPLIER and not supplier.has_usable_password() and not supplier.groups.exists()
    assert "Choisissez votre mot de passe" in mail.outbox[0].subject
    entry = AuditLog.objects.get(action=AuditLog.Action.USER_RIGHTS, object_id=str(supplier.pk))
    assert entry.actor == boss and entry.note == "Création du compte"
    # Le lien d'activation fixe le mot de passe ; le fournisseur arrive dans son espace.
    client.logout()
    page = client.get(_link(mail.outbox[0]), follow=True)
    client.post(page.redirect_chain[-1][0], {"new_password1": PASSWORD, "new_password2": PASSWORD})
    response = client.post("/connexion/", {"username": "li@fournisseur.test", "password": PASSWORD})
    assert response.url == "/fournisseur/"


@pytest.mark.django_db
def test_company_account_needs_a_function(client, boss):
    login_team(client, boss)
    response = _create(client, role=R.MANAGER)
    assert "Choisissez au moins une fonction" in response.content.decode()
    comptable = Group.objects.get(name=COMPTABLE)
    _create(client, role=R.MANAGER, functions=[comptable.pk])
    assert set(User.objects.get(email="li@fournisseur.test").groups.all()) == {comptable}


@pytest.mark.django_db
def test_the_administrator_gives_the_administration_function(client, boss):
    admin_group = Group.objects.get(name=ADMINISTRATION)
    login_team(client, boss)
    _create(client, role=R.MANAGER, functions=[admin_group.pk])
    assert User.objects.get(email="li@fournisseur.test").groups.get() == admin_group


@pytest.mark.django_db
def test_nobody_changes_their_own_rights(client, boss):
    login_team(client, boss)
    page = f"/entreprise/utilisateurs/{boss.pk}/"
    assert "vous ne pouvez pas modifier vos propres droits" in unescape(client.get(page).content.decode())
    comptable = Group.objects.get(name=COMPTABLE)
    response = client.post(page, {"role": R.MANAGER, "functions": [comptable.pk], "is_active": "on"})
    assert "pas modifier vos propres droits" in response.content.decode()
    boss.refresh_from_db()
    assert boss.role == R.ADMIN and boss.is_superuser


@pytest.mark.django_db
def test_rights_change_is_logged(client, boss):
    member = entreprise("+22670100110", ADMINISTRATION, CATALOGUE, email="m@agence.test")
    login_team(client, boss)
    logistique = Group.objects.get(name=LOGISTIQUE)
    client.post(
        f"/entreprise/utilisateurs/{member.pk}/",
        {"role": R.MANAGER, "functions": [logistique.pk], "is_active": "on"},
    )
    assert set(member.groups.values_list("name", flat=True)) == {LOGISTIQUE}
    entry = AuditLog.objects.filter(action=AuditLog.Action.USER_RIGHTS, object_id=str(member.pk)).get()
    assert entry.actor == boss and entry.changes["groups"][1] == [LOGISTIQUE]


@pytest.mark.django_db
def test_disabling_an_account_blocks_its_login(client, boss):
    member = entreprise("+22670100111", CATALOGUE, email="m@agence.test", password=PASSWORD)
    catalogue = Group.objects.get(name=CATALOGUE)
    login_team(client, boss)
    client.post(f"/entreprise/utilisateurs/{member.pk}/", {"role": R.MANAGER, "functions": [catalogue.pk]})
    client.logout()
    client.post("/connexion/", {"username": "m@agence.test", "password": PASSWORD})
    assert "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_user_list_has_an_empty_state_and_filters(client, boss):
    login_team(client, boss)
    html = client.get("/entreprise/utilisateurs/?q=personne").content.decode()
    assert "Aucun compte ne correspond" in html and "Effacer les filtres" in html


# --- Journal d'audit non modifiable (cahier v2, § 10) ------------------------------------------


@pytest.mark.django_db
def test_audit_entries_cannot_be_changed_or_deleted(client, boss):
    entry = AuditLog.objects.create(action=AuditLog.Action.USER_RIGHTS, note="trace")
    entry.note = "réécrite"
    with pytest.raises(AuditLogLocked):
        entry.save()
    with pytest.raises(AuditLogLocked):
        entry.delete()
    assert AuditLog.objects.get(pk=entry.pk).note == "trace"
    login_team(client, boss)
    html = client.get("/entreprise/journal/").content.decode()
    assert "trace" in html


@pytest.mark.django_db
def test_audit_screen_filters_and_explains_an_empty_list(client, boss):
    login_team(client, boss)
    html = client.get("/entreprise/journal/?action=refund").content.decode()
    assert "Aucune entrée pour cette action" in html


@pytest.mark.django_db
def test_dashboard_without_function_says_what_to_do(client):
    login_team(client, entreprise("+22670100120"))
    html = client.get("/entreprise/").content.decode()
    assert "Demandez à un administrateur" in html


@pytest.mark.django_db
def test_old_sms_codes_are_kept_short(db):
    """Le code SMS reste limité à 5 minutes, même en secours."""
    from apps.comptes.otp import request_otp

    client_verifie("+22670100130")
    request_otp("+22670100130")
    from apps.comptes.models import PhoneOTP

    otp = PhoneOTP.objects.get()
    assert otp.expires_at - otp.created_at <= timedelta(minutes=5, seconds=1)
