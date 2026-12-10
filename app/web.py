"""Общие помощники веб-слоя: рендер шаблонов, язык, CSRF, текущий пользователь, аудит."""
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from . import catalog, config, i18n, security
from .db import get_db
from .models import AuditLog, Case, User

templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "templates"))


def current_lang(request: Request) -> str:
    qlang = request.query_params.get("lang")
    if qlang in i18n.SUPPORTED:
        request.session["lang"] = qlang
    lang = request.session.get("lang", i18n.DEFAULT_LANG)
    return lang if lang in i18n.SUPPORTED else i18n.DEFAULT_LANG


def flash(request: Request, key: str, kind: str = "ok") -> None:
    request.session["flash"] = {"key": key, "kind": kind}


def render(request: Request, name: str, user: User | None = None, status_code: int = 200, **ctx):
    lang = current_lang(request)
    context = {
        "request": request,
        "user": user,
        "lang": lang,
        "csrf": security.csrf_token(request.session),
        "t": lambda key: i18n.translate(lang, key),
        "loc": lambda value: catalog.loc(value, lang),
        "office": config.OFFICE,
        "flash": request.session.pop("flash", None),
        **ctx,
    }
    return templates.TemplateResponse(request, name, context, status_code=status_code)


def optional_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    uid = request.session.get("uid")
    return db.get(User, uid) if uid else None


def require_user(user: User | None = Depends(optional_user)) -> User:
    if user is None:
        raise HTTPException(status_code=401, detail="login required")
    return user


async def csrf_guard(request: Request) -> None:
    """Проверка CSRF для всех изменяющих запросов: заголовок X-CSRF-Token (fetch) или поле csrf_token (формы)."""
    supplied = request.headers.get("x-csrf-token")
    if not supplied:
        form = await request.form()
        supplied = form.get("csrf_token")
    if not security.csrf_valid(request.session, supplied):
        raise HTTPException(status_code=403, detail="csrf")


def get_own_case(db: Session, user: User, case_id: str) -> Case:
    """Единственная точка доступа к делу. Чужое и несуществующее дело неотличимы (404)."""
    case = db.get(Case, case_id)
    if case is None or case.user_id != user.id:
        raise HTTPException(status_code=404, detail="not found")
    return case


def audit(db: Session, action: str, user_id: str | None = None, case_id: str | None = None) -> None:
    db.add(AuditLog(user_id=user_id, case_id=case_id, action=action))
    db.commit()


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"
