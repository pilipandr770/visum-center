"""Чат дела: сотрудник, уведомления о статусе и документах, файлы из чата, проверка документов ИИ."""
import json
import uuid
from datetime import date, timedelta

from app import docreview, llm
from app.catalog import CATALOG
from app.db import SessionLocal
from app.models import Case, Document

from .test_admin import _admin

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 200


def _client_case(make_session, service="us-esta"):
    s = make_session()
    s.register(f"cc-{uuid.uuid4().hex[:8]}@example.com")
    r = s.post_form(f"/order/{service}", {"option": "standard", "travelers": "1"}, token_from=f"/order/{service}")
    return s, r.headers["location"].rsplit("/", 1)[-1]


def _texts(s, cid, after=0):
    return s.c.get(f"/api/cases/{cid}/chat?after={after}").json()


def test_staff_chat_bot_silence_and_back(make_session):
    client, cid = _client_case(make_session)
    admin = _admin(make_session)
    page = f"/admin/cases/{cid}"
    r = admin.post_json(f"{page}/chat", {"message": "Здравствуйте, пришлите фото паспорта"}, token_from=page)
    assert r.status_code == 200 and r.json()["with_staff"]
    data = _texts(client, cid)
    assert data["with_staff"] and data["messages"][-1] == {**data["messages"][-1], "role": "staff",
                                                            "text": "Здравствуйте, пришлите фото паспорта"}
    # пока ведёт сотрудник, ИИ не отвечает
    out = client.post_json(f"/api/cases/{cid}/chat", {"message": "хорошо", "after": data["messages"][-1]["id"]},
                           token_from=f"/cases/{cid}").json()
    assert [m["role"] for m in out["messages"]] == ["user"]
    assert "Клиент ждёт ответа" in admin.c.get(page).text
    assert "💬" in admin.c.get("/admin?status=all").text
    admin.post_form(f"{page}/chat/bot", token_from=page)
    out = client.post_json(f"/api/cases/{cid}/chat", {"message": "что осталось?"}, token_from=f"/cases/{cid}").json()
    assert out["messages"][-1]["role"] == "assistant" and not out["with_staff"]
    # чужое дело недоступно
    other = make_session()
    other.register(f"x-{uuid.uuid4().hex[:8]}@example.com")
    assert other.c.get(f"/api/cases/{cid}/chat").status_code == 404


def test_client_handoff_and_unread_badge(make_session):
    client, cid = _client_case(make_session)
    client.post_json(f"/api/cases/{cid}/chat/handoff", {}, token_from=f"/cases/{cid}")
    assert _texts(client, cid)["with_staff"]
    admin = _admin(make_session)
    page = f"/admin/cases/{cid}"
    admin.post_form(f"{page}/notes", {"body": "Документы получили", "to_client": "1"}, token_from=page)
    cab = client.c.get("/cabinet").text
    assert "новых сообщений: 1" in cab
    assert "Документы получили" in client.c.get(f"/cases/{cid}").text
    assert "новых сообщений" not in client.c.get("/cabinet").text


def test_status_change_and_document_review(make_session):
    client, cid = _client_case(make_session)
    client.post_form(f"/cases/{cid}/documents", {"kind": "passport_scan"}, files={"file": ("p.png", PNG, "image/png")},
                     token_from=f"/cases/{cid}")
    with SessionLocal() as db:
        case = db.get(Case, cid)
        case.status = "review"
        doc_id = next(d.id for d in case.documents if d.kind == "passport_scan")
        db.commit()
    admin = _admin(make_session)
    page = f"/admin/cases/{cid}"
    r = admin.post_form(f"{page}/documents/{doc_id}/review", {"decision": "reject", "note": ""}, token_from=page)
    with SessionLocal() as db:
        assert db.get(Document, doc_id).review == ""
    admin.post_form(f"{page}/documents/{doc_id}/review", {"decision": "reject", "note": "Фото размыто"}, token_from=page)
    with SessionLocal() as db:
        case = db.get(Case, cid)
        assert case.status == "needs_info" and db.get(Document, doc_id).review == "rejected"
    msgs = _texts(client, cid)["messages"]
    assert any("Фото размыто" in m["text"] and m.get("doc") for m in msgs)
    assert any(m["role"] == "system" and "Статус дела" in m["text"] for m in msgs)
    html = client.c.get(f"/cases/{cid}").text
    assert "нужно заменить" in html and "Фото размыто" in html
    admin.post_form(f"{page}/documents/{doc_id}/review", {"decision": "accept"}, token_from=page)
    assert "принят" in client.c.get(f"/cases/{cid}").text
    admin.post_form(f"{page}/status", {"status": "submitted", "message": "Подали в посольство"}, token_from=page)
    texts = [m["text"] for m in _texts(client, cid)["messages"]]
    assert "Подали в посольство" in texts and any("Подано" in t for t in texts)


