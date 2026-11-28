import json

import httpx
import pytest

from app import extraction


class FauxReponse:
    def __init__(self, contenu):
        self.contenu = contenu

    def raise_for_status(self):
        return None

    def json(self):
        return {
            "choices": [
                {"message": {"content": json.dumps(self.contenu, ensure_ascii=False)}}
            ]
        }


def faux_post(reponses):
    appels = []

    def post(url, **kwargs):
        appels.append({"url": url, "kwargs": kwargs})
        reponse = reponses.pop(0)
        if isinstance(reponse, Exception):
            raise reponse
        return reponse

    return post, appels


@pytest.fixture(autouse=True)
def config_llm(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://exemple.test/v1")
    monkeypatch.setenv("LLM_API_KEY", "cle-de-test")
    monkeypatch.setenv("LLM_MODEL", "modele-test")


def operation(kind="sale", label="vente pagnes", amount=2500, **extra):
    donnees = {
        "kind": kind,
        "label": label,
        "amount": amount,
        "quantity": None,
        "ambiguous": False,
        "question": None,
        "jour": "aujourdhui",
    }
    donnees.update(extra)
    return donnees


def test_extraire_vente_normale(monkeypatch):
    post, appels = faux_post([FauxReponse({"operations": [operation()]})])
    monkeypatch.setattr(extraction.httpx, "post", post)

    resultats = extraction.extraire("j'ai vendu des pagnes pour 2 500 F")
    assert len(resultats) == 1
    assert resultats[0]["kind"] == "sale"
    assert resultats[0]["amount"] == 2500
    assert resultats[0]["jour"] == "aujourdhui"
    assert appels[0]["kwargs"]["json"]["temperature"] == 0
    assert appels[0]["kwargs"]["json"]["response_format"] == {"type": "json_object"}


def test_cas_ambigu(monkeypatch):
    question = "18 000 F, c'est pour les 2 cartons ou pour chaque carton ?"
    post, _ = faux_post(
        [
            FauxReponse(
                {
                    "operations": [
                        operation(
                            label="vente cartons",
                            amount=18000,
                            quantity=2,
                            ambiguous=True,
                            question=question,
                        )
                    ]
                }
            )
        ]
    )
    monkeypatch.setattr(extraction.httpx, "post", post)

    resultats = extraction.extraire("j'ai vendu 2 cartons à 18 000 F")
    assert resultats[0]["ambiguous"] is True
    assert resultats[0]["question"] == question
    assert resultats[0]["amount"] == 18000


def test_sortie_invalide_puis_valide(monkeypatch):
    post, appels = faux_post(
        [
            FauxReponse({"operations": [operation(amount=0)]}),
            FauxReponse({"operations": [operation(amount=5000)]}),
        ]
    )
    monkeypatch.setattr(extraction.httpx, "post", post)

    resultats = extraction.extraire("vente 5 000 F")
    assert resultats[0]["amount"] == 5000
    assert len(appels) == 2


def test_sortie_invalide_deux_fois(monkeypatch):
    post, appels = faux_post(
        [
            FauxReponse({"operations": [operation(amount=0)]}),
            FauxReponse({"operations": [operation(label="")]}),
        ]
    )
    monkeypatch.setattr(extraction.httpx, "post", post)

    with pytest.raises(ValueError, match="extraction invalide"):
        extraction.extraire("vente")
    assert len(appels) == 2


def test_echec_reseau_utilise_secours(monkeypatch):
    post, _ = faux_post([httpx.ConnectError("indisponible")])
    monkeypatch.setattr(extraction.httpx, "post", post)

    resultats = extraction.extraire("j'ai vendu 2 cartons à 18 000 F")
    assert resultats[0]["amount"] == 18000
    assert resultats[0]["kind"] == "sale"
    assert resultats[0]["quantity"] == 2
    assert resultats[0]["ambiguous"] is True
    assert "18 000 F" in resultats[0]["question"]


def test_secours_nombres_en_lettres(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY")
    resultats = extraction.extraire("j'ai vendu deux cartons à dix-huit mille francs")
    assert resultats[0]["amount"] == 18000
    assert resultats[0]["ambiguous"] is True


def test_secours_sans_montant(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY")
    assert extraction.extraire("j'ai vendu deux cartons") == []


def test_correction_avec_operations_precedentes(monkeypatch):
    precedentes = [operation(label="vente pagnes", amount=2500)]
    nouvelles = precedentes + [
        operation(kind="expense", label="transport", amount=500)
    ]
    post, appels = faux_post([FauxReponse({"operations": nouvelles})])
    monkeypatch.setattr(extraction.httpx, "post", post)

    resultats = extraction.extraire("ajoute 500 F de transport", precedentes)
    assert len(resultats) == 2
    contenu = appels[0]["kwargs"]["json"]["messages"][1]["content"]
    assert "vente pagnes" in contenu
    assert "ajoute 500 F de transport" in contenu
