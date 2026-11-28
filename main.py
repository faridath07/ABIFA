from fastapi import FastAPI, UploadFile, File
from fastapi.responses import FileResponse

app = FastAPI()


@app.get("/")
def accueil():
    return FileResponse("index.html")


@app.post("/audio")
async def recevoir_audio(fichier: UploadFile = File(...)):
    contenu = await fichier.read()
    return {"octets_recus": len(contenu), "message": "Audio bien reçu"}