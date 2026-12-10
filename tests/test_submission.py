"""Экран «Подача»: справочник порталов, данные для копирования, ZIP пакета, учёт подачи и результат клиенту."""
import io
import uuid
import zipfile
from datetime import date, timedelta

from app import submission
from app.catalog import CATALOG
from app.db import SessionLocal
from app.models import Case

from .test_admin import _admin
from .test_casechat import PNG


def _case(make_session, service="us-esta"):
    s = make_session()
    s.register(f"sub-{uuid.uuid4().hex[:8]}@example.com")
    r = s.post_form(f"/order/{service}", {"option": "standard", "travelers": "1"}, token_from=f"/order/{service}")
    cid = r.headers["location"].rsplit("/", 1)[-1]
    s.post_form(f"/cases/{cid}/answers", {"last_name_latin": "MUSTER", "birth_date": "1990-05-01"}, token_from=f"/cases/{cid}")
    s.post_form(f"/cases/{cid}/documents", {"kind": "passport_scan"}, files={"file": ("pass.png", PNG, "image/png")},
                token_from=f"/cases/{cid}")
    return s, cid


def test_guides():
    assert submission.guide(CATALOG["us-esta"])["url"] == "https://esta.cbp.dhs.gov/"
    assert submission.guide(CATALOG["ru-evisa"])["url"].startswith("https://electronic-visa.kdmid.ru")
    assert submission.guide(CATALOG["pass-adult"])["appointment"]
    assert not submission.applies(CATALOG["business-plan"])
    for key, svc in CATALOG.items():
        if submission.applies(svc):
            assert submission.guide(svc)["steps"], key


def test_screen_zip_and_tracking(make_session):
    client, cid = _case(make_session)
    admin = _admin(make_session)
    page = f"/admin/cases/{cid}"
    html = admin.c.get(page).text
    assert "Подача в организацию" in html and "https://esta.cbp.dhs.gov/" in html
    assert 'data-copy="MUSTER"' in html and 'data-copy="01.05.1990"' in html
    z = zipfile.ZipFile(io.BytesIO(admin.c.get(f"{page}/package.zip").content))
    names = z.namelist()
    assert "00_checklist.txt" in names and any(n.endswith("pass.png") for n in names)
    checklist = z.read("00_checklist.txt").decode()
    assert "MUSTER" in checklist and "esta.cbp.dhs.gov" in checklist
    assert client.c.get(f"{page}/package.zip").status_code == 404

    admin.post_form(f"{page}/submission", {"app_ref": "ESTA-123", "fee_paid": "1", "notify": "1"}, token_from=page)
    with SessionLocal() as db:
        case = db.get(Case, cid)
        sub = case.submission
        assert case.status == "submitted" and sub["fee_paid"] and sub["submitted_on"] == date.today().isoformat()
        assert sub["decision_on"] == (date.today() + timedelta(days=3)).isoformat() == sub["followup_on"]
    msgs = client.c.get(f"/api/cases/{cid}/chat").json()["messages"]
    assert any("ESTA-123" in m["text"] for m in msgs)
    assert "ESTA-123" in client.c.get(f"/cases/{cid}").text
    # напоминание появляется, когда подошла дата
    admin.post_form(f"{page}/submission", {"app_ref": "ESTA-123", "followup_on": date.today().isoformat()}, token_from=page)
    assert "Пора проверить статус" in admin.c.get("/admin").text
    n_before = len(client.c.get(f"/api/cases/{cid}/chat").json()["messages"])
    assert n_before == len(msgs)  # тот же номер — клиенту повторно не пишем


