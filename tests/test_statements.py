import datetime

import pytest

from app import db
from app.moteur import ajouter_operation
from app.statements import (
    creer_releve,
    get_statement,
    lister_commercants_consentants,
    revoquer_releve,
)


@pytest.fixture
def base(tmp_path, monkeypatch):
    chemin = tmp_path / "statements_test.db"
    monkeypatch.setattr(db, "DB_PATH", chemin)
    db.init_db()
    conn = db.get_conn()
    conn.executemany(
        """INSERT INTO merchants (id, phone, name, trade, language, consent_mfi)
           VALUES (?, ?, ?, ?, 'fr', ?)""",
        [
            ("m1", "22990000001", "Mama Adjoa", "tissus", 1),
            ("m0", "22990000002", "Rafiatou", "légumes", 0),
        ],
    )
    conn.commit()
    conn.close()

    fin = datetime.date.today()
    debut = fin - datetime.timedelta(days=29)
    for i in range(30):
        jour = (debut + datetime.timedelta(days=i)).isoformat()
        ajouter_operation(
            operation(
                "m1", "sale", "vente tissu", 1000, jour,
                "sms_matched" if i % 2 == 0 else "declared",
            )
        )
    ajouter_operation(operation("m1", "expense", "transport", 500, fin.isoformat()))
    return {
        "consentant": "m1",
        "non_consentant": "m0",
        "debut": debut.isoformat(),
        "fin": fin.isoformat(),
    }


def operation(merchant_id, kind, label, amount, quand, proof="declared"):
    return {
        "merchant_id": merchant_id,
        "kind": kind,
        "label": label,
        "amount": amount,
        "quantity": None,
        "occurred_on": quand,
        "source": "demo",
        "proof": proof,
        "is_correction": False,
    }


def test_periode_trop_courte_refusee(base):
    with pytest.raises(ValueError):
        creer_releve(base["consentant"], base["fin"], base["fin"])


def test_releve_valide_lisible(base):
    token = creer_releve(base["consentant"], base["debut"], base["fin"])
    etat = get_statement(token)
    assert set(etat) == {"valide", "raison", "summary", "optional_sections", "generated_at", "expires_at"}
    assert etat["valide"] is True
    assert etat["raison"] == "ok"
    resume = etat["summary"]
    assert resume["nom"] == "Mama Adjoa"
    assert resume["metier"] == "tissus"
    assert resume["debut"] == base["debut"]
    assert resume["fin"] == base["fin"]
    assert resume["nb_jours_periode"] == 30
    assert resume["ventes"] == 30000
    assert resume["depenses"] == 500
    assert resume["solde"] == 29500
    assert resume["jours_renseignes"] == 30
    assert 0 <= resume["regularite"] <= 1
    assert resume["nb_operations"] == 31
    assert 0 <= resume["part_recoupee"] <= 1
    assert get_statement("inconnu") is None


def test_revocation_sans_donnees(base):
    token = creer_releve(base["consentant"], base["debut"], base["fin"])
    assert revoquer_releve(token) is True
    assert get_statement(token) == {"valide": False, "raison": "revoque"}
    assert revoquer_releve("inconnu") is False


def test_releve_expire_sans_donnees(base):
    token = creer_releve(base["consentant"], base["debut"], base["fin"])
    conn = db.get_conn()
    conn.execute(
        "UPDATE statements SET expires_at = ? WHERE token = ?",
        ("2020-01-01T00:00:00+00:00", token),
    )
    conn.commit()
    conn.close()
    assert get_statement(token) == {"valide": False, "raison": "expire"}


def test_liste_consentants(base):
    token = creer_releve(base["consentant"], base["debut"], base["fin"])
    liste = lister_commercants_consentants(base["debut"], base["fin"])
    assert [c["nom"] for c in liste] == ["Mama Adjoa"]
    entree = liste[0]
    assert set(entree) == {
        "nom", "metier", "jours_renseignes", "regularite",
        "duree_historique_jours", "solde_moyen_par_semaine",
        "part_recoupee", "releve_token",
    }
    assert entree["duree_historique_jours"] == 30
    assert entree["releve_token"] == token


def test_sections_facultatives(base):
    token = creer_releve(
        base["consentant"], base["debut"], base["fin"],
        sections_optionnelles=["detail_hebdo", "detail_depenses"],
    )
    etat = get_statement(token)
    assert etat["optional_sections"] == ["detail_hebdo", "detail_depenses"]
    assert len(etat["summary"]["detail_hebdo"]) == 5
    assert etat["summary"]["detail_depenses"][0] == {"label": "transport", "total": 500}

    token_sans = creer_releve(base["consentant"], base["debut"], base["fin"])
    resume_sans = get_statement(token_sans)["summary"]
    assert "detail_hebdo" not in resume_sans
    assert "detail_depenses" not in resume_sans
    assert get_statement(token_sans)["optional_sections"] == []


def test_section_inconnue_refusee(base):
    with pytest.raises(ValueError):
        creer_releve(
            base["consentant"], base["debut"], base["fin"],
            sections_optionnelles=["inconnu"],
        )


@pytest.fixture
def client(base, monkeypatch):
    monkeypatch.setenv("MFI_PASSWORD", "secret")
    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


def test_route_verif_inconnu(client):
    reponse = client.get("/verif/inconnu")
    assert reponse.status_code == 200
    assert "Relevé non valide ou expiré" in reponse.text
    assert "recoupé par SMS" not in reponse.text


def test_route_verif_valide(client, base):
    token = creer_releve(base["consentant"], base["debut"], base["fin"])
    reponse = client.get(f"/verif/{token}")
    assert reponse.status_code == 200
    assert "Relevé déclaratif, non certifié" in reponse.text
    assert "recoupées par SMS" in reponse.text
    assert "Mama Adjoa" in reponse.text


def test_route_mfi_sans_cookie(client):
    reponse = client.get("/mfi", follow_redirects=False)
    assert reponse.status_code == 303
    assert reponse.headers["location"] == "/mfi/login"


def test_route_mauvais_mot_de_passe(client):
    reponse = client.post("/mfi/login", data={"password": "faux"})
    assert reponse.status_code == 200
    assert "Mot de passe incorrect." in reponse.text
    assert client.get("/mfi", follow_redirects=False).headers["location"] == "/mfi/login"


def test_route_connexion_et_liste(client):
    reponse = client.post("/mfi/login", data={"password": "secret"}, follow_redirects=True)
    assert reponse.status_code == 200
    assert "Commerçants ayant accepté le partage" in reponse.text
    assert "Mama Adjoa" in reponse.text


def test_mfi_non_configure(base, monkeypatch):
    monkeypatch.delenv("MFI_PASSWORD", raising=False)
    from fastapi.testclient import TestClient
    from app.main import app

    reponse = TestClient(app).get("/mfi")
    assert reponse.status_code == 503
    assert "Accès non configuré" in reponse.text
