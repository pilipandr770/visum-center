"""Каталог стран, страницы цен, оформление заказа и знания бота о ценах."""
import uuid

import pytest
from sqlalchemy import select

from app import catalog, chat
from app.db import SessionLocal
from app.models import Case
from app.routes_auth import safe_next

from .conftest import PASSWORD, Session


def test_catalog_matches_live_site():
    assert len(catalog.COUNTRIES) == 15
    esta = catalog.get_service("us-esta")
    assert [(o["days"], o["price"]) for o in esta["options"]] == [(3, 79), (1, 89)]
    ru = catalog.get_service("ru-evisa")  # продукт RU-EVISA = подробная услуга ru-evisa, без дубля
    assert ru["options"][0]["price"] == 159 and ru["country"] == "russia"
    assert len(ru["fields"]) > 10
    assert catalog.get_service("ru-consular-visa")["price_on_request"]
    assert catalog.get_service("power-of-attorney")["price"] == 299
    assert catalog.get_service("cit-exit")["price"] == 1405
    assert catalog.min_price(catalog.get_country("australia")) == 29
    for svc in catalog.CATALOG.values():
        assert svc["fields"] and svc["documents"], svc["key"]


def test_option_labels():
    assert catalog.option_label({"days": 1}, "ru") == "1 день"
    assert catalog.option_label({"days": 3}, "ru") == "3 дня"
    assert catalog.option_label({"days": 14}, "ru") == "14 дней"
    assert catalog.option_label({"days": 3, "unit": "workdays"}, "ru") == "3 рабочих дня"
    assert catalog.option_label({"days": 1, "unit": "workdays"}, "de") == "1 Werktag"


@pytest.mark.parametrize("path", ["/visa", "/visa/india", "/visa/russia", "/visa/belarus", "/consular", "/prices"])
@pytest.mark.parametrize("lang", ["ru", "de", "en"])
def test_catalog_pages_render(path, lang):
    s = Session()
    r = s.c.get(f"{path}?lang={lang}")
    assert r.status_code == 200, path
    assert "[[" not in r.text


def test_unknown_country_404():
    assert Session().c.get("/visa/atlantis").status_code == 404
    assert Session().c.get("/order/nope").status_code == 404


def test_order_flow_anonymous_to_cases(make_session):
    s = make_session()
    r = s.c.get("/order/us-esta?option=express")
    assert r.status_code == 303 and r.headers["location"].startswith("/register?next=/order/us-esta")
    email = f"order-{uuid.uuid4().hex[:8]}@example.com"
    r = s.post_form("/register", {"email": email, "password": PASSWORD, "full_name": "T", "consent": "1",
                                  "next": "/order/us-esta?option=express"}, token_from="/register")
    assert r.headers["location"] == "/order/us-esta?option=express"
    page = s.c.get("/order/us-esta?option=express")
    assert page.status_code == 200 and "89 €" in page.text
    r = s.post_form("/order/us-esta", {"option": "express", "travelers": "2"}, token_from="/order/us-esta")
    assert r.status_code == 303
    first = r.headers["location"].rsplit("/", 1)[-1]
    with SessionLocal() as db:
        ref = db.get(Case, first).order_ref
        cases = list(db.scalars(select(Case).where(Case.order_ref == ref)))
    assert len(cases) == 2
    assert {(c.service_key, c.option_key, c.price_eur) for c in cases} == {("us-esta", "express", 89)}
    page = s.c.get(f"/cases/{first}")
    assert "89 €" in page.text and ref in page.text


def test_order_on_request_has_no_price(make_session):
    s = make_session()
    s.register(f"req-{uuid.uuid4().hex[:8]}@example.com")
    r = s.post_form("/order/ru-consular-visa", {"travelers": "1"}, token_from="/order/ru-consular-visa")
    cid = r.headers["location"].rsplit("/", 1)[-1]
    with SessionLocal() as db:
        c = db.get(Case, cid)
        assert c.price_eur is None and c.service_key == "ru-consular-visa"


def test_order_travelers_clamped_and_bad_option(make_session):
    s = make_session()
    s.register(f"clamp-{uuid.uuid4().hex[:8]}@example.com")
    r = s.post_form("/order/uk-eta", {"option": "hacked", "travelers": "99"}, token_from="/order/uk-eta")
    cid = r.headers["location"].rsplit("/", 1)[-1]
    with SessionLocal() as db:
        ref = db.get(Case, cid).order_ref
        cases = list(db.scalars(select(Case).where(Case.order_ref == ref)))
    assert len(cases) == 6
    assert all(c.option_key == "standard" and c.price_eur == 59 for c in cases)


def test_safe_next_blocks_open_redirect():
    assert safe_next("/order/us-esta?option=express") == "/order/us-esta?option=express"
    for bad in ("//evil.com", "https://evil.com", "/\\evil.com", "", None):
        assert safe_next(bad) is None


def test_bot_knows_prices_without_llm():
    r = chat.public_rule_based("Сколько стоит виза в Индию?", "ru")
    assert "99 €" in r and "/visa/india" in r
    r = chat.public_rule_based("Was kostet ESTA für die USA?", "de")
    assert "79 €" in r
    r = chat.public_rule_based("Нужна доверенность для России", "ru")
    assert "299 €" in r and "доверенность" in r.lower()
    r = chat.public_rule_based("Brauche eine Apostille", "de")
    assert "249 €" in r
    # короткие сокращения не срабатывают внутри слов
    assert chat.find_country("Ich plane für die Zukunft") is None
    assert chat.find_country("летим в UK в мае")["key"] == "uk"


def test_english_catalog_has_titles(make_session):
    """Английская версия не должна терять названия: раньше на /consular были видны только цены."""
    c = make_session().c
    r = c.get("/consular?lang=en")
    assert "Apostille for Russian documents" in r.text and "Certified translation" in r.text
    assert "30-day e-tourist visa" in c.get("/visa/india").text
    assert "Egypt" in c.get("/prices").text
    assert "Apostille für russische" in c.get("/consular?lang=de").text
