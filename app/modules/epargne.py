"""UD-03 : Épargne et comptes — produits autorisés, ouvertures, opérations, intérêts et relevés."""

from io import BytesIO
from flask import Blueprint, flash, g, redirect, render_template, request, send_file, url_for
from fpdf import FPDF
from app.db import get_db, get_param, next_sequence
from app.security import consume_op_token, has_global_agency_access, log_audit, require_permission

bp = Blueprint("epargne", __name__, url_prefix="/epargne")


def _arrondi(montant):
    unite = int(get_param("arrondi_unite", "1") or 1)
    if unite <= 1:
        return round(float(montant))
    return round(float(montant) / unite) * unite


def _get_compte_or_none(db, compte_id):
    row = db.execute(
        """
        SELECT c.*, m.numero_membre, m.nom AS membre_nom, m.prenoms AS membre_prenoms, m.statut AS membre_statut,
               p.code AS produit_code, p.nom AS produit_nom, p.solde_minimum, p.plafond_solde,
               p.taux_interet_annuel, p.periodicite_interets, p.frais_tenue, p.autorise, p.actif AS produit_actif,
               a.code AS agence_code, a.nom AS agence_nom
        FROM comptes_epargne c
        JOIN membres m ON m.id = c.membre_id
        JOIN produits_epargne p ON p.id = c.produit_id
        JOIN agences a ON a.id = c.agence_id
        WHERE c.id = ?
        """,
        (compte_id,),
    ).fetchone()
    if row is None:
        return None
    if not has_global_agency_access() and row["agence_id"] != g.user["agence_id"]:
        return None
    return row


