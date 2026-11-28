import datetime

import pytest

from app import bot, db, moteur

PHONE = bot.MERCHANT_PAR_DEFAUT


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "bot_test.db")
    db.init_db()
    conn = db.get_conn()
    conn.execute(
        """INSERT INTO merchants (id, phone, name, trade, language, consent_mfi)
           VALUES (?, ?, ?, ?, 'fr', 1)""",
        ("demo-mama-adjoa", PHONE, "Mama Adjoa", "tissus"),
    )
    conn.commit()
    conn.close()

    fin = datetime.date.today()
    for i in range(30):
        jour = fin - datetime.timedelta(days=29 - i)
        moteur.ajouter_operation(
            {
                "merchant_id": "demo-mama-adjoa",
                "kind": "sale",
                "label": "vente tissu",
                "amount": 1000,
                "quantity": None,
                "occurred_on": jour.isoformat(),
                "source": "demo",
                "proof": "declared",
                "is_correction": False,
            }
        )
    debut_7 = (fin - datetime.timedelta(days=6)).isoformat()
    solde_7 = moteur.calculer_bilan("demo-mama-adjoa", debut_7, fin.isoformat())["solde"]
    bot.PENDING.clear()
    return {"merchant_id": "demo-mama-adjoa", "solde_7j": solde_7}


def faux_extraire(texte, operations_precedentes=None):
    return [
        {
            "kind": "sale",
            "label": "vente pagnes",
            "amount": 10000,
            "quantity": None,
            "ambiguous": False,
            "question": None,
            "jour": "aujourdhui",
        }
    ]


def faux_transcrire(chemin_ou_octets, nom_fichier="note.webm", langue="fr"):
    return "j'ai vendu deux cartons à dix-huit mille francs"


@pytest.fixture
def client(base, monkeypatch):
    monkeypatch.setattr(bot.extraction, "extraire", faux_extraire)
    monkeypatch.setattr(bot.stt, "transcrire", faux_transcrire)
    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as test_client:
        yield test_client
    bot.PENDING.clear()


def nombre_lignes_voice():
    conn = db.get_conn()
    try:
        return conn.execute(
            "SELECT COUNT(*) AS n FROM transactions WHERE source = 'voice'"
        ).fetchone()["n"]
    finally:
        conn.close()


def test_text_cree_pending(client):
    reponse = client.post("/text", json={"text": "j'ai vendu des pagnes pour 10 000 F"})
    assert reponse.status_code == 200
    donnees = reponse.json()
    assert donnees["pending_id"]
    assert "J'ai compris" in donnees["message"]
    assert donnees["operations"][0]["amount"] == 10000
    assert donnees["transcript"] == "j'ai vendu des pagnes pour 10 000 F"


def test_confirm_accepted_enregistre(client, base):
    attente = client.post("/text", json={"text": "vente 10 000 F"}).json()["pending_id"]
    reponse = client.post("/confirm", json={"pending_id": attente, "accepted": True})
    assert reponse.json()["saved"] == 1
    assert "C'est enregistré" in reponse.json()["message"]

    conn = db.get_conn()
    try:
        lignes = conn.execute(
            "SELECT * FROM transactions WHERE source = 'voice'"
        ).fetchall()
        assert len(lignes) == 1
        assert lignes[0]["confirmed"] == 1
        assert lignes[0]["amount"] == 10000
        assert lignes[0]["transcript"] == "vente 10 000 F"
    finally:
        conn.close()

    bilan = client.get("/bilan", params={"merchant_phone": PHONE}).json()
    assert bilan["solde"] == base["solde_7j"] + 10000


def test_confirm_refuse_sans_ligne(client):
    attente = client.post("/text", json={"text": "vente 10 000 F"}).json()["pending_id"]
    reponse = client.post("/confirm", json={"pending_id": attente, "accepted": False})
    assert reponse.json() == {
        "message": "D'accord, j'annule. Redites-moi la vente.",
        "saved": 0,
    }
    assert nombre_lignes_voice() == 0


def test_oui_en_texte_confirme(client):
    attente = client.post("/text", json={"text": "vente 10 000 F"}).json()["pending_id"]
    reponse = client.post("/text", json={"text": "oui", "pending_id": attente})
    assert reponse.json()["saved"] == 1
    assert nombre_lignes_voice() == 1


def test_pending_expire(client):
    attente = client.post("/text", json={"text": "vente 10 000 F"}).json()["pending_id"]
    bot.PENDING[attente]["expire_a"] = datetime.datetime.now(
        datetime.timezone.utc
    ) - datetime.timedelta(seconds=1)
    reponse = client.post("/confirm", json={"pending_id": attente, "accepted": True})
    assert reponse.status_code == 404
    assert reponse.json()["message"] == "Cette demande a expiré, redites-la."


def test_solde_sans_pending(client):
    reponse = client.post("/text", json={"text": "solde"})
    donnees = reponse.json()
    assert donnees["pending_id"] is None
    assert donnees["operations"] == []
    assert "Solde" in donnees["message"]


def test_audio_avec_stt_faux(client):
    reponse = client.post(
        "/audio",
        files={"file": ("note.webm", b"contenu audio", "audio/webm")},
        data={"merchant_phone": PHONE},
    )
    assert reponse.status_code == 200
    donnees = reponse.json()
    assert donnees["transcript"] == faux_transcrire(b"")
    assert donnees["pending_id"]
    assert "J'ai compris" in donnees["message"]


def test_bilan(client, base):
    reponse = client.get("/bilan", params={"merchant_phone": PHONE})
    donnees = reponse.json()
    assert donnees["debut"] and donnees["fin"]
    assert donnees["solde"] == base["solde_7j"]


def test_releve_et_pdf(client):
    reponse = client.post("/releve", json={"merchant_phone": PHONE})
    assert reponse.status_code == 200
    donnees = reponse.json()
    assert donnees["url"].startswith("/verif/")
    assert donnees["pdf_url"].startswith("/releve.pdf?token=")

    pdf = client.get(donnees["pdf_url"])
    assert pdf.status_code == 200
    assert pdf.content.startswith(b"%PDF")


def test_question_ambigue_puis_correction(client, monkeypatch):
    question = "18 000 F, c'est pour les 2 cartons ou pour chaque carton ?"

    def ambigu(texte, operations_precedentes=None):
        return [
            {
                "kind": "sale",
                "label": "vente cartons",
                "amount": 18000,
                "quantity": 2,
                "ambiguous": True,
                "question": question,
                "jour": "aujourdhui",
            }
        ]

    monkeypatch.setattr(bot.extraction, "extraire", ambigu)
    premiere = client.post("/text", json={"text": "j'ai vendu 2 cartons à 18 000 F"}).json()
    assert premiere["message"] == question
    assert premiere["pending_id"]

    monkeypatch.setattr(bot.extraction, "extraire", faux_extraire)
    correction = client.post(
        "/text",
        json={
            "text": "pour les 2 cartons au total",
            "pending_id": premiere["pending_id"],
        },
    ).json()
    assert correction["operations"][0]["amount"] == 10000
    assert correction["operations"][0]["ambiguous"] is False
