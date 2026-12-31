"""Lot 8b : messages dans l'espace, e-mail au client à chaque étape, avis après la remise.

Cahier v2, § 8 : « Notifications au client : devis prêt, paiement reçu, achat confirmé, expédition,
arrivée au Burkina, commande prête avec code de remise, rupture ou remboursement. SMS pour les
étapes importantes, e-mail pour toutes. » Le code de remise ne part que par SMS (RG-LIV-01).
"""

# ruff: noqa: F811  (fixtures importées, reprises en paramètres)

import re

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse

from apps.achats import services as missions
from apps.comptes.groupes import CATALOGUE, COMMANDES
from apps.comptes.tests.outils import entreprise, login_team
from apps.notifications import services as notifications
from apps.notifications.models import Notification
from apps.paiements import operations
from apps.reclamations import services
from apps.reclamations.models import Claim, Review

from .conftest import paid_order, pictures

W = Claim.Wish


def titles(user):
    return list(Notification.objects.filter(user=user).values_list("title", flat=True))


def _claim(item, wish=W.REFUND):
    return services.open_claim(
        item.order.client,
        item,
        kind=Claim.Kind.DAMAGED,
        quantity=1,
        description="Écran fissuré à l’arrivée.",
        wish=wish,
        photos=pictures(),
    )


# --- Chaque étape, dans l'espace et par e-mail -----------------------------------------------------


def test_every_step_reaches_the_client_without_the_handover_code(delivered, sent):
    """§ 8 : expédition, arrivée, prête, livrée ; le code à 6 chiffres reste dans le SMS seul."""
    client = delivered.client
    got = titles(client)
    for step in ("Articles expédiés", "Arrivée au Burkina", "Commande prête", "Commande livrée"):
        assert step in got, step
    code = re.search(r"\b\d{6}\b", next(m for _, m in sent if "Code de remise" in m)).group()
    for n in Notification.objects.filter(user=client):
        assert code not in n.title + n.body
        assert n.url == reverse("orders:detail", args=[delivered.number])


