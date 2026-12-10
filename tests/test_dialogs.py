"""Виджет диалога, входящие сотрудников и вебхук WhatsApp."""
import hashlib
import hmac
import json
import uuid

import pytest
from sqlalchemy import select

from app import chat, config, voice, whatsapp
from app.db import SessionLocal
from app.models import ChatMessage, Conversation

from .conftest import PASSWORD
from .test_admin import _admin, _login


def _send(s, text):
    return s.post_json("/api/chat", {"message": text})


def test_widget_bot_answers_and_keeps_history(make_session):
    s = make_session()
    r = _send(s, "Сколько стоит виза в Индию?")
    assert r.status_code == 200
    data = r.json()
    roles = [m["role"] for m in data["messages"]]
    assert roles == ["client", "bot"] and data["status"] == "bot"
    assert "/visa/india" in data["messages"][1]["body"]
    hist = s.c.get("/api/chat").json()
    assert [m["id"] for m in hist["messages"]] == [m["id"] for m in data["messages"]]
    # другой браузер чужую переписку не видит
    assert make_session().c.get("/api/chat").json()["messages"] == []


def test_widget_requires_csrf_and_valid_body(make_session):
    s = make_session()
    assert s.c.post("/api/chat", json={"message": "hi"}).status_code == 403
    assert s.post_json("/api/chat", {"message": ""}).status_code == 400
    assert s.post_json("/api/chat", {"message": "x" * 2001}).status_code == 400


def test_widget_blocks_pii_from_anonymous(make_session):
    s = make_session()
    r = _send(s, "Мой паспорт 123456789, IBAN DE89370400440532013000")
    assert r.status_code == 200 and r.json()["messages"] == [] and r.json()["notice"]
    with SessionLocal() as db:
        assert not db.scalar(select(ChatMessage.id).where(ChatMessage.body.like("%DE89370400440532013000%")))


def test_handoff_operator_reply_and_back_to_bot(make_session):
    client = make_session()
    _send(client, "Здравствуйте")
    r = _send(client, "Позовите оператора, пожалуйста")
    assert r.json()["status"] == "waiting"
    assert r.json()["messages"][-1]["role"] == "system"
    # пока ждём сотрудника, бот молчит, а подтверждение не повторяется на каждое сообщение
    r1 = _send(client, "Мне нужно срочно")
    r2 = _send(client, "Ещё вопрос")
    assert [m["role"] for m in r1.json()["messages"]] == ["client"]
    assert [m["role"] for m in r2.json()["messages"]] == ["client"]

    admin = _admin(make_session)
    page = admin.c.get("/admin/inbox")
    assert page.status_code == 200 and "Ещё вопрос" in page.text
    with SessionLocal() as db:
        conv_id = db.scalar(select(ChatMessage.conversation_id).where(ChatMessage.body == "Ещё вопрос"))
    assert admin.c.get("/admin/inbox/count").json()["waiting"] >= 1

    r = admin.post_form(f"/admin/inbox/{conv_id}/reply", {"body": "Добрый день, я помогу"}, token_from=f"/admin/inbox/{conv_id}")
    assert r.status_code == 303
    last = max(m["id"] for m in r2.json()["messages"])
    poll = client.c.get(f"/api/chat?after={last}").json()
    assert poll["status"] == "operator"
    assert [m["role"] for m in poll["messages"]] == ["operator"]

    admin.post_form(f"/admin/inbox/{conv_id}/action", {"do": "bot"}, token_from=f"/admin/inbox/{conv_id}")
    assert client.c.get("/api/chat").json()["status"] == "bot"
    assert [m["role"] for m in _send(client, "Спасибо").json()["messages"]] == ["client", "bot"]


def test_inbox_hidden_from_clients(make_session):
    s = make_session()
    email = f"c-{uuid.uuid4().hex[:8]}@example.com"
    s.register(email)
    assert s.c.get("/admin/inbox").status_code == 404
    assert s.c.get("/admin/inbox/count").status_code == 404
    assert make_session().c.get("/admin/inbox").status_code in (303, 401)


def test_chat_links_to_account_and_is_deleted_with_it(make_session):
    s = make_session()
    _send(s, "Вопрос до регистрации")
    email = f"c-{uuid.uuid4().hex[:8]}@example.com"
    s.register(email)
    _send(s, "Вопрос после регистрации")
    with SessionLocal() as db:
        conv = db.scalar(select(Conversation).join(ChatMessage).where(ChatMessage.body == "Вопрос после регистрации"))
        assert conv.user_id is not None
        assert any(m.body == "Вопрос до регистрации" for m in conv.messages)
        conv_id = conv.id
    r = s.post_form("/account/delete", {"password": PASSWORD}, token_from="/account")
    assert r.status_code == 303
    with SessionLocal() as db:
        assert db.get(Conversation, conv_id) is None


# ---------- WhatsApp ----------

@pytest.fixture
def wa(monkeypatch):
    monkeypatch.setattr(config, "WHATSAPP_APP_SECRET", "test-secret")
    monkeypatch.setattr(config, "WHATSAPP_TOKEN", "test-token")
    monkeypatch.setattr(config, "WHATSAPP_PHONE_NUMBER_ID", "111")
    monkeypatch.setattr(config, "WHATSAPP_VERIFY_TOKEN", "verify-me")
    sent = []
    monkeypatch.setattr(whatsapp, "send_text", lambda to, text: sent.append((to, text)) or True)
    return sent


def _payload(wa_id, text, msg_id=None, kind="text"):
    m = {"from": wa_id, "id": msg_id or f"wamid.{uuid.uuid4().hex}", "type": kind}
    if kind == "text":
        m["text"] = {"body": text}
    return {"entry": [{"changes": [{"value": {
        "metadata": {"phone_number_id": "111"},
        "contacts": [{"wa_id": wa_id, "profile": {"name": "Ivan"}}],
        "messages": [m],
    }}]}]}


