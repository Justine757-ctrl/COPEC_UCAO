"""Sécurité, contrôle d'accès (RBAC), CSRF, anti-rejeu et journal d'audit."""

from datetime import datetime, timedelta, timezone
from functools import wraps
import json
import re
import secrets
from flask import abort, current_app, flash, g, redirect, request, session, url_for
from app.db import get_db


def valider_politique_mot_de_passe(mot_de_passe):
    """Vérifie la robustesse du mot de passe (Section 9)."""
    min_len = current_app.config.get("PASSWORD_MIN_LENGTH", 8)
    if not mot_de_passe or len(mot_de_passe) < min_len:
        return False, f"Le mot de passe doit contenir au moins {min_len} caractères."
    if not re.search(r"[A-Z]", mot_de_passe):
        return False, "Le mot de passe doit contenir au moins une lettre majuscule."
    if not re.search(r"[a-z]", mot_de_passe):
        return False, "Le mot de passe doit contenir au moins une lettre minuscule."
    if not re.search(r"[0-9]", mot_de_passe):
        return False, "Le mot de passe doit contenir au moins un chiffre."
    return True, ""


def generate_csrf_token():
    """Crée ou retourne le jeton CSRF de la session."""
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_urlsafe(32)
    return session["_csrf_token"]


def verify_csrf():
    """Valide le jeton CSRF pour les requêtes de modification (POST/PUT/DELETE)."""
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        # Les appels API JSON utilisent leur propre authentification/en-tête si applicable
        if request.path.startswith("/api/"):
            return
        token = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
        expected = session.get("_csrf_token")
        if not expected or not token or not secrets.compare_digest(token, expected):
            abort(403, description="Jeton de sécurité CSRF invalide ou expiré.")


def generate_op_token():
    """Génère un jeton unique anti-rejeu pour éviter les doubles soumissions financières."""
    token = secrets.token_urlsafe(24)
    tokens = session.get("_op_tokens", [])
    tokens.append(token)
    session["_op_tokens"] = tokens[-20:]
    return token


def consume_op_token(token):
    """Consomme un jeton anti-rejeu (retourne True uniquement la première fois)."""
    tokens = session.get("_op_tokens", [])
    if token and token in tokens:
        tokens.remove(token)
        session["_op_tokens"] = tokens
        return True
    return False


def load_current_user():
    """Charge l'utilisateur connecté et vérifie le délai d'inactivité (Section 9)."""
    g.user = None
    g.permissions = set()
    user_id = session.get("user_id")
    if not user_id:
        return

    # Vérification du verrouillage automatique après inactivité
    last_seen = session.get("last_activity")
    timeout_min = current_app.config.get("SESSION_TIMEOUT_MINUTES", 30)
    if last_seen:
        last_dt = datetime.fromisoformat(last_seen)
        if datetime.now(timezone.utc).replace(tzinfo=None) - last_dt > timedelta(minutes=timeout_min):
            session.clear()
            flash("Votre session a expiré par inactivité. Veuillez vous reconnecter.", "warning")
            return

    db = get_db()
    row = db.execute(
        """
        SELECT u.*, r.code AS role_code, r.nom AS role_nom, r.permissions_json,
               a.code AS agence_code, a.nom AS agence_nom, a.type AS agence_type
        FROM utilisateurs u
        JOIN roles r ON r.id = u.role_id
        JOIN agences a ON a.id = u.agence_id
        WHERE u.id = ? AND u.actif = 1
        """,
        (user_id,),
    ).fetchone()

    if row is None:
        session.clear()
        return

    g.user = row
    g.permissions = set(json.loads(row["permissions_json"] or "[]"))
    session["last_activity"] = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()


def has_permission(perm):
    """Vérifie si l'utilisateur courant dispose d'une permission."""
    user = getattr(g, "user", None)
    if user is None:
        return False
    return perm in getattr(g, "permissions", set())


def has_global_agency_access():
    """Indique si le profil courant peut voir toutes les agences (consolidation EX-01)."""
    return has_permission("agence.all") or has_permission("admin.agences")


def login_required(view):
    """Décorateur imposant une session authentifiée."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if getattr(g, "user", None) is None:
            flash("Veuillez vous connecter pour accéder à l'application.", "warning")
            return redirect(url_for("auth.login", next=request.path))
        return view(*args, **kwargs)

    return wrapped


def require_permission(perm):
    """Décorateur imposant l'authentification et une permission précise."""
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if getattr(g, "user", None) is None:
                flash("Veuillez vous connecter pour continuer.", "warning")
                return redirect(url_for("auth.login", next=request.path))
            if not has_permission(perm):
                log_audit(
                    action="ACCES_REFUSE",
                    entite="SECURITE",
                    details=f"Permission manquante: {perm} sur {request.path}",
                )
                get_db().commit()
                abort(403, description="Vous n'êtes pas habilité(e) à effectuer cette action.")
            return view(*args, **kwargs)

        return wrapped

    return decorator


def log_audit(action, entite, entite_id="", details="", user=None):
    """Enregistre un événement horodaté dans le journal d'audit immuable (EX-02)."""
    db = get_db()
    u = user or getattr(g, "user", None)
    user_id = u["id"] if u else None
    username = u["username"] if u else "SYSTEM"
    role_code = u["role_code"] if u else ""
    agence_id = u["agence_id"] if u else None
    ip = request.remote_addr if request else ""
    db.execute(
        """
        INSERT INTO audit_logs
            (utilisateur_id, username, role_code, agence_id, action, entite, entite_id, details, ip_adresse)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (user_id, username, role_code, agence_id, action, entite, str(entite_id), details, ip or ""),
    )
