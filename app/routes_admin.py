"""Панель сотрудников: операторы обрабатывают дела, суперадмин дополнительно управляет сотрудниками
и видит журнал. Клиентам панель не видна (404), каждое действие с делом пишется в журнал."""
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from . import catalog, docgen, files, finplan, insurance, security
from .db import SessionLocal, get_db
from .models import (
    DELIVERABLE_KIND, InsuranceClick, OPERATOR_STATUSES, QUEUE_STATUSES, ROLES, STAFF_ROLES, STATUSES,
    AuditLog, Case, CaseNote, Document, User,
)
from .routes_auth import EMAIL_RE
from .web import audit, csrf_guard, flash, render, require_admin, require_staff

router = APIRouter(prefix="/admin")

PAGE_SIZE = 50
NOTE_MAX = 4000
DRAFT_MAX = 100_000


def _case(db: Session, case_id: str) -> Case:
    case = db.get(Case, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="not found")
    return case


def _staff(db: Session) -> list[User]:
    return list(db.scalars(
        select(User).where(User.role.in_(STAFF_ROLES), User.is_active.is_(True)).order_by(User.full_name, User.email)
    ))


@router.get("")
def dashboard(
    request: Request,
    status: str = "queue",
    service: str = "",
    who: str = "all",
    q: str = "",
    page: int = 1,
    staff: User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    stmt = select(Case).options(selectinload(Case.user), selectinload(Case.assignee), selectinload(Case.documents))
    if status == "queue":
        stmt = stmt.where(Case.status.in_(QUEUE_STATUSES))
    elif status in STATUSES:
        stmt = stmt.where(Case.status == status)
    else:
        status = "all"
    if service in catalog.CATALOG:
        stmt = stmt.where(Case.service_key == service)
    else:
        service = ""
    if who == "me":
        stmt = stmt.where(Case.assigned_to == staff.id)
    elif who == "none":
        stmt = stmt.where(Case.assigned_to.is_(None))
    else:
        who = "all"
    q = q.strip()[:100]
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.join(User, Case.user_id == User.id).where(
            or_(func.lower(User.email).like(like), func.lower(User.full_name).like(like), Case.id.like(f"{q.lower()}%"))
        )
    page = max(page, 1)
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    cases = list(db.scalars(
        stmt.order_by(Case.updated_at.desc()).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)
    ))
    counts = dict(db.execute(select(Case.status, func.count()).group_by(Case.status)).all())
    mine_open = db.scalar(
        select(func.count()).select_from(Case).where(Case.assigned_to == staff.id, Case.status.in_(QUEUE_STATUSES))
    )
    unassigned = db.scalar(
        select(func.count()).select_from(Case).where(Case.assigned_to.is_(None), Case.status == "review")
    )
    return render(
        request, "admin/dashboard.html", user=staff, cases=cases, total=total, page=page,
        pages=max(1, -(-total // PAGE_SIZE)), counts=counts, mine_open=mine_open, unassigned=unassigned,
        f={"status": status, "service": service, "who": who, "q": q},
        statuses=STATUSES, services=catalog.CATALOG,
        progress=lambda c: catalog.progress(catalog.get_service(c.service_key), c.answers or {}, c.documents),
    )


@router.get("/cases/{case_id}")
def case_detail(case_id: str, request: Request, staff: User = Depends(require_staff), db: Session = Depends(get_db)):
    case = _case(db, case_id)
    svc = catalog.get_service(case.service_key)
    audit(db, "staff_case_viewed", user_id=staff.id, case_id=case.id)
    history = list(db.scalars(
        select(AuditLog).where(AuditLog.case_id == case.id).order_by(AuditLog.id.desc()).limit(100)
    ))
    actor_ids = {h.user_id for h in history if h.user_id}
    actors = {u.id: u for u in db.scalars(select(User).where(User.id.in_(actor_ids)))} if actor_ids else {}
    return render(
        request, "admin/case.html", user=staff, case=case, svc=svc, client=case.user,
        progress=catalog.progress(svc, case.answers or {}, case.documents),
        staff_list=_staff(db), operator_statuses=OPERATOR_STATUSES,
        history=history, actors=actors, messages=case.messages[-100:],
        is_doc=docgen.is_document_service(svc), deliverables=[d for d in case.documents if d.kind == DELIVERABLE_KIND],
        fin=finplan.compute(case.answers or {}) if docgen.is_document_service(svc) else None, finplan=finplan,
    )


@router.post("/cases/{case_id}/status", dependencies=[Depends(csrf_guard)])
def change_status(
    case_id: str,
    request: Request,
    status: str = Form(""),
    message: str = Form(""),
    staff: User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    case = _case(db, case_id)
    message = message.strip()[:NOTE_MAX]
    if status not in OPERATOR_STATUSES or status == case.status:
        flash(request, "adm_bad_status", "err")
        return RedirectResponse(f"/admin/cases/{case.id}", status_code=303)
    if status == "needs_info" and not message:
        # клиент должен понять, что именно исправить
        flash(request, "adm_need_message", "err")
        return RedirectResponse(f"/admin/cases/{case.id}", status_code=303)
    previous = case.status
    case.status = status
    if case.assigned_to is None:
        case.assigned_to = staff.id
    if message:
        db.add(CaseNote(case_id=case.id, author_id=staff.id, body=message, to_client=True))
    db.commit()
    audit(db, "staff_status_changed", user_id=staff.id, case_id=case.id, detail=f"{previous}->{status}")
    flash(request, "adm_status_saved")
    return RedirectResponse(f"/admin/cases/{case.id}", status_code=303)


@router.post("/cases/{case_id}/assign", dependencies=[Depends(csrf_guard)])
def assign(
    case_id: str,
    request: Request,
    assignee: str = Form(""),
    staff: User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    case = _case(db, case_id)
    if assignee == "":
        case.assigned_to = None
    else:
        target = db.get(User, assignee)
        if target is None or not target.is_staff or not target.is_active:
            flash(request, "adm_bad_assignee", "err")
            return RedirectResponse(f"/admin/cases/{case.id}", status_code=303)
        # оператор может взять дело себе; передавать другим — только суперадмин
        if target.id != staff.id and not staff.is_admin:
            raise HTTPException(status_code=404, detail="not found")
        case.assigned_to = target.id
    db.commit()
    audit(db, "staff_assigned", user_id=staff.id, case_id=case.id, detail=case.assigned_to or "none")
    flash(request, "adm_assigned")
    return RedirectResponse(f"/admin/cases/{case.id}", status_code=303)


@router.post("/cases/{case_id}/notes", dependencies=[Depends(csrf_guard)])
def add_note(
    case_id: str,
    request: Request,
    body: str = Form(""),
    to_client: str = Form(""),
    staff: User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    case = _case(db, case_id)
    body = body.strip()[:NOTE_MAX]
    if not body:
        flash(request, "adm_empty_note", "err")
        return RedirectResponse(f"/admin/cases/{case.id}", status_code=303)
    db.add(CaseNote(case_id=case.id, author_id=staff.id, body=body, to_client=bool(to_client)))
    db.commit()
    audit(db, "staff_note_added", user_id=staff.id, case_id=case.id, detail="to_client" if to_client else "internal")
    flash(request, "adm_note_saved")
    return RedirectResponse(f"/admin/cases/{case.id}#notes", status_code=303)


@router.get("/cases/{case_id}/documents/{doc_id}")
def download(case_id: str, doc_id: str, staff: User = Depends(require_staff), db: Session = Depends(get_db)):
    case = _case(db, case_id)
    doc = db.get(Document, doc_id)
    if doc is None or doc.case_id != case.id:
        raise HTTPException(status_code=404, detail="not found")
    try:
        data = files.read_decrypted(case.id, doc.stored_name)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="not found")
    audit(db, "staff_document_downloaded", user_id=staff.id, case_id=case.id, detail=doc.kind)
    return Response(
        content=data,
        media_type=doc.content_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(doc.original_name)}",
            "Cache-Control": "no-store",
        },
    )


# ---------- суперадмин ----------

@router.get("/staff")
def staff_page(request: Request, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    people = list(db.scalars(select(User).where(User.role.in_(STAFF_ROLES)).order_by(User.role, User.email)))
    return render(request, "admin/staff.html", user=admin, people=people, roles=STAFF_ROLES)


@router.post("/staff", dependencies=[Depends(csrf_guard)])
def staff_create(
    request: Request,
    email: str = Form(""),
    full_name: str = Form(""),
    password: str = Form(""),
    role: str = Form("operator"),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    email = email.strip().lower()
    if role not in STAFF_ROLES or not EMAIL_RE.match(email) or len(email) > 254:
        flash(request, "err_generic", "err")
        return RedirectResponse("/admin/staff", status_code=303)
    if len(password) < 12 or len(password) > 200:
        flash(request, "adm_staff_password", "err")
        return RedirectResponse("/admin/staff", status_code=303)
    if db.scalar(select(User).where(User.email == email)):
        flash(request, "adm_staff_exists", "err")
        return RedirectResponse("/admin/staff", status_code=303)
    person = User(
        email=email, full_name=full_name.strip()[:200], role=role,
        password_hash=security.hash_password(password), consent_at=datetime.now(timezone.utc),
    )
    db.add(person)
    db.commit()
    audit(db, "admin_staff_created", user_id=admin.id, detail=f"{person.id}:{role}")
    flash(request, "adm_staff_created")
    return RedirectResponse("/admin/staff", status_code=303)


@router.post("/staff/{person_id}", dependencies=[Depends(csrf_guard)])
def staff_update(
    person_id: str,
    request: Request,
    role: str = Form(""),
    active: str = Form(""),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    person = db.get(User, person_id)
    if person is None or not person.is_staff:
        raise HTTPException(status_code=404, detail="not found")
    if person.id == admin.id:
        # суперадмин не может случайно отключить или понизить сам себя и остаться без доступа
        flash(request, "adm_staff_self", "err")
        return RedirectResponse("/admin/staff", status_code=303)
    if role not in ROLES:
        flash(request, "err_generic", "err")
        return RedirectResponse("/admin/staff", status_code=303)
    person.role = role
    person.is_active = bool(active)
    if role == "client" or not person.is_active:
        # снять с бывшего сотрудника открытые дела, чтобы они вернулись в общую очередь
        for c in db.scalars(select(Case).where(Case.assigned_to == person.id)):
            c.assigned_to = None
    db.commit()
    audit(db, "admin_staff_updated", user_id=admin.id, detail=f"{person.id}:{role}:{'on' if person.is_active else 'off'}")
    flash(request, "adm_staff_saved")
    return RedirectResponse("/admin/staff", status_code=303)


@router.get("/audit")
def audit_page(request: Request, page: int = 1, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    page = max(page, 1)
    rows = list(db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).offset((page - 1) * 100).limit(100)))
    ids = {r.user_id for r in rows if r.user_id}
    actors = {u.id: u for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}
    return render(request, "admin/audit.html", user=admin, rows=rows, actors=actors, page=page)


@router.get("/insurance")
def insurance_stats(request: Request, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Переходы к страховщикам: для сверки с отчётом партнёрской сети."""
    since = datetime.now(timezone.utc) - timedelta(days=30)
    total = dict(db.execute(select(InsuranceClick.offer_key, func.count()).group_by(InsuranceClick.offer_key)).all())
    recent = dict(db.execute(select(InsuranceClick.offer_key, func.count()).where(InsuranceClick.created_at >= since)
                             .group_by(InsuranceClick.offer_key)).all())
    by_source = db.execute(select(InsuranceClick.source, func.count()).where(InsuranceClick.created_at >= since)
                           .group_by(InsuranceClick.source).order_by(func.count().desc())).all()
    rows = [{"offer": o, "total": total.get(o["key"], 0), "recent": recent.get(o["key"], 0),
             "affiliated": insurance.affiliated(o)} for o in insurance.OFFERS]
    return render(request, "admin/insurance.html", user=admin, rows=rows, by_source=by_source)


# ---------- документ-сервис: черновик от ИИ, правка, выдача DOCX ----------

def _doc_case(db: Session, case_id: str) -> tuple[Case, dict]:
    case = _case(db, case_id)
    svc = catalog.get_service(case.service_key)
    if not docgen.is_document_service(svc):
        raise HTTPException(status_code=404, detail="not found")
    return case, svc


def _generate_in_background(case_id: str) -> None:
    """Модель пишет план 1–3 минуты, поэтому не держим запрос сотрудника."""
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        if case is None:
            return
        text = docgen.generate_draft(catalog.get_service(case.service_key), case.answers or {})
        case.draft_state = "ready" if text else "failed"
        if text:
            case.draft = text
        db.commit()


@router.post("/cases/{case_id}/draft/generate", dependencies=[Depends(csrf_guard)])
def draft_generate(case_id: str, request: Request, background: BackgroundTasks,
                   staff: User = Depends(require_staff), db: Session = Depends(get_db)):
    case, _svc = _doc_case(db, case_id)
    if case.draft_state != "generating":
        case.draft_state = "generating"
        if case.assigned_to is None:
            case.assigned_to = staff.id
        db.commit()
        background.add_task(_generate_in_background, case.id)
        audit(db, "staff_draft_generate", user_id=staff.id, case_id=case.id)
    return RedirectResponse(f"/admin/cases/{case.id}#draft", status_code=303)


@router.post("/cases/{case_id}/draft", dependencies=[Depends(csrf_guard)])
def draft_save(case_id: str, request: Request, draft: str = Form(""),
               staff: User = Depends(require_staff), db: Session = Depends(get_db)):
    case, _svc = _doc_case(db, case_id)
    case.draft = draft.replace("\r\n", "\n")[:DRAFT_MAX]
    case.draft_state = "ready"
    db.commit()
    audit(db, "staff_draft_saved", user_id=staff.id, case_id=case.id)
    flash(request, "adm_draft_saved")
    return RedirectResponse(f"/admin/cases/{case.id}#draft", status_code=303)


@router.get("/cases/{case_id}/draft.docx")
def draft_preview(case_id: str, staff: User = Depends(require_staff), db: Session = Depends(get_db)):
    case, svc = _doc_case(db, case_id)
    data = docgen.build_docx(svc, case.answers or {}, case.draft or "")
    return Response(data, media_type=files.DOCX_TYPE, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(docgen.file_name(svc, case.answers or {}))}",
        "Cache-Control": "no-store"})


@router.post("/cases/{case_id}/deliver", dependencies=[Depends(csrf_guard)])
def deliver(case_id: str, request: Request, staff: User = Depends(require_staff), db: Session = Depends(get_db)):
    """Собрать DOCX из утверждённого черновика и положить клиенту в кабинет (зашифрованно). Дело — «готово»."""
    case, svc = _doc_case(db, case_id)
    if not (case.draft or "").strip():
        flash(request, "adm_draft_empty", "err")
        return RedirectResponse(f"/admin/cases/{case.id}#draft", status_code=303)
    data = docgen.build_docx(svc, case.answers or {}, case.draft)
    for old in [d for d in case.documents if d.kind == DELIVERABLE_KIND]:
        files.delete_file(case.id, old.stored_name)
        db.delete(old)
    meta = files.save_generated(case.id, data)
    db.add(Document(case_id=case.id, kind=DELIVERABLE_KIND, original_name=docgen.file_name(svc, case.answers or {}), **meta))
    case.status = "done"
    if case.assigned_to is None:
        case.assigned_to = staff.id
    lang = docgen.plan_lang(case.answers or {})
    db.add(CaseNote(case_id=case.id, author_id=staff.id, to_client=True, body={
        "ru": "Готовый документ лежит в вашем деле, раздел «Готовый документ». Если нужно что-то поправить, напишите нам.",
        "en": "Your finished document is in your case under \"Finished document\". If anything needs changing, write to us.",
    }.get(lang, "Ihr fertiges Dokument liegt in Ihrem Vorgang unter „Fertiges Dokument“. Für Änderungen schreiben Sie uns.")))
    db.commit()
    audit(db, "staff_document_delivered", user_id=staff.id, case_id=case.id)
    flash(request, "adm_delivered")
    return RedirectResponse(f"/admin/cases/{case.id}", status_code=303)
