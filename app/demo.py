import pathlib

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

MERCHANT_DEMO = "22990000001"
NOM_COMMERCANT = "Mama Adjoa"

router = APIRouter()
templates = Jinja2Templates(directory=str(pathlib.Path(__file__).parent / "templates"))


@router.get("/demo", response_class=HTMLResponse)
def demo(request: Request):
    return templates.TemplateResponse(
        request,
        "demo.html",
        {"merchant_phone": MERCHANT_DEMO, "nom_commercant": NOM_COMMERCANT},
    )
