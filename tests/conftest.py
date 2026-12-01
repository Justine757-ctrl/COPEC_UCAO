"""Fixtures pytest partagées pour tester l'application COPEC-UCAO."""

import re
import pytest
from app import create_app


@pytest.fixture
def app(tmp_path):
    db_file = tmp_path / "test_copec.db"
    backup_dir = tmp_path / "backups"
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": str(db_file),
            "BACKUP_DIR": str(backup_dir),
            "SECRET_KEY": "test-secret-key",
        }
    )
    return app


@pytest.fixture
def client(app):
    return app.test_client()


def get_csrf(client, url="/login"):
    """Récupère le jeton CSRF présent dans un formulaire HTML."""
    resp = client.get(url)
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', resp.get_data(as_text=True))
    return match.group(1) if match else ""


def login_as(client, username, password="Copec@2026!"):
    """Connecte un utilisateur de test en respectant le jeton CSRF (déconnecte l'ancien si besoin)."""
    resp = client.get("/login")
    if resp.status_code == 302:
        csrf_out = get_csrf(client, "/")
        client.post("/logout", data={"csrf_token": csrf_out})
    csrf = get_csrf(client, "/login")
    return client.post(
        "/login",
        data={"csrf_token": csrf, "username": username, "password": password},
        follow_redirects=True,
    )
