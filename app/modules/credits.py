"""UD-04 : Gestion des crédits — workflow humain, échéancier, remboursements et PAR."""

from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from flask import Blueprint, flash, g, redirect, render_template, request, send_file, url_for
from fpdf import FPDF
from app.db import get_db, get_param, next_sequence
from app.security import consume_op_token, has_global_agency_access, has_permission, log_audit, require_permission

bp = Blueprint("credits", __name__, url_prefix="/credits")


def _arrondi(montant):
    unite = int(get_param("arrondi_unite", "1") or 1)
    if unite <= 1:
        return round(float(montant))
    return round(float(montant) / unite) * unite


def _ajouter_periode(date_depart, periodicite, rang):
    """Calcule la date d'échéance de rang 1..N selon la périodicité."""
    if periodicite == "HEBDOMADAIRE":
        return date_depart + timedelta(days=7 * rang)
    jours = 90 * rang if periodicite == "TRIMESTRIELLE" else 30 * rang
    return date_depart + timedelta(days=jours)


def generer_echeancier_lignes(montant, duree, taux_annuel, periodicite, methode, frais_taux, date_depart=None):
    """Calcule un échéancier lisible (capital, intérêts, frais, solde restant dû)."""
    if date_depart is None:
        date_depart = date.today()
    duree = int(duree)
    montant = float(montant)
    periodes_par_an = {"HEBDOMADAIRE": 52, "MENSUELLE": 12, "TRIMESTRIELLE": 4}.get(periodicite, 12)
    taux_periode = (float(taux_annuel) / 100.0) / periodes_par_an

    capital_base = _arrondi(montant / duree)
    frais_total = _arrondi(montant * (float(frais_taux) / 100.0))
    restant = montant
    lignes = []

    for i in range(1, duree + 1):
        cap = capital_base if i < duree else _arrondi(restant)
        if methode == "DEGRESSIF":
            interet = _arrondi(restant * taux_periode)
        else:
            interet = _arrondi(montant * taux_periode)
        frais = frais_total if i == 1 else 0
        restant = max(0, _arrondi(restant - cap))
        dt = _ajouter_periode(date_depart, periodicite, i).isoformat()
        lignes.append(
            {
                "numero_echeance": i,
                "date_echeance": dt,
                "capital_du": cap,
                "interet_du": interet,
                "frais_du": frais,
                "total_du": cap + interet + frais,
                "solde_capital_apres": restant,
            }
        )
    return lignes


def _get_credit_or_none(db, credit_id):
    row = db.execute(
        """
        SELECT c.*, m.numero_membre, m.nom AS membre_nom, m.prenoms AS membre_prenoms,
               p.code AS produit_code, p.nom AS produit_nom, p.taux_interet_annuel,
               p.periodicite, p.methode_calcul, p.frais_dossier_taux, p.taux_penalite,
               a.code AS agence_code, a.nom AS agence_nom,
               u_cre.username AS cree_par_nom, u_dec.username AS decide_par_nom
        FROM credits c
        JOIN membres m ON m.id = c.membre_id
        JOIN produits_credit p ON p.id = c.produit_id
        JOIN agences a ON a.id = c.agence_id
        LEFT JOIN utilisateurs u_cre ON u_cre.id = c.cree_par
        LEFT JOIN utilisateurs u_dec ON u_dec.id = c.decide_par
        WHERE c.id = ?
        """,
        (credit_id,),
    ).fetchone()
    if row is None:
        return None
    if not has_global_agency_access() and row["agence_id"] != g.user["agence_id"]:
        return None
    return row


