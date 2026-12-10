"""WhatsApp Business Platform (Cloud API), официальный канал Meta.

Один номер Visumcenter. Meta шлёт все события на /webhooks/whatsapp и подписывает тело
(X-Hub-Signature-256 = sha256=HMAC(app secret, body)). Без секрета ничего не принимаем.
Логика взята из pilipandr770/WhatsAppBot (app/services/whatsapp_cloud.py) и упрощена под один номер.
"""
import hashlib
import hmac
import logging

import httpx

from . import config

log = logging.getLogger("visumcenter.whatsapp")
TEXT_LIMIT = 4096


def configured() -> bool:
    return bool(config.WHATSAPP_TOKEN and config.WHATSAPP_PHONE_NUMBER_ID and config.WHATSAPP_APP_SECRET)


def verify_signature(raw_body: bytes, header: str | None) -> bool:
    secret = config.WHATSAPP_APP_SECRET
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(header[len("sha256="):], expected)


def parse_messages(payload: dict) -> list[dict]:
    """Входящие сообщения из вебхука: [{wa_id, name, id, type, text}]. Статусы доставки пропускаем."""
    out = []
    for entry in payload.get("entry", []) if isinstance(payload, dict) else []:
        for change in entry.get("changes", []):
            value = change.get("value", {})
            if value.get("metadata", {}).get("phone_number_id") not in (None, config.WHATSAPP_PHONE_NUMBER_ID):
                continue
            names = {c.get("wa_id"): c.get("profile", {}).get("name", "") for c in value.get("contacts", [])}
            for m in value.get("messages", []):
                kind = m.get("type", "")
                text = ""
                if kind == "text":
                    text = m.get("text", {}).get("body", "")
                elif kind == "button":
                    text = m.get("button", {}).get("text", "")
                elif kind == "interactive":
                    i = m.get("interactive", {})
                    text = (i.get("button_reply") or i.get("list_reply") or {}).get("title", "")
                out.append({
                    "wa_id": str(m.get("from", "")), "name": names.get(m.get("from"), "")[:120],
                    "id": str(m.get("id", "")), "type": kind, "text": text[:4000],
                })
    return out


def send_text(to_wa_id: str, text: str) -> bool:
    """Отправить текст. Свободный текст доставляется только в течение 24 часов после сообщения клиента;
    позже нужен одобренный шаблон (уведомления о статусе — следующий шаг)."""
    if not configured():
        log.warning("WhatsApp не настроен, сообщение не отправлено")
        return False
    try:
        r = httpx.post(
            f"https://graph.facebook.com/{config.WHATSAPP_GRAPH_VERSION}/{config.WHATSAPP_PHONE_NUMBER_ID}/messages",
            headers={"Authorization": f"Bearer {config.WHATSAPP_TOKEN}"},
            json={"messaging_product": "whatsapp", "recipient_type": "individual", "to": to_wa_id,
                  "type": "text", "text": {"preview_url": False, "body": text[:TEXT_LIMIT]}},
            timeout=20,
        )
    except httpx.HTTPError as e:
        log.error("WhatsApp: сеть: %s", e)
        return False
    if r.status_code >= 400:
        log.error("WhatsApp: %s %s", r.status_code, r.text[:300])
        return False
    return True
