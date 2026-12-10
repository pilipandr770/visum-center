"""Документ-сервис: финплан считается программой, черновик пишет ИИ, сотрудник выдаёт DOCX клиенту."""
import io
import re
import uuid

from sqlalchemy import select

from app import docgen, finplan
from app.catalog import CATALOG, parse_number
from app.db import SessionLocal
from app.models import Case

from .test_admin import _admin

ANSWERS = {
    "purpose": "gruendungszuschuss", "plan_language": "de", "business_name": "Café Morgenrot", "founder": "Anna Muster",
    "legal_form": "einzel", "location": "Frankfurt, Ladenlokal", "start_date": "2027-03-01",
    "idea": "Frühstückscafé", "offer": "Frühstück, Kaffee", "customers": "Pendler", "competition": "Bäckereien",
    "marketing": "Instagram", "qualification": "10 Jahre Gastronomie",
    "own_funds": "10000", "loan_amount": "20000", "loan_rate": "6", "loan_years": "5",
    "investments": "Küche: 15.000\nEinrichtung: 5000", "revenue_month1": "6000", "revenue_growth": "3",
    "revenue_growth_y23": "10", "variable_costs": "30", "fixed_costs": "Miete: 1500\nVersicherung - 100\nkein Betrag",
    "staff_costs": "1000", "owner_draw": "2000",
}


def test_parse_number_variants():
    assert parse_number("1.500") == 1500 and parse_number("1.500,50") == 1500.5 and parse_number("2,5") == 2.5


def test_finplan_math():
    fin = finplan.compute(ANSWERS)
    assert fin["invest"] == 20000
    assert [n for n, _ in fin["fixed_items"]] == ["Miete", "Versicherung"]
    assert fin["reserve"] == 3 * (1600 + 1000 + 2000)
    assert fin["gap"] == 30000 - (20000 + 13800)
    y1 = fin["profit"][0]
    assert round(y1["revenue"]) == round(sum(6000 * 1.03 ** i for i in range(12)))
    assert round(y1["variable"]) == round(y1["revenue"] * 0.3)
    assert round(fin["profit"][1]["revenue"]) == round(y1["revenue"] * 1.1)
    assert 0 < y1["interest"] < 20000 * 0.06
    # кредит гасится аннуитетом: 60 платежей покрывают тело и проценты
    pay = fin["liquidity"][0]["repay"]
    assert 380 < pay < 400
    assert len(fin["liquidity"]) == 12 and fin["liquidity"][0]["balance"] == 10000 + 20000 - 20000 + 6000 - (1800 + 1600 + 1000 + 2000 + pay)


def test_docx_contains_text_and_tables():
    from docx import Document as Docx
    data = docgen.build_docx(CATALOG["business-plan"], ANSWERS, "## Zusammenfassung\nText mit **fett**.\n- Punkt eins")
    doc = Docx(io.BytesIO(data))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "Zusammenfassung" in text and "Punkt eins" in text and "Café Morgenrot" in text
    assert len(doc.tables) == 3 and doc.tables[1].rows[1].cells[0].text == "Umsatz"


def test_documents_page_and_prices(make_session):
    c = make_session().c
    for lang in ("ru", "de", "en"):
        r = c.get(f"/documents?lang={lang}")
        assert r.status_code == 200 and "[[" not in r.text
        assert "/order/business-plan?option=standard" in r.text and "490 €" in r.text
    assert "/order/financial-plan?option=express" in c.get("/prices").text


def test_full_flow_generate_edit_deliver(make_session, monkeypatch):
    client = make_session()
    email = f"bp-{uuid.uuid4().hex[:8]}@example.com"
    client.register(email)
    r = client.post_form("/order/business-plan", {"option": "standard", "travelers": "1"}, token_from="/order/business-plan")
    assert r.status_code == 303
    case_id = r.headers["location"].rsplit("/", 1)[-1]
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        assert case.price_eur == 490
    r = client.post_form(f"/cases/{case_id}/answers", ANSWERS | {"own_funds": "zehn"}, token_from=f"/cases/{case_id}")
    assert "введите число" in r.text
    client.post_form(f"/cases/{case_id}/answers", ANSWERS, token_from=f"/cases/{case_id}")
    with SessionLocal() as db:
        assert db.get(Case, case_id).answers["investments"].startswith("Küche")
    client.post_form(f"/cases/{case_id}/submit", token_from=f"/cases/{case_id}")

    seen = {}

    def fake(svc, answers):
        seen["system"], seen["user"], _ = docgen.build_prompt(svc, answers)
        return "## Zusammenfassung\nCafé Morgenrot startet im März.\n## Finanzplan\n[OFFEN: Preis pro Frühstück]"
    monkeypatch.setattr(docgen, "generate_draft", fake)

    admin = _admin(make_session)
    page = f"/admin/cases/{case_id}"
    assert "Сгенерировать черновик" in admin.c.get(page).text
    admin.post_form(f"{page}/draft/generate", token_from=page)
    assert "German" in seen["system"] and "Start-up grant" in seen["user"] and "Umsatz" in seen["user"]
    html = admin.c.get(page).text
    assert "Café Morgenrot startet im März." in html
    assert admin.c.get(f"{page}/draft.docx").content[:2] == b"PK"
    admin.post_form(f"{page}/draft", {"draft": "## Zusammenfassung\nGeprüfter Text."}, token_from=page)
    r = admin.post_form(f"{page}/deliver", token_from=page)
    assert r.status_code == 303

    with SessionLocal() as db:
        case = db.get(Case, case_id)
        assert case.status == "done"
        doc = next(d for d in case.documents if d.kind == "deliverable")
        doc_id = doc.id
    cpage = client.c.get(f"/cases/{case_id}").text
    assert "Готовый документ" in cpage and f"/cases/{case_id}/documents/{doc_id}" in cpage
    from docx import Document as Docx
    got = client.c.get(f"/cases/{case_id}/documents/{doc_id}")
    assert got.status_code == 200 and "Geprüfter Text." in "\n".join(p.text for p in Docx(io.BytesIO(got.content)).paragraphs)
    # клиент не может удалить выданный документ, чужой клиент его не скачает
    client.post_form(f"/cases/{case_id}/documents/{doc_id}/delete", token_from=f"/cases/{case_id}")
    with SessionLocal() as db:
        assert any(d.id == doc_id for d in db.get(Case, case_id).documents)
    other = make_session()
    other.register(f"o-{uuid.uuid4().hex[:8]}@example.com")
    assert other.c.get(f"/cases/{case_id}/documents/{doc_id}").status_code == 404


def test_draft_only_for_document_services(make_session):
    client = make_session()
    client.register(f"v-{uuid.uuid4().hex[:8]}@example.com")
    r = client.post_form("/order/us-esta", {"option": "standard", "travelers": "1"}, token_from="/order/us-esta")
    case_id = r.headers["location"].rsplit("/", 1)[-1]
    admin = _admin(make_session)
    page = f"/admin/cases/{case_id}"
    assert "Сгенерировать черновик" not in admin.c.get(page).text
    assert admin.post_form(f"{page}/draft/generate", token_from=page).status_code == 404
    # клиент к панели доступа не имеет
    assert client.c.get(f"{page}/draft.docx").status_code == 404
