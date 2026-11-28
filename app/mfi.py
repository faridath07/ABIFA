import datetime
import os
import pathlib
import secrets

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from .statements import get_statement, lister_commercants_consentants

router = APIRouter()
templates = Jinja2Templates(directory=str(pathlib.Path(__file__).parent / "templates"))

COOKIE = "mfi_session"
SESSIONS = set()


def _fcfa(valeur) -> str:
    return f"{round(valeur):,}".replace(",", " ")


templates.env.filters["fcfa"] = _fcfa


def _mot_de_passe() -> str:
    return (os.getenv("MFI_PASSWORD") or "").strip()


def _non_configure() -> PlainTextResponse:
    return PlainTextResponse("Accès non configuré", status_code=503)


@router.get("/verif/{token}", response_class=HTMLResponse)
def verif(request: Request, token: str):
    etat = get_statement(token)
    if etat is None or not etat["valide"]:
        contexte = {"valide": False}
    else:
        contexte = {
            "valide": True,
            "summary": etat["summary"],
            "optional_sections": etat["optional_sections"],
            "generated_at": etat["generated_at"],
            "expires_at": etat["expires_at"],
        }
    return templates.TemplateResponse(request, "verif.html", contexte)


@router.get("/mfi/login", response_class=HTMLResponse)
def mfi_login(request: Request):
    if not _mot_de_passe():
        return _non_configure()
    return templates.TemplateResponse(request, "mfi_login.html", {"erreur": None})


@router.post("/mfi/login", response_class=HTMLResponse)
async def mfi_login_post(request: Request):
    mot_de_passe = _mot_de_passe()
    if not mot_de_passe:
        return _non_configure()
    form = await request.form()
    saisi = form.get("password", "")
    if not isinstance(saisi, str) or not secrets.compare_digest(
        saisi.encode(), mot_de_passe.encode()
    ):
        return templates.TemplateResponse(
            request, "mfi_login.html", {"erreur": "Mot de passe incorrect."}
        )
    session = secrets.token_urlsafe(32)
    SESSIONS.add(session)
    reponse = RedirectResponse("/mfi", status_code=303)
    reponse.set_cookie(COOKIE, session, httponly=True, samesite="lax", path="/mfi")
    return reponse


@router.get("/mfi/logout")
def mfi_logout(request: Request):
    session = request.cookies.get(COOKIE)
    if session:
        SESSIONS.discard(session)
    reponse = RedirectResponse("/mfi/login", status_code=303)
    reponse.delete_cookie(COOKIE, path="/mfi")
    return reponse


@router.get("/mfi", response_class=HTMLResponse)
def mfi(request: Request):
    if not _mot_de_passe():
        return _non_configure()
    if request.cookies.get(COOKIE) not in SESSIONS:
        return RedirectResponse("/mfi/login", status_code=303)

    fin = datetime.date.today()
    debut = fin - datetime.timedelta(days=41)
    commercants = lister_commercants_consentants(debut.isoformat(), fin.isoformat())
    return templates.TemplateResponse(request, "mfi.html", {"commercants": commercants})
