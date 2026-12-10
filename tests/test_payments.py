"""Онлайн-оплата Stripe: блокировка подачи до оплаты, страница оплаты, вебхук, сверка суммы."""
import hashlib
import hmac
import json
import time

from app import config, payments
from app.db import SessionLocal
from app.models import Case

from .test_submission import _case

SECRET = "whsec_test"


def _signed(event):
    body = json.dumps(event).encode()
    ts = int(time.time())
    sig = hmac.new(SECRET.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return body, {"stripe-signature": f"t={ts},v1={sig}", "content-type": "application/json"}


def _session(cid, user_id, amount, status="paid"):
    return {"id": "cs_test_123", "payment_status": status, "currency": "eur", "amount_total": amount,
            "metadata": {"user_id": user_id, "cases": cid}}


def _load(cid):
    with SessionLocal() as db:
        c = db.get(Case, cid)
        return c.price_eur, c.user_id, c.paid_at, c.status


def test_pay_flow_and_webhook(make_session, monkeypatch):
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "sk_test_x")
    monkeypatch.setattr(config, "STRIPE_WEBHOOK_SECRET", SECRET)
    s, cid = _case(make_session)
    price, uid, paid, _ = _load(cid)
    assert price and paid is None
    page = s.c.get(f"/cases/{cid}").text
    assert f"/cases/{cid}/pay" in page and f"{price} €" in page
    # подача до оплаты не проходит
    s.post_form(f"/cases/{cid}/submit", token_from=f"/cases/{cid}")
    assert _load(cid)[3] != "review"
    # кнопка оплаты ведёт на Stripe с правильной суммой
    sent = {}
    monkeypatch.setattr(payments, "_post", lambda path, data: sent.update(data) or {"url": "https://checkout.stripe.com/c/pay/cs_test_123"})
    r = s.post_form(f"/cases/{cid}/pay", token_from=f"/cases/{cid}")
    assert r.headers["location"].startswith("https://checkout.stripe.com/")
    assert sent["line_items[0][price_data][unit_amount]"] == price * 100 and sent["metadata[cases]"] == cid
    # неверная подпись и неверная сумма не отмечают оплату
    body, h = _signed({"type": "checkout.session.completed", "data": {"object": _session(cid, uid, price * 100)}})
    assert s.c.post("/webhooks/stripe", content=body, headers={**h, "stripe-signature": "t=1,v1=bad"}).status_code == 400
    bad, hb = _signed({"type": "checkout.session.completed", "data": {"object": _session(cid, uid, 100)}})
    assert s.c.post("/webhooks/stripe", content=bad, headers=hb).status_code == 200 and _load(cid)[2] is None
    # верный вебхук отмечает оплату, повтор безопасен
    assert s.c.post("/webhooks/stripe", content=body, headers=h).status_code == 200
    assert s.c.post("/webhooks/stripe", content=body, headers=h).status_code == 200
    assert _load(cid)[2] is not None
    page = s.c.get(f"/cases/{cid}").text
    assert f"/cases/{cid}/pay" not in page and "Оплата" in page


def test_return_page_confirms_with_stripe(make_session, monkeypatch):
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "sk_test_x")
    s, cid = _case(make_session)
    price, uid, _, _ = _load(cid)
    other, _ = _case(make_session)
    monkeypatch.setattr(payments, "_get", lambda path: _session(cid, uid, price * 100))
    other.c.get(f"/cases/{cid}/paid", params={"session_id": "cs_test_123"})  # чужое дело: 404, ничего не меняется
    assert _load(cid)[2] is None
    s.c.get(f"/cases/{cid}/paid", params={"session_id": "cs_test_123"})
    assert _load(cid)[2] is not None


def test_disabled_without_key(make_session, monkeypatch):
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "")
    s, cid = _case(make_session)
    assert f"/cases/{cid}/pay" not in s.c.get(f"/cases/{cid}").text
    assert not payments.verify_webhook(b"{}", "t=1,v1=x", "")
