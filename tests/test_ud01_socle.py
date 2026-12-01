"""Tests de l'unité UD-01 : Socle, sécurité, RBAC, séquences et audit immuable."""

import sqlite3
import pytest
from app.db import get_db, next_sequence
from app.security import valider_politique_mot_de_passe
from tests.conftest import get_csrf, login_as


def test_connexion_et_deconnexion(client):
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]

    resp = login_as(client, "admin")
    assert resp.status_code == 200
    assert "COPEC-UCAO" in resp.get_data(as_text=True)

    csrf = get_csrf(client, "/")
    resp = client.post("/logout", data={"csrf_token": csrf}, follow_redirects=True)
    assert "Se connecter" in resp.get_data(as_text=True)


def test_verrouillage_apres_echecs(client):
    for _ in range(5):
        csrf = get_csrf(client, "/login")
        client.post(
            "/login",
            data={"csrf_token": csrf, "username": "caissier_ag01", "password": "MauvaisPassword1"},
            follow_redirects=True,
        )
    csrf = get_csrf(client, "/login")
    resp = client.post(
        "/login",
        data={"csrf_token": csrf, "username": "caissier_ag01", "password": "Copec@2026!"},
        follow_redirects=True,
    )
    assert "verrouillé" in resp.get_data(as_text=True)


def test_politique_mot_de_passe(app):
    with app.app_context():
        assert not valider_politique_mot_de_passe("court")[0]
        assert not valider_politique_mot_de_passe("sansmajuscule1")[0]
        assert not valider_politique_mot_de_passe("SANSCHIFFRE")[0]
        assert valider_politique_mot_de_passe("Valide2026!")[0]


def test_sequences_uniques_non_reutilisables(app):
    with app.app_context():
        db = get_db()
        s1 = next_sequence(db, "MBR-2026", width=4)
        s2 = next_sequence(db, "MBR-2026", width=4)
        assert s1 == "MBR-2026-0001"
        assert s2 == "MBR-2026-0002"


def test_journal_audit_immuable(app):
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO audit_logs (action, entite, details) VALUES ('TEST', 'SOCLE', 'Entree initiale')"
        )
        db.commit()
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE audit_logs SET details = 'Triche'")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM audit_logs")


def test_csrf_obligatoire_sur_post(client):
    login_as(client, "admin")
    resp = client.post("/logout", data={})
    assert resp.status_code == 403
