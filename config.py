"""Configuration simple et centralisée de l'application COPEC-UCAO."""

import os

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


class Config:
    APP_NAME = "COPEC-UCAO | SIG-MF"
    APP_ENV = os.environ.get("COPEC_ENV", "development")
    SECRET_KEY = os.environ.get("COPEC_SECRET_KEY", "copec-ucao-dev-secret-a-changer-en-prod")
    DATABASE_PATH = os.environ.get(
        "COPEC_DB_PATH", os.path.join(BASE_DIR, "data", "copec_ucao.db")
    )
    BACKUP_DIR = os.environ.get("COPEC_BACKUP_DIR", os.path.join(BASE_DIR, "backups"))
    UPLOAD_DIR = os.environ.get("COPEC_UPLOAD_DIR", os.path.join(BASE_DIR, "data", "pieces"))

    # Sécurité des sessions et des mots de passe (Section 9 du CDC)
    SESSION_TIMEOUT_MINUTES = int(os.environ.get("COPEC_SESSION_TIMEOUT", "30"))
    MAX_LOGIN_ATTEMPTS = 5
    LOCKOUT_MINUTES = 15
    PASSWORD_MIN_LENGTH = 8

    # Cookies de session sécurisés
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
