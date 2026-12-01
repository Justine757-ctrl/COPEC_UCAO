"""UD-02 : Gestion des membres, clients, groupements, pièces KYC et doublons."""

from datetime import datetime, timezone
from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from app.db import get_db, next_sequence
from app.security import has_global_agency_access, log_audit, require_permission

bp = Blueprint("membres", __name__, url_prefix="/membres")


def _normaliser_tel(tel):
    return "".join(ch for ch in (tel or "") if ch.isdigit())


def _detecter_doublon(db, nom, prenoms, date_naissance, telephone, numero_piece=None, exclude_id=None):
    """Détecte les doublons potentiels sur téléphone, identité ou numéro de pièce."""
    doublons = []
    tel_norm = _normaliser_tel(telephone)

    rows = db.execute("SELECT id, numero_membre, nom, prenoms, date_naissance, telephone FROM membres").fetchall()
    for r in rows:
        if exclude_id and r["id"] == exclude_id:
            continue
        if tel_norm and _normaliser_tel(r["telephone"]) == tel_norm:
            doublons.append(f"Téléphone déjà utilisé par {r['numero_membre']} ({r['nom']} {r['prenoms']})")
        if (
            nom.strip().upper() == (r["nom"] or "").strip().upper()
            and prenoms.strip().upper() == (r["prenoms"] or "").strip().upper()
            and date_naissance
            and date_naissance == (r["date_naissance"] or "")
        ):
            doublons.append(f"Identité + date de naissance identique à {r['numero_membre']}")

    if numero_piece:
        piece = db.execute(
            """
            SELECT p.membre_id, m.numero_membre, m.nom
            FROM pieces_justificatives p
            JOIN membres m ON m.id = p.membre_id
            WHERE UPPER(TRIM(p.numero_piece)) = UPPER(TRIM(?))
            """,
            (numero_piece,),
        ).fetchone()
        if piece and (not exclude_id or piece["membre_id"] != exclude_id):
            doublons.append(f"Numéro de pièce déjà rattaché au dossier {piece['numero_membre']} ({piece['nom']})")

    return doublons


def _get_membre_or_404(db, membre_id):
    row = db.execute(
        """
        SELECT m.*, a.code AS agence_code, a.nom AS agence_nom
        FROM membres m
        JOIN agences a ON a.id = m.agence_id
        WHERE m.id = ?
        """,
        (membre_id,),
    ).fetchone()
    if row is None:
        return None
    if not has_global_agency_access() and row["agence_id"] != g.user["agence_id"]:
        return None
    return row


@bp.route("/")
@require_permission("membres.view")
def liste():
    """Liste et recherche multicritère des membres dans le périmètre autorisé (EX-04)."""
    db = get_db()
    q = request.args.get("q", "").strip()
    statut = request.args.get("statut", "").strip()
    type_membre = request.args.get("type_membre", "").strip()
    agence_id = request.args.get("agence_id", "").strip()

    sql = """
        SELECT m.*, a.code AS agence_code, a.nom AS agence_nom
        FROM membres m
        JOIN agences a ON a.id = m.agence_id
        WHERE 1=1
    """
    params = []

    if not has_global_agency_access():
        sql += " AND m.agence_id = ?"
        params.append(g.user["agence_id"])
    elif agence_id:
        sql += " AND m.agence_id = ?"
        params.append(int(agence_id))

    if q:
        like = f"%{q}%"
        sql += " AND (m.numero_membre LIKE ? OR m.nom LIKE ? OR m.prenoms LIKE ? OR m.telephone LIKE ?)"
        params.extend([like, like, like, like])
    if statut:
        sql += " AND m.statut = ?"
        params.append(statut)
    if type_membre:
        sql += " AND m.type_membre = ?"
        params.append(type_membre)

    sql += " ORDER BY m.id DESC"
    membres = db.execute(sql, params).fetchall()
    agences = db.execute("SELECT id, code, nom FROM agences WHERE actif = 1 ORDER BY code").fetchall()

    return render_template(
        "membres/liste.html",
        membres=membres,
        agences=agences,
        filtres={"q": q, "statut": statut, "type_membre": type_membre, "agence_id": agence_id},
    )


