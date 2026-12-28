"""Suivi des erreurs (Sentry) : actif seulement avec un DSN, et rien de personnel n'est envoyé."""

import sentry_sdk

from config import suivi


def test_phone_numbers_and_codes_are_masked_before_sending():
    event = {
        "message": "SMS à +226 70 12 34 56 : code 482913",
        "logentry": {
            "message": "Livraison %s",
            "params": ["+22670123456"],
            "formatted": "Code de remise : 104729",
        },
        "exception": {"values": [{"type": "ValueError", "value": "Numéro 0022670123456 refusé"}]},
        "breadcrumbs": {"values": [{"message": "Code 551203 envoyé", "data": {"phone": "+22670123456"}}]},
        "user": {"id": 3, "ip_address": "10.0.0.1"},
    }
    sent = suivi.scrub(event)
    text = str(sent)
    for secret in ("70 12 34 56", "482913", "22670123456", "104729", "551203", "10.0.0.1"):
        assert secret not in text, secret
    assert "user" not in sent and "data" not in sent["breadcrumbs"]["values"][0]
    assert sent["exception"]["values"][0]["type"] == "ValueError"
    # Numéros de commande et montants courts restent lisibles.
    assert suivi.mask("Commande CB-1A2B3C4D : 9000 FCFA") == "Commande CB-1A2B3C4D : 9000 FCFA"


def test_nothing_personal_is_collected():
    rules = suivi.DATA_COLLECTION
    assert rules["user_info"] is False and rules["stack_frame_variables"] is False
    assert rules["http_bodies"] == [] and rules["cookies"] == {"mode": "off"}
    assert rules["url_query_params"] == {"mode": "off"}
    assert rules["http_headers"]["request"]["mode"] == "allowlist"


def test_sentry_starts_only_with_a_dsn(monkeypatch):
    calls = []
    monkeypatch.setattr(sentry_sdk, "init", lambda **options: calls.append(options))
    assert suivi.setup("") is False and calls == []
    assert suivi.setup("https://cle@sentry.exemple.test/1", release="e65ed36") is True
    (options,) = calls
    assert options["before_send"] is suivi.scrub and options["data_collection"] is suivi.DATA_COLLECTION
    assert options["max_request_body_size"] == "never" and options["traces_sample_rate"] == 0.0


def test_production_without_sentry_is_flagged(settings):
    settings.IS_PRODUCTION, settings.SENTRY_DSN = True, ""
    assert [w.id for w in suivi.error_tracking(None)] == ["suivi.W001"]
    settings.SENTRY_DSN = "https://cle@sentry.exemple.test/1"
    assert suivi.error_tracking(None) == []
    settings.IS_PRODUCTION = False
    settings.SENTRY_DSN = ""
    assert suivi.error_tracking(None) == []
