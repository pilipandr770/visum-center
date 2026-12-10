import pytest

from app import chat, pii
from app.catalog import CATALOG, validate_answers
from app.i18n import STRINGS

from .conftest import PASSWORD, PDF, Session


def test_register_login_logout(make_session):
    s = make_session()
    r = s.register("flow@example.com")
    assert r.status_code == 303 and r.headers["location"] == "/cabinet"
    assert s.c.get("/cabinet").status_code == 200
    s.post_form("/logout", token_from="/cabinet")
    assert s.c.get("/cabinet").status_code == 303

    ok = s.post_form("/login", {"email": "FLOW@example.com", "password": PASSWORD}, token_from="/login")
    assert ok.status_code == 303
    s2 = make_session()
    bad = s2.post_form("/login", {"email": "flow@example.com", "password": "wrong-password-1"}, token_from="/login")
    assert bad.status_code == 401


def test_register_validation(make_session):
    s = make_session()
    short = s.post_form("/register", {"email": "x@example.com", "password": "short", "consent": "1"}, token_from="/register")
    assert short.status_code == 400
    no_consent = s.post_form("/register", {"email": "x@example.com", "password": PASSWORD}, token_from="/register")
    assert no_consent.status_code == 400
    s.register("dup@example.com")
    other = make_session()
    dup = other.register("dup@example.com")
    assert dup.status_code == 400  # тот же ответ, что и для остальных ошибок регистрации