def test_appointment_and_result(make_session):
    client, cid = _case(make_session, "pass-adult")
    admin = _admin(make_session)
    page = f"/admin/cases/{cid}"
    admin.post_form(f"{page}/submission", {"appt_at": "2027-01-15T10:30", "appt_place": "Генконсульство, Франкфурт",
                                           "notify": "1"}, token_from=page)
    msgs = client.c.get(f"/api/cases/{cid}/chat").json()["messages"]
    assert any("15.01.2027 10:30" in m["text"] for m in msgs)
    r = admin.post_form(f"{page}/result", files={"file": ("visa.pdf", b"%PDF-1.4 test", "application/pdf")}, token_from=page)
    assert r.status_code == 303
    with SessionLocal() as db:
        case = db.get(Case, cid)
        assert case.status == "done" and any(d.kind == "deliverable" for d in case.documents)
    last = client.c.get(f"/api/cases/{cid}/chat").json()["messages"][-1]
    assert "visa.pdf" in last["text"] and last["doc"]["url"].startswith(f"/cases/{cid}/documents/")
    assert client.c.get(last["doc"]["url"]).content.startswith(b"%PDF")
    bad = admin.post_form(f"{page}/result", files={"file": ("x.exe", b"MZ", "application/octet-stream")}, token_from=page)
    assert bad.status_code == 303


def test_no_submission_for_document_service(make_session):
    s = make_session()
    s.register(f"d-{uuid.uuid4().hex[:8]}@example.com")
    r = s.post_form("/order/business-plan", {"option": "standard", "travelers": "1"}, token_from="/order/business-plan")
    cid = r.headers["location"].rsplit("/", 1)[-1]
    assert "Подача в организацию" not in _admin(make_session).c.get(f"/admin/cases/{cid}").text


def test_drafts_and_clients_visible_to_staff(make_session):
    s = make_session()
    email = f"draft-{uuid.uuid4().hex[:8]}@example.com"
    s.register(email)
    s.post_form("/order/cn-arrival-card", {"option": "standard", "travelers": "1"}, token_from="/order/cn-arrival-card")
    admin = _admin(make_session)
    assert email not in admin.c.get("/admin").text  # очередь — только отправленные дела
    assert email in admin.c.get("/admin?status=filling").text
    page = admin.c.get(f"/admin/clients?q={email}").text
    assert email in page and "Китай" in page
    assert s.c.get("/admin/clients").status_code == 404


def test_official_forms_conditions():
    from app import catalog
    esta = CATALOG["us-esta"]
    keys = [f["key"] for f in esta["fields"]]
    assert {"father_name", "mother_name", "emergency_name", "q_countries", "social_media"} <= set(keys)
    base = {f["key"]: ("no" if f["type"] == "select" else "x") for f in esta["fields"] if f.get("required")}
    base.update(other_names="no", other_citizenship="no", other_passports="no", occupation="retired", transit="no",
                q_refused="no", q_countries="no", sex="m", birth_date="1990-01-01", passport_issue_date="2020-01-01",
                passport_expiry_date="2030-01-01", arrival_date="2027-01-01")
    for f in esta["fields"]:
        if f["type"] == "select" and f["key"] not in base:
            base[f["key"]] = "no"
    clean, errors = catalog.validate_answers(esta, base, "ru")
    assert not errors, errors
    assert "employer_name" not in clean and "q_countries_details" not in clean  # скрытые поля не нужны
    assert catalog.progress(esta, clean, [])["missing_fields"] == []
    clean2, errors2 = catalog.validate_answers(esta, {**base, "q_countries": "yes", "q_countries_details": ""}, "ru")
    assert errors2 == {"q_countries_details": "required"}
    assert "business_card" in [d["kind"] for d in CATALOG["in-e-business"]["documents"]]
    assert any(f.get("section") for f in CATALOG["vn-evisa-single"]["fields"])


def test_form_page_sections_and_conditions(make_session):
    s = make_session()
    s.register(f"f-{uuid.uuid4().hex[:8]}@example.com")
    r = s.post_form("/order/us-esta", {"option": "standard", "travelers": "1"}, token_from="/order/us-esta")
    html = s.c.get(r.headers["location"]).text
    assert 'class="form-section"' in html and 'data-show-field="q_countries"' in html
