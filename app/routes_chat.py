"""Виджет диалога на сайте и вебхук WhatsApp Cloud API. Оба канала пишут в одну таблицу диалогов."""
import json
import logging

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import chat, config, dialogs, security, whatsapp
from .db import SessionLocal, get_db
from .models import ChatMessage, Conversation, User
from .pii import detect_pii
from .web import client_ip, csrf_guard, optional_user

log = logging.getLogger("visumcenter.chat")
router = APIRouter()


def _status_payload(conv: Conversation | None) -> dict:
    return {"status": conv.status if conv else "bot"}


@router.get("/api/chat")
def chat_history(request: Request, after: int = 0, user: User | None = Depends(optional_user), db: Session = Depends(get_db)):
    conv = dialogs.web_conversation(db, request, user, create=False)
    db.commit()
    if conv is None:
        return {"status": "bot", "messages": []}
    msgs = [m for m in conv.messages if m.id > after][-100:]
    return {**_status_payload(conv), "messages": [dialogs.serialize(m) for m in msgs]}


async def _json_text(request: Request, limit: int = 2000) -> str | None:
    try:
        payload = await request.json()
    except ValueError:
        return None
    text = str(payload.get("message", "")).strip() if isinstance(payload, dict) else ""
    return text if 0 < len(text) <= limit else None


@router.post("/api/chat", dependencies=[Depends(csrf_guard)])
async def chat_send(request: Request, user: User | None = Depends(optional_user), db: Session = Depends(get_db)):
    if not security.public_chat_limiter.allow(client_ip(request)):
        return JSONResponse({"error": "rate"}, status_code=429)
    text = await _json_text(request)
    if text is None:
        return JSONResponse({"error": "bad request"}, status_code=400)
    if user is None and detect_pii(text):
        # без входа персональные данные не сохраняем: просим войти или написать в WhatsApp
        lang = chat.detect_lang(text)
        return {"status": "bot", "messages": [], "notice": chat.PII_WARNING[lang]}
    conv = dialogs.web_conversation(db, request, user, create=True)
    new = dialogs.handle_client_text(db, conv, text)
    db.commit()
    return {**_status_payload(conv), "messages": [dialogs.serialize(m) for m in new]}


@router.post("/api/chat/handoff", dependencies=[Depends(csrf_guard)])
def chat_handoff(request: Request, user: User | None = Depends(optional_user), db: Session = Depends(get_db)):
    conv = dialogs.web_conversation(db, request, user, create=True)
    new = [] if conv.status in ("waiting", "operator") else [dialogs.handoff(db, conv)]
    db.commit()
    return {**_status_payload(conv), "messages": [dialogs.serialize(m) for m in new]}


# ---------- WhatsApp Cloud API ----------

@router.get("/webhooks/whatsapp")
def whatsapp_verify(request: Request):
    """Проверка вебхука при подключении в Meta: вернуть hub.challenge, если токен совпал."""
    q = request.query_params
    if (config.WHATSAPP_VERIFY_TOKEN and q.get("hub.mode") == "subscribe"
            and q.get("hub.verify_token") == config.WHATSAPP_VERIFY_TOKEN):
        return PlainTextResponse(q.get("hub.challenge", ""))
    return Response(status_code=403)


def _process_whatsapp(messages: list[dict]) -> None:
    """Обработка после ответа 200: Meta ждёт ответа быстро, а бот может думать несколько секунд."""
    with SessionLocal() as db:
        for m in messages:
            if not m["wa_id"] or (m["id"] and db.scalar(select(ChatMessage.id).where(ChatMessage.external_id == m["id"]))):
                continue  # повтор того же события
            conv = db.scalar(select(Conversation).where(Conversation.wa_id == m["wa_id"]))
            if conv is None:
                conv = Conversation(channel="whatsapp", wa_id=m["wa_id"], contact_name=m["name"])
                db.add(conv)
                db.flush()
            elif m["name"] and not conv.contact_name:
                conv.contact_name = m["name"]
            if m["text"]:
                new = dialogs.handle_client_text(db, conv, m["text"], external_id=m["id"] or None)
            else:
                # фото, документ, голос: не храним вложение в переписке, просим загрузить в кабинет
                new = [dialogs.add(db, conv, "client", f"[{m['type'] or 'вложение'}]", external_id=m["id"] or None)]
                if conv.status == "bot":
                    new.append(dialogs.add(db, conv, "bot", dialogs.system_text("media", conv.lang)))
            db.commit()
            for msg in new:
                if msg.role in ("bot", "system"):
                    whatsapp.send_text(conv.wa_id, msg.body)


@router.post("/webhooks/whatsapp")
async def whatsapp_webhook(request: Request, background: BackgroundTasks):
    raw = await request.body()
    if not whatsapp.verify_signature(raw, request.headers.get("x-hub-signature-256")):
        return Response(status_code=403)
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        return Response(status_code=400)
    messages = whatsapp.parse_messages(payload)
    if messages:
        background.add_task(_process_whatsapp, messages)
    return {"ok": True}
