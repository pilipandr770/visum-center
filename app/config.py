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
    "hours": {"ru": "Пн–Пт, 09:00–14:00", "de": "Mo–Fr, 09:00–14:00"},
    "since": 1998,
}
