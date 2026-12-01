-- ============================================================================
-- COPEC-UCAO | SIG-MF
-- Schéma SQLite — Unité de développement UD-01 : Socle, Sécurité, Agences, RBAC
-- Base simple, lisible et facile à modifier ou démonter.
-- ============================================================================

PRAGMA foreign_keys = ON;

-- 1. Agences et guichets (EX-01 Multi-agences)
CREATE TABLE IF NOT EXISTS agences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    nom TEXT NOT NULL,
    type TEXT NOT NULL CHECK (type IN ('SIEGE', 'AGENCE', 'POINT_SERVICE')),
    adresse TEXT DEFAULT '',
    telephone TEXT DEFAULT '',
    actif INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 2. Rôles et habilitations (Section 5)
CREATE TABLE IF NOT EXISTS roles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    nom TEXT NOT NULL,
    description TEXT DEFAULT '',
    permissions_json TEXT NOT NULL DEFAULT '[]'
);

-- 3. Utilisateurs (Section 4.7, 5 et 9)
CREATE TABLE IF NOT EXISTS utilisateurs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    nom_complet TEXT NOT NULL,
    email TEXT DEFAULT '',
    mot_de_passe_hash TEXT NOT NULL,
    role_id INTEGER NOT NULL REFERENCES roles(id),
    agence_id INTEGER NOT NULL REFERENCES agences(id),
    actif INTEGER NOT NULL DEFAULT 1,
    mfa_active INTEGER NOT NULL DEFAULT 0,
    tentatives_echec INTEGER NOT NULL DEFAULT 0,
    bloque_jusqua TEXT DEFAULT NULL,
    dernier_acces TEXT DEFAULT NULL,
    must_change_password INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 4. Paramètres métier configurables (EX-08 Paramétrabilité)
CREATE TABLE IF NOT EXISTS parametres (
    cle TEXT PRIMARY KEY,
    valeur TEXT NOT NULL,
    description TEXT DEFAULT '',
    categorie TEXT NOT NULL DEFAULT 'GENERAL',
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_by INTEGER REFERENCES utilisateurs(id)
);

-- 5. Séquences de numérotation unique non réutilisable (EX-03)
CREATE TABLE IF NOT EXISTS sequences (
    prefixe TEXT PRIMARY KEY,
    dernier_numero INTEGER NOT NULL DEFAULT 0
);

-- 6. Journal d'audit immuable (EX-02 & Section 9)
CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    horodatage TEXT NOT NULL DEFAULT (datetime('now')),
    utilisateur_id INTEGER,
    username TEXT DEFAULT 'SYSTEM',
    role_code TEXT DEFAULT '',
    agence_id INTEGER,
    action TEXT NOT NULL,
    entite TEXT NOT NULL,
    entite_id TEXT DEFAULT '',
    details TEXT DEFAULT '',
    ip_adresse TEXT DEFAULT ''
);

-- Protection SQL contre toute modification ou suppression du journal d'audit
CREATE TRIGGER IF NOT EXISTS trg_audit_no_update
BEFORE UPDATE ON audit_logs
BEGIN
    SELECT RAISE(ABORT, 'Modification interdite sur le journal audit');
END;

CREATE TRIGGER IF NOT EXISTS trg_audit_no_delete
BEFORE DELETE ON audit_logs
BEGIN
    SELECT RAISE(ABORT, 'Suppression interdite sur le journal audit');
END;

-- ============================================================================
-- Unité de développement UD-02 : Gestion des membres et clients (Section 4.1)
-- ============================================================================

