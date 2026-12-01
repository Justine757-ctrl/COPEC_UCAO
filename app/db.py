"""Gestion simple et explicite de la base SQLite (sans ORM)."""

import json
import os
import sqlite3
from flask import current_app, g
from werkzeug.security import generate_password_hash


def get_db():
    """Retourne la connexion SQLite pour la requête en cours."""
    if "db" not in g:
        db_path = current_app.config["DATABASE_PATH"]
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        conn = sqlite3.connect(db_path, detect_types=sqlite3.PARSE_DECLTYPES)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        g.db = conn
    return g.db


def close_db(e=None):
    """Ferme proprement la connexion en fin de requête."""
    db = g.pop("db", None)
    if db is not None:
        db.close()


def next_sequence(conn, prefixe, width=5):
    """Génère un identifiant unique non réutilisable (EX-03)."""
    conn.execute(
        "INSERT INTO sequences (prefixe, dernier_numero) VALUES (?, 0) "
        "ON CONFLICT(prefixe) DO NOTHING",
        (prefixe,),
    )
    conn.execute(
        "UPDATE sequences SET dernier_numero = dernier_numero + 1 WHERE prefixe = ?",
        (prefixe,),
    )
    row = conn.execute(
        "SELECT dernier_numero FROM sequences WHERE prefixe = ?", (prefixe,)
    ).fetchone()
    return f"{prefixe}-{int(row['dernier_numero']):0{width}d}"


def get_param(cle, default=""):
    """Lit un paramètre métier depuis la table parametres."""
    db = get_db()
    row = db.execute("SELECT valeur FROM parametres WHERE cle = ?", (cle,)).fetchone()
    return row["valeur"] if row else default


def set_param(cle, valeur, user_id=None):
    """Met à jour ou crée un paramètre métier."""
    db = get_db()
    db.execute(
        """
        INSERT INTO parametres (cle, valeur, updated_at, updated_by)
        VALUES (?, ?, datetime('now'), ?)
        ON CONFLICT(cle) DO UPDATE SET
            valeur = excluded.valeur,
            updated_at = datetime('now'),
            updated_by = excluded.updated_by
        """,
        (cle, str(valeur), user_id),
    )


# Définition claire des 8 profils prévus par la Section 5 du Cahier des Charges
ROLES_DEFAUT = [
    (
        "ADMIN_FONCTIONNEL",
        "Administrateur fonctionnel",
        "Paramètres métier, référentiels, produits, utilisateurs et agences (sans auto-validation).",
        [
            "dashboard.view",
            "admin.view",
            "admin.users",
            "admin.agences",
            "admin.params",
            "admin.backup",
            "membres.view",
            "epargne.config",
            "credits.config",
            "comptabilite.config",
            "audit.view",
        ],
    ),
    (
        "DIRECTION",
        "Direction générale",
        "Tableaux de bord consolidés, états de gestion et validations de niveau supérieur.",
        [
            "dashboard.view",
            "agence.all",
            "membres.view",
            "epargne.view",
            "credits.view",
            "credits.decide",
            "credits.writeoff",
            "caisse.view",
            "comptabilite.view",
            "reporting.view",
            "reporting.export",
            "audit.view",
        ],
    ),
    (
        "RESP_AGENCE",
        "Responsable d'agence",
        "Supervision de son agence et validations dans les limites autorisées.",
        [
            "dashboard.view",
            "membres.view",
            "membres.manage",
            "epargne.view",
            "epargne.open",
            "epargne.close",
            "credits.view",
            "credits.decide",
            "caisse.view",
            "caisse.transfer_validate",
            "caisse.contre_operation",
            "reporting.view",
            "reporting.export",
        ],
    ),
    (
        "AGENT_CREDIT",
        "Agent de crédit",
        "Dossiers membres, instruction, analyse, suivi et recouvrement (pas d'auto-approbation).",
        [
            "dashboard.view",
            "membres.view",
            "membres.manage",
            "epargne.view",
            "credits.view",
            "credits.create",
            "credits.instruct",
            "credits.recover",
            "reporting.view",
        ],
    ),
    (
        "CAISSIER",
        "Caissier / guichetier",
        "Opérations de caisse, dépôts/retraits et consultation strictement nécessaire.",
        [
            "dashboard.view",
            "membres.view",
            "epargne.view",
            "epargne.operate",
            "credits.view",
            "credits.repay",
            "credits.disburse",
            "caisse.view",
            "caisse.operate",
        ],
    ),
    (
        "COMPTABLE",
        "Comptable",
        "Écritures, contrôles, rapprochements et clôtures selon habilitation.",
        [
            "dashboard.view",
            "agence.all",
            "epargne.view",
            "credits.view",
            "caisse.view",
            "comptabilite.view",
            "comptabilite.config",
            "comptabilite.manual",
            "comptabilite.validate",
            "comptabilite.close",
            "reporting.view",
            "reporting.export",
        ],
    ),
    (
        "CONTROLE_INTERNE",
        "Contrôle interne / audit",
        "Consultation des pièces, historiques, journaux et rapports (lecture seule).",
        [
            "dashboard.view",
            "agence.all",
            "membres.view",
            "epargne.view",
            "credits.view",
            "caisse.view",
            "comptabilite.view",
            "reporting.view",
            "reporting.export",
            "audit.view",
        ],
    ),
    (
        "CONSULTATION",
        "Consultation",
        "Accès en lecture aux indicateurs et états autorisés.",
        [
            "dashboard.view",
            "reporting.view",
        ],
    ),
]


