"""Общие помощники веб-слоя: рендер шаблонов, язык, CSRF, текущий пользователь, аудит."""
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from . import catalog, config, i18n, insurance, security
from .db import get_db
from .models import AuditLog, Case, User

# меняется при каждом запуске: браузеры не держат старые style.css и *.js после деплоя
ASSET_V = str(int(time.time()))

templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "templates"))


def current_lang(request: Request) -> str:
    qlang = request.query_params.get("lang")
    if qlang in i18n.SUPPORTED:
        request.session["lang"] = qlang
    lang = request.session.get("lang") or browser_lang(request)
    return lang if lang in i18n.SUPPORTED else i18n.DEFAULT_LANG


def browser_lang(request: Request) -> str:
    """Первый поддерживаемый язык из Accept-Language, иначе немецкий."""
    for part in request.headers.get("accept-language", "").split(","):
        code = part.split(";")[0].strip().lower()[:2]
        if code in i18n.SUPPORTED:
            return code
    return i18n.DEFAULT_LANG


def flash(request: Request, key: str, kind: str = "ok") -> None:
    request.session["flash"] = {"key": key, "kind": kind}


BERLIN = ZoneInfo("Europe/Berlin")


def fmt_dt(d: datetime | None) -> str:
    """Время для сотрудников и клиентов — по Франкфурту. SQLite отдаёт naive-время, оно в UTC."""
    if d is None:
        return ""
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(BERLIN).strftime("%d.%m.%Y %H:%M")


def render(request: Request, name: str, user: User | None = None, status_code: int = 200, **ctx):
    # панель сотрудников всегда на русском, независимо от выбранного на сайте языка
    lang = "ru" if (user is not None and user.is_staff) else current_lang(request)
    context = {
        "request": request,
        "user": user,
        "lang": lang,
        "csrf": security.csrf_token(request.session),
        "t": lambda key: i18n.translate(lang, key),
        "loc": lambda value: catalog.loc(value, lang),
        "active": catalog.active,
        "office": config.OFFICE,
        "flash": request.session.pop("flash", None),
        "now_year": datetime.now().year,
        "fmt_dt": fmt_dt,
        "wa_number": config.WHATSAPP_NUMBER,
        "asset_v": ASSET_V,
        "insurance_offers": insurance.offers,
        "voice_on": config.WHISPER_BACKEND in ("local", "openai"),
        **ctx,
    }
    return templates.TemplateResponse(request, name, context, status_code=status_code)


def optional_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    uid = request.session.get("uid")
    user = db.get(User, uid) if uid else None
    if user is not None and not user.is_active:
        # отключённый сотрудник или клиент теряет сессию сразу, без ожидания её истечения
        request.session.pop("uid", None)
        return None
    return user


def require_user(user: User | None = Depends(optional_user)) -> User:
    if user is None:
        raise HTTPException(status_code=401, detail="login required")
    return user


def require_staff(user: User = Depends(require_user)) -> User:
    """Оператор или суперадмин. Остальным панель не существует (404)."""
    if not user.is_staff:
        raise HTTPException(status_code=404, detail="not found")
    return user


def require_admin(user: User = Depends(require_staff)) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=404, detail="not found")
    return user


def home_for(user: User) -> str:
    return "/admin" if user.is_staff else "/cabinet"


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


def audit(db: Session, action: str, user_id: str | None = None, case_id: str | None = None, detail: str = "") -> None:
    db.add(AuditLog(user_id=user_id, case_id=case_id, action=action, detail=detail[:120]))
    db.commit()


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"
