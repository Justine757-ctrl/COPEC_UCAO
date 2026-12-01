"""Tests de l'unité UD-02 : Gestion des membres, doublons, pièces et historique."""

from tests.conftest import get_csrf, login_as


def test_creation_membre_et_detection_doublon(client):
    login_as(client, "agent_ag01")
    csrf = get_csrf(client, "/membres/nouveau")

    resp = client.post(
        "/membres/nouveau",
        data={
            "csrf_token": csrf,
            "type_membre": "PHYSIQUE",
            "nom": "MENSAH",
            "prenoms": "Kossi",
            "date_naissance": "1990-05-12",
            "telephone": "90 11 22 33",
            "profession_activite": "Commerçant",
            "type_piece": "CNI",
            "numero_piece": "CNI-TG-001",
            "consentement_kyc": "1",
        },
        follow_redirects=True,
    )
    body = resp.get_data(as_text=True)
    assert "MBR-" in body
    assert "MENSAH" in body

    # Tentative de création d'un doublon sur le même téléphone
    csrf = get_csrf(client, "/membres/nouveau")
    resp2 = client.post(
        "/membres/nouveau",
        data={
            "csrf_token": csrf,
            "type_membre": "PHYSIQUE",
            "nom": "AUTRE",
            "prenoms": "Personne",
            "telephone": "90112233",
            "consentement_kyc": "1",
        },
        follow_redirects=True,
    )
    assert "Doublon" in resp2.get_data(as_text=True)


def test_modification_et_historique_membre(client):
    login_as(client, "resp_ag01")
    csrf = get_csrf(client, "/membres/nouveau")
    client.post(
        "/membres/nouveau",
        data={
            "csrf_token": csrf,
            "type_membre": "GROUPEMENT",
            "nom": "Coopérative Espoir",
            "telephone": "91000001",
            "representant_legal": "Afiwa",
            "consentement_kyc": "1",
        },
        follow_redirects=True,
    )

    csrf = get_csrf(client, "/membres/1/modifier")
    resp = client.post(
        "/membres/1/modifier",
        data={
            "csrf_token": csrf,
            "nom": "Coopérative Espoir",
            "prenoms": "",
            "telephone": "91000002",
            "email": "espoir@test.tg",
            "profession_activite": "Agriculture",
            "adresse": "Lomé",
            "representant_legal": "Afiwa",
        },
        follow_redirects=True,
    )
    body = resp.get_data(as_text=True)
    assert "91000001" in body
    assert "91000002" in body


def test_caissier_ne_peut_pas_creer_membre(client):
    login_as(client, "caissier_ag01")
    resp = client.get("/membres/nouveau")
    assert resp.status_code == 403
