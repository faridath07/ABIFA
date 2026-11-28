import datetime

import pytest

from app import db
from app.moteur import ajouter_operation, calculer_bilan

CLES_BILAN = {
    "ventes", "achats", "depenses", "solde",
    "jours_renseignes", "nb_operations", "part_recoupee",
}


@pytest.fixture
def merchant_id(tmp_path, monkeypatch):
    chemin = tmp_path / "banquier_test.db"
    monkeypatch.setattr(db, "DB_PATH", chemin)  # get_conn relit DB_PATH à chaque appel
    db.init_db()
    conn = db.get_conn()
    conn.execute(
        "INSERT INTO merchants (id, phone, name) VALUES (?, ?, ?)",
        ("m1", "+22901000000", "Commerçant test"),
    )
    conn.commit()
    conn.close()
    return "m1"


def jour(n):
    return (datetime.date.today() - datetime.timedelta(days=n)).isoformat()


def operation(merchant_id, kind, label, amount, quand, **extra):
    op = {
        "merchant_id": merchant_id,
        "kind": kind,
        "label": label,
        "amount": amount,
        "quantity": None,
        "occurred_on": quand,
        "source": "demo",
        "proof": "declared",
        "is_correction": False,
    }
    op.update(extra)
    return op


def test_get_conn_utilise_db_path_patché(tmp_path, merchant_id):
    conn = db.get_conn()
    try:
        assert conn.execute("PRAGMA database_list").fetchone()["file"] == str(
            tmp_path / "banquier_test.db"
        )
        assert conn.execute(
            "SELECT id FROM merchants WHERE id = ?", (merchant_id,)
        ).fetchone()["id"] == merchant_id
    finally:
        conn.close()


def test_bilan_cas_normal(merchant_id):
    ajouter_operation(operation(merchant_id, "sale", "Vente riz", 10000, jour(1)))
    ajouter_operation(operation(merchant_id, "sale", "Vente maïs", 5000, jour(2)))
    ajouter_operation(operation(merchant_id, "purchase", "Achat farine", 6000, jour(1)))
    ajouter_operation(operation(merchant_id, "expense", "Transport", 1000, jour(2)))

    bilan = calculer_bilan(merchant_id, jour(3), jour(0))

    assert set(bilan) == CLES_BILAN
    assert bilan == {
        "ventes": 15000,
        "achats": 6000,
        "depenses": 1000,
        "solde": 8000,
        "jours_renseignes": 2,
        "nb_operations": 4,
        "part_recoupee": 0.0,
    }


@pytest.mark.parametrize("amount", [0, -1, 1000.0, "1000", True])
def test_amount_invalide_refusé(merchant_id, amount):
    with pytest.raises(ValueError):
        ajouter_operation(operation(merchant_id, "sale", "Vente", amount, jour(0)))


def test_bilan_periode_vide(merchant_id):
    bilan = calculer_bilan(merchant_id, jour(30), jour(28))
    assert set(bilan) == CLES_BILAN
    assert bilan == {
        "ventes": 0,
        "achats": 0,
        "depenses": 0,
        "solde": 0,
        "jours_renseignes": 0,
        "nb_operations": 0,
        "part_recoupee": 0.0,
    }


def test_part_recoupee(merchant_id):
    ajouter_operation(operation(merchant_id, "sale", "Vente 1", 1000, jour(0)))
    ajouter_operation(operation(merchant_id, "sale", "Vente 2", 2000, jour(0), proof="sms_matched"))
    ajouter_operation(operation(merchant_id, "purchase", "Achat 1", 3000, jour(0)))
    ajouter_operation(operation(merchant_id, "purchase", "Achat 2", 4000, jour(0), proof="sms_matched"))

    bilan = calculer_bilan(merchant_id, jour(1), jour(0))
    assert bilan["nb_operations"] == 4
    assert bilan["part_recoupee"] == 0.5


def test_voix_48h_et_demo_sans_limite(merchant_id):
    ancien = jour(5)
    with pytest.raises(ValueError):
        ajouter_operation(
            operation(merchant_id, "sale", "Vente vocale", 1000, ancien, source="voice")
        )
    ajouter_operation(operation(merchant_id, "sale", "Vente démo", 1000, ancien))
    ajouter_operation(
        operation(merchant_id, "sale", "Vente voix récente", 2000, jour(2), source="voice")
    )

    bilan = calculer_bilan(merchant_id, ancien, jour(0))
    assert bilan["nb_operations"] == 2
    assert bilan["ventes"] == 3000


def test_correction_ajoute_une_ligne_sans_toucher_l_ancienne(merchant_id):
    ancien = jour(6)
    id_original = ajouter_operation(
        operation(merchant_id, "sale", "Vente déclarée", 10000, ancien)
    )
    id_correction = ajouter_operation(
        operation(
            merchant_id, "sale", "Vente corrigée", 12000, ancien,
            is_correction=True, proof="sms_matched", sms_text="Paiement 12000 FCFA",
        )
    )

    assert id_correction != id_original
    conn = db.get_conn()
    try:
        lignes = conn.execute(
            "SELECT * FROM transactions WHERE merchant_id = ? ORDER BY label",
            (merchant_id,),
        ).fetchall()
        assert len(lignes) == 2
        original = next(l for l in lignes if l["id"] == id_original)
        correction = next(l for l in lignes if l["id"] == id_correction)
        assert original["amount"] == 10000
        assert original["label"] == "Vente déclarée"
        assert original["is_correction"] == 0
        assert original["confirmed"] == 1
        assert correction["amount"] == 12000
        assert correction["is_correction"] == 1
        assert correction["confirmed"] == 1
        assert correction["created_at"] == f"{ancien}T12:00:00"
    finally:
        conn.close()

    bilan = calculer_bilan(merchant_id, ancien, ancien)
    assert bilan["ventes"] == 22000
    assert bilan["nb_operations"] == 2
    assert bilan["part_recoupee"] == 0.5


def test_bilan_ignore_lignes_non_confirmées(merchant_id):
    ajouter_operation(operation(merchant_id, "sale", "Vente", 10000, jour(0)))
    conn = db.get_conn()
    conn.execute("UPDATE transactions SET confirmed = 0")
    conn.commit()
    conn.close()

    bilan = calculer_bilan(merchant_id, jour(1), jour(0))
    assert bilan["nb_operations"] == 0
    assert bilan["solde"] == 0


@pytest.mark.parametrize(
    "extra,message",
    [
        ({"kind": "autre"}, "kind"),
        ({"label": "   "}, "label"),
        ({"occurred_on": "2026-13-01"}, "occurred_on"),
        ({"occurred_on": (datetime.date.today() + datetime.timedelta(days=1)).isoformat()}, "futur"),
        ({"merchant_id": "inconnu"}, "commerçant"),
    ],
)
def test_validations_refusées(merchant_id, extra, message):
    op = operation(merchant_id, "sale", "Vente", 1000, jour(0))
    op.update(extra)
    with pytest.raises(ValueError, match=message):
        ajouter_operation(op)
