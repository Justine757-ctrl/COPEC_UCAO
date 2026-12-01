"""Tableau de bord principal (accueil institutionnel)."""

from flask import Blueprint, g, render_template
from app.db import get_db
from app.security import has_global_agency_access, login_required

bp = Blueprint("dashboard", __name__)


def _table_exists(db, name):
    row = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


@bp.route("/")
@login_required
def index():
    """Affiche les indicateurs disponibles selon les modules installés."""
    db = get_db()
    all_agencies = has_global_agency_access()
    ag_id = g.user["agence_id"]

    stats = {
        "agences_actives": db.execute("SELECT COUNT(*) FROM agences WHERE actif = 1").fetchone()[0],
        "utilisateurs_actifs": db.execute("SELECT COUNT(*) FROM utilisateurs WHERE actif = 1").fetchone()[0],
        "membres_actifs": None,
        "encours_epargne": None,
        "encours_credit": None,
        "caisses_ouvertes": None,
    }

    if _table_exists(db, "membres"):
        if all_agencies:
            stats["membres_actifs"] = db.execute(
                "SELECT COUNT(*) FROM membres WHERE statut = 'ACTIF'"
            ).fetchone()[0]
        else:
            stats["membres_actifs"] = db.execute(
                "SELECT COUNT(*) FROM membres WHERE statut = 'ACTIF' AND agence_id = ?", (ag_id,)
            ).fetchone()[0]

    if _table_exists(db, "comptes_epargne"):
        if all_agencies:
            stats["encours_epargne"] = db.execute(
                "SELECT COALESCE(SUM(solde), 0) FROM comptes_epargne WHERE statut = 'ACTIF'"
            ).fetchone()[0]
        else:
            stats["encours_epargne"] = db.execute(
                "SELECT COALESCE(SUM(solde), 0) FROM comptes_epargne WHERE statut = 'ACTIF' AND agence_id = ?",
                (ag_id,),
            ).fetchone()[0]

    if _table_exists(db, "credits"):
        if all_agencies:
            stats["encours_credit"] = db.execute(
                "SELECT COALESCE(SUM(solde_capital_restant), 0) FROM credits WHERE statut IN ('EN_COURS', 'EN_RETARD')"
            ).fetchone()[0]
        else:
            stats["encours_credit"] = db.execute(
                "SELECT COALESCE(SUM(solde_capital_restant), 0) FROM credits WHERE statut IN ('EN_COURS', 'EN_RETARD') AND agence_id = ?",
                (ag_id,),
            ).fetchone()[0]

    if _table_exists(db, "sessions_caisse"):
        if all_agencies:
            stats["caisses_ouvertes"] = db.execute(
                "SELECT COUNT(*) FROM sessions_caisse WHERE statut = 'OUVERTE'"
            ).fetchone()[0]
        else:
            stats["caisses_ouvertes"] = db.execute(
                """
                SELECT COUNT(*) FROM sessions_caisse sc
                JOIN caisses c ON c.id = sc.caisse_id
                WHERE sc.statut = 'OUVERTE' AND c.agence_id = ?
                """,
                (ag_id,),
            ).fetchone()[0]

    derniers_logs = db.execute(
        """
        SELECT horodatage, username, action, entite, entite_id, details
        FROM audit_logs
        ORDER BY id DESC
        LIMIT 8
        """
    ).fetchall()

    return render_template("dashboard.html", stats=stats, derniers_logs=derniers_logs)
