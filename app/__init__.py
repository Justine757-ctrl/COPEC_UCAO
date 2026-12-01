"""Fabrique principale de l'application Flask COPEC-UCAO."""

import os
from flask import Flask, render_template
from config import Config
from app.db import close_db, get_param, init_db
from app.security import (
    generate_csrf_token,
    generate_op_token,
    has_global_agency_access,
    has_permission,
    load_current_user,
    verify_csrf,
)


def format_fcfa(valeur):
    """Formate un montant en FCFA avec séparateur d'espace clair."""
    try:
        montant = int(round(float(valeur or 0)))
    except (TypeError, ValueError):
        montant = 0
    return f"{montant:,}".replace(",", " ") + " FCFA"


def create_app(test_config=None):
    """Crée et configure l'instance Flask."""
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    os.makedirs(os.path.dirname(app.config["DATABASE_PATH"]), exist_ok=True)
    os.makedirs(app.config["BACKUP_DIR"], exist_ok=True)

    # Initialisation automatique de la base au démarrage si besoin
    with app.app_context():
        init_db(app)

    app.teardown_appcontext(close_db)
    app.before_request(load_current_user)
    app.before_request(verify_csrf)

    # Utilitaires globaux disponibles dans tous les gabarits Jinja2
    app.jinja_env.filters["fcfa"] = format_fcfa
    app.jinja_env.globals["csrf_token"] = generate_csrf_token
    app.jinja_env.globals["op_token"] = generate_op_token
    app.jinja_env.globals["has_permission"] = has_permission
    app.jinja_env.globals["has_global_agency_access"] = has_global_agency_access
    app.jinja_env.globals["get_param"] = get_param
    app.jinja_env.globals["has_endpoint"] = lambda name: name in app.view_functions

    # Enregistrement des modules actifs (chaque unité s'enregistre ici)
    from app.modules import auth, credits, dashboard, epargne, membres

    app.register_blueprint(auth.bp)
    app.register_blueprint(dashboard.bp)
    app.register_blueprint(membres.bp)
    app.register_blueprint(epargne.bp)
    app.register_blueprint(credits.bp)

    # Pages d'erreur sobres sans divulgation technique (Section 7.1)
    @app.errorhandler(403)
    def forbidden(err):
        return render_template("error.html", code=403, message=str(err.description)), 403

    @app.errorhandler(404)
    def not_found(err):
        return render_template("error.html", code=404, message="Ressource introuvable."), 404

    @app.errorhandler(500)
    def internal_error(err):
        return (
            render_template(
                "error.html",
                code=500,
                message="Une erreur interne est survenue. L'incident a été journalisé.",
            ),
            500,
        )

    return app
