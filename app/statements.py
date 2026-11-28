import datetime
import json
import secrets
import uuid

from . import db
from .moteur import calculer_bilan

SECTIONS_OPT = ("detail_hebdo", "detail_depenses")


def _date(valeur: str, nom: str) -> datetime.date:
    if not isinstance(valeur, str):
        raise ValueError(f"{nom} doit être une date YYYY-MM-DD")
    try:
        date = datetime.date.fromisoformat(valeur)
    except ValueError:
        raise ValueError(f"{nom} doit être une date YYYY-MM-DD") from None
    if date.isoformat() != valeur:
        raise ValueError(f"{nom} doit être une date YYYY-MM-DD")
    return date


def _maintenant() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def _instant(valeur: str) -> datetime.datetime:
    dt = datetime.datetime.fromisoformat(valeur)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def _regularite(jours_renseignes: int, nb_jours: int) -> float:
    if nb_jours <= 0:
        return 0.0
    return min(1.0, max(0.0, jours_renseignes / nb_jours))


def _sections(sections_optionnelles) -> list:
    if sections_optionnelles is None:
        return []
    if not isinstance(sections_optionnelles, (list, tuple, set)):
        raise ValueError("sections_optionnelles invalide")
    sections = list(sections_optionnelles)
    for section in sections:
        if section not in SECTIONS_OPT:
            raise ValueError(f"section inconnue: {section}")
    return [s for s in SECTIONS_OPT if s in sections]


def _detail_hebdo(conn, merchant_id: str, debut: datetime.date, fin: datetime.date) -> list:
    nb_jours = (fin - debut).days + 1
    nb_semaines = (nb_jours + 6) // 7
    semaines = []
    for i in range(nb_semaines):
        debut_semaine = debut + datetime.timedelta(days=7 * i)
        fin_semaine = min(debut + datetime.timedelta(days=7 * i + 6), fin)
        semaines.append(
            {
                "semaine": i + 1,
                "debut": debut_semaine.isoformat(),
                "fin": fin_semaine.isoformat(),
                "ventes": 0,
                "achats": 0,
                "depenses": 0,
                "solde": 0,
            }
        )

    lignes = conn.execute(
        """SELECT occurred_on, kind, amount FROM transactions
           WHERE merchant_id = ? AND confirmed = 1
             AND occurred_on >= ? AND occurred_on <= ?""",
        (merchant_id, debut.isoformat(), fin.isoformat()),
    ).fetchall()
    colonnes = {"sale": "ventes", "purchase": "achats", "expense": "depenses"}
    for ligne in lignes:
        index = (datetime.date.fromisoformat(ligne["occurred_on"]) - debut).days // 7
        colonne = colonnes.get(ligne["kind"])
        if 0 <= index < nb_semaines and colonne:
            semaines[index][colonne] += ligne["amount"]
    for semaine in semaines:
        semaine["solde"] = semaine["ventes"] - semaine["achats"] - semaine["depenses"]
    return semaines


def _detail_depenses(conn, merchant_id: str, debut: datetime.date, fin: datetime.date) -> list:
    lignes = conn.execute(
        """SELECT label, SUM(amount) AS total FROM transactions
           WHERE merchant_id = ? AND confirmed = 1 AND kind = 'expense'
             AND occurred_on >= ? AND occurred_on <= ?
           GROUP BY label ORDER BY total DESC, label""",
        (merchant_id, debut.isoformat(), fin.isoformat()),
    ).fetchall()
    return [{"label": ligne["label"], "total": int(ligne["total"])} for ligne in lignes]


