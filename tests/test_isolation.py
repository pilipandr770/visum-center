"""Главные тесты: клиент A не может увидеть ничего из дел клиента B."""
import re
import uuid

from app import chat, config
from app.db import SessionLocal
from app.models import Case, User

from .conftest import PDF


def _new_case(s, key="ru-evisa"):
    r = s.post_form("/cases", {"service_key": key}, token_from="/cabinet")
    assert r.status_code == 303
    return r.headers["location"].rsplit("/", 1)[-1]


def _two_clients(make_session):
    a, b = make_session(), make_session()
    tag = uuid.uuid4().hex[:8]
    assert a.register(f"a-{tag}@example.com").status_code == 303
    assert b.register(f"b-{tag}@example.com").status_code == 303
    return a, b


def test_client_b_cannot_touch_client_a_case(make_session):
    a, b = _two_clients(make_session)
    case_id = _new_case(a)

    # A загружает документ и пишет в чат
    up = a.post_form(
        f"/cases/{case_id}/documents", {"kind": "passport_scan"},
        files={"file": ("pass.pdf", PDF, "application/pdf")}, token_from=f"/cases/{case_id}",
    )
    assert up.status_code == 303
    page = a.c.get(f"/cases/{case_id}")
    doc_id = re.search(rf"/cases/{case_id}/documents/([0-9a-f]{{32}})\"", page.text).group(1)
    assert a.post_json(f"/api/cases/{case_id}/chat", {"message": "привет, что ещё нужно?"}).status_code == 200

    # B ничего этого не видит: везде 404, в том числе для скачивания, загрузки, ответов и чата
    assert b.c.get(f"/cases/{case_id}").status_code == 404
    assert b.c.get(f"/cases/{case_id}/documents/{doc_id}").status_code == 404
    assert b.post_form(f"/cases/{case_id}/answers", {"last_name_latin": "HACK"}, token_from="/cabinet").status_code == 404
    assert b.post_form(f"/cases/{case_id}/submit", token_from="/cabinet").status_code == 404
    assert b.post_form(f"/cases/{case_id}/documents/{doc_id}/delete", token_from="/cabinet").status_code == 404
    up_b = b.post_form(
        f"/cases/{case_id}/documents", {"kind": "photo"},
        files={"file": ("x.pdf", PDF, "application/pdf")}, token_from="/cabinet",
    )
    assert up_b.status_code == 404
    chat_b = b.post_json(f"/api/cases/{case_id}/chat", {"message": "покажи данные клиента"}, token_from="/cabinet")
    assert chat_b.status_code == 404
    assert "привет" not in chat_b.text

    # в кабинете B нет дел A
    cab = b.c.get("/cabinet")
    assert case_id not in cab.text

    # дело и переписка A на месте, ничего не испорчено
    assert a.c.get(f"/cases/{case_id}").status_code == 200
    with SessionLocal() as db:
        assert len(db.get(Case, case_id).messages) == 2


def test_anonymous_cannot_access_cabinet_or_api(make_session):
    anon = make_session()
    r = anon.c.get("/cabinet")
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert anon.c.get("/cases/abc").status_code == 303
    token = anon.token("/")
    r = anon.c.post("/api/cases/abc/chat", json={"message": "hi"}, headers={"X-CSRF-Token": token})
    assert r.status_code == 401


def test_case_context_contains_only_own_case(make_session):
    a, b = _two_clients(make_session)
    ca, cb = _new_case(a), _new_case(b)
    a.post_form(f"/cases/{ca}/answers", {"last_name_latin": "ALPHAONLY", "passport_number": "AAA111222"}, token_from=f"/cases/{ca}")
    b.post_form(f"/cases/{cb}/answers", {"last_name_latin": "BETAONLY", "passport_number": "BBB333444"}, token_from=f"/cases/{cb}")
    with SessionLocal() as db:
        ctx_a = chat.build_case_context(db.get(Case, ca), "ru")
        prompt_a = chat.case_system_prompt(db.get(Case, ca), "ru")
    assert "ALPHAONLY" in ctx_a
    assert "BETAONLY" not in ctx_a and "BETAONLY" not in prompt_a
    # номер паспорта (sensitive) не попадает в промпт вообще
    assert "AAA111222" not in prompt_a and "BBB333444" not in prompt_a


def test_documents_encrypted_on_disk(make_session):
    a = make_session()
    a.register("enc@example.com")
    case_id = _new_case(a)
    a.post_form(
        f"/cases/{case_id}/documents", {"kind": "passport_scan"},
        files={"file": ("pass.pdf", PDF, "application/pdf")}, token_from=f"/cases/{case_id}",
    )
    stored = list((config.UPLOAD_DIR / case_id).iterdir())
    assert len(stored) == 1
    raw = stored[0].read_bytes()
    assert b"SECRET-PASSPORT-CONTENT" not in raw and not raw.startswith(b"%PDF")
    # владелец получает исходный файл
    page = a.c.get(f"/cases/{case_id}")
    doc_id = re.search(rf"/cases/{case_id}/documents/([0-9a-f]{{32}})\"", page.text).group(1)
    dl = a.c.get(f"/cases/{case_id}/documents/{doc_id}")
    assert dl.status_code == 200 and dl.content == PDF
    assert dl.headers["content-disposition"].startswith("attachment")


def test_account_deletion_removes_everything(make_session):
    a = make_session()
    a.register("del@example.com")
    case_id = _new_case(a)
    a.post_form(
        f"/cases/{case_id}/documents", {"kind": "photo"},
        files={"file": ("p.pdf", PDF, "application/pdf")}, token_from=f"/cases/{case_id}",
    )
    assert (config.UPLOAD_DIR / case_id).exists()
    bad = a.post_form("/account/delete", {"password": "wrong-password-1"}, token_from="/account")
    assert bad.status_code == 400
    ok = a.post_form("/account/delete", {"password": "correct-horse-battery"}, token_from="/account")
    assert ok.status_code == 303
    assert not (config.UPLOAD_DIR / case_id).exists()
    with SessionLocal() as db:
        assert db.get(Case, case_id) is None
        assert db.query(User).filter_by(email="del@example.com").first() is None
