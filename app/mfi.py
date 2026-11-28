import pathlib
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

router = APIRouter()
templates = Jinja2Templates(directory=str(pathlib.Path(__file__).parent / "templates"))

@router.get("/verif/{token}", response_class=HTMLResponse)
def verif(request: Request, token: str):
    return templates.TemplateResponse(request, "verif.html", {"token": token})

@router.get("/mfi", response_class=HTMLResponse)
def mfi(request: Request):
    return templates.TemplateResponse(request, "mfi.html", {})