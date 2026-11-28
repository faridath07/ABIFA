import json
import os
import re
import unicodedata
from typing import Literal

import httpx
from pydantic import BaseModel, Field, ValidationError, field_validator

PROMPT_SYSTEME = (
    "Tu extrais des opérations de commerce à partir d'une phrase d'un commerçant béninois. "
    "Types possibles : sale (vente), purchase (achat de stock), expense (dépense : transport, "
    "loyer, électricité, salaire...). Les montants sont en FCFA, entiers, et amount est le TOTAL "
    "de la ligne. Comprends les nombres dits en lettres (dix-huit mille = 18000, deux mille cinq "
    "cents = 2500) et les formes 18 000 F ou 18k. Réponds UNIQUEMENT par un JSON "
    '{"operations":[...]} suivant exactement le schéma : chaque opération a kind, label, amount, '
    "quantity, ambiguous, question, jour (aujourdhui ou hier). Si le sens n'est pas clair, par "
    "exemple deux cartons à 18 000 F, mets ambiguous à true, amount à la valeur dite et question à "
    "une question courte du type : 18 000 F, c'est pour les 2 cartons ou pour chaque carton ? Ne "
    "devine jamais. Hier donne jour = hier. Ne crée aucune opération sans montant. Ne calcule "
    "jamais de solde."
)


class Operation(BaseModel):
    kind: Literal["sale", "purchase", "expense"]
    label: str
    amount: int = Field(gt=0)
    quantity: float | None = None
    ambiguous: bool = False
    question: str | None = None
    jour: Literal["aujourdhui", "hier"] = "aujourdhui"

    @field_validator("label")
    @classmethod
    def label_non_vide(cls, valeur):
        if not isinstance(valeur, str) or not valeur.strip():
            raise ValueError("label vide")
        return valeur.strip()

    @field_validator("amount")
    @classmethod
    def amount_entier(cls, valeur):
        if isinstance(valeur, bool) or not isinstance(valeur, int) or valeur <= 0:
            raise ValueError("amount doit être un entier positif")
        return valeur


class Extraction(BaseModel):
    operations: list[Operation]


class ErreurAppelLLM(Exception):
    pass


def _messages(texte: str, operations_precedentes: list | None) -> list:
    if operations_precedentes is None:
        contenu = texte
    else:
        contenu = json.dumps(
            {
                "instruction": "Corrige ou complète la liste en renvoyant la liste complète mise à jour.",
                "operations_precedentes": operations_precedentes,
                "nouvelle_phrase": texte,
            },
            ensure_ascii=False,
        )
    return [
        {"role": "system", "content": PROMPT_SYSTEME},
        {"role": "user", "content": contenu},
    ]


def _appel_llm(messages: list) -> str:
    cle = os.getenv("LLM_API_KEY") or ""
    base = (os.getenv("LLM_BASE_URL") or "").rstrip("/")
    modele = os.getenv("LLM_MODEL") or ""
    if not cle or not base or not modele:
        raise ErreurAppelLLM("service LLM indisponible")
    try:
        reponse = httpx.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {cle}"},
            json={
                "model": modele,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": messages,
            },
            timeout=30.0,
        )
        reponse.raise_for_status()
        donnees = reponse.json()
        contenu = donnees["choices"][0]["message"]["content"]
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
        raise ErreurAppelLLM("service LLM indisponible") from exc
    if not isinstance(contenu, str):
        raise ErreurAppelLLM("réponse LLM inattendue")
    return contenu


def _valider(contenu: str) -> list:
    donnees = json.loads(contenu)
    extraction = Extraction.model_validate(donnees)
    return [operation.model_dump() for operation in extraction.operations]


def extraire(texte: str, operations_precedentes: list | None = None) -> list:
    messages = _messages(texte, operations_precedentes)
    for tentative in range(2):
        envoi = messages
        if tentative:
            envoi = messages + [
                {
                    "role": "user",
                    "content": "Réponds uniquement par un JSON valide conforme au schéma.",
                }
            ]
        try:
            contenu = _appel_llm(envoi)
        except ErreurAppelLLM:
            return extraire_secours(texte)
        try:
            return _valider(contenu)
        except (ValidationError, json.JSONDecodeError, TypeError, ValueError):
            continue
    raise ValueError("extraction invalide")


def _normalise(texte: str) -> str:
    brut = unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode().lower()
    return brut


def _format_fcfa(montant) -> str:
    return f"{int(round(montant)):,}".replace(",", " ") + " F"


_UNITES = {
    "zero": 0, "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5,
    "six": 6, "sept": 7, "huit": 8, "neuf": 9, "dix": 10, "onze": 11, "douze": 12,
    "treize": 13, "quatorze": 14, "quinze": 15, "seize": 16,
}
_DIZAINES = {
    "dix-huit": 18, "dix-neuf": 19, "vingt": 20, "trente": 30, "quarante": 40,
    "cinquante": 50, "soixante": 60, "quatre-vingts": 80, "quatre-vingt": 80,
}


