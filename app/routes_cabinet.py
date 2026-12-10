from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy.orm import Session, object_session

from . import casechat, catalog, chat, config, docreview, files, payments, security
from .db import get_db
from .models import CHAT_KIND, DELIVERABLE_KIND, EDITABLE_STATUSES, Case, Document, Message, User
from .web import audit, csrf_guard, current_lang, flash, get_own_case, render, require_user

router = APIRouter()


@router.get("/cabinet")
def cabinet(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    if user.is_staff:
        return RedirectResponse("/admin", status_code=303)
    cases = sorted(user.cases, key=lambda c: c.created_at, reverse=True)
    return render(
        request, "cabinet.html", user=user, cases=cases, unread={c.id: casechat.unread_for_client(c) for c in cases},
        services=list(catalog.CATALOG.values()), services_by_key=catalog.CATALOG,
    )


@router.post("/cases", dependencies=[Depends(csrf_guard)])
def create_case(
    service_key: str = Form(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    if not catalog.get_service(service_key):
        raise HTTPException(status_code=400, detail="unknown service")
    case = Case(user_id=user.id, service_key=service_key, status="draft", answers={})
    db.add(case)
    db.commit()
    audit(db, "case_created", user_id=user.id, case_id=case.id)
    return RedirectResponse(f"/cases/{case.id}", status_code=303)


def valid_documents(case: Case) -> list[Document]:
    """Документы, которые засчитываются в готовность: без отклонённых сотрудником."""
    return [d for d in case.documents if d.review != "rejected"]


def _case_page(request: Request, user: User, case: Case, status_code: int = 200, errors: dict | None = None, values: dict | None = None):
    svc = catalog.get_service(case.service_key)
    msgs = casechat.messages_after(case, 0, f"/cases/{case.id}")[-100:]
    return render(
        request, "case.html", user=user, status_code=status_code,
        case=case, svc=svc,
        progress=catalog.progress(svc, case.answers or {}, valid_documents(case)),
        editable=case.status in EDITABLE_STATUSES,
        errors=errors or {}, values=values if values is not None else (case.answers or {}),
        messages=msgs, last_id=msgs[-1]["id"] if msgs else 0,
        chat_files=[d for d in case.documents if d.kind == CHAT_KIND],
        opt=catalog.get_option(svc, case.option_key), option_label=catalog.option_label,
        needs_payment=payments.needs_payment(case),
        pay_total=sum(c.price_eur for c in payments.order_cases(object_session(case), case)) if payments.needs_payment(case) else 0,
    )


def _seen(db: Session, case: Case) -> None:
    case.client_seen_at = datetime.now(timezone.utc)
    db.commit()


@router.get("/cases/{case_id}")
def case_page(case_id: str, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    case = get_own_case(db, user, case_id)
    page = _case_page(request, user, case)
    _seen(db, case)
    return page


@router.post("/cases/{case_id}/answers", dependencies=[Depends(csrf_guard)])
async def save_answers(case_id: str, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    case = get_own_case(db, user, case_id)
    if case.status not in EDITABLE_STATUSES:
        flash(request, "case_locked", "err")
        return RedirectResponse(f"/cases/{case.id}", status_code=303)
    svc = catalog.get_service(case.service_key)
    form = await request.form()
    raw = {k: v for k, v in form.items() if isinstance(v, str)}
    cleaned, errors = catalog.validate_answers(svc, raw, current_lang(request))
    # Необязательные ошибки не блокируют сохранение черновика: сохраняем всё валидное, ошибки показываем.
    case.answers = cleaned
    if case.status == "draft":
        case.status = "collecting"
    db.commit()
    audit(db, "answers_saved", user_id=user.id, case_id=case.id)
    if errors:
        return _case_page(request, user, case, status_code=200, errors=errors, values=raw)
    flash(request, "case_saved")
    return RedirectResponse(f"/cases/{case.id}", status_code=303)


@router.post("/cases/{case_id}/submit", dependencies=[Depends(csrf_guard)])
def submit_case(case_id: str, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    case = get_own_case(db, user, case_id)
    svc = catalog.get_service(case.service_key)
    if case.status in EDITABLE_STATUSES:
        if payments.needs_payment(case):
            flash(request, "pay_first", "err")
        elif catalog.progress(svc, case.answers or {}, valid_documents(case))["complete"]:
            previous = case.status
            case.status = "review"
            case.submitted_at = datetime.now(timezone.utc)
            db.commit()
            audit(db, "case_submitted_for_review", user_id=user.id, case_id=case.id, detail=f"{previous}->review")
            flash(request, "case_submitted")
        else:
            flash(request, "case_not_ready", "err")
    return RedirectResponse(f"/cases/{case.id}", status_code=303)


@router.post("/cases/{case_id}/documents", dependencies=[Depends(csrf_guard)])
def upload_document(
    case_id: str,
    request: Request,
    background: BackgroundTasks,
    kind: str = Form(""),
    file: UploadFile = File(...),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    case = get_own_case(db, user, case_id)
    if case.status not in EDITABLE_STATUSES:
        flash(request, "case_locked", "err")
        return RedirectResponse(f"/cases/{case.id}", status_code=303)
    if not security.upload_limiter.allow(user.id):
        flash(request, "err_rate", "err")
        return RedirectResponse(f"/cases/{case.id}", status_code=303)
    svc = catalog.get_service(case.service_key)
    if kind not in {d["kind"] for d in svc["documents"]}:
        flash(request, "upload_bad_kind", "err")
        return RedirectResponse(f"/cases/{case.id}", status_code=303)
    data = file.file.read(config.MAX_UPLOAD_MB * 1024 * 1024 + 1)
    try:
        meta = files.save_encrypted(case.id, file.filename or "", data)
    except files.UploadError as e:
        flash(request, f"upload_{e.code}", "err")
        return RedirectResponse(f"/cases/{case.id}", status_code=303)
    # один файл на тип документа: новый заменяет старый
    for old in [d for d in case.documents if d.kind == kind]:
        files.delete_file(case.id, old.stored_name)
        db.delete(old)
    doc = Document(case_id=case.id, kind=kind, original_name=(file.filename or "file")[:255], **meta)
    doc.ai_status = "pending" if docreview.enabled() else ""
    db.add(doc)
    if case.status == "draft":
        case.status = "collecting"
    db.commit()
    if docreview.enabled():
        background.add_task(docreview.review_document, case.id, doc.id, kind)
    audit(db, "document_uploaded", user_id=user.id, case_id=case.id)
    flash(request, "doc_uploaded")
    return RedirectResponse(f"/cases/{case.id}", status_code=303)


def _own_document(db: Session, case: Case, doc_id: str) -> Document:
    doc = db.get(Document, doc_id)
    if doc is None or doc.case_id != case.id:
        raise HTTPException(status_code=404, detail="not found")
    return doc


@router.get("/cases/{case_id}/documents/{doc_id}")
def download_document(case_id: str, doc_id: str, user: User = Depends(require_user), db: Session = Depends(get_db)):
    case = get_own_case(db, user, case_id)
    doc = _own_document(db, case, doc_id)
    try:
        data = files.read_decrypted(case.id, doc.stored_name)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="not found")
    audit(db, "document_downloaded", user_id=user.id, case_id=case.id)
    return Response(
        content=data,
        media_type=doc.content_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(doc.original_name)}",
            "Cache-Control": "no-store",
        },
    )


@router.post("/cases/{case_id}/documents/{doc_id}/delete", dependencies=[Depends(csrf_guard)])
def delete_document(case_id: str, doc_id: str, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    case = get_own_case(db, user, case_id)
    doc = _own_document(db, case, doc_id)
    if case.status in EDITABLE_STATUSES and doc.kind != DELIVERABLE_KIND:
        files.delete_file(case.id, doc.stored_name)
        db.delete(doc)
        db.commit()
        audit(db, "document_deleted", user_id=user.id, case_id=case.id)
        flash(request, "doc_deleted")
    else:
        flash(request, "case_locked", "err")
    return RedirectResponse(f"/cases/{case.id}", status_code=303)


@router.get("/api/cases/{case_id}/chat")
def case_chat_poll(case_id: str, after: int = 0, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Новые сообщения дела (ответы сотрудника, уведомления, итоги проверки документов)."""
    case = get_own_case(db, user, case_id)
    out = {"messages": casechat.messages_after(case, after, f"/cases/{case.id}"), "with_staff": case.chat_with_staff}
    _seen(db, case)
    return out


@router.post("/api/cases/{case_id}/chat", dependencies=[Depends(csrf_guard)])
async def case_chat(case_id: str, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Сообщение клиента в чат дела. Пока идёт разговор с сотрудником, ИИ не отвечает."""
    case = get_own_case(db, user, case_id)
    if not security.case_chat_limiter.allow(user.id):
        return JSONResponse({"error": "rate"}, status_code=429)
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse({"error": "bad request"}, status_code=400)
    text = str(payload.get("message", "")).strip() if isinstance(payload, dict) else ""
    after = payload.get("after", 0) if isinstance(payload, dict) else 0
    after = after if isinstance(after, int) else 0
    if not text or len(text) > 2000:
        return JSONResponse({"error": "bad request"}, status_code=400)
    if not case.chat_with_staff:
        history = casechat.history_for_bot(case)
        # отвечаем на языке сообщения клиента; без букв — на языке сайта
        lang = chat.detect_lang(text) if any(c.isalpha() for c in text) else current_lang(request)
        reply = chat.case_reply(case, text, history, lang)
        casechat.post(db, case, "user", text)
        casechat.post(db, case, "assistant", reply)
    else:
        casechat.post(db, case, "user", text)
    case.client_seen_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(case)
    return {"messages": casechat.messages_after(case, after, f"/cases/{case.id}"), "with_staff": case.chat_with_staff}


@router.post("/api/cases/{case_id}/chat/handoff", dependencies=[Depends(csrf_guard)])
def case_chat_handoff(case_id: str, user: User = Depends(require_user), db: Session = Depends(get_db)):
    case = get_own_case(db, user, case_id)
    if not case.chat_with_staff:
        case.chat_with_staff = True
        casechat.notify(db, case, "handoff")
        db.commit()
        audit(db, "case_chat_handoff", user_id=user.id, case_id=case.id)
    return {"ok": True}


@router.post("/api/cases/{case_id}/chat/file", dependencies=[Depends(csrf_guard)])
def case_chat_file(case_id: str, background: BackgroundTasks, kind: str = Form(""), file: UploadFile = File(...),
                   user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Файл из чата сохраняется в деле. Тип выбирает клиент или определяет ИИ."""
    case = get_own_case(db, user, case_id)
    if case.status not in EDITABLE_STATUSES:
        return JSONResponse({"error": "locked"}, status_code=409)
    if not security.upload_limiter.allow(user.id):
        return JSONResponse({"error": "rate"}, status_code=429)
    svc = catalog.get_service(case.service_key)
    kinds = {d["kind"] for d in svc["documents"]}
    expected = kind if kind in kinds else None
    data = file.file.read(config.MAX_UPLOAD_MB * 1024 * 1024 + 1)
    try:
        meta = files.save_encrypted(case.id, file.filename or "", data)
    except files.UploadError as e:
        return JSONResponse({"error": e.code}, status_code=400)
    if expected:
        for old in [d for d in case.documents if d.kind == expected]:
            files.delete_file(case.id, old.stored_name)
            db.delete(old)
    name = (file.filename or "file")[:255]
    doc = Document(case_id=case.id, kind=expected or CHAT_KIND, original_name=name, **meta)
    doc.ai_status = "pending" if docreview.enabled() else ""
    db.add(doc)
    db.flush()
    casechat.post(db, case, "user", "📎 " + name, doc_id=doc.id)
    lang = casechat.client_lang(case)
    if not docreview.enabled():
        casechat.notify(db, case, "file_saved" if expected else "file_unsorted", doc=casechat.doc_label(svc, doc.kind, lang))
    if case.status == "draft":
        case.status = "collecting"
    db.commit()
    if docreview.enabled():
        background.add_task(docreview.review_document, case.id, doc.id, expected)
    audit(db, "document_uploaded", user_id=user.id, case_id=case.id, detail="chat")
    return {"ok": True}


@router.post("/cases/{case_id}/pay", dependencies=[Depends(csrf_guard)])
def pay_case(case_id: str, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Оплатить заказ (все неоплаченные дела того же заказа) на странице Stripe."""
    case = get_own_case(db, user, case_id)
    cases = payments.order_cases(db, case)
    if not cases:
        return RedirectResponse(f"/cases/{case.id}", status_code=303)
    try:
        url = payments.create_checkout(cases, user, current_lang(request), case.id)
    except Exception:  # Stripe недоступен или ключ неверный: клиенту — понятная ошибка, детали в журнал
        audit(db, "payment_start_failed", user_id=user.id, case_id=case.id)
        flash(request, "pay_error", "err")
        return RedirectResponse(f"/cases/{case.id}", status_code=303)
    audit(db, "payment_started", user_id=user.id, case_id=case.id, detail=f"{len(cases)} cases")
    return RedirectResponse(url, status_code=303)


@router.get("/cases/{case_id}/paid")
def case_paid(case_id: str, request: Request, session_id: str = "", user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Возврат со страницы оплаты. Сумму и статус подтверждает Stripe, а не параметры адреса."""
    case = get_own_case(db, user, case_id)
    try:
        payments.confirm_return(db, session_id, user)
    except Exception:
        pass  # вебхук всё равно отметит оплату
    db.refresh(case)
    flash(request, "pay_done" if case.paid_at else "pay_pending", "ok" if case.paid_at else "err")
    return RedirectResponse(f"/cases/{case.id}", status_code=303)


@router.post("/webhooks/stripe")
async def stripe_webhook(request: Request, db: Session = Depends(get_db)):
    """События Stripe: завершённая оплата заказа. Подпись проверяется секретом STRIPE_WEBHOOK_SECRET."""
    raw = await request.body()
    if not payments.verify_webhook(raw, request.headers.get("stripe-signature", ""), config.STRIPE_WEBHOOK_SECRET):
        return Response(status_code=400)
    import json
    try:
        event = json.loads(raw)
    except ValueError:
        return Response(status_code=400)
    if event.get("type") in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
        payments.apply_session(db, (event.get("data") or {}).get("object") or {})
    return {"ok": True}
