"""Подача заявки в организацию (портал e-визы, консульство): помощь сотруднику.

Автоматически мы не подаём: у порталов нет API для агентств, есть капчи, оплата и их правила использования.
Здесь — справочник порталов, данные в порядке анкеты для копирования, пакет документов одним ZIP
и учёт подачи (номер заявки, сбор, даты, запись на приём).
"""
import io
import zipfile
from datetime import date, timedelta

import yaml

from . import config, files
from .catalog import active, loc
from .models import CHAT_KIND, DELIVERABLE_KIND, Case

FIELDS = ("app_ref", "fee_paid", "submitted_on", "decision_on", "followup_on", "appt_at", "appt_place")


def _load() -> dict:
    path = config.SERVICES_DIR / "_submission.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}


GUIDES = _load()


def guide(svc: dict) -> dict:
    """Портал и шаги для услуги: сначала точная услуга, потом страна."""
    g = (GUIDES.get("services") or {}).get(svc["key"]) or (GUIDES.get("countries") or {}).get(svc.get("country", "")) or {}
    return {"name": g.get("name", ""), "url": g.get("url", ""), "steps": g.get("steps", []),
            "decision_days": int(g.get("decision_days", 7)), "appointment": bool(g.get("appointment", False))}


def applies(svc: dict) -> bool:
    return svc.get("kind") != "document"


def fmt_value(f: dict, value: str) -> str:
    if not value:
        return ""
    if f["type"] == "date":
        try:
            return date.fromisoformat(value).strftime("%d.%m.%Y")
        except ValueError:
            return value
    if f["type"] == "select":
        return next((loc(c["label"], "en") for c in f["choices"] if c["value"] == value), value)
    return value


def portal_fields(svc: dict, answers: dict) -> list[dict]:
    """Поля анкеты в порядке услуги: подпись по-русски, значение для копирования (даты ДД.ММ.ГГГГ, выбор — по-английски)."""
    return [{"key": f["key"], "label": loc(f["label"], "ru"), "value": fmt_value(f, str(answers.get(f["key"], "") or ""))}
            for f in svc["fields"] if active(f, answers)]


def state(case: Case) -> dict:
    s = dict(case.submission or {})
    return {k: s.get(k, False if k == "fee_paid" else "") for k in FIELDS}


def default_decision(svc: dict, start: date | None = None) -> str:
    return ((start or date.today()) + timedelta(days=guide(svc)["decision_days"])).isoformat()


def followup_due(case: Case, today: date | None = None) -> bool:
    s = case.submission or {}
    try:
        due = date.fromisoformat(s.get("followup_on") or "")
    except ValueError:
        return False
    return case.status == "submitted" and due <= (today or date.today())


def build_zip(case: Case, svc: dict) -> bytes:
    """Все документы дела (кроме отклонённых и готовых результатов) + чек-лист для сотрудника."""
    buf = io.BytesIO()
    g = guide(svc)
    lines = [f"Дело {case.id[:8]} · {loc(svc['title'], 'ru')}", f"Клиент: {case.user.full_name or '—'} <{case.user.email}>",
             f"Заказ: {case.order_ref or '—'} · срочность: {case.option_key or '—'}", ""]
    if g["name"]:
        lines += [f"Куда подавать: {g['name']} {g['url']}".rstrip()] + [f"  {i}. {s}" for i, s in enumerate(g["steps"], 1)] + [""]
    lines.append("АНКЕТА")
    lines += [f"  {f['label']}: {f['value'] or '—'}" for f in portal_fields(svc, case.answers or {})]
    lines += ["", "ДОКУМЕНТЫ"]
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        labels = {d["kind"]: loc(d["label"], "ru") for d in svc["documents"]}
        for d in svc["documents"]:
            if not any(doc.kind == d["kind"] for doc in case.documents):
                lines.append(f"  [нет] {labels[d['kind']]}{' (обязательно)' if d.get('required') else ''}")
        for n, doc in enumerate(case.documents, 1):
            if doc.kind == DELIVERABLE_KIND:
                continue
            mark = {"accepted": "принят", "rejected": "ОТКЛОНЁН — не в пакете"}.get(doc.review, "не проверен")
            lines.append(f"  [{mark}] {labels.get(doc.kind, 'файл из чата' if doc.kind == CHAT_KIND else doc.kind)}: {doc.original_name}")
            if doc.review == "rejected":
                continue
            try:
                data = files.read_decrypted(case.id, doc.stored_name)
            except FileNotFoundError:
                continue
            safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in doc.original_name)[-80:]
            z.writestr(f"{n:02d}_{doc.kind}_{safe}", data)
        z.writestr("00_checklist.txt", "\n".join(lines) + "\n")
    return buf.getvalue()
