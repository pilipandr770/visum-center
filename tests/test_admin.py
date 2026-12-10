"""Панель сотрудников: кто куда может попасть, обработка дела, суперадмин и журнал."""
import re
import uuid

from sqlalchemy import select

from app import manage
from app.db import SessionLocal
from app.models import AuditLog, Case, User

from .conftest import PASSWORD, PDF

STAFF_PASSWORD = "staff-password-long-enough"


def _tag():
    return uuid.uuid4().hex[:8]


def _login(s, email, password):
    return s.post_form("/login", {"email": email, "password": password}, token_from="/login")


def _admin(make_session):
    email = f"boss-{_tag()}@example.com"
    manage.create_admin(email, "Boss", STAFF_PASSWORD)
    s = make_session()
    r = _login(s, email, STAFF_PASSWORD)
    assert r.status_code == 303 and r.headers["location"] == "/admin"
    return s


def _operator(make_session, admin):
    email = f"op-{_tag()}@example.com"
    r = admin.post_form(
        "/admin/staff",
        {"email": email, "full_name": "Operator", "password": STAFF_PASSWORD, "role": "operator"},
        token_from="/admin/staff",
    )
    assert r.status_code == 303
    s = make_session()
    assert _login(s, email, STAFF_PASSWORD).headers["location"] == "/admin"
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.email == email))
    return s, uid, email


def _client_with_submitted_case(make_session):
    c = make_session()
    assert c.register(f"client-{_tag()}@example.com").status_code == 303
    r = c.post_form("/cases", {"service_key": "power-of-attorney"}, token_from="/cabinet")
    case_id = r.headers["location"].rsplit("/", 1)[-1]
    # заполняем дело напрямую, чтобы не зависеть от состава анкеты
    from app import catalog
    svc = catalog.get_service("power-of-attorney")
    answers = {}
    for f in svc["fields"]:
        if f["type"] == "date":
            answers[f["key"]] = "1980-01-01"
        elif f["type"] == "select":
            answers[f["key"]] = f["choices"][0]["value"]
        else:
            answers[f["key"]] = "Test value"
    assert c.post_form(f"/cases/{case_id}/answers", answers, token_from=f"/cases/{case_id}").status_code == 303
    for d in svc["documents"]:
        c.post_form(f"/cases/{case_id}/documents", {"kind": d["kind"]},
                    files={"file": ("doc.pdf", PDF, "application/pdf")}, token_from=f"/cases/{case_id}")
    assert c.post_form(f"/cases/{case_id}/submit", token_from=f"/cases/{case_id}").status_code == 303
    with SessionLocal() as db:
        assert db.get(Case, case_id).status == "review"
    return c, case_id


def test_client_and_anonymous_cannot_see_panel(make_session):
    anon = make_session()
    assert anon.c.get("/admin").status_code == 303  # на вход
    c, case_id = _client_with_submitted_case(make_session)
    for path in ("/admin", f"/admin/cases/{case_id}", "/admin/staff", "/admin/audit"):
        assert c.c.get(path).status_code == 404, path
    assert c.post_form(f"/admin/cases/{case_id}/status", {"status": "done"}, token_from="/cabinet").status_code == 404
    assert c.post_form("/admin/staff", {"email": "x@example.com", "password": STAFF_PASSWORD, "role": "admin"},
                       token_from="/cabinet").status_code == 404