def creer_releve(
    merchant_id,
    debut,
    fin,
    sections_optionnelles=None,
    validite_jours=30,
    minimum_jours=28,
) -> str:
    debut_date = _date(debut, "debut")
    fin_date = _date(fin, "fin")
    nb_jours = (fin_date - debut_date).days + 1
    if nb_jours < minimum_jours:
        raise ValueError("période trop courte")
    sections = _sections(sections_optionnelles)

    conn = db.get_conn()
    try:
        marchand = conn.execute(
            "SELECT name, trade FROM merchants WHERE id = ?", (merchant_id,)
        ).fetchone()
        if marchand is None:
            raise ValueError("commerçant inexistant")
        nom, metier = marchand["name"], marchand["trade"] or ""

        bilan = calculer_bilan(merchant_id, debut_date.isoformat(), fin_date.isoformat())
        if bilan["nb_operations"] == 0:
            raise ValueError("aucune opération dans la période")

        resume = {
            "nom": nom,
            "metier": metier,
            "debut": debut_date.isoformat(),
            "fin": fin_date.isoformat(),
            "nb_jours_periode": nb_jours,
            "ventes": bilan["ventes"],
            "achats": bilan["achats"],
            "depenses": bilan["depenses"],
            "solde": bilan["solde"],
            "jours_renseignes": bilan["jours_renseignes"],
            "regularite": _regularite(bilan["jours_renseignes"], nb_jours),
            "nb_operations": bilan["nb_operations"],
            "part_recoupee": bilan["part_recoupee"],
        }
        if "detail_hebdo" in sections:
            resume["detail_hebdo"] = _detail_hebdo(conn, merchant_id, debut_date, fin_date)
        if "detail_depenses" in sections:
            resume["detail_depenses"] = _detail_depenses(conn, merchant_id, debut_date, fin_date)

        maintenant = _maintenant()
        token = secrets.token_urlsafe(32)
        conn.execute(
            """INSERT INTO statements
               (id, token, merchant_id, period_start, period_end, summary,
                generated_at, expires_at, consented_at, optional_sections)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                str(uuid.uuid4()),
                token,
                merchant_id,
                debut_date.isoformat(),
                fin_date.isoformat(),
                json.dumps(resume, ensure_ascii=False),
                maintenant.isoformat(),
                (maintenant + datetime.timedelta(days=validite_jours)).isoformat(),
                maintenant.isoformat(),
                json.dumps(sections),
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return token


def get_statement(token) -> dict | None:
    conn = db.get_conn()
    try:
        ligne = conn.execute(
            """SELECT summary, optional_sections, generated_at, expires_at, revoked_at
               FROM statements WHERE token = ?""",
            (token,),
        ).fetchone()
    finally:
        conn.close()
    if ligne is None:
        return None

    maintenant = _maintenant()
    if ligne["revoked_at"] is not None:
        return {"valide": False, "raison": "revoque"}
    if ligne["expires_at"] is not None and _instant(ligne["expires_at"]) <= maintenant:
        return {"valide": False, "raison": "expire"}
    return {
        "valide": True,
        "raison": "ok",
        "summary": json.loads(ligne["summary"]),
        "optional_sections": json.loads(ligne["optional_sections"]),
        "generated_at": ligne["generated_at"],
        "expires_at": ligne["expires_at"],
    }


def revoquer_releve(token) -> bool:
    conn = db.get_conn()
    try:
        trouve = conn.execute(
            "SELECT 1 FROM statements WHERE token = ?", (token,)
        ).fetchone()
        if trouve is None:
            return False
        conn.execute(
            "UPDATE statements SET revoked_at = ? WHERE token = ? AND revoked_at IS NULL",
            (_maintenant().isoformat(), token),
        )
        conn.commit()
        return True
    finally:
        conn.close()


def lister_commercants_consentants(debut, fin) -> list:
    debut_date = _date(debut, "debut")
    fin_date = _date(fin, "fin")
    nb_jours = (fin_date - debut_date).days + 1
    if nb_jours <= 0:
        raise ValueError("période invalide")
    nb_semaines = (nb_jours + 6) // 7
    maintenant = _maintenant()

    conn = db.get_conn()
    try:
        marchands = conn.execute(
            "SELECT id, name, trade FROM merchants WHERE consent_mfi = 1"
        ).fetchall()
        resultats = []
        for marchand in marchands:
            bilan = calculer_bilan(marchand["id"], debut_date.isoformat(), fin_date.isoformat())
            bornes = conn.execute(
                """SELECT MIN(occurred_on) AS premier, MAX(occurred_on) AS dernier
                   FROM transactions WHERE merchant_id = ? AND confirmed = 1""",
                (marchand["id"],),
            ).fetchone()
            duree = 0
            if bornes["premier"] and bornes["dernier"]:
                duree = (
                    datetime.date.fromisoformat(bornes["dernier"])
                    - datetime.date.fromisoformat(bornes["premier"])
                ).days + 1

            token = None
            releves = conn.execute(
                """SELECT token, generated_at, expires_at, revoked_at FROM statements
                   WHERE merchant_id = ? ORDER BY generated_at DESC, rowid DESC""",
                (marchand["id"],),
            ).fetchall()
            for releve in releves:
                if releve["revoked_at"] is not None:
                    continue
                if releve["expires_at"] is not None and _instant(releve["expires_at"]) <= maintenant:
                    continue
                token = releve["token"]
                break

            resultats.append(
                {
                    "nom": marchand["name"],
                    "metier": marchand["trade"] or "",
                    "jours_renseignes": bilan["jours_renseignes"],
                    "regularite": _regularite(bilan["jours_renseignes"], nb_jours),
                    "duree_historique_jours": duree,
                    "solde_moyen_par_semaine": round(bilan["solde"] / nb_semaines, 2),
                    "part_recoupee": bilan["part_recoupee"],
                    "releve_token": token,
                }
            )
    finally:
        conn.close()
    resultats.sort(key=lambda entree: (-entree["regularite"], entree["nom"]))
    return resultats