def test_csrf_required(make_session):
    s = make_session()
    r = s.c.post("/login", data={"email": "a@b.de", "password": "x"})
    assert r.status_code == 403
    r = s.c.post("/api/public-chat", json={"messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 401 or r.status_code == 403


def test_login_rate_limit(make_session):
    s = make_session()
    codes = []
    for _ in range(10):
        codes.append(s.post_form("/login", {"email": "nobody@example.com", "password": "wrong-password-1"}, token_from="/login").status_code)
    assert 429 in codes


def test_security_headers():
    s = Session()
    r = s.c.get("/")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "<script>" not in r.text  # нет inline-скриптов (CSP)


@pytest.mark.parametrize("path", ["/", "/services/ru-evisa", "/register", "/login", "/impressum", "/datenschutz"])
@pytest.mark.parametrize("lang", ["ru", "de", "en"])
def test_pages_render_without_missing_strings(path, lang):
    s = Session()
    r = s.c.get(f"{path}?lang={lang}")
    assert r.status_code == 200
    assert "[[" not in r.text
    assert f'lang="{lang}"' in r.text


def test_cabinet_pages_render_both_languages(make_session):
    s = make_session()
    s.register("pages@example.com")
    r = s.post_form("/cases", {"service_key": "ru-consular-visa"}, token_from="/cabinet")
    case_url = r.headers["location"]
    for lang in ("ru", "de", "en"):
        for path in ("/cabinet", case_url, "/account"):
            resp = s.c.get(f"{path}?lang={lang}")
            assert resp.status_code == 200 and "[[" not in resp.text


def test_i18n_keys_match():
    assert set(STRINGS["ru"]) == set(STRINGS["de"])
    # английский нужен для всего сайта; панель сотрудников всегда на русском
    site_keys = {k for k in STRINGS["de"] if not k.startswith("adm_")}
    assert site_keys <= set(STRINGS["en"]), site_keys - set(STRINGS["en"])


def test_language_from_browser_and_default_german(make_session):
    c = make_session().c
    assert '<html lang="de">' in c.get("/", headers={"Accept-Language": ""}).text
    assert '<html lang="de">' in make_session().c.get("/", headers={"Accept-Language": "fr-FR,fr"}).text
    c2 = make_session().c
    assert '<html lang="en">' in c2.get("/", headers={"Accept-Language": "en-US,en;q=0.9"}).text
    c3 = make_session().c
    assert '<html lang="ru">' in c3.get("/", headers={"Accept-Language": "ru,de;q=0.8"}).text
    # выбор на сайте важнее браузера
    assert '<html lang="de">' in c3.get("/?lang=de").text


# ---------- публичный чат ----------

def test_public_chat_blocks_personal_data_and_does_not_call_llm(make_session, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("LLM не должен вызываться с ПДн")

    monkeypatch.setattr(chat.llm, "configured", lambda: True)
    monkeypatch.setattr(chat.llm, "complete", boom)
    s = make_session()
    for text in ["Мой email ivan@example.com", "Звоните +49 160 95030120", "паспорт C01X00T47", "родился 12.03.1980"]:
        r = s.post_json("/api/public-chat", {"messages": [{"role": "user", "content": text}]})
        assert r.status_code == 200 and r.json()["blocked"] is True, text


def test_public_chat_filters_pii_from_history(monkeypatch):
    seen = {}

    def fake(system, messages, max_tokens=700):
        seen["messages"] = messages
        return "ok"

    monkeypatch.setattr(chat.llm, "configured", lambda: True)
    monkeypatch.setattr(chat.llm, "complete", fake)
    history = [
        {"role": "user", "content": "почта ivan@example.com"},
        {"role": "assistant", "content": "не присылайте"},
        {"role": "user", "content": "нужна виза в Россию"},
    ]
    out = chat.public_reply(history)
    assert out["reply"] == "ok"
    assert all("ivan@example.com" not in m["content"] for m in seen["messages"])


def test_public_chat_recommends_service_without_llm(make_session):
    s = make_session()
    r = s.post_json("/api/public-chat", {"messages": [{"role": "user", "content": "Нужна доверенность для России"}]})
    body = r.json()
    assert r.status_code == 200 and not body["blocked"] and "доверенность" in body["reply"].lower()


def test_public_chat_validation_and_rate_limit(make_session):
    s = make_session()
    assert s.post_json("/api/public-chat", {"messages": []}).status_code == 400
    assert s.post_json("/api/public-chat", {"nope": 1}).status_code == 400
    codes = [
        s.post_json("/api/public-chat", {"messages": [{"role": "user", "content": "hi"}]}).status_code
        for _ in range(25)
    ]
    assert 429 in codes


def test_pii_detector():
    assert pii.detect_pii("hello, I need a visa for Russia in March") == []
    assert pii.detect_pii("поездка 15.03.2027 на 10 дней") == []
    assert "email" in pii.detect_pii("a.b@c.de")
    assert "iban" in pii.detect_pii("DE89370400440532013000")


# ---------- загрузка файлов и анкета ----------

def test_upload_validation(make_session):
    s = make_session()
    s.register("up@example.com")
    cid = s.post_form("/cases", {"service_key": "ru-evisa"}, token_from="/cabinet").headers["location"].rsplit("/", 1)[-1]

    def upload(name, data, kind="passport_scan"):
        r = s.post_form(f"/cases/{cid}/documents", {"kind": kind}, files={"file": (name, data, "application/octet-stream")}, token_from=f"/cases/{cid}")
        return s.c.get(f"/cases/{cid}").text  # flash виден на следующей странице

    assert "Допустимы только PDF" in upload("evil.exe", b"MZ\x90\x00")
    assert "Допустимы только PDF" in upload("fake.pdf", b"not a pdf at all")
    assert "Неверный тип документа" in upload("a.pdf", PDF, kind="../../etc/passwd")
    assert "Файл загружен" in upload("ok.pdf", PDF)


def test_answers_validation():
    svc = CATALOG["ru-evisa"]
    cleaned, errors = validate_answers(svc, {"birth_date": "31-02-2000", "other_citizenship": "hack"}, "ru")
    assert errors["birth_date"] == "bad_date" and errors["other_citizenship"] == "bad_choice"
    assert errors["last_name_latin"] == "required"
    cleaned, errors = validate_answers(svc, {"last_name_latin": "IVANOV", "birth_date": "1980-03-12"}, "ru")
    assert cleaned["last_name_latin"] == "IVANOV" and "birth_date" not in errors


def test_submit_flow_and_locking(make_session):
    s = make_session()
    s.register("flow2@example.com")
    cid = s.post_form("/cases", {"service_key": "power-of-attorney"}, token_from="/cabinet").headers["location"].rsplit("/", 1)[-1]
    # неполное дело отправить нельзя
    s.post_form(f"/cases/{cid}/submit", token_from=f"/cases/{cid}")
    assert "Заполните все обязательные" in s.c.get(f"/cases/{cid}").text

    answers = {
        "name_cyrillic": "Иванов Иван", "name_latin": "IVANOV IVAN", "birth_date": "1980-03-12",
        "address": "Frankfurt", "attorney_name": "Петров Пётр", "purpose": "оформление", "validity": "1y",
    }
    assert s.post_form(f"/cases/{cid}/answers", answers, token_from=f"/cases/{cid}").status_code == 303
    s.post_form(f"/cases/{cid}/documents", {"kind": "passport_scan"}, files={"file": ("p.pdf", PDF, "application/pdf")}, token_from=f"/cases/{cid}")
    assert "100%" in s.c.get(f"/cases/{cid}").text
    s.post_form(f"/cases/{cid}/submit", token_from=f"/cases/{cid}")
    page = s.c.get(f"/cases/{cid}").text
    assert "На проверке" in page and "редактирование закрыто" in page
    # после отправки анкета заблокирована
    s.post_form(f"/cases/{cid}/answers", {"name_cyrillic": "Другой"}, token_from=f"/cases/{cid}")
    assert "Иванов Иван" in s.c.get(f"/cases/{cid}").text


def test_case_chat_fallback_summarizes_missing(make_session):
    s = make_session()
    s.register("chat@example.com")
    cid = s.post_form("/cases", {"service_key": "ru-evisa"}, token_from="/cabinet").headers["location"].rsplit("/", 1)[-1]
    r = s.post_json(f"/api/cases/{cid}/chat", {"message": "что осталось?"}, token_from=f"/cases/{cid}")
    assert r.status_code == 200 and "Не заполнено" in r.json()["messages"][-1]["text"]
    assert s.post_json(f"/api/cases/{cid}/chat", {"message": ""}, token_from=f"/cases/{cid}").status_code == 400
    assert s.post_json(f"/api/cases/{cid}/chat", {"message": "x" * 2001}, token_from=f"/cases/{cid}").status_code == 400
    # история видна при перезагрузке
    assert "что осталось?" in s.c.get(f"/cases/{cid}").text