@bp.route("/")
@require_permission("credits.view")
def liste():
    """Liste des dossiers de crédit et filtres par statut/agence."""
    db = get_db()
    statut = request.args.get("statut", "").strip()
    q = request.args.get("q", "").strip()

    sql = """
        SELECT c.*, m.numero_membre, m.nom AS membre_nom, m.prenoms AS membre_prenoms,
               p.code AS produit_code, p.nom AS produit_nom, a.code AS agence_code
        FROM credits c
        JOIN membres m ON m.id = c.membre_id
        JOIN produits_credit p ON p.id = c.produit_id
        JOIN agences a ON a.id = c.agence_id
        WHERE 1=1
    """
    params = []
    if not has_global_agency_access():
        sql += " AND c.agence_id = ?"
        params.append(g.user["agence_id"])
    if statut:
        sql += " AND c.statut = ?"
        params.append(statut)
    if q:
        like = f"%{q}%"
        sql += " AND (c.numero_credit LIKE ? OR m.numero_membre LIKE ? OR m.nom LIKE ?)"
        params.extend([like, like, like])
    sql += " ORDER BY c.id DESC"

    dossiers = db.execute(sql, params).fetchall()
    return render_template("credits/liste.html", credits=dossiers, filtres={"statut": statut, "q": q})


@bp.route("/produits", methods=["GET", "POST"])
@require_permission("credits.config")
def produits():
    """Paramétrage des produits de crédit autorisés (EX-08)."""
    db = get_db()
    if request.method == "POST":
        code = request.form.get("code", "").strip().upper()
        nom = request.form.get("nom", "").strip()
        montant_min = float(request.form.get("montant_min") or 0)
        montant_max = float(request.form.get("montant_max") or 0)
        duree_min = int(request.form.get("duree_min") or 1)
        duree_max = int(request.form.get("duree_max") or 12)
        taux = float(request.form.get("taux_interet_annuel") or 0)
        periodicite = request.form.get("periodicite", "MENSUELLE")
        methode = request.form.get("methode_calcul", "LINEAIRE")
        frais = float(request.form.get("frais_dossier_taux") or 0)
        penalite = float(request.form.get("taux_penalite") or 0)
        autorise = 1 if request.form.get("autorise") == "1" else 0
        actif = 1 if request.form.get("actif") == "1" else 0

        if not code or not nom:
            flash("Code et nom obligatoires.", "danger")
        else:
            db.execute(
                """
                INSERT INTO produits_credit
                    (code, nom, montant_min, montant_max, duree_min, duree_max, taux_interet_annuel,
                     periodicite, methode_calcul, frais_dossier_taux, taux_penalite, autorise, actif)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(code) DO UPDATE SET
                    nom = excluded.nom,
                    montant_min = excluded.montant_min,
                    montant_max = excluded.montant_max,
                    duree_min = excluded.duree_min,
                    duree_max = excluded.duree_max,
                    taux_interet_annuel = excluded.taux_interet_annuel,
                    periodicite = excluded.periodicite,
                    methode_calcul = excluded.methode_calcul,
                    frais_dossier_taux = excluded.frais_dossier_taux,
                    taux_penalite = excluded.taux_penalite,
                    autorise = excluded.autorise,
                    actif = excluded.actif
                """,
                (code, nom, montant_min, montant_max, duree_min, duree_max, taux, periodicite, methode, frais, penalite, autorise, actif),
            )
            log_audit("PARAM_PRODUIT_CREDIT", "PRODUIT_CREDIT", code, f"{nom} ({methode}, {taux}%)")
            db.commit()
            flash(f"Produit de crédit {code} enregistré.", "success")
            return redirect(url_for("credits.produits"))

    liste_produits = db.execute("SELECT * FROM produits_credit ORDER BY code").fetchall()
    return render_template("credits/produits.html", produits=liste_produits)


