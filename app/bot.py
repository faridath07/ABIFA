import datetime
import os
import re
import unicodedata
import uuid

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from . import db, extraction, moteur, pdf, statements, stt

router = APIRouter()

MERCHANT_PAR_DEFAUT = "22990000001"
PENDING = {}
DUREE_PENDING = datetime.timedelta(minutes=30)
CONFIRME = {"oui", "c est bon", "ok", "d accord", "exact"}
REFUS = {"non", "annule"}


def _maintenant() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _nettoyer_pending():
    maintenant = _maintenant()
    for identifiant, attente in list(PENDING.items()):
        if attente["expire_a"] <= maintenant:
            del PENDING[identifiant]


def _merchant(telephone) -> str:
    telephone = str(telephone or MERCHANT_PAR_DEFAUT).strip() or MERCHANT_PAR_DEFAUT
    conn = db.get_conn()
    try:
        ligne = conn.execute(
            "SELECT id FROM merchants WHERE phone = ?", (telephone,)
        ).fetchone()
        if ligne is not None:
            return ligne["id"]
        identifiant = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO merchants (id, phone, name, language, consent_mfi)
               VALUES (?, ?, 'Commerçant', 'fr', 0)""",
            (identifiant, telephone),
        )
        conn.commit()
        return identifiant
    finally:
        conn.close()


def _fmt(valeur) -> str:
    return f"{int(round(valeur)):,}".replace(",", " ")


def _normalise(texte: str) -> str:
    brut = unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", brut).strip()


def _operations_nettoyees(operations: list) -> list:
    resultat = []
    for operation in operations:
        jour = operation.get("jour", "aujourdhui")
        resultat.append(
            {
                "kind": operation.get("kind"),
                "label": str(operation.get("label") or "opération").strip(),
                "amount": int(operation.get("amount", 0)),
                "quantity": operation.get("quantity"),
                "ambiguous": bool(operation.get("ambiguous", False)),
                "question": operation.get("question"),
                "jour": jour if jour in ("aujourdhui", "hier") else "aujourdhui",
            }
        )
    return resultat


def _message_operations(operations: list) -> str:
    lignes = []
    for operation in operations:
        quantite = operation.get("quantity")
        prefixe = f"{int(quantite)} " if quantite and float(quantite) > 1 else ""
        lignes.append(f"{prefixe}{operation['label']}, {_fmt(operation['amount'])} F")
    return "J'ai compris :\n" + "\n".join(lignes) + "\nC'est bon ?"


def _message_question(operations: list) -> str:
    questions = [
        operation["question"]
        for operation in operations
        if operation.get("ambiguous") and operation.get("question")
    ]
    return " ".join(questions) if questions else "Pouvez-vous préciser le montant ?"


def _bilan_phrase(merchant_id: str) -> str:
    fin = datetime.date.today()
    debut = fin - datetime.timedelta(days=6)
    bilan = moteur.calculer_bilan(merchant_id, debut.isoformat(), fin.isoformat())
    return (
        f"Sur les 7 derniers jours : ventes {_fmt(bilan['ventes'])} F, "
        f"achats {_fmt(bilan['achats'])} F, dépenses {_fmt(bilan['depenses'])} F. "
        f"Solde : {_fmt(bilan['solde'])} F."
    )


def _reponse(transcript, operations, message, pending_id):
    return {
        "transcript": transcript,
        "operations": operations,
        "message": message,
        "pending_id": pending_id,
    }


def _creer_pending(merchant_id, operations, transcript, identifiant=None) -> str:
    identifiant = identifiant or str(uuid.uuid4())
    PENDING[identifiant] = {
        "merchant_id": merchant_id,
        "operations": operations,
        "transcript": transcript,
        "expire_a": _maintenant() + DUREE_PENDING,
    }
    return identifiant


def _confirmer(identifiant, accepte):
    if not isinstance(identifiant, str):
        return JSONResponse(
            {"message": "Cette demande a expiré, redites-la."}, status_code=404
        )
    attente = PENDING.get(identifiant)
    if attente is None:
        return JSONResponse(
            {"message": "Cette demande a expiré, redites-la."}, status_code=404
        )
    if not accepte:
        del PENDING[identifiant]
        return {"message": "D'accord, j'annule. Redites-moi la vente.", "saved": 0}

    aujourd_hui = datetime.date.today()
    try:
        for operation in attente["operations"]:
            jour = (
                aujourd_hui
                if operation.get("jour", "aujourdhui") == "aujourdhui"
                else aujourd_hui - datetime.timedelta(days=1)
            )
            moteur.ajouter_operation(
                {
                    "merchant_id": attente["merchant_id"],
                    "kind": operation["kind"],
                    "label": operation["label"],
                    "amount": operation["amount"],
                    "quantity": operation.get("quantity"),
                    "occurred_on": jour.isoformat(),
                    "source": "voice",
                    "proof": "declared",
                    "is_correction": False,
                    "transcript": attente["transcript"],
                }
            )
    except ValueError as exc:
        PENDING.pop(identifiant, None)
        return JSONResponse(
            {"message": str(exc) or "opération invalide"}, status_code=400
        )

    bilan = moteur.calculer_bilan(
        attente["merchant_id"], aujourd_hui.isoformat(), aujourd_hui.isoformat()
    )
    del PENDING[identifiant]
    return {
        "message": f"C'est enregistré. Solde du jour : {_fmt(bilan['solde'])} F.",
        "saved": len(attente["operations"]),
    }


def traiter_texte(texte, merchant_phone=MERCHANT_PAR_DEFAUT, pending_id=None):
    _nettoyer_pending()
    if not isinstance(pending_id, str):
        pending_id = None
    transcript = texte if isinstance(texte, str) else ""
    normalise = _normalise(transcript)

    if "solde" in normalise or "resume" in normalise:
        merchant_id = _merchant(merchant_phone)
        return _reponse(transcript, [], _bilan_phrase(merchant_id), None)

    attente = PENDING.get(pending_id) if pending_id else None
    if attente is not None and normalise in CONFIRME:
        return _confirmer(pending_id, True)
    if attente is not None and normalise in REFUS:
        return _confirmer(pending_id, False)

    try:
        operations_dites = extraction.extraire(
            transcript, attente["operations"] if attente else None
        )
    except ValueError:
        return _reponse(
            transcript,
            [],
            "Je n'ai pas compris, pouvez-vous répéter ?",
            pending_id if attente else None,
        )

    operations = _operations_nettoyees(operations_dites)
    merchant_id = attente["merchant_id"] if attente else _merchant(merchant_phone)
    if not operations:
        return _reponse(
            transcript,
            [],
            "Je n'ai pas trouvé de montant, pouvez-vous répéter ?",
            pending_id if attente else None,
        )

    identifiant = _creer_pending(
        merchant_id, operations, transcript, pending_id if attente else None
    )
    if any(operation["ambiguous"] for operation in operations):
        return _reponse(transcript, operations, _message_question(operations), identifiant)
    return _reponse(transcript, operations, _message_operations(operations), identifiant)


@router.get("/webhook")
async def verify(request: Request):
    _nettoyer_pending()
    p = request.query_params
    if p.get("hub.mode") == "subscribe" and p.get("hub.verify_token") == os.getenv(
        "VERIFY_TOKEN"
    ):
        return Response(p.get("hub.challenge"), media_type="text/plain")
    return Response(status_code=403)


@router.post("/webhook")
async def receive(request: Request):
    _nettoyer_pending()
    data = await request.json()
    print(data)
    return {"ok": True}


@router.post("/audio")
async def audio(request: Request):
    _nettoyer_pending()
    form = await request.form()
    fichier = form.get("file")
    if fichier is None:
        return JSONResponse(
            {
                "transcript": "",
                "operations": [],
                "message": "Je n'ai pas compris l'audio, pouvez-vous répéter ?",
                "pending_id": None,
            }
        )
    contenu = await fichier.read()
    nom = getattr(fichier, "filename", None) or "note.webm"
    try:
        transcription = stt.transcrire(contenu, nom_fichier=nom)
    except (ValueError, RuntimeError):
        return JSONResponse(
            {
                "transcript": "",
                "operations": [],
                "message": "Je n'ai pas compris l'audio, pouvez-vous répéter ?",
                "pending_id": None,
            }
        )
    return traiter_texte(
        transcription,
        form.get("merchant_phone") or MERCHANT_PAR_DEFAUT,
        form.get("pending_id") or None,
    )


@router.post("/text")
async def texte(request: Request):
    _nettoyer_pending()
    donnees = await request.json()
    return traiter_texte(
        donnees.get("text", ""),
        donnees.get("merchant_phone") or MERCHANT_PAR_DEFAUT,
        donnees.get("pending_id") or None,
    )


@router.post("/confirm")
async def confirm(request: Request):
    _nettoyer_pending()
    donnees = await request.json()
    return _confirmer(donnees.get("pending_id"), bool(donnees.get("accepted")))


@router.get("/bilan")
async def bilan(request: Request):
    _nettoyer_pending()
    merchant_id = _merchant(
        request.query_params.get("merchant_phone") or MERCHANT_PAR_DEFAUT
    )
    fin = datetime.date.today()
    debut = fin - datetime.timedelta(days=6)
    resultat = moteur.calculer_bilan(merchant_id, debut.isoformat(), fin.isoformat())
    resultat["debut"] = debut.isoformat()
    resultat["fin"] = fin.isoformat()
    return resultat


@router.post("/releve")
async def releve(request: Request):
    _nettoyer_pending()
    donnees = await request.json()
    merchant_id = _merchant(
        donnees.get("merchant_phone") or MERCHANT_PAR_DEFAUT
    )
    fin = datetime.date.today()
    debut = fin - datetime.timedelta(days=41)
    try:
        token = statements.creer_releve(
            merchant_id,
            debut.isoformat(),
            fin.isoformat(),
            sections_optionnelles=["detail_hebdo"],
        )
    except ValueError as exc:
        return JSONResponse({"message": str(exc)}, status_code=400)
    return {"url": f"/verif/{token}", "pdf_url": f"/releve.pdf?token={token}"}


@router.get("/releve.pdf")
async def releve_pdf(request: Request):
    _nettoyer_pending()
    token = request.query_params.get("token")
    etat = statements.get_statement(token) if token else None
    if etat is None or not etat["valide"]:
        return JSONResponse(
            {"message": "Relevé non valide ou expiré"}, status_code=404
        )
    contenu = pdf.generer_pdf(etat, token)
    return Response(contenu, media_type="application/pdf")
