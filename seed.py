import datetime
import random

from app import db
from app.moteur import ajouter_operation, calculer_bilan

PHONES_DEMO = ("22990000001", "22990000002", "22990000003")
NB_JOURS = 42

MARCHANDS = (
    {
        "id": "demo-mama-adjoa",
        "phone": PHONES_DEMO[0],
        "name": "Mama Adjoa",
        "trade": "vente de tissus et pagnes",
        "consent_mfi": 1,
    },
    {
        "id": "demo-dossou-fabrice",
        "phone": PHONES_DEMO[1],
        "name": "Dossou Fabrice",
        "trade": "poisson frais au marché",
        "consent_mfi": 1,
    },
    {
        "id": "demo-rafihatou",
        "phone": PHONES_DEMO[2],
        "name": "Rafiatou",
        "trade": "vente de légumes",
        "consent_mfi": 0,
    },
)

LIBELLES_BILAN = {
    "ventes": "ventes",
    "achats": "achats",
    "depenses": "depenses",
    "solde": "solde",
    "jours_renseignes": "jours_renseignes",
    "nb_operations": "nb_operations",
    "part_recoupee": "part_recoupee",
}


def marqueurs(n):
    return ",".join(["?"] * n)


def nettoyer_demo(conn):
    # Supprime seulement les commerçants dont le téléphone est dans la liste.
    ids = [
        ligne["id"]
        for ligne in conn.execute(
            f"SELECT id FROM merchants WHERE phone IN ({marqueurs(len(PHONES_DEMO))})",
            PHONES_DEMO,
        )
    ]
    if not ids:
        return
    places = marqueurs(len(ids))
    conn.execute(f"DELETE FROM transactions WHERE merchant_id IN ({places})", ids)
    conn.execute(f"DELETE FROM statements WHERE merchant_id IN ({places})", ids)
    conn.execute(f"DELETE FROM merchants WHERE id IN ({places})", ids)
    conn.commit()


def creer_marchands(conn):
    conn.executemany(
        """INSERT INTO merchants (id, phone, name, trade, language, consent_mfi)
           VALUES (?, ?, ?, ?, 'fr', ?)""",
        [
            (m["id"], m["phone"], m["name"], m["trade"], m["consent_mfi"])
            for m in MARCHANDS
        ],
    )
    conn.commit()


def dates_periode():
    today = datetime.date.today()
    return [
        today - datetime.timedelta(days=NB_JOURS - 1 - i) for i in range(NB_JOURS)
    ]


def operation(merchant_id, kind, label, amount, jour, quantite=None):
    return {
        "merchant_id": merchant_id,
        "kind": kind,
        "label": label,
        "amount": amount,
        "quantity": quantite,
        "occurred_on": jour.isoformat(),
        "source": "demo",
        "proof": "declared",
        "is_correction": False,
    }


def vente(rng, merchant_id, label, jour, maximum=40000):
    return operation(
        merchant_id,
        "sale",
        label,
        rng.randrange(2000, maximum + 1, 500),
        jour,
        rng.randint(1, 8),
    )


def operations_mama(rng, dates, merchant_id):
    # 3 jours sans rien, un achat par semaine, quelques dépenses.
    jours_vides = set(rng.sample(range(NB_JOURS), 3))
    ops = []
    for i, jour in enumerate(dates):
        if i in jours_vides:
            continue
        ops.append(
            vente(rng, merchant_id, rng.choice(("vente pagnes", "vente tissu", "vente wax")), jour)
        )
        if i % 7 == 3:
            ops.append(
                operation(
                    merchant_id,
                    "purchase",
                    rng.choice(("achat stock tissu", "achat pagnes")),
                    rng.randrange(15000, 80001, 1000),
                    jour,
                    rng.randint(2, 10),
                )
            )
        if i % 6 == 0:
            ops.append(
                operation(
                    merchant_id,
                    "expense",
                    rng.choice(("transport", "loyer du stand")),
                    rng.randrange(500, 10001, 500),
                    jour,
                )
            )
    return ops


def operations_dossou(rng, dates, merchant_id):
    # Ventes 5 jours sur 7, achat tous les 3 jours.
    ops = []
    for i, jour in enumerate(dates):
        if i % 7 < 5:
            ops.append(
                vente(rng, merchant_id, rng.choice(("vente poisson frais", "vente poisson")), jour, 30000)
            )
        if i % 3 == 1:
            ops.append(
                operation(
                    merchant_id,
                    "purchase",
                    "achat poisson frais",
                    rng.randrange(15000, 30001, 1000),
                    jour,
                    rng.randint(5, 25),
                )
            )
        if i % 10 == 4:
            ops.append(
                operation(merchant_id, "expense", "transport", rng.randrange(500, 5001, 500), jour)
            )
    return ops


def operations_rafihatou(rng, dates, merchant_id):
    # 20 jours renseignés seulement, achats et dépenses sur ces mêmes jours.
    jours_actifs = sorted(rng.sample(range(NB_JOURS), 20))
    ops = []
    for position, i in enumerate(jours_actifs):
        jour = dates[i]
        ops.append(
            vente(rng, merchant_id, rng.choice(("vente légumes", "vente tomates", "vente oignons")), jour, 30000)
        )
        if position % 5 == 2:
            ops.append(
                operation(
                    merchant_id,
                    "purchase",
                    rng.choice(("achat légumes", "achat tomates")),
                    rng.randrange(15000, 40001, 1000),
                    jour,
                    rng.randint(2, 10),
                )
            )
        if position % 9 == 4:
            ops.append(
                operation(merchant_id, "expense", "transport", rng.randrange(500, 5001, 500), jour)
            )
    return ops


def marquer_sms(rng, ops, part):
    # Nombre entier d'opérations appariées proche de la part demandée.
    for i in rng.sample(range(len(ops)), round(len(ops) * part)):
        ops[i]["proof"] = "sms_matched"
        ops[i]["sms_text"] = f"Paiement de {ops[i]['amount']} FCFA reçu"


def afficher_bilan(marchand, bilan):
    print(f"{marchand['name']} ({marchand['phone']})")
    for cle, valeur in bilan.items():
        if cle == "part_recoupee":
            valeur = f"{valeur:.2f}"
        print(f"  {LIBELLES_BILAN[cle]}: {valeur}")


def main():
    db.init_db()
    conn = db.get_conn()
    try:
        nettoyer_demo(conn)
        creer_marchands(conn)
    finally:
        conn.close()

    rng = random.Random(42)
    dates = dates_periode()
    historiques = (
        (MARCHANDS[0], operations_mama(rng, dates, MARCHANDS[0]["id"]), 0.40),
        (MARCHANDS[1], operations_dossou(rng, dates, MARCHANDS[1]["id"]), 0.30),
        (MARCHANDS[2], operations_rafihatou(rng, dates, MARCHANDS[2]["id"]), 0.10),
    )

    for _, ops, part in historiques:
        marquer_sms(rng, ops, part)
        for op in ops:
            ajouter_operation(op)

    debut, fin = dates[0].isoformat(), dates[-1].isoformat()
    print(f"Bilan du {debut} au {fin} (42 jours)")
    for marchand, _, _ in historiques:
        afficher_bilan(marchand, calculer_bilan(marchand["id"], debut, fin))


if __name__ == "__main__":
    main()