@bp.route("/demander", methods=["GET", "POST"])
@require_permission("credits.create")
def demander():
    """Enregistrement d'une nouvelle demande de crédit (étape Réception)."""
    db = get_db()
    sql_m = "SELECT id, numero_membre, nom, prenoms, agence_id FROM membres WHERE statut = 'ACTIF'"
    params_m = []
    if not has_global_agency_access():
        sql_m += " AND agence_id = ?"
        params_m.append(g.user["agence_id"])
    membres = db.execute(sql_m + " ORDER BY nom", params_m).fetchall()
    produits_actifs = db.execute(
        "SELECT * FROM produits_credit WHERE autorise = 1 AND actif = 1 ORDER BY code"
    ).fetchall()

    if request.method == "POST":
        membre_id = int(request.form.get("membre_id") or 0)
        produit_id = int(request.form.get("produit_id") or 0)
        montant = _arrondi(request.form.get("montant_demande") or 0)
        duree = int(request.form.get("duree") or 0)
        objet = request.form.get("objet", "").strip()
        revenus = float(request.form.get("revenus_mensuels") or 0)
        charges = float(request.form.get("charges_mensuelles") or 0)
        garanties = request.form.get("garanties_description", "").strip()
        caution = request.form.get("caution_nom", "").strip()

        membre = db.execute("SELECT * FROM membres WHERE id = ?", (membre_id,)).fetchone()
        produit = db.execute("SELECT * FROM produits_credit WHERE id = ?", (produit_id,)).fetchone()

        if membre is None or membre["statut"] != "ACTIF":
            flash("Membre introuvable ou non actif.", "danger")
            return render_template("credits/demander.html", membres=membres, produits=produits_actifs)
        if produit is None or not produit["autorise"] or not produit["actif"]:
            flash("Produit de crédit non autorisé ou inactif.", "danger")
            return render_template("credits/demander.html", membres=membres, produits=produits_actifs)
        if montant < float(produit["montant_min"]) or montant > float(produit["montant_max"]):
            flash("Montant hors des limites du produit.", "danger")
            return render_template("credits/demander.html", membres=membres, produits=produits_actifs)
        if duree < int(produit["duree_min"]) or duree > int(produit["duree_max"]):
            flash("Durée hors des limites du produit.", "danger")
            return render_template("credits/demander.html", membres=membres, produits=produits_actifs)
        if not objet:
            flash("L'objet du crédit est obligatoire.", "danger")
            return render_template("credits/demander.html", membres=membres, produits=produits_actifs)

        annee = datetime.now(timezone.utc).year
        numero_credit = next_sequence(db, f"CRD-{annee}", width=5)

        cur = db.execute(
            """
            INSERT INTO credits (
                numero_credit, membre_id, produit_id, agence_id, montant_demande, duree,
                objet, revenus_mensuels, charges_mensuelles, garanties_description, caution_nom,
                statut, cree_par
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'RECEPTION', ?)
            """,
            (
                numero_credit, membre_id, produit_id, membre["agence_id"], montant, duree,
                objet, revenus, charges, garanties, caution, g.user["id"],
            ),
        )
        credit_id = cur.lastrowid
        log_audit("DEMANDE_CREDIT", "CREDIT", numero_credit, f"{montant} FCFA sur {duree} échéances")
        db.commit()
        flash(f"Demande de crédit {numero_credit} enregistrée (en attente d'instruction et validation humaine).", "success")
        return redirect(url_for("credits.detail", credit_id=credit_id))

    return render_template("credits/demander.html", membres=membres, produits=produits_actifs)


@bp.route("/<int:credit_id>")
@require_permission("credits.view")
def detail(credit_id):
    """Affiche le dossier crédit, son échéancier, les remboursements et le recouvrement."""
    db = get_db()
    credit = _get_credit_or_none(db, credit_id)
    if credit is None:
        flash("Dossier de crédit introuvable ou hors périmètre.", "danger")
        return redirect(url_for("credits.liste"))

    echeances = db.execute(
        "SELECT * FROM echeances_credit WHERE credit_id = ? ORDER BY numero_echeance",
        (credit_id,),
    ).fetchall()
    remboursements = db.execute(
        """
        SELECT r.*, u.username
        FROM remboursements_credit r
        LEFT JOIN utilisateurs u ON u.id = r.utilisateur_id
        WHERE r.credit_id = ?
        ORDER BY r.id DESC
        """,
        (credit_id,),
    ).fetchall()
    actions_rec = db.execute(
        """
        SELECT ra.*, u.username
        FROM recouvrement_actions ra
        LEFT JOIN utilisateurs u ON u.id = ra.utilisateur_id
        WHERE ra.credit_id = ?
        ORDER BY ra.id DESC
        """,
        (credit_id,),
    ).fetchall()

    # Prévisualisation indicative avant décaissement
    apercu = []
    if not echeances:
        montant_ref = credit["montant_approuve"] if credit["montant_approuve"] > 0 else credit["montant_demande"]
        apercu = generer_echeancier_lignes(
            montant_ref, credit["duree"], credit["taux_interet_annuel"],
            credit["periodicite"], credit["methode_calcul"], credit["frais_dossier_taux"]
        )

    seuil_agence = float(get_param("seuil_credit_agence", "1000000") or 1000000)
    return render_template(
        "credits/detail.html",
        credit=credit,
        echeances=echeances,
        apercu=apercu,
        remboursements=remboursements,
        actions_rec=actions_rec,
        seuil_agence=seuil_agence,
    )