def test_chat_file_without_ai(make_session, monkeypatch):
    monkeypatch.setattr(docreview, "enabled", lambda: False)
    client, cid = _client_case(make_session)
    r = client.c.post(f"/api/cases/{cid}/chat/file", data={"kind": ""}, files={"file": ("scan.png", PNG, "image/png")},
                      headers={"X-CSRF-Token": client.token(f"/cases/{cid}")})
    assert r.status_code == 200
    msgs = _texts(client, cid)["messages"]
    assert msgs[-2]["text"] == "📎 scan.png" and msgs[-2]["doc"]["url"].startswith(f"/cases/{cid}/documents/")
    assert "Сотрудник определит" in msgs[-1]["text"]
    assert "Файлы из чата" in client.c.get(f"/cases/{cid}").text
    bad = client.c.post(f"/api/cases/{cid}/chat/file", files={"file": ("x.exe", b"MZ..", "application/octet-stream")},
                        headers={"X-CSRF-Token": client.token(f"/cases/{cid}")})
    assert bad.status_code == 400
    # сотрудник назначает тип
    with SessionLocal() as db:
        doc_id = next(d.id for d in db.get(Case, cid).documents if d.kind == "chat")
    admin = _admin(make_session)
    page = f"/admin/cases/{cid}"
    admin.post_form(f"{page}/documents/{doc_id}/review", {"decision": "assign", "kind": "passport_scan"}, token_from=page)
    with SessionLocal() as db:
        assert db.get(Document, doc_id).kind == "passport_scan"


def test_ai_check_prefills_and_warns(make_session, monkeypatch):
    soon = (date.today() + timedelta(days=60)).isoformat()
    reply = {"kind": "passport_scan", "readable": True, "issues": [],
             "passport": {"surname": "MUSTER", "given_names": "ANNA", "birth_date": "1990-05-01", "nationality": "DEU",
                          "passport_number": "C01X00T47", "issue_date": "2020-01-01", "expiry_date": soon}}
    seen = {}

    def fake(system, content, **kw):
        seen["system"], seen["types"] = system, [b["type"] for b in content]
        return "Here: " + json.dumps(reply)
    monkeypatch.setattr(docreview, "enabled", lambda: True)
    monkeypatch.setattr(llm, "complete_blocks", fake)
    client, cid = _client_case(make_session)
    client.post_form(f"/cases/{cid}/answers", {"last_name_latin": "Schmidt"}, token_from=f"/cases/{cid}")
    client.c.post(f"/api/cases/{cid}/chat/file", data={"kind": ""}, files={"file": ("pass.png", PNG, "image/png")},
                  headers={"X-CSRF-Token": client.token(f"/cases/{cid}")})
    assert seen["types"] == ["image", "text"] and "passport_scan" in seen["system"]
    with SessionLocal() as db:
        case = db.get(Case, cid)
        doc = next(d for d in case.documents if d.original_name == "pass.png")
        assert doc.kind == "passport_scan" and doc.ai_status == "warn"
        a = case.answers
        assert a["last_name_latin"] == "Schmidt"  # заполненное клиентом не трогаем
        assert a["first_name_latin"] == "ANNA" and a["passport_expiry_date"] == soon
    last = _texts(client, cid)["messages"][-1]
    assert last["role"] == "system" and "6 месяцев" in last["text"] and "Заполнил в анкете" in last["text"]


def test_ai_helpers():
    assert docreview.parse('```json\n{"kind": "photo"}\n```') == {"kind": "photo"}
    assert docreview.parse("no json") is None
    past = date.today() - timedelta(days=1)
    assert "просрочен" in docreview.expiry_issue(past, {}, "ru")
    assert docreview.expiry_issue(date.today() + timedelta(days=900), {"arrival_date": "2027-01-01"}, "ru") is None
    svc = CATALOG["us-esta"]
    answers, filled = docreview.prefill(svc, {}, {"birth_date": "01.05.1990", "surname": "X"}, "de")
    assert "birth_date" not in answers and answers.get("last_name_latin") == "X"
