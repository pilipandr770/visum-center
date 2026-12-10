"""Панель сотрудников: операторы обрабатывают дела, суперадмин дополнительно управляет сотрудниками
и видит журнал. Клиентам панель не видна (404), каждое действие с делом пишется в журнал."""
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from . import casechat, config, catalog, docgen, files, finplan, insurance, security, submission
from .db import SessionLocal, get_db
from .models import (
    CHAT_KIND, DELIVERABLE_KIND, EDITABLE_STATUSES, InsuranceClick, OPERATOR_STATUSES, QUEUE_STATUSES, ROLES, STAFF_ROLES, STATUSES,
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
    elif status == "filling":  # клиент ещё заполняет: черновики и сбор документов
        stmt = stmt.where(Case.status.in_(("draft", "collecting")))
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
    # напоминания «проверить статус заявки»: поданные дела, у которых подошла дата проверки
    followups = [c for c in db.scalars(select(Case).options(selectinload(Case.user)).where(Case.status == "submitted"))
                 if submission.followup_due(c)]
    return render(
        request, "admin/dashboard.html", user=staff, cases=cases, total=total, page=page, followups=followups,
        pages=max(1, -(-total // PAGE_SIZE)), counts=counts, mine_open=mine_open, unassigned=unassigned,
        f={"status": status, "service": service, "who": who, "q": q},
        statuses=STATUSES, services=catalog.CATALOG,
        progress=lambda c: catalog.progress(catalog.get_service(c.service_key), c.answers or {},
                                            [d for d in c.documents if d.review != "rejected"]),
        waiting=casechat.waiting_for_staff,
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
    msgs = casechat.messages_after(case, 0, f"/admin/cases/{case.id}", staff_view=True)[-150:]
    case.staff_seen_at = datetime.now(timezone.utc)
    db.commit()
    return render(
        request, "admin/case.html", user=staff, case=case, svc=svc, client=case.user,
        progress=catalog.progress(svc, case.answers or {}, [d for d in case.documents if d.review != "rejected"]),
        staff_list=_staff(db), operator_statuses=OPERATOR_STATUSES,
        history=history, actors=actors, messages=msgs, last_id=msgs[-1]["id"] if msgs else 0,
        chat_files=[d for d in case.documents if d.kind == CHAT_KIND], waiting=casechat.waiting_for_staff(case),
        sub_on=submission.applies(svc), sub_guide=submission.guide(svc), sub=submission.state(case),
        sub_fields=submission.portal_fields(svc, case.answers or {}),
        sub_default_decision=submission.default_decision(svc), today=date.today().isoformat(),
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
    # клиент видит смену статуса и сообщение сотрудника в чате своего дела
    casechat.notify(db, case, "status", status=t_status(status, casechat.client_lang(case)))
    if message:
        casechat.post(db, case, "staff", message, author_id=staff.id)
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
    if to_client:
        casechat.post(db, case, "staff", body, author_id=staff.id)  # сообщение клиенту идёт в чат дела
    else:
        db.add(CaseNote(case_id=case.id, author_id=staff.id, body=body, to_client=False))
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
    db.flush()
    delivered = next(d for d in case.documents if d.kind == DELIVERABLE_KIND) if any(
        d.kind == DELIVERABLE_KIND for d in case.documents) else None
    casechat.notify(db, case, "deliverable", doc_id=delivered.id if delivered else None,
                    doc=docgen.file_name(svc, case.answers or {}))
    db.commit()
    audit(db, "staff_document_delivered", user_id=staff.id, case_id=case.id)
    flash(request, "adm_delivered")
    return RedirectResponse(f"/admin/cases/{case.id}", status_code=303)



# ---------- чат дела и решение по документам ----------

def t_status(status: str, lang: str) -> str:
    from .i18n import STRINGS
    return STRINGS.get(lang, STRINGS["de"]).get(f"status_{status}", status)


@router.get("/cases/{case_id}/chat")
def staff_chat_poll(case_id: str, after: int = 0, staff: User = Depends(require_staff), db: Session = Depends(get_db)):
    case = _case(db, case_id)
    out = {"messages": casechat.messages_after(case, after, f"/admin/cases/{case.id}", staff_view=True),
           "with_staff": case.chat_with_staff}
    case.staff_seen_at = datetime.now(timezone.utc)
    db.commit()
    return out


@router.post("/cases/{case_id}/chat", dependencies=[Depends(csrf_guard)])
async def staff_chat_send(case_id: str, request: Request, staff: User = Depends(require_staff), db: Session = Depends(get_db)):
    """Ответ сотрудника клиенту в чат дела. Пока сотрудник ведёт разговор, ИИ молчит."""
    case = _case(db, case_id)
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse({"error": "bad request"}, status_code=400)
    text = str(payload.get("message", "")).strip() if isinstance(payload, dict) else ""
    after = payload.get("after", 0) if isinstance(payload, dict) and isinstance(payload.get("after"), int) else 0
    if not text or len(text) > NOTE_MAX:
        return JSONResponse({"error": "bad request"}, status_code=400)
    casechat.post(db, case, "staff", text, author_id=staff.id)
    case.chat_with_staff = True
    case.staff_seen_at = datetime.now(timezone.utc)
    if case.assigned_to is None:
        case.assigned_to = staff.id
    db.commit()
    db.refresh(case)
    audit(db, "staff_chat_message", user_id=staff.id, case_id=case.id)
    return {"messages": casechat.messages_after(case, after, f"/admin/cases/{case.id}", staff_view=True),
            "with_staff": case.chat_with_staff}


@router.post("/cases/{case_id}/chat/bot", dependencies=[Depends(csrf_guard)])
def staff_chat_to_bot(case_id: str, staff: User = Depends(require_staff), db: Session = Depends(get_db)):
    case = _case(db, case_id)
    if case.chat_with_staff:
        case.chat_with_staff = False
        casechat.notify(db, case, "to_bot")
        db.commit()
    return RedirectResponse(f"/admin/cases/{case.id}#chat", status_code=303)


@router.post("/cases/{case_id}/documents/{doc_id}/review", dependencies=[Depends(csrf_guard)])
def review_document(case_id: str, doc_id: str, request: Request, decision: str = Form(""), note: str = Form(""),
                    kind: str = Form(""), staff: User = Depends(require_staff), db: Session = Depends(get_db)):
    """Решение по файлу: принять, отправить на замену (с причиной клиенту в чат) или назначить тип файлу из чата."""
    case = _case(db, case_id)
    svc = catalog.get_service(case.service_key)
    doc = db.get(Document, doc_id)
    if doc is None or doc.case_id != case.id or doc.kind == DELIVERABLE_KIND:
        raise HTTPException(status_code=404, detail="not found")
    lang = casechat.client_lang(case)
    note = note.strip()[:1000]
    kinds = {d["kind"] for d in svc["documents"]}
    if decision == "assign" and kind in kinds:
        for old in [d for d in case.documents if d.kind == kind and d.id != doc.id]:
            files.delete_file(case.id, old.stored_name)
            db.delete(old)
        doc.kind = kind
        casechat.notify(db, case, "file_saved", doc_id=doc.id, doc=casechat.doc_label(svc, kind, lang))
    elif decision == "accept":
        doc.review, doc.review_note = "accepted", ""
        required = {d["kind"] for d in svc["documents"] if d.get("required")}
        accepted = {d.kind for d in case.documents if d.review == "accepted"}
        if required and required <= accepted:
            casechat.notify(db, case, "accepted_all")
    elif decision == "reject":
        if not note:
            flash(request, "adm_reject_need_note", "err")
            return RedirectResponse(f"/admin/cases/{case.id}#docs", status_code=303)
        doc.review, doc.review_note = "rejected", note
        casechat.post(db, case, "staff", casechat.text("rejected", lang, doc=casechat.doc_label(svc, doc.kind, lang), note=note),
                      author_id=staff.id, doc_id=doc.id)
        if case.status not in EDITABLE_STATUSES:
            # клиент снова может загрузить файл; статус виден ему в чате
            case.status = "needs_info"
            casechat.notify(db, case, "status", status=t_status("needs_info", lang))
    else:
        flash(request, "adm_bad_status", "err")
        return RedirectResponse(f"/admin/cases/{case.id}#docs", status_code=303)
    if case.assigned_to is None:
        case.assigned_to = staff.id
    db.commit()
    audit(db, "staff_document_review", user_id=staff.id, case_id=case.id, detail=decision)
    return RedirectResponse(f"/admin/cases/{case.id}#docs", status_code=303)



# ---------- подача в организацию ----------

def _date(v: str) -> str:
    try:
        return date.fromisoformat(v.strip()[:10]).isoformat()
    except ValueError:
        return ""


@router.get("/cases/{case_id}/package.zip")
def package_zip(case_id: str, staff: User = Depends(require_staff), db: Session = Depends(get_db)):
    case = _case(db, case_id)
    svc = catalog.get_service(case.service_key)
    data = submission.build_zip(case, svc)
    audit(db, "staff_package_downloaded", user_id=staff.id, case_id=case.id)
    name = f"{case.id[:8]}_{case.service_key}.zip"
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@router.post("/cases/{case_id}/submission", dependencies=[Depends(csrf_guard)])
def save_submission(case_id: str, request: Request, app_ref: str = Form(""), fee_paid: str = Form(""),
                    submitted_on: str = Form(""), decision_on: str = Form(""), followup_on: str = Form(""),
                    appt_at: str = Form(""), appt_place: str = Form(""), notify: str = Form(""),
                    staff: User = Depends(require_staff), db: Session = Depends(get_db)):
    """Учёт подачи. Первый номер заявки переводит дело в «Подано»; клиент узнаёт об этом в чате."""
    case = _case(db, case_id)
    svc = catalog.get_service(case.service_key)
    old = submission.state(case)
    new = {
        "app_ref": app_ref.strip()[:64], "fee_paid": bool(fee_paid),
        "submitted_on": _date(submitted_on) or (date.today().isoformat() if app_ref.strip() else ""),
        "decision_on": _date(decision_on), "followup_on": _date(followup_on),
        "appt_at": appt_at.strip()[:16] if len(appt_at.strip()) >= 16 else "", "appt_place": appt_place.strip()[:200],
    }
    if new["app_ref"] and not new["decision_on"]:
        new["decision_on"] = submission.default_decision(svc, date.fromisoformat(new["submitted_on"]))
    if new["app_ref"] and not new["followup_on"]:
        new["followup_on"] = new["decision_on"]
    case.submission = new
    lang = casechat.client_lang(case)
    tell = bool(notify)
    if new["app_ref"] and new["app_ref"] != old["app_ref"]:
        if case.status not in ("submitted", "done", "cancelled"):
            case.status = "submitted"
        if tell:
            eta = casechat.text("eta", lang, d=date.fromisoformat(new["decision_on"]).strftime("%d.%m.%Y")) if new["decision_on"] else ""
            casechat.notify(db, case, "submitted", ref=new["app_ref"], eta=eta)
    if new["appt_at"] and (new["appt_at"], new["appt_place"]) != (old["appt_at"], old["appt_place"]) and tell:
        when = datetime.fromisoformat(new["appt_at"]).strftime("%d.%m.%Y %H:%M")
        casechat.notify(db, case, "appointment", when=when, place=new["appt_place"] or "—")
    if case.assigned_to is None:
        case.assigned_to = staff.id
    db.commit()
    audit(db, "staff_submission_saved", user_id=staff.id, case_id=case.id)
    flash(request, "adm_sub_saved")
    return RedirectResponse(f"/admin/cases/{case.id}#submission", status_code=303)


@router.post("/cases/{case_id}/result", dependencies=[Depends(csrf_guard)])
def upload_result(case_id: str, request: Request, file: UploadFile = File(...),
                  staff: User = Depends(require_staff), db: Session = Depends(get_db)):
    """Результат от организации (PDF визы, подтверждение, QR-код): клиенту в чат и в «Готовый документ», дело — «Готово»."""
    case = _case(db, case_id)
    data = file.file.read(config.MAX_UPLOAD_MB * 1024 * 1024 + 1)
    try:
        meta = files.save_encrypted(case.id, file.filename or "", data)
    except files.UploadError as e:
        flash(request, f"upload_{e.code}", "err")
        return RedirectResponse(f"/admin/cases/{case.id}#submission", status_code=303)
    doc = Document(case_id=case.id, kind=DELIVERABLE_KIND, original_name=(file.filename or "result")[:255], **meta)
    db.add(doc)
    db.flush()
    case.status = "done"
    if case.assigned_to is None:
        case.assigned_to = staff.id
    casechat.notify(db, case, "result", doc_id=doc.id, doc=doc.original_name)
    db.commit()
    audit(db, "staff_result_uploaded", user_id=staff.id, case_id=case.id)
    flash(request, "adm_result_saved")
    return RedirectResponse(f"/admin/cases/{case.id}#submission", status_code=303)



@router.get("/clients")
def clients(request: Request, q: str = "", page: int = 1, staff: User = Depends(require_staff),
            db: Session = Depends(get_db)):
    """Все зарегистрированные клиенты, новые сверху, с их делами (в т. ч. черновиками)."""
    stmt = select(User).options(selectinload(User.cases)).where(User.role == "client")
    q = q.strip()[:100]
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(or_(func.lower(User.email).like(like), func.lower(User.full_name).like(like)))
    page = max(page, 1)
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    users = list(db.scalars(stmt.order_by(User.created_at.desc()).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)))
    return render(request, "admin/clients.html", user=staff, clients=users, total=total, page=page,
                  pages=max(1, -(-total // PAGE_SIZE)), q=q, services=catalog.CATALOG)
