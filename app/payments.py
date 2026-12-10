"""Онлайн-оплата услуг через Stripe Checkout.

Карту клиент вводит на странице Stripe, к нам данные карты не попадают. Оплачивается весь заказ
(все путешественники одного order_ref). Факт оплаты подтверждают два пути: вебхук Stripe
(/webhooks/stripe, подпись проверяется) и проверка сессии, когда клиент вернулся со страницы оплаты.
Ключи: STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET. Без ключа оплата выключена и подача не блокируется.
"""
import hashlib
import hmac
import time
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import casechat, catalog, config
from .models import AuditLog, Case, User

API = "https://api.stripe.com/v1"
UNPAYABLE = ("cancelled", "done")


def enabled() -> bool:
    return bool(config.STRIPE_SECRET_KEY)


def needs_payment(case: Case) -> bool:
    return enabled() and bool(case.price_eur) and case.paid_at is None and case.status not in UNPAYABLE


def order_cases(db: Session, case: Case) -> list[Case]:
    """Неоплаченные дела того же заказа и того же клиента (или одно дело без заказа)."""
    if not case.order_ref:
        return [case] if needs_payment(case) else []
    rows = db.scalars(select(Case).where(Case.order_ref == case.order_ref, Case.user_id == case.user_id)
                      .order_by(Case.created_at)).all()
    return [c for c in rows if needs_payment(c)]


def _post(path: str, data: dict) -> dict:
    r = httpx.post(API + path, data=data, auth=(config.STRIPE_SECRET_KEY, ""), timeout=20)
    r.raise_for_status()
    return r.json()


def _get(path: str) -> dict:
    r = httpx.get(API + path, auth=(config.STRIPE_SECRET_KEY, ""), timeout=20)
    r.raise_for_status()
    return r.json()


def create_checkout(cases: list[Case], user: User, lang: str, return_case_id: str) -> str:
    """Создать сессию Stripe Checkout и вернуть адрес страницы оплаты."""
    base = config.PUBLIC_BASE_URL
    data = {
        "mode": "payment",
        "customer_email": user.email,
        "client_reference_id": user.id,
        "locale": lang if lang in ("de", "en", "ru") else "auto",
        "success_url": f"{base}/cases/{return_case_id}/paid?session_id={{CHECKOUT_SESSION_ID}}",
        "cancel_url": f"{base}/cases/{return_case_id}",
        "metadata[user_id]": user.id,
        "metadata[cases]": ",".join(c.id for c in cases),
        "metadata[order_ref]": cases[0].order_ref or "",
        "payment_intent_data[description]": f"Visumcenter {cases[0].order_ref or cases[0].id[:8]}",
    }
    for i, c in enumerate(cases):
        svc = catalog.get_service(c.service_key) or {}
        name = catalog.loc(svc.get("title", c.service_key), lang)
        traveler = " ".join(x for x in ((c.answers or {}).get("first_name_latin"), (c.answers or {}).get("last_name_latin")) if x)
        data[f"line_items[{i}][quantity]"] = 1
        data[f"line_items[{i}][price_data][currency]"] = "eur"
        data[f"line_items[{i}][price_data][unit_amount]"] = int(c.price_eur) * 100
        data[f"line_items[{i}][price_data][product_data][name]"] = (f"{name} · {traveler}" if traveler else name)[:250]
    return _post("/checkout/sessions", data)["url"]


def apply_session(db: Session, session: dict) -> list[Case]:
    """Отметить дела оплаченными по завершённой сессии. Проверяет статус, валюту и сумму. Повторный вызов безопасен."""
    if session.get("payment_status") != "paid" or session.get("currency") != "eur":
        return []
    meta = session.get("metadata") or {}
    ids = [x for x in (meta.get("cases") or "").split(",") if x]
    cases = db.scalars(select(Case).where(Case.id.in_(ids), Case.user_id == meta.get("user_id"))).all() if ids else []
    if len(cases) != len(ids) or sum(int(c.price_eur or 0) for c in cases) * 100 != session.get("amount_total"):
        db.add(AuditLog(user_id=meta.get("user_id"), action="payment_mismatch", detail=str(session.get("id"))[:120]))
        db.commit()
        return []
    fresh = [c for c in cases if c.paid_at is None]
    now = datetime.now(timezone.utc)
    for c in fresh:
        c.paid_at = now
        c.payment_ref = str(session.get("id"))[:80]
    if fresh:
        db.commit()
        for c in fresh:
            db.add(AuditLog(user_id=c.user_id, case_id=c.id, action="payment_received", detail=f"{c.price_eur} EUR {c.payment_ref}"))
            casechat.notify(db, c, "paid", amount=c.price_eur)
        db.commit()
    return fresh


def confirm_return(db: Session, session_id: str, user: User) -> list[Case]:
    """Клиент вернулся со страницы оплаты: спросить Stripe, оплачена ли сессия."""
    if not enabled() or not session_id.startswith("cs_"):
        return []
    session = _get(f"/checkout/sessions/{session_id}")
    if (session.get("metadata") or {}).get("user_id") != user.id:
        return []
    return apply_session(db, session)


def verify_webhook(payload: bytes, header: str, secret: str, tolerance: int = 300) -> bool:
    """Проверка подписи Stripe-Signature: t=<время>,v1=<HMAC-SHA256 от "t.тело">."""
    if not secret or not header:
        return False
    parts = {}
    for item in header.split(","):
        k, _, v = item.partition("=")
        parts.setdefault(k.strip(), []).append(v.strip())
    try:
        ts = int(parts.get("t", ["0"])[0])
    except ValueError:
        return False
    if abs(time.time() - ts) > tolerance:
        return False
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, sig) for sig in parts.get("v1", []))