@bp.route("/<int:credit_id>/instruire", methods=["POST"])
@require_permission("credits.instruct")
def instruire(credit_id):
    """Passage en instruction / analyse avec avis motivé de l'agent."""
    db = get_db()
    credit = _get_credit_or_none(db, credit_id)
    if credit is None or credit["statut"] not in ("RECEPTION", "INSTRUCTION"):
        flash("Dossier non éligible à l'instruction.", "danger")
        return redirect(url_for("credits.liste"))

    avis = request.form.get("avis_agent", "").strip()
    nouveau_statut = request.form.get("etape", "ANALYSE")
    if nouveau_statut not in ("INSTRUCTION", "ANALYSE"):
        nouveau_statut = "ANALYSE"
    if not avis:
        flash("L'avis d'instruction est obligatoire.", "danger")
        return redirect(url_for("credits.detail", credit_id=credit_id))

    db.execute(
        "UPDATE credits SET statut = ?, avis_agent = ?, instruit_par = ? WHERE id = ?",
        (nouveau_statut, avis, g.user["id"], credit_id),
    )
    log_audit("INSTRUCTION_CREDIT", "CREDIT", credit["numero_credit"], f"Étape -> {nouveau_statut}")
    db.commit()
    flash(f"Dossier passé à l'étape {nouveau_statut}.", "success")
    return redirect(url_for("credits.detail", credit_id=credit_id))


@bp.route("/<int:credit_id>/decider", methods=["POST"])
@require_permission("credits.decide")
def decider(credit_id):
    """Décision humaine du comité / responsable (séparation des tâches et seuils appliqués)."""
    db = get_db()
    credit = _get_credit_or_none(db, credit_id)
    if credit is None or credit["statut"] not in ("ANALYSE", "INSTRUCTION"):
        flash("Le dossier doit être instruit/analysé avant décision.", "danger")
        return redirect(url_for("credits.detail", credit_id=credit_id))

    # Règle stricte : pas d'auto-approbation !
    if g.user["id"] in (credit["cree_par"], credit["instruit_par"]):
        log_audit("SOD_BLOQUE_CREDIT", "CREDIT", credit["numero_credit"], "Tentative d'auto-approbation bloquée")
        db.commit()
        flash("Séparation des tâches : vous ne pouvez pas approuver un dossier que vous avez créé ou instruit.", "danger")
        return redirect(url_for("credits.detail", credit_id=credit_id))

    decision = request.form.get("decision", "")
    montant_approuve = _arrondi(request.form.get("montant_approuve") or credit["montant_demande"])
    avis_comite = request.form.get("avis_comite", "").strip()

    seuil_agence = float(get_param("seuil_credit_agence", "1000000") or 1000000)
    if decision == "APPROUVE" and montant_approuve > seuil_agence and g.user["role_code"] != "DIRECTION":
        flash(
            f"Montant supérieur au seuil agence ({int(seuil_agence)} FCFA) : validation de la Direction générale requise.",
            "danger",
        )
        return redirect(url_for("credits.detail", credit_id=credit_id))

    if decision not in ("APPROUVE", "REJETE"):
        flash("Décision invalide.", "danger")
        return redirect(url_for("credits.detail", credit_id=credit_id))

    db.execute(
        """
        UPDATE credits
        SET statut = ?, montant_approuve = ?, avis_comite = ?, decide_par = ?, date_decision = date('now')
        WHERE id = ?
        """,
        (decision, montant_approuve if decision == "APPROUVE" else 0, avis_comite, g.user["id"], credit_id),
    )
    log_audit("DECISION_CREDIT", "CREDIT", credit["numero_credit"], f"{decision} ({montant_approuve} FCFA)")
    db.commit()
    flash(f"Décision enregistrée : {decision}.", "success")
    return redirect(url_for("credits.detail", credit_id=credit_id))


