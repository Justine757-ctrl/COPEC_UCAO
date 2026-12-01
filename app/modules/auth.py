"""Module d'authentification : connexion, déconnexion, verrouillage et mot de passe."""

from datetime import datetime, timedelta, timezone
from flask import Blueprint, current_app, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from app.db import get_db
from app.security import log_audit, login_required, valider_politique_mot_de_passe

bp = Blueprint("auth", __name__)


@bp.route("/login", methods=["GET", "POST"])
def login():
    """Page de connexion avec limitation des tentatives et journalisation."""
    if getattr(g, "user", None) is not None:
        return redirect(url_for("dashboard.index"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        db = get_db()

        user = db.execute(
            """
            SELECT u.*, r.code AS role_code, r.nom AS role_nom
            FROM utilisateurs u
            JOIN roles r ON r.id = u.role_id
            WHERE u.username = ?
            """,
            (username,),
        ).fetchone()

        if user is None:
            log_audit("CONNEXION_ECHOUEE", "AUTH", username, "Utilisateur inconnu")
            db.commit()
            flash("Identifiant ou mot de passe incorrect.", "danger")
            return render_template("login.html")

        if not user["actif"]:
            log_audit("CONNEXION_REFUSEE", "AUTH", user["id"], "Compte désactivé", user=user)
            db.commit()
            flash("Ce compte est désactivé. Contactez l'administrateur.", "danger")
            return render_template("login.html")

        # Vérification du verrouillage temporaire après échecs répétés
        if user["bloque_jusqua"]:
            bloque_dt = datetime.fromisoformat(user["bloque_jusqua"])
            if datetime.now(timezone.utc).replace(tzinfo=None) < bloque_dt:
                flash(
                    "Compte temporairement verrouillé suite à plusieurs tentatives échouées. Réessayez plus tard.",
                    "danger",
                )
                return render_template("login.html")

        if not check_password_hash(user["mot_de_passe_hash"], password):
            tentatives = user["tentatives_echec"] + 1
            max_attempts = current_app.config.get("MAX_LOGIN_ATTEMPTS", 5)
            lock_min = current_app.config.get("LOCKOUT_MINUTES", 15)
            bloque_jusqua = None
            if tentatives >= max_attempts:
                bloque_jusqua = (
                    datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=lock_min)
                ).isoformat()
            db.execute(
                "UPDATE utilisateurs SET tentatives_echec = ?, bloque_jusqua = ? WHERE id = ?",
                (tentatives, bloque_jusqua, user["id"]),
            )
            log_audit(
                "CONNEXION_ECHOUEE",
                "AUTH",
                user["id"],
                f"Mot de passe invalide (tentative {tentatives}/{max_attempts})",
                user=user,
            )
            db.commit()
            flash("Identifiant ou mot de passe incorrect.", "danger")
            return render_template("login.html")

        # Succès : réinitialisation du compteur et création de la session
        db.execute(
            """
            UPDATE utilisateurs
            SET tentatives_echec = 0, bloque_jusqua = NULL, dernier_acces = datetime('now')
            WHERE id = ?
            """,
            (user["id"],),
        )
        session.clear()
        session["user_id"] = user["id"]
        session["last_activity"] = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        log_audit("CONNEXION_REUSSIE", "AUTH", user["id"], "Ouverture de session", user=user)
        db.commit()

        if user["must_change_password"]:
            flash("Veuillez définir un nouveau mot de passe personnel.", "warning")
            return redirect(url_for("auth.change_password"))

        next_url = request.args.get("next")
        if next_url and next_url.startswith("/"):
            return redirect(next_url)
        return redirect(url_for("dashboard.index"))

    return render_template("login.html")


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    """Déconnexion propre avec journalisation."""
    db = get_db()
    log_audit("DECONNEXION", "AUTH", g.user["id"], "Fermeture de session")
    db.commit()
    session.clear()
    flash("Vous avez été déconnecté.", "info")
    return redirect(url_for("auth.login"))


@bp.route("/mon-mot-de-passe", methods=["GET", "POST"])
@login_required
def change_password():
    """Changement de mot de passe soumis à la politique de robustesse."""
    if request.method == "POST":
        ancien = request.form.get("ancien_mot_de_passe", "")
        nouveau = request.form.get("nouveau_mot_de_passe", "")
        confirmation = request.form.get("confirmation", "")

        if not check_password_hash(g.user["mot_de_passe_hash"], ancien):
            flash("L'ancien mot de passe est incorrect.", "danger")
            return render_template("change_password.html")

        if nouveau != confirmation:
            flash("La confirmation ne correspond pas au nouveau mot de passe.", "danger")
            return render_template("change_password.html")

        ok, msg = valider_politique_mot_de_passe(nouveau)
        if not ok:
            flash(msg, "danger")
            return render_template("change_password.html")

        db = get_db()
        db.execute(
            "UPDATE utilisateurs SET mot_de_passe_hash = ?, must_change_password = 0 WHERE id = ?",
            (generate_password_hash(nouveau), g.user["id"]),
        )
        log_audit("MOT_DE_PASSE_MODIFIE", "UTILISATEUR", g.user["id"], "Changement volontaire")
        db.commit()
        flash("Mot de passe mis à jour avec succès.", "success")
        return redirect(url_for("dashboard.index"))

    return render_template("change_password.html")