@bp.route("/nouveau", methods=["GET", "POST"])
@require_permission("membres.manage")
def creer():
    """Création d'un dossier membre unique avec contrôle de doublon et consentement KYC."""
    db = get_db()
    agences = db.execute("SELECT id, code, nom FROM agences WHERE actif = 1 ORDER BY code").fetchall()

    if request.method == "POST":
        type_membre = request.form.get("type_membre", "PHYSIQUE")
        nom = request.form.get("nom", "").strip()
        prenoms = request.form.get("prenoms", "").strip()
        date_naissance = request.form.get("date_naissance", "").strip()
        sexe = request.form.get("sexe", "").strip()
        profession = request.form.get("profession_activite", "").strip()
        telephone = request.form.get("telephone", "").strip()
        email = request.form.get("email", "").strip()
        adresse = request.form.get("adresse", "").strip()
        representant = request.form.get("representant_legal", "").strip()
        consentement = 1 if request.form.get("consentement_kyc") == "1" else 0
        type_piece = request.form.get("type_piece", "").strip()
        numero_piece = request.form.get("numero_piece", "").strip()
        date_emission = request.form.get("date_emission", "").strip()
        date_expiration = request.form.get("date_expiration", "").strip()

        agence_id = (
            int(request.form.get("agence_id", g.user["agence_id"]))
            if has_global_agency_access()
            else g.user["agence_id"]
        )

        if not nom or not telephone:
            flash("Le nom et le téléphone sont obligatoires.", "danger")
            return render_template("membres/form.html", agences=agences, membre=None)

        if not consentement:
            flash("Le consentement KYC du membre doit être recueilli.", "danger")
            return render_template("membres/form.html", agences=agences, membre=None)

        doublons = _detecter_doublon(db, nom, prenoms, date_naissance, telephone, numero_piece or None)
        if doublons:
            flash("Doublon détecté : " + " ; ".join(doublons), "danger")
            return render_template("membres/form.html", agences=agences, membre=None)

        annee = datetime.now(timezone.utc).year
        numero_membre = next_sequence(db, f"MBR-{annee}", width=5)
        date_kyc = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        cur = db.execute(
            """
            INSERT INTO membres (
                numero_membre, type_membre, nom, prenoms, date_naissance, sexe,
                profession_activite, telephone, email, adresse, representant_legal,
                agence_id, statut, consentement_kyc, date_consentement_kyc, cree_par
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIF', 1, ?, ?)
            """,
            (
                numero_membre, type_membre, nom, prenoms, date_naissance, sexe,
                profession, telephone, email, adresse, representant,
                agence_id, date_kyc, g.user["id"],
            ),
        )
        membre_id = cur.lastrowid

        if type_piece and numero_piece:
            db.execute(
                """
                INSERT INTO pieces_justificatives
                    (membre_id, type_piece, numero_piece, date_emission, date_expiration, statut_verification)
                VALUES (?, ?, ?, ?, ?, 'EN_ATTENTE')
                """,
                (membre_id, type_piece, numero_piece, date_emission, date_expiration),
            )

        log_audit("CREATION_MEMBRE", "MEMBRE", numero_membre, f"Création dossier {nom} {prenoms}")
        db.commit()
        flash(f"Dossier membre {numero_membre} créé avec succès.", "success")
        return redirect(url_for("membres.detail", membre_id=membre_id))

    return render_template("membres/form.html", agences=agences, membre=None)


