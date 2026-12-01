"""Tests de l'unité UD-03 : Produits autorisés, comptes épargne, limites, intérêts et relevé PDF."""

import re
from tests.conftest import get_csrf, login_as


def _creer_membre_test(client):
    login_as(client, "agent_ag01")
    csrf = get_csrf(client, "/membres/nouveau")
    client.post(
        "/membres/nouveau",
        data={
            "csrf_token": csrf,
            "type_membre": "PHYSIQUE",
            "nom": "ABALO",
            "prenoms": "Jean",
            "telephone": "92000010",
            "consentement_kyc": "1",
        },
        follow_redirects=True,
    )


def _get_op_token(client, url):
    resp = client.get(url)
    html = resp.get_data(as_text=True)
    csrf = re.search(r'name="csrf_token"\s+value="([^"]+)"', html).group(1)
    op = re.search(r'name="op_token"\s+value="([^"]+)"', html).group(1)
    return csrf, op


def test_ouverture_compte_depot_retrait_et_limites(client):
    _creer_membre_test(client)

    login_as(client, "resp_ag01")
    csrf = get_csrf(client, "/epargne/ouvrir")
    resp = client.post(
        "/epargne/ouvrir",
        data={
            "csrf_token": csrf,
            "membre_id": "1",
            "produit_id": "1",
            "depot_initial": "10000",
        },
        follow_redirects=True,
    )
    assert "CPT-AG01-" in resp.get_data(as_text=True)

    # Dépôt par caissier
    login_as(client, "caissier_ag01")
    csrf, op = _get_op_token(client, "/epargne/comptes/1")
    resp = client.post(
        "/epargne/comptes/1/operation",
        data={
            "csrf_token": csrf,
            "op_token": op,
            "type_op": "DEPOT",
            "montant": "5000",
            "motif": "Versement espèce",
        },
        follow_redirects=True,
    )
    assert "14 000 FCFA" in resp.get_data(as_text=True)  # 10000 - 1000 frais ouverture + 5000

    # Retrait refusé si solde descendrait sous le minimum (2000 FCFA)
    csrf, op = _get_op_token(client, "/epargne/comptes/1")
    resp = client.post(
        "/epargne/comptes/1/operation",
        data={
            "csrf_token": csrf,
            "op_token": op,
            "type_op": "RETRAIT",
            "montant": "13500",
            "motif": "Test limite",
        },
        follow_redirects=True,
    )
    assert "Solde insuffisant" in resp.get_data(as_text=True)


def test_produit_non_autorise_bloque(client):
    _creer_membre_test(client)
    login_as(client, "admin")
    csrf = get_csrf(client, "/epargne/produits")
    client.post(
        "/epargne/produits",
        data={
            "csrf_token": csrf,
            "code": "EPG-NON",
            "nom": "Produit interdit",
            "depot_minimum": "1000",
            "solde_minimum": "0",
            "plafond_solde": "0",
            "frais_ouverture": "0",
            "frais_tenue": "0",
            "taux_interet_annuel": "0",
            "periodicite_interets": "ANNUELLE",
            # autorise non coché !
            "actif": "1",
        },
        follow_redirects=True,
    )

    login_as(client, "resp_ag01")
    csrf = get_csrf(client, "/epargne/ouvrir")
    resp = client.post(
        "/epargne/ouvrir",
        data={"csrf_token": csrf, "membre_id": "1", "produit_id": "3", "depot_initial": "5000"},
        follow_redirects=True,
    )
    assert "pas autorisé" in resp.get_data(as_text=True)


def test_releve_pdf_et_interets(client):
    _creer_membre_test(client)
    login_as(client, "resp_ag01")
    csrf = get_csrf(client, "/epargne/ouvrir")
    client.post(
        "/epargne/ouvrir",
        data={"csrf_token": csrf, "membre_id": "1", "produit_id": "1", "depot_initial": "101000"},
        follow_redirects=True,
    )
    csrf = get_csrf(client, "/epargne/comptes/1")
    resp = client.post("/epargne/comptes/1/interets", data={"csrf_token": csrf}, follow_redirects=True)
    assert "Intérêts crédités" in resp.get_data(as_text=True)

    pdf_resp = client.get("/epargne/comptes/1/releve.pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.mimetype == "application/pdf"
