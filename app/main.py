from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI
from app.db import init_db
from app import bot, mfi
from app import demo

init_db()
app = FastAPI(title="Banquier Vocal")
app.include_router(bot.router)   # webhook WhatsApp (ton collègue)
app.include_router(mfi.router)   # pages microfinance (toi)
app.include_router(demo.router)

@app.get("/health")
def health():
    return {"ok": True}