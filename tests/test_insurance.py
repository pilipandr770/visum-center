"""Страховки: только партнёрские ссылки с пометкой «реклама», переход считается, редирект только на адреса из каталога."""
import uuid

from sqlalchemy import select

from app import config, insurance
from app.db import SessionLocal
from app.models import InsuranceClick

from .test_admin import _admin


def test_blocks_on_pages(make_session):
    c = make_session().c
    for lang in ("ru", "de", "en"):
        page = c.get(f"/insurance?lang={lang}").text
        assert "[[" not in page and "/go/insurance/hm-travel-health?from=page" in page and 'rel="sponsored' in page
    assert "Werbung" in c.get("/insurance?lang=de").text
    assert "/go/insurance/hm-travel-health?from=country" in c.get("/visa/india").text
    consular = c.get("/consular").text
    assert "hm-visitor-visa" in consular and "hm-travel-health" not in consular


def test_go_counts_and_redirects(make_session):
    c = make_session().c
    r = c.get("/go/insurance/hm-travel-health?from=country", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "https://www.hansemerkur.de/reisekrankenversicherung"
    assert c.get("/go/insurance/evil?url=https://evil.example", follow_redirects=False).status_code == 404
    c.get("/go/insurance/hm-visitor-visa?from=<script>", follow_redirects=False)
    with SessionLocal() as db:
        sources = {x.source for x in db.scalars(select(InsuranceClick))}
    assert "country" in sources and "other" in sources and "<script>" not in sources


def test_awin_link_when_configured(monkeypatch):
    offer = insurance.BY_KEY["hm-travel-health"]
    assert insurance.target_url(offer) == offer["url"]
    monkeypatch.setattr(config, "AWIN_AFFILIATE_ID", "12345")
    url = insurance.target_url(offer, "abc")
    assert url.startswith("https://www.awin1.com/cread.php?awinmid=11705&awinaffid=12345&ued=https%3A%2F%2Fwww.hansemerkur.de")
    assert url.endswith("&clickref=abc")


def test_case_link_only_for_own_case(make_session):
    owner = make_session()
    owner.register(f"i-{uuid.uuid4().hex[:8]}@example.com")
    r = owner.post_form("/order/us-esta", {"option": "standard", "travelers": "1"}, token_from="/order/us-esta")
    case_id = r.headers["location"].rsplit("/", 1)[-1]
    assert f"/go/insurance/hm-travel-health?from=case&amp;case={case_id}" in owner.c.get(f"/cases/{case_id}").text
    owner.c.get(f"/go/insurance/hm-travel-health?from=case&case={case_id}", follow_redirects=False)
    stranger = make_session()
    stranger.register(f"s-{uuid.uuid4().hex[:8]}@example.com")
    stranger.c.get(f"/go/insurance/hm-trip-cancellation?from=case&case={case_id}", follow_redirects=False)
    with SessionLocal() as db:
        clicks = {x.offer_key: x.case_id for x in db.scalars(select(InsuranceClick).where(InsuranceClick.source == "case"))}
    assert clicks["hm-travel-health"] == case_id and clicks["hm-trip-cancellation"] is None


def test_admin_stats_and_bot_digest(make_session):
    admin = _admin(make_session)
    page = admin.c.get("/admin/insurance").text
    assert "HanseMerkur" in page and "AWIN_AFFILIATE_ID" in page
    assert make_session().c.get("/admin/insurance", follow_redirects=False).status_code in (303, 404)
    from app.catalog import catalog_digest
    assert "/insurance" in catalog_digest("de") and "do NOT sell" in catalog_digest("de")
