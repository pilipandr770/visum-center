"""Каталог услуг: каждая услуга — YAML-шаблон дела (поля, документы, шаги).
Новая услуга добавляется файлом в services/, без изменения кода."""
from datetime import date

import yaml

from . import config

LANGS = ("ru", "de")
FIELD_TYPES = {"text", "textarea", "date", "select"}


def loc(value, lang: str):
    """Достать строку нужного языка из {ru:..., de:...}."""
    if isinstance(value, dict):
        return value.get(lang) or value.get("ru") or next(iter(value.values()), "")
    return value


def _validate(svc: dict, path) -> None:
    for key in ("key", "title", "summary", "fields", "documents"):
        if key not in svc:
            raise ValueError(f"{path}: нет ключа {key}")
    seen = set()
    for f in svc["fields"]:
        if f["type"] not in FIELD_TYPES:
            raise ValueError(f"{path}: неизвестный тип поля {f['type']}")
        if f["key"] in seen:
            raise ValueError(f"{path}: повтор поля {f['key']}")
        seen.add(f["key"])
        if f["type"] == "select" and not f.get("choices"):
            raise ValueError(f"{path}: у select {f['key']} нет choices")


def load_catalog() -> dict[str, dict]:
    catalog: dict[str, dict] = {}
    for path in sorted(config.SERVICES_DIR.glob("*.yaml")):
        svc = yaml.safe_load(path.read_text(encoding="utf-8"))
        _validate(svc, path)
        catalog[svc["key"]] = svc
    return catalog


CATALOG = load_catalog()


def get_service(key: str) -> dict | None:
    return CATALOG.get(key)


def validate_answers(svc: dict, raw: dict[str, str], lang: str) -> tuple[dict, dict]:
    """Вернуть (очищенные ответы, ошибки по ключам полей). Пустые необязательные поля пропускаются."""
    cleaned: dict[str, str] = {}
    errors: dict[str, str] = {}
    for f in svc["fields"]:
        key = f["key"]
        value = (raw.get(key) or "").strip()
        max_len = 2000 if f["type"] == "textarea" else 300
        if len(value) > max_len:
            errors[key] = "too_long"
            continue
        if not value:
            if f.get("required"):
                errors[key] = "required"
            continue
        if f["type"] == "date":
            try:
                date.fromisoformat(value)
            except ValueError:
                errors[key] = "bad_date"
                continue
        if f["type"] == "select" and value not in {c["value"] for c in f["choices"]}:
            errors[key] = "bad_choice"
            continue
        cleaned[key] = value
    return cleaned, errors


def progress(svc: dict, answers: dict, documents) -> dict:
    """Готовность дела: обязательные поля и документы."""
    req_fields = [f["key"] for f in svc["fields"] if f.get("required")]
    req_docs = [d["kind"] for d in svc["documents"] if d.get("required")]
    uploaded = {d.kind for d in documents}
    missing_fields = [k for k in req_fields if not answers.get(k)]
    missing_docs = [k for k in req_docs if k not in uploaded]
    total = len(req_fields) + len(req_docs)
    done = total - len(missing_fields) - len(missing_docs)
    return {
        "percent": int(100 * done / total) if total else 100,
        "missing_fields": missing_fields,
        "missing_docs": missing_docs,
        "complete": not missing_fields and not missing_docs,
    }
