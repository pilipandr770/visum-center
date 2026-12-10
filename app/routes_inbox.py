"""Входящие чаты для сотрудников: сайт и WhatsApp в одной очереди. Клиентам не видно (404)."""
from datetime import timedelta, timezone

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import case as sql_case, func, select
from sqlalchemy.orm import Session, selectinload

from . import dialogs, whatsapp
from .db import get_db
from .models import Case, ChatMessage, Conversation, User
from .web import audit, csrf_guard, flash, render, require_staff

router = APIRouter(prefix="/admin/inbox")

REPLY_MAX = 4000
WA_WINDOW = timedelta(hours=24)


def _conv(db: Session, conv_id: str) -> Conversation:
    conv = db.get(Conversation, conv_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="not found")
    return conv


def _waiting_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(Conversation).where(
        (Conversation.status == "waiting") | ((Conversation.status == "operator") & Conversation.unread.is_(True))))


def _deliver(request: Request, conv: Conversation, msg: ChatMessage) -> None:
    """Для WhatsApp сообщение сотрудника надо ещё отправить через Cloud API. На сайте клиент заберёт его сам."""
    if conv.channel != "whatsapp":
        return
    if not whatsapp.send_text(conv.wa_id, msg.body):
        flash(request, "adm_wa_failed", "err")


def _last_client_at(conv: Conversation):
    times = [m.created_at for m in conv.messages if m.role == "client"]
    if not times:
        return None
    t = max(times)
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)  # SQLite отдаёт время без зоны


@router.get("")
def inbox(request: Request, view: str = "open", channel: str = "", staff: User = Depends(require_staff),
          db: Session = Depends(get_db)):
    stmt = select(Conversation).options(selectinload(Conversation.user), selectinload(Conversation.assignee))
    if view == "open":
        stmt = stmt.where(Conversation.status.in_(("waiting", "operator")))
    elif view == "mine":
        stmt = stmt.where(Conversation.assigned_to == staff.id, Conversation.status != "closed")
    else:
        view = "all"
    if channel in ("web", "whatsapp"):
        stmt = stmt.where(Conversation.channel == channel)
    else:
        channel = ""
    # сначала те, кто ждёт ответа, потом по времени
    order = sql_case((Conversation.status == "waiting", 0), (Conversation.unread.is_(True), 1), else_=2)
    convs = list(db.scalars(stmt.order_by(order, Conversation.last_message_at.desc()).limit(200)))
    last = {}
    if convs:
        ids = [c.id for c in convs]
        sub = select(func.max(ChatMessage.id)).where(ChatMessage.conversation_id.in_(ids)).group_by(ChatMessage.conversation_id)
        last = {m.conversation_id: m for m in db.scalars(select(ChatMessage).where(ChatMessage.id.in_(sub)))}
    return render(request, "admin/inbox.html", user=staff, convs=convs, last=last, f={"view": view, "channel": channel},
                  waiting=_waiting_count(db))


@router.get("/count")
def inbox_count(staff: User = Depends(require_staff), db: Session = Depends(get_db)):
    return {"waiting": _waiting_count(db)}


@router.get("/{conv_id}")
def conversation(conv_id: str, request: Request, staff: User = Depends(require_staff), db: Session = Depends(get_db)):
    conv = _conv(db, conv_id)
    if conv.unread and conv.status == "operator" and conv.assigned_to == staff.id:
        conv.unread = False
        db.commit()
    cases = []
    if conv.user_id:
        cases = list(db.scalars(select(Case).where(Case.user_id == conv.user_id).order_by(Case.updated_at.desc()).limit(20)))
    last_client = _last_client_at(conv)
    window_closed = bool(conv.channel == "whatsapp" and last_client and dialogs.now() - last_client > WA_WINDOW)
    authors = {m.author_id for m in conv.messages if m.author_id}
    names = {u.id: (u.full_name or u.email) for u in db.scalars(select(User).where(User.id.in_(authors)))} if authors else {}
    return render(request, "admin/conversation.html", user=staff, conv=conv, messages=conv.messages[-300:],
                  cases=cases, names=names, window_closed=window_closed)


@router.get("/{conv_id}/poll")
def conversation_poll(conv_id: str, after: int = 0, staff: User = Depends(require_staff), db: Session = Depends(get_db)):
    conv = _conv(db, conv_id)
    msgs = [m for m in conv.messages if m.id > after][-100:]
    return {"status": conv.status, "messages": [dialogs.serialize(m) for m in msgs]}


@router.post("/{conv_id}/reply", dependencies=[Depends(csrf_guard)])
def reply(conv_id: str, request: Request, body: str = Form(""), staff: User = Depends(require_staff),
          db: Session = Depends(get_db)):
    conv = _conv(db, conv_id)
    body = body.strip()[:REPLY_MAX]
    if not body:
        return RedirectResponse(f"/admin/inbox/{conv.id}", status_code=303)
    # ответ сотрудника переводит диалог на него: бот замолкает, пока его не вернут
    conv.status = "operator"
    conv.unread = False
    if conv.assigned_to is None:
        conv.assigned_to = staff.id
    msg = dialogs.add(db, conv, "operator", body, author_id=staff.id)
    db.commit()
    _deliver(request, conv, msg)
    audit(db, "staff_chat_reply", user_id=staff.id, detail=conv.id)
    return RedirectResponse(f"/admin/inbox/{conv.id}#reply", status_code=303)


@router.post("/{conv_id}/action", dependencies=[Depends(csrf_guard)])
def action(conv_id: str, request: Request, do: str = Form(""), staff: User = Depends(require_staff),
           db: Session = Depends(get_db)):
    conv = _conv(db, conv_id)
    msg = None
    if do == "take":
        conv.status = "operator"
        conv.assigned_to = staff.id
        conv.unread = False
    elif do == "bot":
        conv.status = "bot"
        conv.unread = False
        msg = dialogs.add(db, conv, "system", dialogs.system_text("back_to_bot", conv.lang))
    elif do == "close":
        conv.status = "closed"
        conv.unread = False
    else:
        raise HTTPException(status_code=400, detail="bad action")
    db.commit()
    if msg is not None:
        _deliver(request, conv, msg)
    audit(db, f"staff_chat_{do}", user_id=staff.id, detail=conv.id)
    return RedirectResponse("/admin/inbox" if do == "close" else f"/admin/inbox/{conv.id}", status_code=303)