_MOT_NOMBRE = (
    r"(?:dix-huit|dix-neuf|quatre-vingts|quatre-vingt|vingt|trente|quarante|"
    r"cinquante|soixante|onze|douze|treize|quatorze|quinze|seize|dix|neuf|huit|"
    r"sept|six|cinq|quatre|trois|deux|une|un)"
)


def _valeur_mot(mot: str | None) -> int:
    if not mot:
        return 0
    if mot in _DIZAINES:
        return _DIZAINES[mot]
    return sum(_UNITES.get(partie, 0) for partie in mot.split("-"))


def _nombre_lettres(texte: str) -> int | None:
    total = 0
    motif = rf"\b({_MOT_NOMBRE})(?:[-\s]+({_MOT_NOMBRE}))?\s+(mille|cents?)\b"
    for trouvaille in re.finditer(motif, texte):
        nombre = _valeur_mot(trouvaille.group(1)) + _valeur_mot(trouvaille.group(2))
        total += nombre * (1000 if trouvaille.group(3) == "mille" else 100)
    if total:
        return total
    motif_direct = rf"\b({_MOT_NOMBRE})(?:[-\s]+({_MOT_NOMBRE}))?\s+(?:francs?|fcfa|f)\b"
    trouvaille = re.search(motif_direct, texte)
    if trouvaille:
        return _valeur_mot(trouvaille.group(1)) + _valeur_mot(trouvaille.group(2))
    return None


def _montant_secours(texte: str) -> int | None:
    for motif in (
        r"\b(\d+(?:\s+\d+)*)\s*k\b",
        r"\b(\d+(?:\s+\d+)*)\s*(?:fcfa|francs?|f)\b",
    ):
        trouvaille = re.search(motif, texte)
        if trouvaille:
            montant = int(re.sub(r"\s+", "", trouvaille.group(1)))
            if re.search(r"\bk\b", trouvaille.group(0)):
                montant *= 1000
            if montant > 0:
                return montant

    trouvaille = re.search(r"\b\d{4,}\b", texte)
    if trouvaille:
        return int(trouvaille.group(0))
    if re.search(r"\b(mille|cents?|francs?|fcfa|f)\b", texte):
        return _nombre_lettres(texte)
    return None


def _quantite_secours(texte: str):
    nombres = r"(\d+|un|une|deux|trois|quatre|cinq|six|sept|huit|neuf|dix)"
    objets = r"(cartons?|sacs?|pieces?|kilos?|kg|metres?|lots?|paniers?)"
    trouvaille = re.search(r"\b" + nombres + r"\s+" + objets + r"\b", texte)
    if not trouvaille:
        return None, None
    brut = trouvaille.group(1)
    quantite = int(brut) if brut.isdigit() else _UNITES.get(brut, 0)
    unite = trouvaille.group(2)
    base = unite[:-1] if unite.endswith("s") else unite
    pluriel = base if base == "kg" else base + "s"
    return quantite, pluriel


def _question_ambiguite(montant: int, quantite: int, unite: str) -> str:
    return (
        f"{_format_fcfa(montant)}, c'est pour les {quantite} {unite} "
        f"ou pour chaque {unite[:-1] if unite.endswith('s') else unite} ?"
    )


def extraire_secours(texte: str) -> list:
    """Secours limité : mots-clés et chiffres, sans compréhension du langage."""
    normalise = _normalise(texte)
    montant = _montant_secours(normalise)
    if montant is None:
        return []

    if re.search(r"\b(vendu|vente|vends|vendre)\b", normalise):
        kind, label = "sale", "vente"
    elif re.search(r"\b(achete|achat|acheter)\b", normalise):
        kind, label = "purchase", "achat stock"
    elif re.search(r"\b(depense|transport|loyer|electricite|salaire|paye)\b", normalise):
        kind, label = "expense", "depense"
        for mot, libelle in (
            ("transport", "transport"),
            ("loyer", "loyer"),
            ("electricite", "electricite"),
            ("salaire", "salaire"),
        ):
            if mot in normalise:
                label = libelle
                break
    else:
        return []

    quantite, unite = _quantite_secours(normalise)
    ambigu = quantite is not None and quantite > 1
    if unite and kind != "expense":
        label = f"{label} {unite}"
    jour = "hier" if re.search(r"\bhier\b", normalise) else "aujourdhui"
    return [
        {
            "kind": kind,
            "label": label,
            "amount": montant,
            "quantity": float(quantite) if quantite is not None else None,
            "ambiguous": ambigu,
            "question": _question_ambiguite(montant, quantite, unite) if ambigu else None,
            "jour": jour,
        }
    ]
