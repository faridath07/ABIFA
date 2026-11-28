import os
from fastapi import APIRouter, Request, Response

router = APIRouter(prefix="/webhook")

@router.get("")
async def verify(request: Request):
    p = request.query_params
    if p.get("hub.mode") == "subscribe" and p.get("hub.verify_token") == os.getenv("VERIFY_TOKEN"):
        return Response(p.get("hub.challenge"), media_type="text/plain")
    return Response(status_code=403)

@router.post("")
async def receive(request: Request):
    data = await request.json()
    print(data)  # TODO ton collègue : signature, dédoublonnage, transcription...
    return {"ok": True}