def test_each_step_is_also_an_email_to_the_client(delivered, mailoutbox, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        notifications.order_status_changed(delivered, "delivered")
    to_client = [m for m in mailoutbox if m.to == [delivered.client.email]]
    assert [m.subject.split(" – ")[0] for m in to_client] == ["Commande prête", "Commande livrée"]
    mail = to_client[-1]
    assert mail.body.startswith("Bonjour") and reverse("orders:detail", args=[delivered.number]) in mail.body


def test_claim_answer_and_refund_are_told_to_the_client(delivered, item, clerk, checker, mailoutbox):
    claim = _claim(item, wish=W.CREDIT)
    services.decide(claim, clerk, accept=True, remedy=W.CREDIT, amount=2_000)
    answer = Notification.objects.get(user=delivered.client, title="Réponse à votre réclamation")
    assert claim.number in answer.body and "2000 FCFA en avoir" in answer.body
    operations.approve(Claim.objects.get().operation, by=checker)
    done = Notification.objects.get(user=delivered.client, title="Remboursement effectué")
    assert "2000 FCFA" in done.body and "avoir" in done.body
    other = _claim(item)
    services.decide(other, clerk, accept=False, note="Photo illisible, renvoyez-en une autre.")
    refused = Notification.objects.filter(user=delivered.client, title="Réponse à votre réclamation").first()
    assert "refusée : Photo illisible" in refused.body


def test_supplier_gets_the_mission_in_his_space(team, supplier, product, tomorrow):
    """Mission envoyée : e-mail et message au fournisseur, lien vers la mission."""
    paid_order(product, 2)
    (mission,), _ = missions.propose_missions(team)
    missions.update_draft(mission, team, instructions="", deadline=tomorrow)
    missions.send_mission(mission, team)
    note = Notification.objects.get(user=mission.supplier)
    assert note.title.startswith("New purchase mission")  # rédigé en anglais pour le fournisseur (§ 10)
    assert note.url == reverse("supplier:mission", args=[mission.pk])
    assert "Hello" not in note.body and ": 1 item, " in note.body


def test_team_email_also_lands_in_the_company_space(db):
    allowed = entreprise("+22670810001", COMMANDES, email="cmd@agence.test")
    other = entreprise("+22670810002", CATALOGUE, email="cat@agence.test")
    notifications.email_team(
        "Commande CB-1 payée", "Corps\n\nhttp://autre.site/piege", permission="orders.view_order"
    )
    assert titles(allowed) == ["Commande CB-1 payée"] and titles(other) == []
    assert Notification.objects.get(user=allowed).url == ""  # lien d'un autre site : ignoré


def test_message_keeps_the_text_and_an_internal_link(db, settings):
    from apps.comptes.models import User

    settings.SITE_URL = "https://importfaso.test"
    user = User.objects.create_user(phone="+22670810003")
    note = notifications.post(
        user,
        f"Votre devis D-1 – {settings.SITE_NAME}",
        "Bonjour Awa,\n\nVotre devis est prêt.\n\nVoir : https://importfaso.test/compte/devis/D-1/?a=1\n\n"
        f"{settings.SITE_NAME}",
    )
    assert note.title == "Votre devis D-1"
    assert note.body == "Votre devis est prêt."
    assert note.url == "/compte/devis/D-1/?a=1"


# --- Écrans des messages -----------------------------------------------------------------------


def test_inbox_lists_only_own_messages_and_marks_them_read(client, delivered, product):
    owner = delivered.client
    stranger = paid_order(product, 1).client
    mine = Notification.objects.filter(user=owner).first()
    client.force_login(owner)
    page = client.get(reverse("notifications:inbox")).content.decode()
    assert "Commande livrée" in page and "Non lu" in page
    assert "Messages" in client.get(reverse("orders:list")).content.decode()  # lien de l'en-tête
    response = client.get(reverse("notifications:open", args=[mine.pk]))
    assert response.status_code == 302 and response.url == mine.url
    mine.refresh_from_db()
    assert mine.read_at is not None
    client.post(reverse("notifications:read_all"))
    assert not Notification.objects.filter(user=owner, read_at__isnull=True).exists()
    client.force_login(stranger)  # RG-ACC-03 : le message d'un autre renvoie 404
    assert client.get(reverse("notifications:open", args=[mine.pk])).status_code == 404
    assert "Commande livrée" not in client.get(reverse("notifications:inbox")).content.decode()


def test_opening_a_message_never_leaves_the_site(client, db):
    from apps.comptes.models import User

    user = User.objects.create_user(phone="+22670810004")
    for url in ("https://autre.site/x", "//autre.site/x", "/\\autre.site"):
        note = Notification.objects.create(user=user, title="Piège", url=url)
        client.force_login(user)
        response = client.get(reverse("notifications:open", args=[note.pk]))
        assert response.url == reverse("notifications:inbox"), url


def test_inbox_needs_a_login_and_read_all_a_post(client, db):
    assert client.get(reverse("notifications:inbox")).status_code == 302
    from apps.comptes.models import User

    client.force_login(User.objects.create_user(phone="+22670810005"))
    page = client.get(reverse("notifications:inbox")).content.decode()
    assert "Aucun message" in page
    assert client.get(reverse("notifications:read_all")).status_code == 405


def test_supplier_and_company_read_messages_in_their_space(client, supplier, clerk):
    Notification.objects.create(user=supplier, title="Mission à lire")
    Notification.objects.create(user=clerk, title="Réclamation à lire")
    client.force_login(supplier)
    page = client.get(reverse("notifications:inbox")).content.decode()
    # Espace fournisseur en anglais (cahier v2, § 10).
    assert "Supplier space" in page and "Mission à lire" in page and "Réclamation à lire" not in page
    login_team(client, clerk)
    page = client.get(reverse("notifications:inbox")).content.decode()
    assert "Espace entreprise" in page and "Réclamation à lire" in page and "Mission à lire" not in page


# --- Avis ----------------------------------------------------------------------------------------


def test_client_rates_a_received_article_once(client, delivered, item):
    client.force_login(delivered.client)
    detail = reverse("orders:detail", args=[delivered.number])
    assert "Votre avis sur" in client.get(detail).content.decode()
    url = reverse("claims:review_new", args=[delivered.number, item.pk])
    response = client.post(url, {"rating": "4", "comment": "Bonne qualité."}, follow=True)
    assert "Merci pour votre avis" in response.content.decode()
    review = Review.objects.get()
    assert (review.rating, review.comment, review.client) == (4, "Bonne qualité.", delivered.client)
    assert "Votre avis sur" not in client.get(detail).content.decode()
    with pytest.raises(services.ClaimError, match="déjà donné"):
        services.leave_review(delivered.client, item, rating=5)


@pytest.mark.parametrize("rating", ["0", "6", "", "cinq"])
def test_rating_is_between_1_and_5(item, rating):
    with pytest.raises(services.ClaimError, match="de 1 à 5"):
        services.leave_review(item.order.client, item, rating=rating)


def test_database_refuses_a_rating_out_of_range(item):
    with transaction.atomic(), pytest.raises(IntegrityError):
        Review.objects.create(order_item=item, client=item.order.client, rating=7)


def test_no_review_before_reception_nor_on_the_order_of_another(client, item, product):
    waiting = paid_order(product, 1)
    with pytest.raises(services.ClaimError, match="une fois reçu"):
        services.leave_review(waiting.client, waiting.items.get(), rating=5)
    with pytest.raises(services.ClaimError, match="pas la vôtre"):
        services.leave_review(waiting.client, item, rating=5)
    client.force_login(waiting.client)
    url = reverse("claims:review_new", args=[item.order.number, item.pk])
    assert client.post(url, {"rating": "5"}).status_code == 404
    assert not Review.objects.exists()


def test_company_reviews_screen_follows_the_rights(client, item, clerk, supplier):
    services.leave_review(item.order.client, item, rating=2, comment="Couleur différente.")
    url = reverse("company:reviews")
    login_team(client, clerk)
    page = client.get(url).content.decode()
    assert "Couleur différente." in page and "moyenne 2,0 sur 5" in page
    assert "Aucun avis avec cette note" in client.get(url + "?note=5").content.decode()
    login_team(client, entreprise("+22670810006", CATALOGUE))
    assert client.get(url).status_code == 403
    client.force_login(supplier)
    assert client.get(url).status_code == 404
    client.force_login(item.order.client)
    assert client.get(url).status_code == 404
