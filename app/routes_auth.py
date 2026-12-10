import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import files, security
from .db import get_db
from .models import Conversation, User
from .web import audit, client_ip, csrf_guard, current_lang, home_for, optional_user, render, require_user

router = APIRouter()


def safe_next(value: str | None) -> str | None:
    """Только локальный путь: защищает от открытого редиректа на чужой сайт."""
    if value and value.startswith("/") and not value.startswith("//") and "\\" not in value and len(value) < 300:
        return value
    return None
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")


def _login_session(request: Request, user: User) -> None:
    lang = request.session.get("lang", "ru")
    chat_id = request.session.get("chat_id")  # переписку в виджете до входа переносим в аккаунт
    request.session.clear()  # защита от фиксации сессии
    request.session["uid"] = user.id
    request.session["lang"] = lang
    if chat_id:
        request.session["chat_id"] = chat_id


@router.get("/register")
def register_form(request: Request, next: str = "", user: User | None = Depends(optional_user)):
    if user:
        return RedirectResponse(safe_next(next) or home_for(user), status_code=303)
    return render(request, "register.html", user=None, next=safe_next(next) or "")


@router.post("/register", dependencies=[Depends(csrf_guard)])
def register(
    request: Request,
    email: str = Form(""),
    password: str = Form(""),
    full_name: str = Form(""),
    consent: str = Form(""),
    next: str = Form(""),
    db: Session = Depends(get_db),
):
    if not security.register_limiter.allow(client_ip(request)):
        return render(request, "register.html", status_code=429, error="err_rate", next=safe_next(next) or "")
    email = email.strip().lower()
    if not consent:
        return render(request, "register.html", status_code=400, error="err_consent", email=email, full_name=full_name, next=safe_next(next) or "")
    if len(password) < 10 or len(password) > 200:
        return render(request, "register.html", status_code=400, error="err_password", email=email, full_name=full_name, next=safe_next(next) or "")
    if not EMAIL_RE.match(email) or len(email) > 254:
        return render(request, "register.html", status_code=400, error="err_register", email=email, full_name=full_name, next=safe_next(next) or "")
    exists = db.scalar(select(User).where(User.email == email))
    if exists:
        # тот же ответ, что и при других ошибках: не раскрываем, есть ли такая почта
        return render(request, "register.html", status_code=400, error="err_register", email=email, full_name=full_name, next=safe_next(next) or "")
    user = User(
        email=email,
        password_hash=security.hash_password(password),
        full_name=full_name.strip()[:200],
        lang=current_lang(request),
        consent_at=datetime.now(timezone.utc),
    )
    db.add(user)
    db.commit()
    audit(db, "register", user_id=user.id)
    _login_session(request, user)
    return RedirectResponse(safe_next(next) or "/cabinet", status_code=303)


@router.get("/login")
def login_form(request: Request, next: str = "", user: User | None = Depends(optional_user)):
    if user:
        return RedirectResponse(safe_next(next) or home_for(user), status_code=303)
    return render(request, "login.html", user=None, next=safe_next(next) or "")


@router.post("/login", dependencies=[Depends(csrf_guard)])
def login(
    request: Request,
    email: str = Form(""),
    password: str = Form(""),
    next: str = Form(""),
    db: Session = Depends(get_db),
):
    email = email.strip().lower()
    if not security.login_limiter.allow(f"{client_ip(request)}|{email}"):
        return render(request, "login.html", status_code=429, error="err_rate", next=safe_next(next) or "")
    user = db.scalar(select(User).where(User.email == email))
    if not security.verify_password(password[:200], user.password_hash if user else None) or not user or not user.is_active:
        return render(request, "login.html", status_code=401, error="err_login", email=email, next=safe_next(next) or "")
    audit(db, "login", user_id=user.id)
    _login_session(request, user)
    target = home_for(user) if user.is_staff else (safe_next(next) or "/cabinet")
    return RedirectResponse(target, status_code=303)


@router.post("/logout", dependencies=[Depends(csrf_guard)])
def logout(request: Request):
    lang = request.session.get("lang", "ru")
    request.session.clear()
    request.session["lang"] = lang
    return RedirectResponse("/", status_code=303)


@router.get("/account")
def account(request: Request, user: User = Depends(require_user)):
    return render(request, "account.html", user=user)


@router.post("/account/delete", dependencies=[Depends(csrf_guard)])
def delete_account(
    request: Request,
    password: str = Form(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """DSGVO: удаление аккаунта вместе с делами, перепиской и файлами."""
    if not security.verify_password(password[:200], user.password_hash):
        return render(request, "account.html", user=user, status_code=400, error="account_delete_bad")
    for case in list(user.cases):
        files.delete_case_files(case.id)
    # переписка в чате тоже персональные данные
    for conv in db.scalars(select(Conversation).where(Conversation.user_id == user.id)):
        db.delete(conv)
    uid = user.id
    db.delete(user)
    db.commit()
    audit(db, "account_deleted", user_id=uid)
    lang = request.session.get("lang", "ru")
    request.session.clear()
    request.session["lang"] = lang
    return RedirectResponse("/", status_code=303)
