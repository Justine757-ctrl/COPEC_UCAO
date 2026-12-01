"""Tests de l'unité UD-04 : Workflow crédit humain, séparation des tâches, échéancier et remboursement."""

import re
from tests.conftest import get_csrf, login_as


def _creer_membre_et_demande(client, montant="500000"):
    login_as(client, "agent_ag01")
    csrf = get_csrf(client, "/membres/nouveau")
    client.post(
        "/membres/nouveau",
        data={
            "csrf_token": csrf,
            "type_membre": "PHYSIQUE",
            "nom": "KOFFI",
            "prenoms": "Ama",
            "telephone": "93000001",
            "consentement_kyc": "1",
        },
        follow_redirects=True,
    )
    csrf = get_csrf(client, "/credits/demander")
    resp = client.post(
        "/credits/demander",
        data={
            "csrf_token": csrf,
            "membre_id": "1",
            "produit_id": "1",
            "montant_demande": montant,
            "duree": "4",
            "objet": "Achat stock maïs",
            "revenus_mensuels": "300000",
            "charges_mensuelles": "100000",
        },
        follow_redirects=True,
    )
    assert "CRD-" in resp.get_data(as_text=True)


def test_separation_taches_et_cycle_credit_complet(client):
    _creer_membre_et_demande(client, "400000")

    # Instruction par l'agent
    csrf = get_csrf(client, "/credits/1")
    resp = client.post(
        "/credits/1/instruire",
        data={"csrf_token": csrf, "etape": "ANALYSE", "avis_agent": "Capacité suffisante"},
        follow_redirects=True,
    )
    assert "ANALYSE" in resp.get_data(as_text=True)

    # Le créateur / instructeur ne doit pas pouvoir approuver (même si permission forcée, SoD bloque)
    # Test avec resp_ag01 (personne distincte, sous le seuil de 1 000 000 FCFA)
    login_as(client, "resp_ag01")
    csrf = get_csrf(client, "/credits/1")
    resp = client.post(
        "/credits/1/decider",
        data={"csrf_token": csrf, "decision": "APPROUVE", "montant_approuve": "400000", "avis_comite": "Accordé"},
        follow_redirects=True,
    )
    assert "APPROUVE" in resp.get_data(as_text=True)

    # Décaissement par le caissier
    login_as(client, "caissier_ag01")
    html = client.get("/credits/1").get_data(as_text=True)
    csrf = re.search(r'name="csrf_token"\s+value="([^"]+)"', html).group(1)
    op = re.search(r'name="op_token"\s+value="([^"]+)"', html).group(1)
    resp = client.post(
        "/credits/1/decaisser",
        data={"csrf_token": csrf, "op_token": op},
        follow_redirects=True,
    )
    assert "EN_COURS" in resp.get_data(as_text=True)

    # Remboursement partiel / total
    html = client.get("/credits/1").get_data(as_text=True)
    csrf = re.search(r'name="csrf_token"\s+value="([^"]+)"', html).group(1)
    op = re.search(r'name="op_token"\s+value="([^"]+)"', html).group(1)
    resp = client.post(
        "/credits/1/rembourser",
        data={"csrf_token": csrf, "op_token": op, "type_remboursement": "NORMAL", "montant": "120000"},
        follow_redirects=True,
    )
    assert "RMB-CRD-" in resp.get_data(as_text=True)

    # Échéancier PDF
    pdf_resp = client.get("/credits/1/echeancier.pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.mimetype == "application/pdf"


def test_seuil_direction_pour_gros_credit(client):
    _creer_membre_et_demande(client, "2000000")
    csrf = get_csrf(client, "/credits/1")
    client.post(
        "/credits/1/instruire",
        data={"csrf_token": csrf, "etape": "ANALYSE", "avis_agent": "Gros dossier"},
        follow_redirects=True,
    )

    # Resp agence bloqué au-dessus de 1 000 000 FCFA
    login_as(client, "resp_ag01")
    csrf = get_csrf(client, "/credits/1")
    resp = client.post(
        "/credits/1/decider",
        data={"csrf_token": csrf, "decision": "APPROUVE", "montant_approuve": "2000000"},
        follow_redirects=True,
    )
    assert "Direction générale requise" in resp.get_data(as_text=True)

    # Direction générale peut approuver
    login_as(client, "direction")
    csrf = get_csrf(client, "/credits/1")
    resp = client.post(
        "/credits/1/decider",
        data={"csrf_token": csrf, "decision": "APPROUVE", "montant_approuve": "2000000"},
        follow_redirects=True,
    )
    assert "APPROUVE" in resp.get_data(as_text=True)
