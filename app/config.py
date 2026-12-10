"""Настройки из переменных окружения. В prod обязательные секреты не имеют значений по умолчанию."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
ENV = os.getenv("APP_ENV", "dev")
IS_PROD = ENV == "prod"

DATA_DIR = Path(os.getenv("DATA_DIR", BASE_DIR / "data"))
UPLOAD_DIR = DATA_DIR / "uploads"
SERVICES_DIR = BASE_DIR / "services"
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DATA_DIR / 'app.db'}")


def _require(name: str, dev_default: str) -> str:
    value = os.getenv(name)
    if value:
        return value
    if IS_PROD:
        raise RuntimeError(f"{name} должен быть задан в production")
    return dev_default


SECRET_KEY = _require("SECRET_KEY", "dev-only-insecure-secret-key-change-me")
# Ключ шифрования файлов (Fernet). В dev создаётся автоматически в DATA_DIR.
FILE_ENCRYPTION_KEY = os.getenv("FILE_ENCRYPTION_KEY", "")

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")

# WhatsApp Business Platform (Cloud API). Пусто — канал выключен, иконка на сайте скрыта.
WHATSAPP_NUMBER = os.getenv("WHATSAPP_NUMBER", "").replace("+", "").replace(" ", "")  # публичный номер для wa.me
WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN", "")
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
WHATSAPP_APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "")
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "")
WHATSAPP_GRAPH_VERSION = os.getenv("WHATSAPP_GRAPH_VERSION", "v23.0")
# Анонимные диалоги с сайта храним ограниченное время (DSGVO).
CHAT_RETENTION_DAYS = int(os.getenv("CHAT_RETENTION_DAYS", "30"))
# Голосовые сообщения: local — faster-whisper на нашем сервере, openai — API, off — выключено
WHISPER_BACKEND = os.getenv("WHISPER_BACKEND", "local")
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "small")
WHISPER_THREADS = int(os.getenv("WHISPER_THREADS", "2"))
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_TRANSCRIBE_MODEL = os.getenv("OPENAI_TRANSCRIBE_MODEL", "gpt-4o-mini-transcribe")
# Проверка загруженных документов ИИ (тип, читаемость, срок паспорта, автозаполнение). 0 — выключить.
DOC_AI_CHECK = os.getenv("DOC_AI_CHECK", "1") == "1"
# Партнёрская сеть Awin (страховки): ID издателя после одобрения программы
AWIN_AFFILIATE_ID = os.getenv("AWIN_AFFILIATE_ID", "").strip()
# Stripe Checkout. Пусто — онлайн-оплата выключена, подача дела не требует оплаты.
STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "").strip()
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "").strip()
# Ссылка на расширение в Chrome Web Store (после публикации); пусто — в админке ссылка на ZIP
EXT_STORE_URL = os.getenv("EXT_STORE_URL", "").strip()
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")

MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "10"))
SESSION_DAYS = int(os.getenv("SESSION_DAYS", "7"))
COOKIE_SECURE = IS_PROD

# Данные офиса — с действующего сайта visumcenter.de
OFFICE = {
    "name": "Visumcenter Frankfurt",
    "address": "Oeder Weg 14, 60318 Frankfurt am Main",
    "phone": "069 61 10 68",
    "express": "0162 3555000",
    "email": "info@visumcenter.de",
    "hours": {"ru": "Пн–Пт, 09:00–14:00", "de": "Mo–Fr, 09:00–14:00", "en": "Mon–Fri, 09:00–14:00"},
    "since": 1998,
}