CREATE TABLE IF NOT EXISTS membres (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    numero_membre TEXT NOT NULL UNIQUE,
    type_membre TEXT NOT NULL CHECK (type_membre IN ('PHYSIQUE', 'MORALE', 'GROUPEMENT')),
    nom TEXT NOT NULL,
    prenoms TEXT DEFAULT '',
    date_naissance TEXT DEFAULT '',
    sexe TEXT DEFAULT '',
    profession_activite TEXT DEFAULT '',
    telephone TEXT NOT NULL,
    email TEXT DEFAULT '',
    adresse TEXT DEFAULT '',
    representant_legal TEXT DEFAULT '',
    agence_id INTEGER NOT NULL REFERENCES agences(id),
    statut TEXT NOT NULL DEFAULT 'ACTIF' CHECK (statut IN ('ACTIF', 'SUSPENDU', 'CLOTURE')),
    consentement_kyc INTEGER NOT NULL DEFAULT 0,
    date_consentement_kyc TEXT DEFAULT '',
    cree_par INTEGER REFERENCES utilisateurs(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS pieces_justificatives (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    membre_id INTEGER NOT NULL REFERENCES membres(id),
    type_piece TEXT NOT NULL,
    numero_piece TEXT NOT NULL,
    date_emission TEXT DEFAULT '',
    date_expiration TEXT DEFAULT '',
    statut_verification TEXT NOT NULL DEFAULT 'EN_ATTENTE'
        CHECK (statut_verification IN ('EN_ATTENTE', 'VERIFIEE', 'REJETEE', 'EXPIREE')),
    verifie_par INTEGER REFERENCES utilisateurs(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS membres_historique (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    membre_id INTEGER NOT NULL REFERENCES membres(id),
    horodatage TEXT NOT NULL DEFAULT (datetime('now')),
    utilisateur_id INTEGER REFERENCES utilisateurs(id),
    champ TEXT NOT NULL,
    ancienne_valeur TEXT DEFAULT '',
    nouvelle_valeur TEXT DEFAULT '',
    motif TEXT DEFAULT ''
);

-- ============================================================================
-- Unité de développement UD-03 : Épargne et comptes (Section 4.2)
-- ============================================================================

CREATE TABLE IF NOT EXISTS produits_epargne (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    nom TEXT NOT NULL,
    description TEXT DEFAULT '',
    depot_minimum REAL NOT NULL DEFAULT 0,
    solde_minimum REAL NOT NULL DEFAULT 0,
    plafond_solde REAL NOT NULL DEFAULT 0, -- 0 = sans plafond
    frais_ouverture REAL NOT NULL DEFAULT 0,
    frais_tenue REAL NOT NULL DEFAULT 0,
    taux_interet_annuel REAL NOT NULL DEFAULT 0, -- en pourcentage (ex: 3.5)
    periodicite_interets TEXT NOT NULL DEFAULT 'ANNUELLE'
        CHECK (periodicite_interets IN ('MENSUELLE', 'TRIMESTRIELLE', 'ANNUELLE')),
    autorise INTEGER NOT NULL DEFAULT 1, -- Seuls les produits autorisés sont activables
    actif INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS comptes_epargne (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    numero_compte TEXT NOT NULL UNIQUE,
    membre_id INTEGER NOT NULL REFERENCES membres(id),
    produit_id INTEGER NOT NULL REFERENCES produits_epargne(id),
    agence_id INTEGER NOT NULL REFERENCES agences(id),
    solde REAL NOT NULL DEFAULT 0,
    statut TEXT NOT NULL DEFAULT 'ACTIF' CHECK (statut IN ('ACTIF', 'BLOQUE', 'CLOTURE')),
    date_ouverture TEXT NOT NULL DEFAULT (date('now')),
    date_cloture TEXT DEFAULT NULL,
    cree_par INTEGER REFERENCES utilisateurs(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS mouvements_epargne (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reference TEXT NOT NULL UNIQUE,
    compte_id INTEGER NOT NULL REFERENCES comptes_epargne(id),
    type_mouvement TEXT NOT NULL CHECK (
        type_mouvement IN ('DEPOT', 'RETRAIT', 'VIREMENT_DEBIT', 'VIREMENT_CREDIT', 'INTERETS', 'FRAIS', 'REGULARISATION', 'CLOTURE')
    ),
    sens TEXT NOT NULL CHECK (sens IN ('CREDIT', 'DEBIT')),
    montant REAL NOT NULL CHECK (montant >= 0),
    solde_avant REAL NOT NULL,
    solde_apres REAL NOT NULL,
    motif TEXT DEFAULT '',
    utilisateur_id INTEGER REFERENCES utilisateurs(id),
    agence_id INTEGER REFERENCES agences(id),
    horodatage TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ============================================================================
-- Unité de développement UD-04 : Gestion des crédits & recouvrement (Section 4.3)
-- ============================================================================

CREATE TABLE IF NOT EXISTS produits_credit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    nom TEXT NOT NULL,
    description TEXT DEFAULT '',
    montant_min REAL NOT NULL DEFAULT 50000,
    montant_max REAL NOT NULL DEFAULT 5000000,
    duree_min INTEGER NOT NULL DEFAULT 3,
    duree_max INTEGER NOT NULL DEFAULT 36,
    taux_interet_annuel REAL NOT NULL DEFAULT 18.0,
    periodicite TEXT NOT NULL DEFAULT 'MENSUELLE'
        CHECK (periodicite IN ('HEBDOMADAIRE', 'MENSUELLE', 'TRIMESTRIELLE')),
    methode_calcul TEXT NOT NULL DEFAULT 'LINEAIRE'
        CHECK (methode_calcul IN ('LINEAIRE', 'DEGRESSIF')),
    frais_dossier_taux REAL NOT NULL DEFAULT 1.5,
    taux_penalite REAL NOT NULL DEFAULT 2.0,
    autorise INTEGER NOT NULL DEFAULT 1,
    actif INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS credits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    numero_credit TEXT NOT NULL UNIQUE,
    membre_id INTEGER NOT NULL REFERENCES membres(id),
    produit_id INTEGER NOT NULL REFERENCES produits_credit(id),
    agence_id INTEGER NOT NULL REFERENCES agences(id),
    montant_demande REAL NOT NULL,
    montant_approuve REAL DEFAULT 0,
    solde_capital_restant REAL NOT NULL DEFAULT 0,
    duree INTEGER NOT NULL,
    objet TEXT NOT NULL,
    revenus_mensuels REAL NOT NULL DEFAULT 0,
    charges_mensuelles REAL NOT NULL DEFAULT 0,
    garanties_description TEXT DEFAULT '',
    caution_nom TEXT DEFAULT '',
    avis_agent TEXT DEFAULT '',
    avis_comite TEXT DEFAULT '',
    statut TEXT NOT NULL DEFAULT 'RECEPTION'
        CHECK (statut IN ('RECEPTION', 'INSTRUCTION', 'ANALYSE', 'APPROUVE', 'REJETE', 'EN_COURS', 'EN_RETARD', 'REMBOURSE', 'REECHELONNE', 'PERTE')),
    cree_par INTEGER REFERENCES utilisateurs(id),
    instruit_par INTEGER REFERENCES utilisateurs(id),
    decide_par INTEGER REFERENCES utilisateurs(id),
    decaisse_par INTEGER REFERENCES utilisateurs(id),
    date_demande TEXT NOT NULL DEFAULT (date('now')),
    date_decision TEXT DEFAULT NULL,
    date_decaissement TEXT DEFAULT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS echeances_credit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    credit_id INTEGER NOT NULL REFERENCES credits(id),
    numero_echeance INTEGER NOT NULL,
    date_echeance TEXT NOT NULL,
    capital_du REAL NOT NULL,
    interet_du REAL NOT NULL,
    frais_du REAL NOT NULL DEFAULT 0,
    total_du REAL NOT NULL,
    capital_paye REAL NOT NULL DEFAULT 0,
    interet_paye REAL NOT NULL DEFAULT 0,
    frais_paye REAL NOT NULL DEFAULT 0,
    solde_capital_apres REAL NOT NULL DEFAULT 0,
    statut TEXT NOT NULL DEFAULT 'A_VENIR'
        CHECK (statut IN ('A_VENIR', 'PARTIELLE', 'PAYEE', 'EN_RETARD'))
);

CREATE TABLE IF NOT EXISTS remboursements_credit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reference TEXT NOT NULL UNIQUE,
    credit_id INTEGER NOT NULL REFERENCES credits(id),
    type_remboursement TEXT NOT NULL DEFAULT 'NORMAL'
        CHECK (type_remboursement IN ('NORMAL', 'PARTIEL', 'ANTICIPE', 'TOTAL')),
    montant_total REAL NOT NULL,
    part_capital REAL NOT NULL DEFAULT 0,
    part_interet REAL NOT NULL DEFAULT 0,
    part_frais REAL NOT NULL DEFAULT 0,
    motif TEXT DEFAULT '',
    utilisateur_id INTEGER REFERENCES utilisateurs(id),
    agence_id INTEGER REFERENCES agences(id),
    date_remboursement TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS recouvrement_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    credit_id INTEGER NOT NULL REFERENCES credits(id),
    type_action TEXT NOT NULL CHECK (type_action IN ('RELANCE', 'PROMESSE', 'VISITE', 'REECHELONNEMENT', 'RESTRUCTURATION', 'PASSAGE_PERTE')),
    date_action TEXT NOT NULL DEFAULT (date('now')),
    date_promesse TEXT DEFAULT '',
    montant_promis REAL DEFAULT 0,
    commentaire TEXT NOT NULL,
    utilisateur_id INTEGER REFERENCES utilisateurs(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);



