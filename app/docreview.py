"""Проверка загруженного документа ИИ сразу после загрузки.

Что делает: определяет тип документа, проверяет читаемость и качество, у паспорта — срок действия,
и подставляет данные паспорта в пустые поля анкеты. Итог приходит клиенту в чат дела.
Решение «принят / переделать» остаётся за сотрудником: ИИ только подсказывает.
"""
import base64
import json
import logging
import re
from datetime import date, timedelta

from . import casechat, catalog, config, files, llm
from .catalog import loc
from .db import SessionLocal
from .models import CHAT_KIND, DELIVERABLE_KIND, EDITABLE_STATUSES, Case, Document

log = logging.getLogger("visumcenter.docreview")

MAX_IMAGE_BYTES = 5 * 1024 * 1024  # ограничение API на картинку
PASSPORT_KINDS = {"passport_scan", "attorney_passport"}
PHOTO_KINDS = {"photo"}
# поле из паспорта → ключ поля анкеты
PREFILL = {
    "surname": "last_name_latin", "given_names": "first_name_latin", "birth_date": "birth_date",
    "nationality": "citizenship", "passport_number": "passport_number",
    "issue_date": "passport_issue_date", "expiry_date": "passport_expiry_date",
}
LANG_NAMES = {"ru": "Russian", "de": "German", "en": "English"}

T = {
    "ok": {"ru": "Проверил «{doc}»: читается хорошо.", "de": "„{doc}“ geprüft: gut lesbar.", "en": "Checked \"{doc}\": clearly readable."},
    "warn": {"ru": "Проверил «{doc}», есть замечания:", "de": "„{doc}“ geprüft, bitte beachten:", "en": "Checked \"{doc}\", please note:"},
    "redo": {"ru": "Лучше загрузить файл заново. Сотрудник всё равно посмотрит документ сам.",
             "de": "Am besten laden Sie die Datei neu hoch. Ein Mitarbeiter prüft das Dokument zusätzlich.",
             "en": "It is best to upload the file again. A staff member will also check it."},
    "filled": {"ru": "Заполнил в анкете по документу: {fields}. Проверьте, пожалуйста.",
               "de": "Aus dem Dokument im Fragebogen eingetragen: {fields}. Bitte prüfen.",
               "en": "Filled in from the document: {fields}. Please check."},
    "expired": {"ru": "паспорт просрочен ({d})", "de": "der Pass ist abgelaufen ({d})", "en": "the passport has expired ({d})"},
    "expiry_soon": {"ru": "паспорт действует до {d}; многие страны требуют ещё 6 месяцев после поездки",
                    "de": "der Pass gilt bis {d}; viele Länder verlangen 6 Monate Gültigkeit nach der Reise",
                    "en": "the passport is valid until {d}; many countries require 6 more months after the trip"},
    "mismatch": {"ru": "похоже, это не «{want}», а другой документ", "de": "das scheint nicht „{want}“ zu sein",
                 "en": "this does not look like \"{want}\""},
    "assigned": {"ru": "Распознал как «{doc}» и сохранил в деле.", "de": "Als „{doc}“ erkannt und im Vorgang gespeichert.",
                 "en": "Recognised as \"{doc}\" and saved in your case."},
    "too_big": {"ru": "Файл «{doc}» сохранён. Он слишком большой для автопроверки, его посмотрит сотрудник.",
                "de": "Datei „{doc}“ gespeichert. Für die automatische Prüfung ist sie zu groß; ein Mitarbeiter sieht sie sich an.",
                "en": "File \"{doc}\" saved. It is too large for the automatic check; a staff member will review it."},
}


def enabled() -> bool:
    return config.DOC_AI_CHECK and llm.configured()


def _t(key: str, lang: str, **kw) -> str:
    return T[key].get(lang, T[key]["de"]).format(**kw)


