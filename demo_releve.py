import datetime
import os

from dotenv import load_dotenv

from app import db
from app.statements import creer_releve, lister_commercants_consentants

load_dotenv()

BASE_URL = os.getenv("BASE_URL", "http://127.0.0.1:8000").rstrip("/")


def main():
    db.init_db()
    fin = datetime.date.today()
    debut = fin - datetime.timedelta(days=41)
    debut_texte, fin_texte = debut.isoformat(), fin.isoformat()

    conn = db.get_conn()
    try:
        ids = {
            ligne["name"]: ligne["id"]
            for ligne in conn.execute("SELECT id, name FROM merchants WHERE consent_mfi = 1")
        }
    finally:
        conn.close()

    for marchand in lister_commercants_consentants(debut_texte, fin_texte):
        token = creer_releve(
            ids[marchand["nom"]],
            debut_texte,
            fin_texte,
            sections_optionnelles=["detail_hebdo"],
        )
        print(f"{BASE_URL}/verif/{token}")


if __name__ == "__main__":
    main()