@bp.route("/<int:credit_id>/decaisser", methods=["POST"])
@require_permission("credits.disburse")
def decaisser(credit_id):
    """Décaissement d'un crédit approuvé et génération définitive de l'échéancier."""
    db = get_db()
    credit = _get_credit_or_none(db, credit_id)
    if credit is None or credit["statut"] != "APPROUVE":
        flash("Seul un crédit approuvé peut être décaissé.", "danger")
        return redirect(url_for("credits.detail", credit_id=credit_id))

    if not consume_op_token(request.form.get("op_token")):
        flash("Opération déjà exécutée ou jeton expiré.", "warning")
        return redirect(url_for("credits.detail", credit_id=credit_id))

    montant = float(credit["montant_approuve"])
    lignes = generer_echeancier_lignes(
        montant, credit["duree"], credit["taux_interet_annuel"],
        credit["periodicite"], credit["methode_calcul"], credit["frais_dossier_taux"]
    )
    for lg in lignes:
        db.execute(
            """
            INSERT INTO echeances_credit
                (credit_id, numero_echeance, date_echeance, capital_du, interet_du, frais_du, total_du, solde_capital_apres)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                credit_id, lg["numero_echeance"], lg["date_echeance"],
                lg["capital_du"], lg["interet_du"], lg["frais_du"], lg["total_du"], lg["solde_capital_apres"],
            ),
        )

    db.execute(
        """
        UPDATE credits
        SET statut = 'EN_COURS', solde_capital_restant = ?, decaisse_par = ?, date_decaissement = date('now')
        WHERE id = ?
        """,
        (montant, g.user["id"], credit_id),
    )
    log_audit("DECAISSEMENT_CREDIT", "CREDIT", credit["numero_credit"], f"Décaissement {int(montant)} FCFA")
    db.commit()
    flash(f"Crédit {credit['numero_credit']} décaissé et échéancier généré.", "success")
    return redirect(url_for("credits.detail", credit_id=credit_id))


@bp.route("/<int:credit_id>/rembourser", methods=["POST"])
@require_permission("credits.repay")
def rembourser(credit_id):
    """Enregistre un remboursement normal, partiel, anticipé ou total."""
    db = get_db()
    credit = _get_credit_or_none(db, credit_id)
    if credit is None or credit["statut"] not in ("EN_COURS", "EN_RETARD", "REECHELONNE"):
        flash("Ce crédit n'est pas en cours de remboursement.", "danger")
        return redirect(url_for("credits.detail", credit_id=credit_id))

    if not consume_op_token(request.form.get("op_token")):
        flash("Remboursement déjà soumis ou jeton expiré.", "warning")
        return redirect(url_for("credits.detail", credit_id=credit_id))

    montant = _arrondi(request.form.get("montant") or 0)
    type_remb = request.form.get("type_remboursement", "NORMAL")
    motif = request.form.get("motif", "").strip()
    if montant <= 0:
        flash("Montant de remboursement invalide.", "danger")
        return redirect(url_for("credits.detail", credit_id=credit_id))

    echeances = db.execute(
        "SELECT * FROM echeances_credit WHERE credit_id = ? AND statut != 'PAYEE' ORDER BY numero_echeance",
        (credit_id,),
    ).fetchall()

    reste_a_affecter = float(montant)
    total_cap = 0.0
    total_int = 0.0
    total_frais = 0.0

    for ech in echeances:
        if reste_a_affecter <= 0:
            break
        frais_rest = float(ech["frais_du"]) - float(ech["frais_paye"])
        int_rest = float(ech["interet_du"]) - float(ech["interet_paye"])
        cap_rest = float(ech["capital_du"]) - float(ech["capital_paye"])

        p_frais = min(reste_a_affecter, max(0.0, frais_rest))
        reste_a_affecter -= p_frais
        p_int = min(reste_a_affecter, max(0.0, int_rest))
        reste_a_affecter -= p_int
        p_cap = min(reste_a_affecter, max(0.0, cap_rest))
        reste_a_affecter -= p_cap

        total_frais += p_frais
        total_int += p_int
        total_cap += p_cap

        new_frais = float(ech["frais_paye"]) + p_frais
        new_int = float(ech["interet_paye"]) + p_int
        new_cap = float(ech["capital_paye"]) + p_cap

        solde_ech = (float(ech["frais_du"]) - new_frais) + (float(ech["interet_du"]) - new_int) + (float(ech["capital_du"]) - new_cap)
        new_statut = "PAYEE" if solde_ech <= 0.01 else "PARTIELLE"
        db.execute(
            """
            UPDATE echeances_credit
            SET frais_paye = ?, interet_paye = ?, capital_paye = ?, statut = ?
            WHERE id = ?
            """,
            (new_frais, new_int, new_cap, new_statut, ech["id"]),
        )

    nouveau_capital_restant = max(0.0, float(credit["solde_capital_restant"]) - total_cap)
    ref = next_sequence(db, "RMB-CRD", width=6)
    db.execute(
        """
        INSERT INTO remboursements_credit
            (reference, credit_id, type_remboursement, montant_total, part_capital, part_interet, part_frais, motif, utilisateur_id, agence_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (ref, credit_id, type_remb, montant, total_cap, total_int, total_frais, motif, g.user["id"], credit["agence_id"]),
    )

    ech_non_payees = db.execute(
        "SELECT COUNT(*) FROM echeances_credit WHERE credit_id = ? AND statut != 'PAYEE'", (credit_id,)
    ).fetchone()[0]
    statut_credit = "REMBOURSE" if (nouveau_capital_restant <= 0.01 and ech_non_payees == 0) else "EN_COURS"

    db.execute(
        "UPDATE credits SET solde_capital_restant = ?, statut = ? WHERE id = ?",
        (nouveau_capital_restant, statut_credit, credit_id),
    )
    log_audit("REMBOURSEMENT_CREDIT", "CREDIT", credit["numero_credit"], f"{ref} : {int(montant)} FCFA (capital {int(total_cap)})")
    db.commit()
    flash(f"Remboursement {ref} enregistré ({int(montant)} FCFA).", "success")
    return redirect(url_for("credits.detail", credit_id=credit_id))


@bp.route("/<int:credit_id>/recouvrement", methods=["POST"])
@require_permission("credits.recover")
def recouvrement(credit_id):
    """Trace les actions de recouvrement, rééchelonnements et passages en perte."""
    db = get_db()
    credit = _get_credit_or_none(db, credit_id)
    if credit is None:
        flash("Crédit introuvable.", "danger")
        return redirect(url_for("credits.liste"))

    type_action = request.form.get("type_action", "RELANCE")
    date_promesse = request.form.get("date_promesse", "").strip()
    montant_promis = float(request.form.get("montant_promis") or 0)
    commentaire = request.form.get("commentaire", "").strip()

    if not commentaire:
        flash("Un commentaire justificatif est requis.", "danger")
        return redirect(url_for("credits.detail", credit_id=credit_id))

    if type_action == "PASSAGE_PERTE" and not has_permission("credits.writeoff"):
        flash("Seule la Direction générale peut autoriser un passage en perte.", "danger")
        return redirect(url_for("credits.detail", credit_id=credit_id))

    db.execute(
        """
        INSERT INTO recouvrement_actions
            (credit_id, type_action, date_promesse, montant_promis, commentaire, utilisateur_id)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (credit_id, type_action, date_promesse, montant_promis, commentaire, g.user["id"]),
    )

    if type_action == "REECHELONNEMENT":
        db.execute("UPDATE credits SET statut = 'REECHELONNE' WHERE id = ?", (credit_id,))
    elif type_action == "PASSAGE_PERTE":
        db.execute("UPDATE credits SET statut = 'PERTE' WHERE id = ?", (credit_id,))

    log_audit("ACTION_RECOUVREMENT", "CREDIT", credit["numero_credit"], f"{type_action} : {commentaire}")
    db.commit()
    flash(f"Action de recouvrement ({type_action}) enregistrée.", "success")
    return redirect(url_for("credits.detail", credit_id=credit_id))


@bp.route("/par")
@require_permission("credits.view")
def portefeuille_risque():
    """État des encours, impayés et Portefeuille à Risque (PAR1+, PAR30+, PAR90+)."""
    db = get_db()
    today_str = date.today().isoformat()
    sql = """
        SELECT c.id, c.numero_credit, c.solde_capital_restant, c.statut,
               m.numero_membre, m.nom AS membre_nom, m.prenoms AS membre_prenoms,
               a.code AS agence_code,
               MIN(CASE WHEN e.statut != 'PAYEE' AND e.date_echeance < ? THEN e.date_echeance END) AS plus_vieille_impayee,
               COALESCE(SUM(CASE WHEN e.statut != 'PAYEE' AND e.date_echeance < ? THEN (e.total_du - e.capital_paye - e.interet_paye - e.frais_paye) ELSE 0 END), 0) AS montant_impaye
        FROM credits c
        JOIN membres m ON m.id = c.membre_id
        JOIN agences a ON a.id = c.agence_id
        LEFT JOIN echeances_credit e ON e.credit_id = c.id
        WHERE c.statut IN ('EN_COURS', 'EN_RETARD', 'REECHELONNE')
    """
    params = [today_str, today_str]
    if not has_global_agency_access():
        sql += " AND c.agence_id = ?"
        params.append(g.user["agence_id"])
    sql += " GROUP BY c.id ORDER BY montant_impaye DESC"

    rows = db.execute(sql, params).fetchall()
    encours_total = sum(float(r["solde_capital_restant"]) for r in rows)
    par1 = par30 = par90 = 0.0
    lignes = []
    for r in rows:
        jours = 0
        if r["plus_vieille_impayee"]:
            jours = (date.today() - date.fromisoformat(r["plus_vieille_impayee"])).days
        if jours >= 1:
            par1 += float(r["solde_capital_restant"])
        if jours >= 30:
            par30 += float(r["solde_capital_restant"])
        if jours >= 90:
            par90 += float(r["solde_capital_restant"])
        lignes.append({**dict(r), "jours_retard": jours})

    return render_template(
        "credits/par.html",
        lignes=lignes,
        encours_total=encours_total,
        par1=par1,
        par30=par30,
        par90=par90,
    )


@bp.route("/<int:credit_id>/echeancier.pdf")
@require_permission("credits.view")
def echeancier_pdf(credit_id):
    """Téléchargement de l'échéancier de crédit au format PDF (EX-05)."""
    db = get_db()
    credit = _get_credit_or_none(db, credit_id)
    if credit is None:
        flash("Crédit introuvable.", "danger")
        return redirect(url_for("credits.liste"))

    echeances = db.execute(
        "SELECT * FROM echeances_credit WHERE credit_id = ? ORDER BY numero_echeance",
        (credit_id,),
    ).fetchall()

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 10, "COPEC-UCAO - ECHEANCIER DE CREDIT", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, f"Credit : {credit['numero_credit']} | Produit : {credit['produit_nom']}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, f"Emprunteur : {credit['membre_nom']} {credit['membre_prenoms']} ({credit['numero_membre']})", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, f"Montant approuve : {int(credit['montant_approuve'])} FCFA | Duree : {credit['duree']} ({credit['periodicite']})", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    pdf.set_font("Helvetica", "B", 9)
    for title, w in [("N°", 12), ("Date ech.", 28), ("Capital", 28), ("Interet", 28), ("Frais", 24), ("Total du", 30), ("Solde restant", 35)]:
        pdf.cell(w, 7, title, border=1, align="R" if w > 15 and title != "Date ech." else "L")
    pdf.ln()

    pdf.set_font("Helvetica", "", 8)
    for e in echeances:
        pdf.cell(12, 6, str(e["numero_echeance"]), border=1)
        pdf.cell(28, 6, e["date_echeance"], border=1)
        pdf.cell(28, 6, str(int(e["capital_du"])), border=1, align="R")
        pdf.cell(28, 6, str(int(e["interet_du"])), border=1, align="R")
        pdf.cell(24, 6, str(int(e["frais_du"])), border=1, align="R")
        pdf.cell(30, 6, str(int(e["total_du"])), border=1, align="R")
        pdf.cell(35, 6, str(int(e["solde_capital_apres"])), border=1, align="R", new_x="LMARGIN", new_y="NEXT")

    buf = BytesIO(pdf.output())
    buf.seek(0)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"echeancier_{credit['numero_credit']}.pdf")
