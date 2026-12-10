"""Чат дела в кабинете: единое место общения клиента с ИИ-помощником и сотрудниками.

Сюда же приходят уведомления (смена статуса, решение по документу, проверка ИИ, готовый результат)
и файлы, которые клиент прикрепил в чате. Почта не нужна: клиент видит всё в своём кабинете.
"""
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from .catalog import loc
from .models import Case, Document, Message

NOTICE_ROLES = ("staff", "system")  # то, что клиент ещё не видел, считается «новым»

TEXTS = {
    "status": {"ru": "Статус дела: {status}.", "de": "Status Ihres Vorgangs: {status}.", "en": "Case status: {status}."},
    "handoff": {"ru": "Передали вопрос сотруднику. Он ответит здесь, в рабочее время обычно в течение часа.",
                "de": "Wir haben Ihre Frage an einen Mitarbeiter weitergegeben. Er antwortet hier, zu Bürozeiten meist innerhalb einer Stunde.",
                "en": "We passed your question to a staff member. They will reply here, usually within an hour during office hours."},
    "to_bot": {"ru": "Сотрудник завершил разговор. Дальше снова отвечает ИИ-помощник, сотрудника можно позвать кнопкой.",
               "de": "Der Mitarbeiter hat das Gespräch beendet. Ab jetzt antwortet wieder der KI-Assistent; einen Mitarbeiter erreichen Sie über die Schaltfläche.",
               "en": "The staff member has finished. The AI assistant answers again; use the button to call a staff member."},
    "rejected": {"ru": "Документ «{doc}» нужно заменить: {note}", "de": "Bitte ersetzen Sie das Dokument „{doc}“: {note}",
                 "en": "Please replace the document \"{doc}\": {note}"},
    "accepted_all": {"ru": "Все документы проверены и приняты.", "de": "Alle Dokumente sind geprüft und angenommen.",
                     "en": "All documents have been checked and accepted."},
    "file_saved": {"ru": "Файл сохранён в деле: {doc}.", "de": "Datei im Vorgang gespeichert: {doc}.", "en": "File saved in your case: {doc}."},
    "file_unsorted": {"ru": "Файл сохранён в деле. Сотрудник определит, к какому документу он относится.",
                      "de": "Datei gespeichert. Ein Mitarbeiter ordnet sie dem passenden Dokument zu.",
                      "en": "File saved. A staff member will assign it to the right document."},
    "submitted": {"ru": "Заявка подана. Номер заявки: {ref}.{eta}", "de": "Antrag eingereicht. Antragsnummer: {ref}.{eta}",
                  "en": "Application submitted. Application number: {ref}.{eta}"},
    "paid": {"ru": "Оплата {amount} € получена, спасибо.", "de": "Zahlung über {amount} € erhalten, vielen Dank.", "en": "Payment of {amount} € received, thank you."},
    "eta": {"ru": " Решение ожидаем примерно к {d}.", "de": " Die Entscheidung erwarten wir etwa bis {d}.", "en": " We expect a decision by about {d}."},
    "appointment": {"ru": "Запись на приём: {when}, {place}. Возьмите оригинал паспорта; что ещё взять, напишем здесь.",
                    "de": "Termin: {when}, {place}. Bitte bringen Sie Ihren Originalpass mit; weitere Unterlagen nennen wir Ihnen hier.",
                    "en": "Appointment: {when}, {place}. Please bring your original passport; we will tell you here what else to bring."},
    "result": {"ru": "Готово! Результат по вашей заявке: {doc}. Он также лежит в разделе «Готовый документ».",
               "de": "Fertig! Das Ergebnis Ihres Antrags: {doc}. Es liegt auch unter „Fertiges Dokument“.",
               "en": "Done! The result of your application: {doc}. It is also under \"Finished document\"."},
    "deliverable": {"ru": "Готовый документ: {doc}. Он также лежит в разделе «Готовый документ».",
                    "de": "Ihr fertiges Dokument: {doc}. Es liegt auch unter „Fertiges Dokument“.",
                    "en": "Your finished document: {doc}. It is also under \"Finished document\"."},
}


def text(key: str, lang: str, **kw) -> str:
    t = TEXTS[key]
    return t.get(lang, t["de"]).format(**kw)


def client_lang(case: Case) -> str:
    return case.user.lang if case.user and case.user.lang in ("ru", "de", "en") else "de"


def post(db: Session, case: Case, role: str, content: str, author_id: str | None = None,
         doc_id: str | None = None) -> Message:
    m = Message(case_id=case.id, role=role, content=content[:4000], author_id=author_id, doc_id=doc_id)
    db.add(m)
    return m


def notify(db: Session, case: Case, key: str, doc_id: str | None = None, **kw) -> Message:
    return post(db, case, "system", text(key, client_lang(case), **kw), doc_id=doc_id)


def _aware(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


def unread_for_client(case: Case) -> int:
    seen = _aware(case.client_seen_at)
    return sum(1 for m in case.messages if m.role in NOTICE_ROLES and (seen is None or _aware(m.created_at) > seen))


def waiting_for_staff(case: Case) -> bool:
    """Клиент написал сотруднику и ему ещё не ответили."""
    if not case.chat_with_staff or not case.messages:
        return False
    last = next((m for m in reversed(case.messages) if m.role in ("user", "staff")), None)
    return last is not None and last.role == "user"


def doc_label(svc: dict, kind: str, lang: str) -> str:
    for d in svc.get("documents", []):
        if d["kind"] == kind:
            return loc(d["label"], lang)
    return {"ru": "Файл из чата", "de": "Datei aus dem Chat", "en": "File from chat"}.get(lang, "Datei")


def serialize(m: Message, docs: dict[str, Document], url_prefix: str, staff_view: bool = False) -> dict:
    out = {"id": m.id, "role": m.role, "text": m.content, "at": _aware(m.created_at).isoformat() if m.created_at else None}
    d = docs.get(m.doc_id) if m.doc_id else None
    if d is not None:
        out["doc"] = {"name": d.original_name, "url": f"{url_prefix}/documents/{d.id}"}
    if staff_view and m.role == "staff" and m.author:
        out["author"] = m.author.full_name or m.author.email
    return out


def messages_after(case: Case, after: int, url_prefix: str, staff_view: bool = False) -> list[dict]:
    docs = {d.id: d for d in case.documents}
    return [serialize(m, docs, url_prefix, staff_view) for m in case.messages if m.id > after]


def history_for_bot(case: Case) -> list[dict]:
    """История для модели: реплики сотрудника и уведомления идут как контекст ассистента."""
    out = []
    for m in case.messages[-30:]:
        if m.role == "user":
            out.append({"role": "user", "content": m.content})
        elif m.role == "assistant":
            out.append({"role": "assistant", "content": m.content})
        elif m.role == "staff":
            out.append({"role": "assistant", "content": f"[Office staff wrote]: {m.content}"})
        elif m.role == "system":
            out.append({"role": "assistant", "content": f"[Notice]: {m.content}"})
    return out