def enregistrer_mouvement_epargne(db, compte_id, type_mouvement, sens, montant, motif, user_id, agence_id):
    """Fonction métier réutilisable (épargne/caisse/compta) qui met à jour le solde avec traçabilité."""
    compte = db.execute("SELECT * FROM comptes_epargne WHERE id = ?", (compte_id,)).fetchone()
    if compte is None:
        raise ValueError("Compte introuvable.")
    montant = _arrondi(montant)
    if montant <= 0:
        raise ValueError("Le montant doit être strictement positif.")

    solde_avant = float(compte["solde"])
    if sens == "CREDIT":
        solde_apres = solde_avant + montant
    else:
        solde_apres = solde_avant - montant

    ref = next_sequence(db, "MVT-EPG", width=6)
    db.execute(
        """
        INSERT INTO mouvements_epargne
            (reference, compte_id, type_mouvement, sens, montant, solde_avant, solde_apres, motif, utilisateur_id, agence_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (ref, compte_id, type_mouvement, sens, montant, solde_avant, solde_apres, motif, user_id, agence_id),
    )
    db.execute("UPDATE comptes_epargne SET solde = ? WHERE id = ?", (solde_apres, compte_id))
    return ref, solde_apres


@bp.route("/")
@require_permission("epargne.view")
def comptes():
    """Liste et recherche des comptes d'épargne."""
    db = get_db()
    q = request.args.get("q", "").strip()
    statut = request.args.get("statut", "").strip()

    sql = """
        SELECT c.*, m.numero_membre, m.nom AS membre_nom, m.prenoms AS membre_prenoms,
               p.code AS produit_code, p.nom AS produit_nom, a.code AS agence_code
        FROM comptes_epargne c
        JOIN membres m ON m.id = c.membre_id
        JOIN produits_epargne p ON p.id = c.produit_id
        JOIN agences a ON a.id = c.agence_id
        WHERE 1=1
    """
    params = []
    if not has_global_agency_access():
        sql += " AND c.agence_id = ?"
        params.append(g.user["agence_id"])
    if q:
        like = f"%{q}%"
        sql += " AND (c.numero_compte LIKE ? OR m.numero_membre LIKE ? OR m.nom LIKE ?)"
        params.extend([like, like, like])
    if statut:
        sql += " AND c.statut = ?"
        params.append(statut)
    sql += " ORDER BY c.id DESC"

    liste_comptes = db.execute(sql, params).fetchall()
    produits = db.execute("SELECT * FROM produits_epargne ORDER BY code").fetchall()
    return render_template(
        "epargne/comptes.html",
        comptes=liste_comptes,
        produits=produits,
        filtres={"q": q, "statut": statut},
    )


@bp.route("/produits", methods=["GET", "POST"])
@require_permission("epargne.config")
def produits():
    """Paramétrage des produits d'épargne autorisés (EX-08 & Section 4.2)."""
    db = get_db()
    if request.method == "POST":
        code = request.form.get("code", "").strip().upper()
        nom = request.form.get("nom", "").strip()
        description = request.form.get("description", "").strip()
        depot_min = float(request.form.get("depot_minimum") or 0)
        solde_min = float(request.form.get("solde_minimum") or 0)
        plafond = float(request.form.get("plafond_solde") or 0)
        frais_ouv = float(request.form.get("frais_ouverture") or 0)
        frais_tenue = float(request.form.get("frais_tenue") or 0)
        taux = float(request.form.get("taux_interet_annuel") or 0)
        periodicite = request.form.get("periodicite_interets", "ANNUELLE")
        autorise = 1 if request.form.get("autorise") == "1" else 0
        actif = 1 if request.form.get("actif") == "1" else 0

        if not code or not nom:
            flash("Le code et le nom du produit sont obligatoires.", "danger")
        else:
            db.execute(
                """
                INSERT INTO produits_epargne
                    (code, nom, description, depot_minimum, solde_minimum, plafond_solde,
                     frais_ouverture, frais_tenue, taux_interet_annuel, periodicite_interets, autorise, actif)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(code) DO UPDATE SET
                    nom = excluded.nom,
                    description = excluded.description,
                    depot_minimum = excluded.depot_minimum,
                    solde_minimum = excluded.solde_minimum,
                    plafond_solde = excluded.plafond_solde,
                    frais_ouverture = excluded.frais_ouverture,
                    frais_tenue = excluded.frais_tenue,
                    taux_interet_annuel = excluded.taux_interet_annuel,
                    periodicite_interets = excluded.periodicite_interets,
                    autorise = excluded.autorise,
                    actif = excluded.actif
                """,
                (code, nom, description, depot_min, solde_min, plafond, frais_ouv, frais_tenue, taux, periodicite, autorise, actif),
            )
            log_audit("PARAM_PRODUIT_EPARGNE", "PRODUIT_EPARGNE", code, f"{nom} (autorise={autorise}, actif={actif})")
            db.commit()
            flash(f"Produit d'épargne {code} enregistré.", "success")
            return redirect(url_for("epargne.produits"))

    liste_produits = db.execute("SELECT * FROM produits_epargne ORDER BY code").fetchall()
    return render_template("epargne/produits.html", produits=liste_produits)


@bp.route("/ouvrir", methods=["GET", "POST"])
@require_permission("epargne.open")
def ouvrir():
    """Ouverture d'un compte rattaché à un membre actif sur un produit autorisé."""
    db = get_db()
    sql_m = "SELECT id, numero_membre, nom, prenoms, agence_id FROM membres WHERE statut = 'ACTIF'"
    params_m = []
    if not has_global_agency_access():
        sql_m += " AND agence_id = ?"
        params_m.append(g.user["agence_id"])
    membres = db.execute(sql_m + " ORDER BY nom", params_m).fetchall()

    produits_autorises = db.execute(
        "SELECT * FROM produits_epargne WHERE autorise = 1 AND actif = 1 ORDER BY code"
    ).fetchall()

    if request.method == "POST":
        membre_id = int(request.form.get("membre_id") or 0)
        produit_id = int(request.form.get("produit_id") or 0)
        depot_initial = _arrondi(request.form.get("depot_initial") or 0)

        membre = db.execute("SELECT * FROM membres WHERE id = ?", (membre_id,)).fetchone()
        produit = db.execute("SELECT * FROM produits_epargne WHERE id = ?", (produit_id,)).fetchone()

        if membre is None or membre["statut"] != "ACTIF":
            flash("Le membre sélectionné doit être actif.", "danger")
            return render_template("epargne/ouvrir.html", membres=membres, produits=produits_autorises)
        if not has_global_agency_access() and membre["agence_id"] != g.user["agence_id"]:
            flash("Membre hors de votre agence.", "danger")
            return render_template("epargne/ouvrir.html", membres=membres, produits=produits_autorises)
        if produit is None or not produit["autorise"] or not produit["actif"]:
            flash("Ce produit d'épargne n'est pas autorisé ou est inactif.", "danger")
            return render_template("epargne/ouvrir.html", membres=membres, produits=produits_autorises)
        if depot_initial < float(produit["depot_minimum"]):
            flash(f"Le dépôt initial doit être au moins égal à {int(produit['depot_minimum'])} FCFA.", "danger")
            return render_template("epargne/ouvrir.html", membres=membres, produits=produits_autorises)
        if float(produit["plafond_solde"]) > 0 and depot_initial > float(produit["plafond_solde"]):
            flash("Le dépôt initial dépasse le plafond autorisé pour ce produit.", "danger")
            return render_template("epargne/ouvrir.html", membres=membres, produits=produits_autorises)

        agence = db.execute("SELECT code FROM agences WHERE id = ?", (membre["agence_id"],)).fetchone()
        numero_compte = next_sequence(db, f"CPT-{agence['code']}", width=5)

        cur = db.execute(
            """
            INSERT INTO comptes_epargne (numero_compte, membre_id, produit_id, agence_id, solde, statut, cree_par)
            VALUES (?, ?, ?, ?, 0, 'ACTIF', ?)
            """,
            (numero_compte, membre_id, produit_id, membre["agence_id"], g.user["id"]),
        )
        compte_id = cur.lastrowid

        if depot_initial > 0:
            enregistrer_mouvement_epargne(
                db, compte_id, "DEPOT", "CREDIT", depot_initial, "Dépôt d'ouverture de compte",
                g.user["id"], membre["agence_id"]
            )
        if float(produit["frais_ouverture"]) > 0:
            # Frais prélevés uniquement si le solde reste >= solde_minimum
            solde_actuel = db.execute("SELECT solde FROM comptes_epargne WHERE id = ?", (compte_id,)).fetchone()["solde"]
            if solde_actuel - float(produit["frais_ouverture"]) >= float(produit["solde_minimum"]):
                enregistrer_mouvement_epargne(
                    db, compte_id, "FRAIS", "DEBIT", float(produit["frais_ouverture"]),
                    "Frais d'ouverture (tarification produit)", g.user["id"], membre["agence_id"]
                )

        log_audit("OUVERTURE_COMPTE", "COMPTE_EPARGNE", numero_compte, f"Membre {membre['numero_membre']}, Produit {produit['code']}")
        db.commit()
        flash(f"Compte {numero_compte} ouvert avec succès.", "success")
        return redirect(url_for("epargne.detail_compte", compte_id=compte_id))

    return render_template("epargne/ouvrir.html", membres=membres, produits=produits_autorises)


@bp.route("/comptes/<int:compte_id>")
@require_permission("epargne.view")
def detail_compte(compte_id):
    """Détail d'un compte d'épargne, opérations et relevé."""
    db = get_db()
    compte = _get_compte_or_none(db, compte_id)
    if compte is None:
        flash("Compte introuvable ou hors périmètre.", "danger")
        return redirect(url_for("epargne.comptes"))

    mouvements = db.execute(
        """
        SELECT mv.*, u.username
        FROM mouvements_epargne mv
        LEFT JOIN utilisateurs u ON u.id = mv.utilisateur_id
        WHERE mv.compte_id = ?
        ORDER BY mv.id DESC
        """,
        (compte_id,),
    ).fetchall()

    autres_comptes = db.execute(
        """
        SELECT c.id, c.numero_compte, m.nom, m.prenoms
        FROM comptes_epargne c
        JOIN membres m ON m.id = c.membre_id
        WHERE c.statut = 'ACTIF' AND c.id != ?
        ORDER BY c.numero_compte
        """,
        (compte_id,),
    ).fetchall()

    return render_template(
        "epargne/detail_compte.html",
        compte=compte,
        mouvements=mouvements,
        autres_comptes=autres_comptes,
    )


@bp.route("/comptes/<int:compte_id>/operation", methods=["POST"])
@require_permission("epargne.operate")
def operation(compte_id):
    """Enregistre dépôt, retrait ou virement interne avec contrôles de limites."""
    db = get_db()
    compte = _get_compte_or_none(db, compte_id)
    if compte is None:
        flash("Compte introuvable.", "danger")
        return redirect(url_for("epargne.comptes"))

    if not consume_op_token(request.form.get("op_token")):
        flash("Opération déjà soumise ou jeton expiré (protection anti-rejeu).", "warning")
        return redirect(url_for("epargne.detail_compte", compte_id=compte_id))

    if compte["statut"] != "ACTIF" or compte["membre_statut"] != "ACTIF":
        flash("Opération refusée : le compte ou le membre n'est pas actif.", "danger")
        return redirect(url_for("epargne.detail_compte", compte_id=compte_id))
    if not compte["autorise"] or not compte["produit_actif"]:
        flash("Opération refusée : produit non autorisé ou désactivé.", "danger")
        return redirect(url_for("epargne.detail_compte", compte_id=compte_id))

    type_op = request.form.get("type_op", "")
    montant = _arrondi(request.form.get("montant") or 0)
    motif = request.form.get("motif", "").strip() or type_op

    if montant <= 0:
        flash("Le montant doit être supérieur à zéro.", "danger")
        return redirect(url_for("epargne.detail_compte", compte_id=compte_id))

    solde_actuel = float(compte["solde"])
    solde_min = float(compte["solde_minimum"])
    plafond = float(compte["plafond_solde"])

    if type_op == "DEPOT":
        if plafond > 0 and solde_actuel + montant > plafond:
            flash(f"Plafond du compte dépassé (max {int(plafond)} FCFA).", "danger")
            return redirect(url_for("epargne.detail_compte", compte_id=compte_id))
        ref, _ = enregistrer_mouvement_epargne(
            db, compte_id, "DEPOT", "CREDIT", montant, motif, g.user["id"], compte["agence_id"]
        )
        log_audit("DEPOT_EPARGNE", "COMPTE_EPARGNE", compte["numero_compte"], f"{ref} : +{montant} FCFA")
        db.commit()
        flash(f"Dépôt enregistré (Réf. {ref}).", "success")

    elif type_op == "RETRAIT":
        if solde_actuel - montant < solde_min:
            flash(
                f"Solde insuffisant : le solde minimum réglementaire est de {int(solde_min)} FCFA.",
                "danger",
            )
            return redirect(url_for("epargne.detail_compte", compte_id=compte_id))
        ref, _ = enregistrer_mouvement_epargne(
            db, compte_id, "RETRAIT", "DEBIT", montant, motif, g.user["id"], compte["agence_id"]
        )
        log_audit("RETRAIT_EPARGNE", "COMPTE_EPARGNE", compte["numero_compte"], f"{ref} : -{montant} FCFA")
        db.commit()
        flash(f"Retrait enregistré (Réf. {ref}).", "success")

    elif type_op == "VIREMENT":
        dest_id = int(request.form.get("compte_dest_id") or 0)
        dest = db.execute(
            """
            SELECT c.*, p.plafond_solde, p.autorise, p.actif AS produit_actif
            FROM comptes_epargne c
            JOIN produits_epargne p ON p.id = c.produit_id
            WHERE c.id = ? AND c.statut = 'ACTIF'
            """,
            (dest_id,),
        ).fetchone()
        if dest is None or dest["id"] == compte_id:
            flash("Compte destinataire invalide.", "danger")
            return redirect(url_for("epargne.detail_compte", compte_id=compte_id))
        if solde_actuel - montant < solde_min:
            flash("Solde insuffisant sur le compte émetteur.", "danger")
            return redirect(url_for("epargne.detail_compte", compte_id=compte_id))
        if float(dest["plafond_solde"]) > 0 and float(dest["solde"]) + montant > float(dest["plafond_solde"]):
            flash("Le virement ferait dépasser le plafond du compte destinataire.", "danger")
            return redirect(url_for("epargne.detail_compte", compte_id=compte_id))

        ref_d, _ = enregistrer_mouvement_epargne(
            db, compte_id, "VIREMENT_DEBIT", "DEBIT", montant,
            f"Virement vers {dest['numero_compte']} : {motif}", g.user["id"], compte["agence_id"]
        )
        ref_c, _ = enregistrer_mouvement_epargne(
            db, dest_id, "VIREMENT_CREDIT", "CREDIT", montant,
            f"Virement reçu de {compte['numero_compte']} : {motif}", g.user["id"], dest["agence_id"]
        )
        log_audit(
            "VIREMENT_INTERNE", "COMPTE_EPARGNE", compte["numero_compte"],
            f"{montant} FCFA vers {dest['numero_compte']} ({ref_d} / {ref_c})"
        )
        db.commit()
        flash(f"Virement interne effectué ({ref_d}).", "success")

    else:
        flash("Type d'opération non reconnu.", "danger")

    return redirect(url_for("epargne.detail_compte", compte_id=compte_id))


@bp.route("/comptes/<int:compte_id>/interets", methods=["POST"])
@require_permission("epargne.open")
def calculer_interets(compte_id):
    """Calcule et crédite les intérêts selon le taux annuel et la périodicité du produit."""
    db = get_db()
    compte = _get_compte_or_none(db, compte_id)
    if compte is None or compte["statut"] != "ACTIF":
        flash("Compte introuvable ou inactif.", "danger")
        return redirect(url_for("epargne.comptes"))

    taux = float(compte["taux_interet_annuel"])
    if taux <= 0 or float(compte["solde"]) <= 0:
        flash("Aucun intérêt à calculer pour ce compte.", "warning")
        return redirect(url_for("epargne.detail_compte", compte_id=compte_id))

    diviseur = {"MENSUELLE": 12, "TRIMESTRIELLE": 4, "ANNUELLE": 1}.get(compte["periodicite_interets"], 1)
    interet = _arrondi(float(compte["solde"]) * (taux / 100.0) / diviseur)
    if interet <= 0:
        flash("Montant d'intérêt arrondi à 0 FCFA.", "info")
        return redirect(url_for("epargne.detail_compte", compte_id=compte_id))

    ref, _ = enregistrer_mouvement_epargne(
        db, compte_id, "INTERETS", "CREDIT", interet,
        f"Intérêts ({compte['periodicite_interets']} à {taux}%/an)",
        g.user["id"], compte["agence_id"]
    )
    log_audit("CALCUL_INTERETS", "COMPTE_EPARGNE", compte["numero_compte"], f"{ref} : +{interet} FCFA")
    db.commit()
    flash(f"Intérêts crédités : {int(interet)} FCFA ({ref}).", "success")
    return redirect(url_for("epargne.detail_compte", compte_id=compte_id))


@bp.route("/comptes/<int:compte_id>/cloturer", methods=["POST"])
@require_permission("epargne.close")
def cloturer_compte(compte_id):
    """Clôture un compte d'épargne en soldant le montant restant."""
    db = get_db()
    compte = _get_compte_or_none(db, compte_id)
    if compte is None or compte["statut"] == "CLOTURE":
        flash("Compte introuvable ou déjà clôturé.", "danger")
        return redirect(url_for("epargne.comptes"))

    motif = request.form.get("motif", "").strip() or "Clôture demandée"
    solde = float(compte["solde"])
    if solde > 0:
        enregistrer_mouvement_epargne(
            db, compte_id, "CLOTURE", "DEBIT", solde,
            f"Solde de clôture remis au client ({motif})",
            g.user["id"], compte["agence_id"]
        )
    db.execute(
        "UPDATE comptes_epargne SET statut = 'CLOTURE', date_cloture = date('now') WHERE id = ?",
        (compte_id,),
    )
    log_audit("CLOTURE_COMPTE", "COMPTE_EPARGNE", compte["numero_compte"], motif)
    db.commit()
    flash(f"Compte {compte['numero_compte']} clôturé.", "success")
    return redirect(url_for("epargne.detail_compte", compte_id=compte_id))


@bp.route("/comptes/<int:compte_id>/releve.pdf")
@require_permission("epargne.view")
def releve_pdf(compte_id):
    """Génère un relevé de compte officiel au format PDF (EX-05)."""
    db = get_db()
    compte = _get_compte_or_none(db, compte_id)
    if compte is None:
        flash("Compte introuvable.", "danger")
        return redirect(url_for("epargne.comptes"))

    mouvements = db.execute(
        "SELECT * FROM mouvements_epargne WHERE compte_id = ? ORDER BY id DESC LIMIT 50",
        (compte_id,),
    ).fetchall()

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 10, "COPEC-UCAO - RELEVE DE COMPTE D'EPARGNE", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, f"Compte : {compte['numero_compte']} | Produit : {compte['produit_nom']}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, f"Titulaire : {compte['nom'] if 'nom' in compte.keys() else compte['membre_nom']} {compte['membre_prenoms']} ({compte['numero_membre']})", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, f"Agence : {compte['agence_code']} - {compte['agence_nom']} | Solde actuel : {int(compte['solde'])} FCFA", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(35, 7, "Date", border=1)
    pdf.cell(32, 7, "Reference", border=1)
    pdf.cell(35, 7, "Operation", border=1)
    pdf.cell(28, 7, "Montant", border=1, align="R")
    pdf.cell(28, 7, "Solde apres", border=1, align="R")
    pdf.cell(32, 7, "Motif", border=1, new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("Helvetica", "", 8)
    for mv in mouvements:
        signe = "+" if mv["sens"] == "CREDIT" else "-"
        pdf.cell(35, 6, str(mv["horodatage"])[:16], border=1)
        pdf.cell(32, 6, mv["reference"], border=1)
        pdf.cell(35, 6, mv["type_mouvement"], border=1)
        pdf.cell(28, 6, f"{signe}{int(mv['montant'])}", border=1, align="R")
        pdf.cell(28, 6, f"{int(mv['solde_apres'])}", border=1, align="R")
        pdf.cell(32, 6, (mv["motif"] or "")[:20], border=1, new_x="LMARGIN", new_y="NEXT")

    log_audit("EXPORT_RELEVE_PDF", "COMPTE_EPARGNE", compte["numero_compte"], "Téléchargement relevé PDF")
    db.commit()

    buf = BytesIO(pdf.output())
    buf.seek(0)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"releve_{compte['numero_compte']}.pdf")
