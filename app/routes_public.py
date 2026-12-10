from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from . import catalog, chat, security
from .models import User
from .web import client_ip, csrf_guard, optional_user, render

router = APIRouter()


@router.get("/")
def landing(request: Request, user: User | None = Depends(optional_user)):
    popular = [c for c in catalog.COUNTRIES if c["key"] in ("russia", "india", "usa", "uk", "egypt", "thailand", "vietnam", "china")]
    return render(request, "landing.html", user=user, countries=popular, min_price=catalog.min_price)


@router.get("/services/{key}")
def service_page(key: str, request: Request, user: User | None = Depends(optional_user)):
    svc = catalog.get_service(key)
    if not svc:
        raise HTTPException(status_code=404, detail="not found")
    return render(request, "service.html", user=user, svc=svc)


@router.get("/impressum")
def impressum(request: Request, user: User | None = Depends(optional_user)):
    return render(request, "legal.html", user=user, page="impressum")


@router.get("/datenschutz")
def datenschutz(request: Request, user: User | None = Depends(optional_user)):
    return render(request, "legal.html", user=user, page="datenschutz")


@router.get("/favicon.ico", include_in_schema=False)
def favicon():
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/static/favicon.svg", status_code=301)


@router.get("/healthz")
def healthz():
    return {"ok": True}


@router.post("/api/public-chat", dependencies=[Depends(csrf_guard)])
async def public_chat(request: Request):
    """Публичный бот-продавец: без авторизации, без хранения, ПДн в модель не передаются."""
    if not security.public_chat_limiter.allow(client_ip(request)):
        return JSONResponse({"error": "rate"}, status_code=429)
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse({"error": "bad request"}, status_code=400)
    messages = payload.get("messages") if isinstance(payload, dict) else None
    if not isinstance(messages, list) or not messages or len(messages) > 50:
        return JSONResponse({"error": "bad request"}, status_code=400)
    history = [m for m in messages if isinstance(m, dict)]
    return chat.public_reply(history)


@router.get("/extension/privacy")
def extension_privacy(request: Request, user: User | None = Depends(optional_user)):
    """Политика конфиденциальности расширения Chrome (нужна для Chrome Web Store). Текст на английском и немецком."""
    return render(request, "extension_privacy.html", user=user)
