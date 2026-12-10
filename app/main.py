from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from . import config
from .db import SessionLocal, init_db
from . import dialogs
from .routes_admin import router as admin_router
from .routes_auth import router as auth_router
from .routes_cabinet import router as cabinet_router
from .routes_catalog import router as catalog_router
from .routes_chat import router as chat_router
from .routes_ext import router as ext_router
from .routes_inbox import router as inbox_router
from .routes_public import router as public_router
from .web import render

BASE = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    with SessionLocal() as db:
        dialogs.purge_old(db)
    yield


app = FastAPI(title="Visumcenter", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "connect-src 'self'; frame-ancestors 'none'; form-action 'self' https://checkout.stripe.com; base-uri 'none'"
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    # Грубый предел размера запроса (точная проверка файла — в files.save_encrypted)
    length = request.headers.get("content-length")
    limit = (config.MAX_UPLOAD_MB + 1) * 1024 * 1024
    if request.method in ("POST", "PUT", "PATCH") and length and length.isdigit() and int(length) > limit:
        return PlainTextResponse("Request too large", status_code=413)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(self), geolocation=()"
    if config.IS_PROD:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if request.url.path.startswith(("/cabinet", "/cases", "/account", "/api/", "/admin")):
        response.headers["Cache-Control"] = "no-store"
    return response


app.add_middleware(
    SessionMiddleware,
    secret_key=config.SECRET_KEY,
    session_cookie="vc_session",
    max_age=config.SESSION_DAYS * 24 * 3600,
    same_site="lax",
    https_only=config.COOKIE_SECURE,
)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    is_api = request.url.path.startswith("/api/")
    if exc.status_code == 401 and not is_api:
        return RedirectResponse("/login", status_code=303)
    if is_api:
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)
    if exc.status_code == 404:
        return render(request, "error.html", status_code=404, message="not_found")
    if exc.status_code == 403:
        return render(request, "error.html", status_code=403, message="err_csrf")
    return PlainTextResponse(str(exc.detail), status_code=exc.status_code)


app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
app.include_router(public_router)
app.include_router(catalog_router)
app.include_router(auth_router)
app.include_router(cabinet_router)
app.include_router(chat_router)
app.include_router(inbox_router)
app.include_router(ext_router)
app.include_router(admin_router)