PARAMETRES_DEFAUT = [
    ("nom_institution", "COPEC-UCAO", "Nom officiel de l'institution", "GENERAL"),
    ("pays", "Togo", "Pays d'implantation", "GENERAL"),
    ("zone_reglementaire", "UMOA", "Espace réglementaire applicable", "GENERAL"),
    ("devise", "FCFA", "Code devise affiché", "FINANCE"),
    ("arrondi_unite", "1", "Unité d'arrondi monétaire (1 FCFA)", "FINANCE"),
    ("seuil_credit_agence", "1000000", "Plafond décision crédit Responsable d'agence (FCFA)", "CREDIT"),
    ("plafond_caisse_defaut", "5000000", "Plafond de caisse par défaut (FCFA)", "CAISSE"),
]


def init_db(app=None):
    """Initialise les tables et insère les données de référence si la base est vide."""
    db = get_db()
    schema_path = os.path.join(os.path.dirname(__file__), "schema.sql")
    with open(schema_path, "r", encoding="utf-8") as f:
        db.executescript(f.read())
    seed_initial_data(db)
    db.commit()


def seed_initial_data(conn):
    """Insère les agences, rôles, paramètres et comptes de démarrage s'ils n'existent pas."""
    # Agences initiales
    agences_count = conn.execute("SELECT COUNT(*) FROM agences").fetchone()[0]
    if agences_count == 0:
        conn.execute(
            "INSERT INTO agences (code, nom, type, adresse, telephone) VALUES (?, ?, ?, ?, ?)",
            ("AG00", "Siège Central COPEC-UCAO", "SIEGE", "Lomé, Togo", "+228 22 00 00 00"),
        )
        conn.execute(
            "INSERT INTO agences (code, nom, type, adresse, telephone) VALUES (?, ?, ?, ?, ?)",
            ("AG01", "Agence Lomé Centre", "AGENCE", "Boulevard du 13 Janvier, Lomé", "+228 22 00 00 01"),
        )

    # Rôles (mise à jour/insertion idempotente)
    for code, nom, desc, perms in ROLES_DEFAUT:
        conn.execute(
            """
            INSERT INTO roles (code, nom, description, permissions_json)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(code) DO UPDATE SET
                nom = excluded.nom,
                description = excluded.description,
                permissions_json = excluded.permissions_json
            """,
            (code, nom, desc, json.dumps(perms)),
        )

    # Paramètres par défaut
    for cle, val, desc, cat in PARAMETRES_DEFAUT:
        conn.execute(
            """
            INSERT INTO parametres (cle, valeur, description, categorie)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(cle) DO NOTHING
            """,
            (cle, val, desc, cat),
        )

    # Comptes utilisateurs initiaux de démonstration
    users_count = conn.execute("SELECT COUNT(*) FROM utilisateurs").fetchone()[0]
    if users_count == 0:
        siege_id = conn.execute("SELECT id FROM agences WHERE code = 'AG00'").fetchone()["id"]
        ag01_id = conn.execute("SELECT id FROM agences WHERE code = 'AG01'").fetchone()["id"]
        pwd_hash = generate_password_hash("Copec@2026!")

        comptes_demo = [
            ("admin", "Administrateur Fonctionnel", "admin@copec-ucao.tg", "ADMIN_FONCTIONNEL", siege_id),
            ("direction", "Directrice Générale", "direction@copec-ucao.tg", "DIRECTION", siege_id),
            ("resp_ag01", "Responsable Agence Lomé", "resp.ag01@copec-ucao.tg", "RESP_AGENCE", ag01_id),
            ("agent_ag01", "Agent de Crédit Lomé", "agent.ag01@copec-ucao.tg", "AGENT_CREDIT", ag01_id),
            ("caissier_ag01", "Caissier Guichet 1", "caisse.ag01@copec-ucao.tg", "CAISSIER", ag01_id),
            ("comptable", "Chef Comptable", "compta@copec-ucao.tg", "COMPTABLE", siege_id),
            ("audit", "Contrôleur Interne", "audit@copec-ucao.tg", "CONTROLE_INTERNE", siege_id),
        ]
        for uname, nom, email, role_code, ag_id in comptes_demo:
            role_id = conn.execute("SELECT id FROM roles WHERE code = ?", (role_code,)).fetchone()["id"]
            conn.execute(
                """
                INSERT INTO utilisateurs (username, nom_complet, email, mot_de_passe_hash, role_id, agence_id)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (uname, nom, email, pwd_hash, role_id, ag_id),
            )

    # Produits d'épargne initiaux (si la table existe)
    has_epargne = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'produits_epargne'"
    ).fetchone()
    if has_epargne and conn.execute("SELECT COUNT(*) FROM produits_epargne").fetchone()[0] == 0:
        conn.execute(
            """
            INSERT INTO produits_epargne
                (code, nom, description, depot_minimum, solde_minimum, plafond_solde, frais_ouverture, frais_tenue, taux_interet_annuel, periodicite_interets, autorise, actif)
            VALUES
                ('EPG-ORD', 'Épargne Ordinaire', 'Compte d''épargne standard à vue', 5000, 2000, 0, 1000, 500, 3.5, 'ANNUELLE', 1, 1),
                ('EPG-PRJ', 'Épargne Projet', 'Épargne rémunérée avec plafond', 10000, 5000, 5000000, 1000, 0, 4.5, 'TRIMESTRIELLE', 1, 1)
            """
        )

    # Produits de crédit initiaux (si la table existe)
    has_credit = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'produits_credit'"
    ).fetchone()
    if has_credit and conn.execute("SELECT COUNT(*) FROM produits_credit").fetchone()[0] == 0:
        conn.execute(
            """
            INSERT INTO produits_credit
                (code, nom, description, montant_min, montant_max, duree_min, duree_max, taux_interet_annuel, periodicite, methode_calcul, frais_dossier_taux, taux_penalite, autorise, actif)
            VALUES
                ('CRD-AGR', 'Crédit Activité / Agricole', 'Financement des activités rurales et microentreprises', 50000, 2000000, 3, 24, 18.0, 'MENSUELLE', 'LINEAIRE', 1.5, 2.0, 1, 1),
                ('CRD-COM', 'Crédit Commercial', 'Financement fonds de roulement commerçants', 100000, 5000000, 3, 36, 15.0, 'MENSUELLE', 'DEGRESSIF', 2.0, 2.0, 1, 1)
            """
        )
