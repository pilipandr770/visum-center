"""Диалоги с клиентами: виджет на сайте и WhatsApp в одной очереди оператора."""
from datetime import datetime, timedelta, timezone

from fastapi import Request
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import catalog, chat, config
from .models import ChatMessage, Conversation, User

SYSTEM_TEXT = {
    "voice_failed": {
        "ru": "Не получилось разобрать голосовое сообщение. Напишите, пожалуйста, текстом.",
        "de": "Die Sprachnachricht konnte ich nicht verstehen. Bitte schreiben Sie mir kurz als Text.",
        "en": "I could not understand the voice message. Please send it as text.",
    },
    "handoff": {
        "ru": "Передал ваш вопрос сотруднику. Ответ придёт сюда же. Часы работы офиса: {hours}.",
        "de": "Ich habe Ihre Frage an einen Mitarbeiter weitergegeben. Die Antwort kommt hier. Bürozeiten: {hours}.",
        "en": "I have passed your question to a member of our staff. The answer will arrive here. Office hours: {hours}.",
    },
    "waiting": {
        "ru": "Сообщение получено, сотрудник ответит здесь.",
        "de": "Nachricht erhalten, ein Mitarbeiter antwortet hier.",
        "en": "Message received, our staff will reply here.",
    },
    "back_to_bot": {
        "ru": "Сотрудник завершил разговор. Если появятся вопросы, я на связи.",
        "de": "Der Mitarbeiter hat das Gespräch beendet. Bei Fragen bin ich da.",
        "en": "Our staff member has finished the conversation. If you have more questions, I am here.",
    },
    "media": {
        "ru": "Спасибо! Документы безопаснее загрузить в личном кабинете, там они хранятся зашифрованными: {url}/cabinet",
        "de": "Danke! Dokumente laden Sie am sichersten in Ihrem Bereich hoch, dort werden sie verschlüsselt gespeichert: {url}/cabinet",
        "en": "Thank you! Documents are safest uploaded in your personal area, where they are stored encrypted: {url}/cabinet",
    },
}


def now() -> datetime:
    return datetime.now(timezone.utc)


def system_text(key: str, lang: str) -> str:
    lang = lang if lang in ("ru", "de", "en") else "de"
    return SYSTEM_TEXT[key][lang].format(hours=catalog.loc(config.OFFICE["hours"], lang), url=config.PUBLIC_BASE_URL)


def web_conversation(db: Session, request: Request, user: User | None, create: bool) -> Conversation | None:
    """Диалог виджета хранится по id в подписанной сессии браузера. После входа он привязывается к пользователю."""
    cid = request.session.get("chat_id")
    conv = db.get(Conversation, cid) if cid else None
    if conv is not None and conv.channel != "web":
        conv = None
    if conv is not None and conv.user_id and (user is None or conv.user_id != user.id):
        conv = None  # после выхода из аккаунта чужую переписку не показываем
    if conv is None and user is not None:
        conv = db.scalar(select(Conversation).where(Conversation.channel == "web", Conversation.user_id == user.id,
                                                    Conversation.status != "closed")
                         .order_by(Conversation.last_message_at.desc()))
    if conv is None and create:
        conv = Conversation(channel="web", user_id=user.id if user else None)
        db.add(conv)
        db.flush()
    if conv is not None:
        if user is not None and conv.user_id is None:
            conv.user_id = user.id
        request.session["chat_id"] = conv.id
    return conv


def add(db: Session, conv: Conversation, role: str, body: str, author_id: str | None = None,
        external_id: str | None = None) -> ChatMessage:
    msg = ChatMessage(conversation_id=conv.id, role=role, body=body[:4000], author_id=author_id, external_id=external_id)
    db.add(msg)
    conv.last_message_at = now()
    if role == "client" and conv.status in ("waiting", "operator"):
        conv.unread = True
    db.flush()
    return msg


def history_for_bot(conv: Conversation) -> list[dict]:
    out = []
    for m in conv.messages[-20:]:
        if m.role == "client":
            out.append({"role": "user", "content": m.body})
        elif m.role in ("bot", "operator"):
            out.append({"role": "assistant", "content": m.body})
    return out


def handle_client_text(db: Session, conv: Conversation, text: str, external_id: str | None = None) -> list[ChatMessage]:
    """Сообщение клиента: сохранить и, если диалог у бота, ответить. Возвращает новые сообщения."""
    conv.lang = chat.detect_lang(text) if any(c.isalpha() for c in text) else conv.lang
    text = text[:4000]
    if conv.status == "closed":
        conv.status = "bot"
    prev_role = conv.messages[-1].role if conv.messages else None
    new = [add(db, conv, "client", text, external_id=external_id)]
    if conv.status == "bot" and chat.wants_human(text):
        new.append(handoff(db, conv))
    elif conv.status == "bot":
        db.refresh(conv)
        reply = chat.dialog_reply(history_for_bot(conv), conv.lang, conv.channel)
        new.append(add(db, conv, "bot", reply))
    elif conv.status == "waiting" and prev_role not in ("client", "system"):
        # подтверждаем один раз на серию сообщений, если система только что не сказала то же самое
        new.append(add(db, conv, "system", system_text("waiting", conv.lang)))
    return new


def handoff(db: Session, conv: Conversation) -> ChatMessage:
    conv.status = "waiting"
    conv.unread = True
    return add(db, conv, "system", system_text("handoff", conv.lang))


def purge_old(db: Session) -> int:
    """Удалить анонимные диалоги сайта старше срока хранения."""
    border = now() - timedelta(days=config.CHAT_RETENTION_DAYS)
    old = list(db.scalars(select(Conversation.id).where(
        Conversation.channel == "web", Conversation.user_id.is_(None), Conversation.last_message_at < border)))
    if old:
        db.execute(delete(ChatMessage).where(ChatMessage.conversation_id.in_(old)))
        db.execute(delete(Conversation).where(Conversation.id.in_(old)))
        db.commit()
    return len(old)


VOICE_MARK = "🎤 "


def handle_voice(db: Session, conv: Conversation, audio: bytes, filename: str,
                 external_id: str | None = None) -> list[ChatMessage]:
    """Голосовое: распознать и обработать как текст. Само аудио не сохраняем."""
    from . import voice

    text = voice.transcribe(audio, filename)
    if not text:
        new = [add(db, conv, "client", "[voice]", external_id=external_id)]
        if conv.status == "bot":
            new.append(add(db, conv, "bot", system_text("voice_failed", conv.lang)))
        return new
    return handle_client_text(db, conv, VOICE_MARK + text, external_id=external_id)


def serialize(m: ChatMessage) -> dict:
    return {"id": m.id, "role": m.role, "body": m.body}