@bp.route("/<int:membre_id>")
@require_permission("membres.view")
def detail(membre_id):
    """Fiche détaillée du dossier membre, pièces justificatives et historique."""
    db = get_db()
    membre = _get_membre_or_404(db, membre_id)
    if membre is None:
        flash("Dossier membre introuvable ou hors de votre périmètre d'agence.", "danger")
        return redirect(url_for("membres.liste"))

    pieces = db.execute(
        "SELECT * FROM pieces_justificatives WHERE membre_id = ? ORDER BY id DESC", (membre_id,)
    ).fetchall()
    historique = db.execute(
        """
        SELECT h.*, u.username
        FROM membres_historique h
        LEFT JOIN utilisateurs u ON u.id = h.utilisateur_id
        WHERE h.membre_id = ?
        ORDER BY h.id DESC
        """,
        (membre_id,),
    ).fetchall()

    return render_template("membres/detail.html", membre=membre, pieces=pieces, historique=historique)


@bp.route("/<int:membre_id>/modifier", methods=["GET", "POST"])
@require_permission("membres.manage")
def modifier(membre_id):
    """Modification du dossier avec trace obligatoire dans membres_historique."""
    db = get_db()
    membre = _get_membre_or_404(db, membre_id)
    if membre is None:
        flash("Dossier introuvable ou accès refusé.", "danger")
        return redirect(url_for("membres.liste"))

    agences = db.execute("SELECT id, code, nom FROM agences WHERE actif = 1 ORDER BY code").fetchall()

    if request.method == "POST":
        nom = request.form.get("nom", "").strip()
        prenoms = request.form.get("prenoms", "").strip()
        telephone = request.form.get("telephone", "").strip()
        email = request.form.get("email", "").strip()
        profession = request.form.get("profession_activite", "").strip()
        adresse = request.form.get("adresse", "").strip()
        representant = request.form.get("representant_legal", "").strip()

        if not nom or not telephone:
            flash("Le nom et le téléphone sont obligatoires.", "danger")
            return render_template("membres/form.html", agences=agences, membre=membre)

        doublons = _detecter_doublon(
            db, nom, prenoms, membre["date_naissance"], telephone, exclude_id=membre_id
        )
        if doublons:
            flash("Doublon détecté : " + " ; ".join(doublons), "danger")
            return render_template("membres/form.html", agences=agences, membre=membre)

        champs = {
            "nom": nom,
            "prenoms": prenoms,
            "telephone": telephone,
            "email": email,
            "profession_activite": profession,
            "adresse": adresse,
            "representant_legal": representant,
        }
        for col, new_val in champs.items():
            old_val = membre[col] or ""
            if str(old_val) != str(new_val):
                db.execute(
                    """
                    INSERT INTO membres_historique (membre_id, utilisateur_id, champ, ancienne_valeur, nouvelle_valeur)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (membre_id, g.user["id"], col, str(old_val), str(new_val)),
                )

        db.execute(
            """
            UPDATE membres
            SET nom = ?, prenoms = ?, telephone = ?, email = ?, profession_activite = ?,
                adresse = ?, representant_legal = ?, updated_at = datetime('now')
            WHERE id = ?
            """,
            (nom, prenoms, telephone, email, profession, adresse, representant, membre_id),
        )
        log_audit("MODIFICATION_MEMBRE", "MEMBRE", membre["numero_membre"], "Mise à jour fiche membre")
        db.commit()
        flash("Dossier membre mis à jour.", "success")
        return redirect(url_for("membres.detail", membre_id=membre_id))

    return render_template("membres/form.html", agences=agences, membre=membre)


@bp.route("/<int:membre_id>/statut", methods=["POST"])
@require_permission("membres.manage")
def changer_statut(membre_id):
    """Suspension, clôture ou réactivation d'un dossier membre."""
    db = get_db()
    membre = _get_membre_or_404(db, membre_id)
    if membre is None:
        flash("Dossier introuvable.", "danger")
        return redirect(url_for("membres.liste"))

    nouveau_statut = request.form.get("statut", "").strip()
    motif = request.form.get("motif", "").strip()
    if nouveau_statut not in ("ACTIF", "SUSPENDU", "CLOTURE"):
        flash("Statut invalide.", "danger")
        return redirect(url_for("membres.detail", membre_id=membre_id))

    if nouveau_statut != membre["statut"]:
        db.execute(
            """
            INSERT INTO membres_historique (membre_id, utilisateur_id, champ, ancienne_valeur, nouvelle_valeur, motif)
            VALUES (?, ?, 'statut', ?, ?, ?)
            """,
            (membre_id, g.user["id"], membre["statut"], nouveau_statut, motif),
        )
        db.execute(
            "UPDATE membres SET statut = ?, updated_at = datetime('now') WHERE id = ?",
            (nouveau_statut, membre_id),
        )
        log_audit("STATUT_MEMBRE", "MEMBRE", membre["numero_membre"], f"{membre['statut']} -> {nouveau_statut} ({motif})")
        db.commit()
        flash(f"Statut du membre mis à jour : {nouveau_statut}.", "success")

    return redirect(url_for("membres.detail", membre_id=membre_id))


@bp.route("/<int:membre_id>/pieces", methods=["POST"])
@require_permission("membres.manage")
def ajouter_piece(membre_id):
    """Ajoute une pièce justificative à un dossier membre."""
    db = get_db()
    membre = _get_membre_or_404(db, membre_id)
    if membre is None:
        flash("Dossier introuvable.", "danger")
        return redirect(url_for("membres.liste"))

    type_piece = request.form.get("type_piece", "").strip()
    numero_piece = request.form.get("numero_piece", "").strip()
    date_emission = request.form.get("date_emission", "").strip()
    date_expiration = request.form.get("date_expiration", "").strip()

    if not type_piece or not numero_piece:
        flash("Type et numéro de pièce requis.", "danger")
        return redirect(url_for("membres.detail", membre_id=membre_id))

    existing = db.execute(
        "SELECT id FROM pieces_justificatives WHERE UPPER(TRIM(numero_piece)) = UPPER(TRIM(?))",
        (numero_piece,),
    ).fetchone()
    if existing:
        flash("Ce numéro de pièce existe déjà dans le système.", "danger")
        return redirect(url_for("membres.detail", membre_id=membre_id))

    db.execute(
        """
        INSERT INTO pieces_justificatives
            (membre_id, type_piece, numero_piece, date_emission, date_expiration, statut_verification)
        VALUES (?, ?, ?, ?, ?, 'EN_ATTENTE')
        """,
        (membre_id, type_piece, numero_piece, date_emission, date_expiration),
    )
    log_audit("AJOUT_PIECE", "MEMBRE", membre["numero_membre"], f"Pièce {type_piece} {numero_piece}")
    db.commit()
    flash("Pièce justificative ajoutée.", "success")
    return redirect(url_for("membres.detail", membre_id=membre_id))


@bp.route("/pieces/<int:piece_id>/verifier", methods=["POST"])
@require_permission("membres.manage")
def verifier_piece(piece_id):
    """Met à jour le statut de vérification d'une pièce (VERIFIEE / REJETEE)."""
    db = get_db()
    piece = db.execute(
        """
        SELECT p.*, m.agence_id, m.numero_membre
        FROM pieces_justificatives p
        JOIN membres m ON m.id = p.membre_id
        WHERE p.id = ?
        """,
        (piece_id,),
    ).fetchone()
    if piece is None or (not has_global_agency_access() and piece["agence_id"] != g.user["agence_id"]):
        flash("Pièce introuvable.", "danger")
        return redirect(url_for("membres.liste"))

    statut = request.form.get("statut_verification", "VERIFIEE")
    if statut not in ("VERIFIEE", "REJETEE", "EXPIREE"):
        statut = "VERIFIEE"

    db.execute(
        "UPDATE pieces_justificatives SET statut_verification = ?, verifie_par = ? WHERE id = ?",
        (statut, g.user["id"], piece_id),
    )
    log_audit("VERIFICATION_PIECE", "MEMBRE", piece["numero_membre"], f"Pièce {piece['numero_piece']} -> {statut}")
    db.commit()
    flash(f"Statut de la pièce mis à jour ({statut}).", "success")
    return redirect(url_for("membres.detail", membre_id=piece["membre_id"]))