def _post_wa(s, payload, secret="test-secret"):
    raw = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return s.c.post("/webhooks/whatsapp", content=raw, headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"})


def test_whatsapp_verify_challenge(make_session, wa):
    c = make_session().c
    ok = c.get("/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "42"})
    assert ok.status_code == 200 and ok.text == "42"
    bad = c.get("/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "42"})
    assert bad.status_code == 403


def test_whatsapp_rejects_bad_signature(make_session, wa):
    s = make_session()
    assert _post_wa(s, _payload("4915100000001", "hi"), secret="wrong").status_code == 403
    assert s.c.post("/webhooks/whatsapp", json=_payload("4915100000001", "hi")).status_code == 403
    assert wa == []


def test_whatsapp_bot_reply_dedup_and_operator(make_session, wa):
    s = make_session()
    wa_id = "49151" + uuid.uuid4().hex[:7].translate(str.maketrans("abcdef", "123456"))
    p = _payload(wa_id, "Виза в Египет сколько стоит?", msg_id=f"wamid.{uuid.uuid4().hex}")
    assert _post_wa(s, p).status_code == 200
    assert _post_wa(s, p).status_code == 200  # Meta повторила событие
    assert len(wa) == 1 and wa[0][0] == wa_id
    assert "localhost" in wa[0][1] or "/visa/egypt" in wa[0][1]
    with SessionLocal() as db:
        conv = db.scalar(select(Conversation).where(Conversation.wa_id == wa_id))
        assert conv.contact_name == "Ivan" and [m.role for m in conv.messages] == ["client", "bot"]
        conv_id = conv.id

    # фото: вложение не храним, просим загрузить в кабинет
    _post_wa(s, _payload(wa_id, "", kind="image"))
    assert "/cabinet" in wa[-1][1]

    admin = _admin(make_session)
    admin.post_form(f"/admin/inbox/{conv_id}/reply", {"body": "Здравствуйте, Иван!"}, token_from=f"/admin/inbox/{conv_id}")
    assert wa[-1] == (wa_id, "Здравствуйте, Иван!")
    # пока диалог у сотрудника, бот в WhatsApp не отвечает
    n = len(wa)
    _post_wa(s, _payload(wa_id, "Спасибо"))
    assert len(wa) == n


def test_detect_lang():
    assert chat.detect_lang("Сколько стоит виза?") == "ru"
    assert chat.detect_lang("How much is a visa for India?") == "en"
    assert chat.detect_lang("Was kostet ein Visum für Indien?") == "de"
    assert chat.detect_lang("👍") == "de"


def test_english_client_gets_english_service_texts(make_session):
    s = make_session()
    r = _send(s, "Can I talk to a human please?")
    assert r.json()["status"] == "waiting"
    assert "staff" in r.json()["messages"][-1]["body"]


def test_widget_voice_is_transcribed_not_stored(make_session, monkeypatch):
    monkeypatch.setattr(config, "WHISPER_BACKEND", "local")
    monkeypatch.setattr(voice, "_local", lambda audio: "Wie viel kostet ein Visum für Indien?")
    s = make_session()
    r = s.c.post("/api/chat/voice", files={"audio": ("v.webm", b"fake-opus", "audio/webm")},
                 headers={"X-CSRF-Token": s.token()})
    assert r.status_code == 200
    msgs = r.json()["messages"]
    assert msgs[0]["role"] == "client" and msgs[0]["body"].startswith("🎤 Wie viel")
    assert msgs[1]["role"] == "bot"
    # без CSRF не принимаем, пустой файл отклоняем
    assert s.c.post("/api/chat/voice", files={"audio": ("v.webm", b"x", "audio/webm")}).status_code == 403
    assert s.c.post("/api/chat/voice", files={"audio": ("v.webm", b"", "audio/webm")},
                    headers={"X-CSRF-Token": s.token()}).status_code == 400
    monkeypatch.setattr(voice, "_local", lambda audio: "")
    assert s.c.post("/api/chat/voice", files={"audio": ("v.webm", b"noise", "audio/webm")},
                    headers={"X-CSRF-Token": s.token()}).status_code == 422


def test_whatsapp_voice_message(make_session, wa, monkeypatch):
    monkeypatch.setattr(config, "WHISPER_BACKEND", "local")
    monkeypatch.setattr(whatsapp, "download_media", lambda media_id, max_bytes: b"ogg-bytes" if media_id == "m1" else b"")
    monkeypatch.setattr(voice, "_local", lambda audio: "Сколько стоит виза в Египет?")
    s = make_session()
    wa_id = "49152" + uuid.uuid4().hex[:7].translate(str.maketrans("abcdef", "123456"))
    p = _payload(wa_id, "", kind="audio")
    p["entry"][0]["changes"][0]["value"]["messages"][0]["audio"] = {"id": "m1", "mime_type": "audio/ogg; codecs=opus"}
    assert _post_wa(s, p).status_code == 200
    with SessionLocal() as db:
        conv = db.scalar(select(Conversation).where(Conversation.wa_id == wa_id))
        assert conv.messages[0].body == "🎤 Сколько стоит виза в Египет?"
        assert conv.lang == "ru"
    assert wa and wa[-1][0] == wa_id

    # не удалось распознать: просим написать текстом
    p2 = _payload(wa_id, "", kind="audio")
    p2["entry"][0]["changes"][0]["value"]["messages"][0]["audio"] = {"id": "broken"}
    _post_wa(s, p2)
    assert "текстом" in wa[-1][1]
