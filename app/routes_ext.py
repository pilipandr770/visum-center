"""Расширение Chrome для сотрудников: ключи доступа (админка) и API дел для заполнения порталов.

Расширение ничего не отправляет на порталы само: оно только вписывает данные дела в поля открытой страницы.
Капчу, оплату и кнопку «Отправить» делает сотрудник. Доступ — по личному ключу сотрудника (Bearer),
ключ хранится в базе только как SHA-256, его можно отозвать. Каждое обращение пишется в журнал.
"""
import hashlib
import io
import secrets
import zipfile
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from . import catalog, config, files, security, submission
from .catalog import active, loc
from .db import get_db
from .models import DELIVERABLE_KIND, Case, ExtToken, User
from .web import audit, client_ip, csrf_guard, flash, render, require_staff

router = APIRouter()
LIST_STATUSES = ("review", "needs_info", "submitted", "collecting", "draft")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def ext_dir():
    from pathlib import Path
    return Path(__file__).resolve().parent.parent / "extension"


# ---------- админка: ключи и скачивание ----------

@router.get("/admin/extension")
def ext_page(request: Request, staff: User = Depends(require_staff), db: Session = Depends(get_db), new_token: str = ""):
    tokens = list(db.scalars(select(ExtToken).where(ExtToken.user_id == staff.id, ExtToken.revoked.is_(False))
                             .order_by(ExtToken.created_at.desc())))
    return render(request, "admin/extension.html", user=staff, tokens=tokens, new_token=new_token,
                  store_url=config.EXT_STORE_URL, site_url=str(request.base_url).rstrip("/"))


@router.post("/admin/extension/token", dependencies=[Depends(csrf_guard)])
def ext_token_create(request: Request, label: str = Form(""), staff: User = Depends(require_staff),
                     db: Session = Depends(get_db)):
    token = "vcx_" + secrets.token_urlsafe(32)
    db.add(ExtToken(user_id=staff.id, token_hash=_hash(token), label=label.strip()[:80] or "Chrome"))
    db.commit()
    audit(db, "ext_token_created", user_id=staff.id)
    # ключ показываем один раз, прямо в ответе (не в URL и не в сессии)
    return ext_page(request, staff, db, new_token=token)


@router.post("/admin/extension/token/{token_id}/revoke", dependencies=[Depends(csrf_guard)])
def ext_token_revoke(token_id: str, request: Request, staff: User = Depends(require_staff), db: Session = Depends(get_db)):
    t = db.get(ExtToken, token_id)
    if t is None or (t.user_id != staff.id and not staff.is_admin):
        raise HTTPException(404)
    t.revoked = True
    db.commit()
    audit(db, "ext_token_revoked", user_id=staff.id)
    flash(request, "adm_ext_revoked")
    return RedirectResponse("/admin/extension", status_code=303)


@router.get("/admin/extension.zip")
def ext_zip(staff: User = Depends(require_staff)):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(ext_dir().rglob("*")):
            if p.is_file():
                z.write(p, "visumcenter-extension/" + p.relative_to(ext_dir()).as_posix())
    return Response(buf.getvalue(), media_type="application/zip", headers={
        "Content-Disposition": 'attachment; filename="visumcenter-extension.zip"', "Cache-Control": "no-store"})


# ---------- API для расширения ----------

def ext_staff(request: Request, db: Session = Depends(get_db)) -> User:
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if not token.startswith("vcx_") or not security.ext_limiter.allow(client_ip(request)):
        raise HTTPException(401, "bad_token")
    t = db.scalar(select(ExtToken).options(selectinload(ExtToken.user)).where(ExtToken.token_hash == _hash(token)))
    if t is None or t.revoked or not t.user.is_active or not t.user.is_staff:
        raise HTTPException(401, "bad_token")
    t.last_used_at = datetime.now(timezone.utc)
    db.commit()
    return t.user


def _ext_case(db: Session, case_id: str) -> Case:
    case = db.get(Case, case_id)
    if case is None:
        raise HTTPException(404, "not_found")
    return case


@router.get("/api/ext/me")
def ext_me(staff: User = Depends(ext_staff)):
    return {"email": staff.email, "name": staff.full_name}


@router.get("/api/ext/cases")
def ext_cases(q: str = "", staff: User = Depends(ext_staff), db: Session = Depends(get_db)):
    stmt = (select(Case).options(selectinload(Case.user)).join(User, Case.user_id == User.id)
            .where(Case.status.in_(LIST_STATUSES)))
    q = q.strip()[:100]
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(or_(func.lower(User.email).like(like), func.lower(User.full_name).like(like), Case.id.like(f"{q.lower()}%")))
    cases = db.scalars(stmt.order_by(Case.updated_at.desc()).limit(40))
    out = []
    for c in cases:
        svc = catalog.get_service(c.service_key)
        a = c.answers or {}
        name = " ".join(x for x in (a.get("first_name_latin"), a.get("last_name_latin")) if x) or c.user.full_name or c.user.email
        out.append({"id": c.id, "short": c.id[:8], "client": name, "service": loc(svc["title"], "ru") if svc else c.service_key,
                    "status": c.status})
    return {"cases": out}


@router.get("/api/ext/cases/{case_id}")
def ext_case(case_id: str, staff: User = Depends(ext_staff), db: Session = Depends(get_db)):
    case = _ext_case(db, case_id)
    svc = catalog.get_service(case.service_key)
    answers = dict(case.answers or {})
    fields = []
    for f in svc["fields"]:
        if not active(f, answers):
            continue
        v = str(answers.get(f["key"], "") or "")
        display = v
        if f["type"] == "select" and v:
            display = next((loc(c["label"], "en") for c in f["choices"] if c["value"] == v), v)
        fields.append({"key": f["key"], "type": f["type"], "label": loc(f["label"], "ru"), "label_en": loc(f["label"], "en"),
                       "value": v, "display": display})
    labels = {d["kind"]: loc(d["label"], "ru") for d in svc["documents"]}
    docs = [{"id": d.id, "kind": d.kind, "label": labels.get(d.kind, d.kind), "name": d.original_name,
             "content_type": d.content_type, "review": d.review}
            for d in case.documents if d.kind != DELIVERABLE_KIND and d.review != "rejected"]
    g = submission.guide(svc)
    audit(db, "ext_case_opened", user_id=staff.id, case_id=case.id)
    return {"id": case.id, "short": case.id[:8], "service_key": case.service_key, "service": loc(svc["title"], "ru"),
            "country": svc.get("country", ""), "portal": {"name": g["name"], "url": g["url"]},
            "client": {"name": case.user.full_name, "email": case.user.email},
            "values": {**answers, "email": case.user.email}, "fields": fields, "documents": docs,
            "admin_url": f"/admin/cases/{case.id}#submission"}


@router.get("/api/ext/cases/{case_id}/documents/{doc_id}")
def ext_document(case_id: str, doc_id: str, staff: User = Depends(ext_staff), db: Session = Depends(get_db)):
    case = _ext_case(db, case_id)
    doc = next((d for d in case.documents if d.id == doc_id), None)
    if doc is None:
        raise HTTPException(404, "not_found")
    data = files.read_decrypted(case.id, doc.stored_name)
    audit(db, "ext_document_read", user_id=staff.id, case_id=case.id)
    return Response(data, media_type=doc.content_type or "application/octet-stream", headers={"Cache-Control": "no-store"})
