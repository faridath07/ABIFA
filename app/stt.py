import os

import httpx


def transcrire(chemin_ou_octets, nom_fichier="note.webm", langue="fr") -> str:
    cle = os.getenv("STT_API_KEY") or ""
    base = (os.getenv("STT_BASE_URL") or "").rstrip("/")
    modele = os.getenv("STT_MODEL") or ""
    if not cle:
        raise ValueError("clé STT manquante")
    if not base or not modele:
        raise RuntimeError("service STT non configuré")

    if isinstance(chemin_ou_octets, (bytes, bytearray)):
        contenu = bytes(chemin_ou_octets)
    else:
        try:
            with open(chemin_ou_octets, "rb") as fichier:
                contenu = fichier.read()
        except OSError as exc:
            raise RuntimeError("audio illisible") from exc

    try:
        reponse = httpx.post(
            f"{base}/audio/transcriptions",
            headers={"Authorization": f"Bearer {cle}"},
            data={"model": modele, "language": langue, "response_format": "json"},
            files={"file": (nom_fichier, contenu)},
            timeout=60.0,
        )
        reponse.raise_for_status()
        donnees = reponse.json()
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        raise RuntimeError("échec de la transcription") from exc

    texte = donnees.get("text", "") if isinstance(donnees, dict) else ""
    if not isinstance(texte, str) or not texte.strip():
        raise RuntimeError("audio inaudible")
    return texte.strip()