def _block(doc: Document, data: bytes) -> dict | None:
    b64 = base64.standard_b64encode(data).decode()
    if doc.content_type == "application/pdf":
        return {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": b64}}
    if doc.content_type in ("image/jpeg", "image/png") and len(data) <= MAX_IMAGE_BYTES:
        return {"type": "image", "source": {"type": "base64", "media_type": doc.content_type, "data": b64}}
    return None


def build_prompt(svc: dict, expected: str | None, lang: str) -> str:
    kinds = "\n".join(f"- {d['kind']}: {loc(d['label'], 'en')}" for d in svc["documents"])
    want = f"The client says this is: {expected}." if expected else "The client did not say which document this is."
    return (
        "You check a document a client uploaded for a visa or consular application. "
        f"Possible document types:\n{kinds}\n{want}\n"
        "Reply with ONLY a JSON object, no other text:\n"
        '{"kind": "<one of the types above or unknown>", "readable": true|false, '
        f'"issues": ["<short problem, in {LANG_NAMES[lang]}>"], '
        '"passport": {"surname": "", "given_names": "", "birth_date": "YYYY-MM-DD", "nationality": "", '
        '"passport_number": "", "issue_date": "YYYY-MM-DD", "expiry_date": "YYYY-MM-DD"} or null}\n'
        "Rules: issues only for real problems a consulate would reject: blurry, cut off, glare over data, too dark, "
        "wrong page, wrong document, photo not on a light plain background or face not clearly visible. "
        "Empty list if fine. Fill passport only for a passport or ID data page and only with values you can read "
        "clearly (names in Latin letters as printed); leave unknown values empty. Never guess."
    )


def parse(raw: str | None) -> dict | None:
    if not raw:
        return None
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _iso(v) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        return None


def expiry_issue(expiry: date | None, answers: dict, lang: str, today: date | None = None) -> str | None:
    if expiry is None:
        return None
    today = today or date.today()
    trip = _iso(answers.get("departure_date")) or _iso(answers.get("arrival_date")) or today
    if expiry < today:
        return _t("expired", lang, d=expiry.strftime("%d.%m.%Y"))
    if expiry < max(trip, today) + timedelta(days=182):
        return _t("expiry_soon", lang, d=expiry.strftime("%d.%m.%Y"))
    return None


def prefill(svc: dict, answers: dict, passport: dict | None, lang: str) -> tuple[dict, list[str]]:
    """Подставить данные паспорта только в пустые поля анкеты. Возвращает (новые ответы, подписи полей)."""
    if not isinstance(passport, dict):
        return answers, []
    fields = {f["key"]: f for f in svc["fields"]}
    out, filled = dict(answers), []
    for src, key in PREFILL.items():
        value = str(passport.get(src) or "").strip()[:300]
        if not value or key not in fields or out.get(key):
            continue
        if fields[key]["type"] == "date":
            d = _iso(value)
            if d is None:
                continue
            value = d.isoformat()
        out[key] = value
        filled.append(loc(fields[key]["label"], lang))
    return out, filled


def apply_result(db, case: Case, doc: Document, svc: dict, result: dict | None, expected: str | None) -> None:
    """Записать итог проверки в документ и анкету и сообщить клиенту в чат."""
    lang = casechat.client_lang(case)
    kinds = {d["kind"] for d in svc["documents"]}
    if result is None:
        doc.ai_status = "skipped"
        return
    detected = result.get("kind") if result.get("kind") in kinds else None
    lines = []
    if doc.kind == CHAT_KIND and detected:
        for old in [d for d in case.documents if d.kind == detected and d.id != doc.id and d.kind != DELIVERABLE_KIND]:
            files.delete_file(case.id, old.stored_name)
            db.delete(old)
        doc.kind = detected
        lines.append(_t("assigned", lang, doc=casechat.doc_label(svc, detected, lang)))
    label = casechat.doc_label(svc, doc.kind, lang)

    issues = [str(i).strip()[:200] for i in (result.get("issues") or []) if str(i).strip()][:5]
    if expected and detected and detected != expected:
        issues.insert(0, _t("mismatch", lang, want=casechat.doc_label(svc, expected, lang)))
    passport = result.get("passport") if doc.kind in PASSPORT_KINDS or detected in PASSPORT_KINDS else None
    if isinstance(passport, dict):
        exp = expiry_issue(_iso(passport.get("expiry_date")), case.answers or {}, lang)
        if exp:
            issues.append(exp)
    if result.get("readable") is False and not issues:
        issues.append({"ru": "плохо читается", "de": "schlecht lesbar", "en": "hard to read"}.get(lang, "schlecht lesbar"))

    if issues:
        doc.ai_status = "warn"
        lines.append(_t("warn", lang, doc=label))
        lines += [f"• {i}" for i in issues]
        if result.get("readable") is False or any(k in " ".join(issues).lower() for k in ("blur", "размыт", "unscharf")):
            lines.append(_t("redo", lang))
    else:
        doc.ai_status = "ok"
        lines.append(_t("ok", lang, doc=label))
    doc.ai_note = "; ".join(issues)[:1000]

    if case.status in EDITABLE_STATUSES and isinstance(passport, dict):
        answers, filled = prefill(svc, case.answers or {}, passport, lang)
        if filled:
            case.answers = answers
            lines.append(_t("filled", lang, fields=", ".join(filled)))
    casechat.post(db, case, "system", "\n".join(lines), doc_id=doc.id)


def review_document(case_id: str, doc_id: str, expected: str | None = None) -> None:
    """Фоновая задача после загрузки. Ошибки не мешают клиенту: файл уже сохранён."""
    with SessionLocal() as db:
        case, doc = db.get(Case, case_id), db.get(Document, doc_id)
        if case is None or doc is None or doc.case_id != case.id:
            return
        svc = catalog.get_service(case.service_key)
        try:
            data = files.read_decrypted(case.id, doc.stored_name)
        except Exception:
            log.exception("cannot read document for review")
            return
        block = _block(doc, data)
        if block is None:
            doc.ai_status = "skipped"
            casechat.post(db, case, "system", _t("too_big", casechat.client_lang(case), doc=doc.original_name), doc_id=doc.id)
            db.commit()
            return
        raw = llm.complete_blocks(build_prompt(svc, expected, casechat.client_lang(case)),
                                  [block, {"type": "text", "text": "Check this document."}])
        apply_result(db, case, doc, svc, parse(raw), expected)
        db.commit()
