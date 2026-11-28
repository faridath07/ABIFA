import html
import io
import os

import qrcode
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

VERT = colors.HexColor("#14532D")
CLAIR = colors.HexColor("#EEF4F0")
GRIS = colors.HexColor("#4C5E54")


def _fcfa(valeur) -> str:
    return f"{int(round(valeur)):,}".replace(",", " ") + " FCFA"


def _pourcentage(valeur) -> str:
    return f"{int(round(float(valeur) * 100))} %"


def _table(lignes, largeurs, petite=False):
    tableau = Table(lignes, colWidths=largeurs, hAlign="LEFT")
    taille = 7.5 if petite else 9
    tableau.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), VERT),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), taille),
                ("LEADING", (0, 0), (-1, -1), taille + 3),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#C7D5CC")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, CLAIR]),
            ]
        )
    )
    return tableau


def generer_pdf(statement: dict, token: str) -> bytes:
    resume = statement.get("summary", {})
    base = (os.getenv("BASE_URL") or "http://127.0.0.1:8000").rstrip("/")
    url = f"{base}/verif/{token}"

    tampon = io.BytesIO()
    largeur, _ = A4
    marge = 18 * mm
    largeur_utile = largeur - 2 * marge
    document = SimpleDocTemplate(
        tampon,
        pagesize=A4,
        leftMargin=marge,
        rightMargin=marge,
        topMargin=16 * mm,
        bottomMargin=14 * mm,
        title="Relevé d'activité",
    )

    titre = ParagraphStyle("titre", fontName="Helvetica-Bold", fontSize=18, leading=22, textColor=VERT)
    sous_titre = ParagraphStyle("sous", fontName="Helvetica-Bold", fontSize=11, leading=15, spaceAfter=2)
    normal = ParagraphStyle("normal", fontName="Helvetica", fontSize=9, leading=12, alignment=TA_LEFT)
    bandeau_style = ParagraphStyle("bandeau", fontName="Helvetica-Bold", fontSize=9, leading=12, textColor=VERT)

    elements = [
        Paragraph("Relevé d'activité", titre),
        Paragraph(html.escape(f"{resume.get('nom', '')} — {resume.get('metier', '')}"), sous_titre),
        Paragraph(
            html.escape(f"Période : du {resume.get('debut', '')} au {resume.get('fin', '')}"),
            normal,
        ),
        Spacer(1, 5 * mm),
    ]

    part_sms = _pourcentage(resume.get("part_recoupee", 0))
    bandeau = Table(
        [
            [
                Paragraph(
                    "Relevé déclaratif, non certifié. Données saisies par le commerçant, "
                    f"{part_sms} recoupées par SMS.",
                    bandeau_style,
                )
            ]
        ],
        colWidths=[largeur_utile],
    )
    bandeau.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), CLAIR),
                ("LINEBEFORE", (0, 0), (0, -1), 3, VERT),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    elements.extend([bandeau, Spacer(1, 5 * mm)])

    lignes = [
        ["Indicateur", "Valeur"],
        ["Ventes", _fcfa(resume.get("ventes", 0))],
        ["Achats", _fcfa(resume.get("achats", 0))],
        ["Dépenses", _fcfa(resume.get("depenses", 0))],
        ["Solde", _fcfa(resume.get("solde", 0))],
        ["Jours renseignés", f"{resume.get('jours_renseignes', 0)} sur {resume.get('nb_jours_periode', 0)}"],
        ["Régularité", _pourcentage(resume.get("regularite", 0))],
        ["Part recoupée par SMS", part_sms],
    ]
    elements.extend([_table(lignes, [75 * mm, largeur_utile - 75 * mm]), Spacer(1, 5 * mm)])

    hebdo = resume.get("detail_hebdo")
    if hebdo:
        lignes_hebdo = [["Semaine", "Période", "Ventes", "Achats", "Dépenses", "Solde"]]
        for semaine in hebdo:
            lignes_hebdo.append(
                [
                    str(semaine.get("semaine", "")),
                    f"{str(semaine.get('debut', ''))[5:]} au {str(semaine.get('fin', ''))[5:]}",
                    _fcfa(semaine.get("ventes", 0)),
                    _fcfa(semaine.get("achats", 0)),
                    _fcfa(semaine.get("depenses", 0)),
                    _fcfa(semaine.get("solde", 0)),
                ]
            )
        elements.extend(
            [
                Paragraph("Détail par semaine", sous_titre),
                _table(
                    lignes_hebdo,
                    [18 * mm, 34 * mm, 28 * mm, 28 * mm, 28 * mm, 28 * mm],
                    petite=True,
                ),
                Spacer(1, 5 * mm),
            ]
        )

    qr = qrcode.QRCode(box_size=6, border=1)
    qr.add_data(url)
    qr.make(fit=True)
    image_qr = qr.make_image(fill_color="black", back_color="white")
    flux = io.BytesIO()
    image_qr.save(flux, format="PNG")
    flux.seek(0)
    image = Image(flux, width=38 * mm, height=38 * mm)

    dates = Paragraph(
        "Généré le "
        + html.escape(str(statement.get("generated_at", ""))[:10])
        + ". Expire le "
        + html.escape(str(statement.get("expires_at", ""))[:10])
        + ".<br/>Scannez le QR pour comparer avec la version enregistrée.",
        normal,
    )
    pied = Table([[image, dates]], colWidths=[42 * mm, largeur_utile - 42 * mm], hAlign="LEFT")
    pied.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TEXTCOLOR", (1, 0), (1, 0), GRIS),
            ]
        )
    )
    elements.append(pied)

    document.build(elements)
    return tampon.getvalue()
