import datetime
import uuid

from . import db

KINDS = ("sale", "purchase", "expense")
SOURCES = ("voice", "demo")
PROOFS = ("declared", "sms_matched")


def _parse_date(valeur: str, nom: str) -> datetime.date:
    # Accepte uniquement le format YYYY-MM-DD.
    if not isinstance(valeur, str):
        raise ValueError(f"{nom} doit être une date YYYY-MM-DD")
    try:
        date = datetime.date.fromisoformat(valeur)
    except ValueError:
        raise ValueError(f"{nom} doit être une date YYYY-MM-DD") from None
    if date.isoformat() != valeur:
        raise ValueError(f"{nom} doit être une date YYYY-MM-DD")
    return date


def ajouter_operation(op: dict) -> str:
    kind = op.get("kind")
    if kind not in KINDS:
        raise ValueError("kind invalide")

    label = op.get("label")
    if not isinstance(label, str) or not label.strip():
        raise ValueError("label vide")

    amount = op.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
        raise ValueError("amount doit être un entier positif")

    source = op.get("source")
    if source not in SOURCES:
        raise ValueError("source invalide")

    proof = op.get("proof")
    if proof not in PROOFS:
        raise ValueError("proof invalide")

    occurred_on = op.get("occurred_on")
    date = _parse_date(occurred_on, "occurred_on")
    aujourd_hui = datetime.date.today()
    if date > aujourd_hui:
        raise ValueError("occurred_on ne peut pas être dans le futur")
    if source == "voice" and aujourd_hui - date > datetime.timedelta(days=2):
        raise ValueError("voix : occurred_on trop ancien (48 h max)")

    merchant_id = op.get("merchant_id")
    conn = db.get_conn()
    try:
        existe = conn.execute(
            "SELECT 1 FROM merchants WHERE id = ?", (merchant_id,)
        ).fetchone()
        if existe is None:
            raise ValueError("commerçant inexistant")

        operation_id = str(uuid.uuid4())
        created_at = (
            f"{occurred_on}T12:00:00" if source == "demo" else None
        )  # voix : valeur par défaut (UTC)
        conn.execute(
            """INSERT INTO transactions
               (id, merchant_id, occurred_on, kind, label, amount, quantity,
                source, transcript, confirmed, proof, sms_text, is_correction, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP))""",
            (
                operation_id,
                merchant_id,
                occurred_on,
                kind,
                label,
                amount,
                op.get("quantity"),
                source,
                op.get("transcript"),
                proof,
                op.get("sms_text"),
                int(bool(op.get("is_correction", False))),
                created_at,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return operation_id


def calculer_bilan(merchant_id: str, debut: str, fin: str) -> dict:
    debut_date = _parse_date(debut, "debut")
    fin_date = _parse_date(fin, "fin")

    conn = db.get_conn()
    try:
        ligne = conn.execute(
            """SELECT
                 COALESCE(SUM(CASE WHEN kind = 'sale' THEN amount ELSE 0 END), 0) AS ventes,
                 COALESCE(SUM(CASE WHEN kind = 'purchase' THEN amount ELSE 0 END), 0) AS achats,
                 COALESCE(SUM(CASE WHEN kind = 'expense' THEN amount ELSE 0 END), 0) AS depenses,
                 COUNT(*) AS nb_operations,
                 COALESCE(SUM(CASE WHEN proof = 'sms_matched' THEN 1 ELSE 0 END), 0) AS recoupees,
                 COUNT(DISTINCT date(created_at)) AS jours_renseignes
               FROM transactions
               WHERE merchant_id = ? AND confirmed = 1
                 AND occurred_on >= ? AND occurred_on <= ?""",
            (merchant_id, debut_date.isoformat(), fin_date.isoformat()),
        ).fetchone()
    finally:
        conn.close()

    nb_operations = int(ligne["nb_operations"])
    part_recoupee = (
        ligne["recoupees"] / nb_operations if nb_operations else 0.0
    )  # calcul python, pas SQL
    return {
        "ventes": int(ligne["ventes"]),
        "achats": int(ligne["achats"]),
        "depenses": int(ligne["depenses"]),
        "solde": int(ligne["ventes"]) - int(ligne["achats"]) - int(ligne["depenses"]),
        "jours_renseignes": int(ligne["jours_renseignes"]),
        "nb_operations": nb_operations,
        "part_recoupee": float(part_recoupee),
    }