def test_operator_processes_case_and_client_sees_message(make_session):
    admin = _admin(make_session)
    op, op_id, _ = _operator(make_session, admin)
    client, case_id = _client_with_submitted_case(make_session)

    dash = op.c.get("/admin")
    assert dash.status_code == 200 and case_id[:8] in dash.text
    page = op.c.get(f"/admin/cases/{case_id}")
    assert page.status_code == 200 and "Test value" in page.text
    doc_id = re.search(rf"/admin/cases/{case_id}/documents/([0-9a-f]{{32}})\"", page.text).group(1)
    dl = op.c.get(f"/admin/cases/{case_id}/documents/{doc_id}")
    assert dl.status_code == 200 and dl.content == PDF

    # «нужны уточнения» без сообщения не проходит
    op.post_form(f"/admin/cases/{case_id}/status", {"status": "needs_info"}, token_from=f"/admin/cases/{case_id}")
    with SessionLocal() as db:
        assert db.get(Case, case_id).status == "review"

    op.post_form(f"/admin/cases/{case_id}/status",
                 {"status": "needs_info", "message": "Загрузите паспорт в цвете"}, token_from=f"/admin/cases/{case_id}")
    op.post_form(f"/admin/cases/{case_id}/notes", {"body": "Внутренняя пометка для коллег"},
                 token_from=f"/admin/cases/{case_id}")
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        assert case.status == "needs_info" and case.assigned_to == op_id

    # клиент видит сообщение, но не внутреннюю заметку, и снова может править дело
    cp = client.c.get(f"/cases/{case_id}")
    assert "Загрузите паспорт в цвете" in cp.text
    assert "Внутренняя пометка" not in cp.text
    assert client.post_form(f"/cases/{case_id}/submit", token_from=f"/cases/{case_id}").status_code == 303
    with SessionLocal() as db:
        assert db.get(Case, case_id).status == "review"

    # всё записано в журнал от имени оператора
    with SessionLocal() as db:
        actions = set(db.scalars(select(AuditLog.action).where(AuditLog.case_id == case_id, AuditLog.user_id == op_id)))
    assert {"staff_case_viewed", "staff_document_downloaded", "staff_status_changed", "staff_note_added"} <= actions


def test_operator_cannot_manage_staff_or_assign_others(make_session):
    admin = _admin(make_session)
    op, op_id, _ = _operator(make_session, admin)
    _, other_id, _ = _operator(make_session, admin)
    _, case_id = _client_with_submitted_case(make_session)
    assert op.c.get("/admin/staff").status_code == 404
    assert op.c.get("/admin/audit").status_code == 404
    r = op.post_form(f"/admin/cases/{case_id}/assign", {"assignee": other_id}, token_from="/admin")
    assert r.status_code == 404
    op.post_form(f"/admin/cases/{case_id}/assign", {"assignee": op_id}, token_from="/admin")
    with SessionLocal() as db:
        assert db.get(Case, case_id).assigned_to == op_id


def test_admin_disables_operator_and_session_dies(make_session):
    admin = _admin(make_session)
    op, op_id, email = _operator(make_session, admin)
    _, case_id = _client_with_submitted_case(make_session)
    op.post_form(f"/admin/cases/{case_id}/assign", {"assignee": op_id}, token_from="/admin")

    admin.post_form(f"/admin/staff/{op_id}", {"role": "operator"}, token_from="/admin/staff")  # active снят
    assert op.c.get("/admin").status_code == 303  # сессия больше не действует
    assert _login(make_session(), email, STAFF_PASSWORD).status_code == 401
    with SessionLocal() as db:
        assert db.get(Case, case_id).assigned_to is None  # дело вернулось в очередь
    assert admin.c.get("/admin/audit").status_code == 200


def test_admin_cannot_lock_himself_out(make_session):
    admin = _admin(make_session)
    page = admin.c.get("/admin/staff")
    with SessionLocal() as db:
        me = db.scalar(select(User).where(User.role == "admin").order_by(User.created_at.desc()))
    admin.post_form(f"/admin/staff/{me.id}", {"role": "client"}, token_from="/admin/staff")
    with SessionLocal() as db:
        assert db.get(User, me.id).role == "admin"
    assert page.status_code == 200


def test_staff_pages_render_both_languages(make_session):
    admin = _admin(make_session)
    _, case_id = _client_with_submitted_case(make_session)
    for lang in ("ru", "de", "en"):
        admin.c.get(f"/admin?lang={lang}")
        for path in ("/admin", "/admin?status=all", f"/admin/cases/{case_id}", "/admin/staff", "/admin/audit", "/admin?q=client",
                     "/admin/inbox"):
            r = admin.c.get(path)
            assert r.status_code == 200, path
            assert "[[" not in r.text, (lang, path)
            assert '<html lang="ru">' in r.text, (lang, path)  # панель всегда на русском


def test_weak_staff_password_rejected(make_session):
    admin = _admin(make_session)
    email = f"weak-{_tag()}@example.com"
    admin.post_form("/admin/staff", {"email": email, "password": "short", "role": "operator"}, token_from="/admin/staff")
    with SessionLocal() as db:
        assert db.scalar(select(User).where(User.email == email)) is None
    assert PASSWORD  # пароль клиентов в conftest не меняем
