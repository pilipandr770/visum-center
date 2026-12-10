"""Хранение документов клиентов: проверка формата, шифрование на диске (Fernet), выдача только владельцу."""
import hashlib
import logging
import uuid
from pathlib import Path

from cryptography.fernet import Fernet

from . import config

log = logging.getLogger("visumcenter.files")

ALLOWED = {
    # расширение: (content-type, сигнатура)
    "pdf": ("application/pdf", b"%PDF-"),
    "jpg": ("image/jpeg", b"\xff\xd8\xff"),
    "jpeg": ("image/jpeg", b"\xff\xd8\xff"),
    "png": ("image/png", b"\x89PNG\r\n\x1a\n"),
}


class UploadError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _fernet() -> Fernet:
    key = config.FILE_ENCRYPTION_KEY
    if not key:
        if config.IS_PROD:
            raise RuntimeError("FILE_ENCRYPTION_KEY должен быть задан в production")
        key_path = config.DATA_DIR / "dev_file.key"
        if not key_path.exists():
            key_path.write_bytes(Fernet.generate_key())
            log.warning("Создан dev-ключ шифрования файлов: %s", key_path)
        key = key_path.read_text().strip()
    return Fernet(key.encode() if isinstance(key, str) else key)


def case_dir(case_id: str) -> Path:
    return config.UPLOAD_DIR / case_id


def save_encrypted(case_id: str, original_name: str, data: bytes) -> dict:
    """Проверить и сохранить файл. Возвращает метаданные для записи Document."""
    if not data:
        raise UploadError("empty")
    if len(data) > config.MAX_UPLOAD_MB * 1024 * 1024:
        raise UploadError("too_large")
    ext = original_name.rsplit(".", 1)[-1].lower() if "." in original_name else ""
    if ext not in ALLOWED:
        raise UploadError("bad_type")
    content_type, magic = ALLOWED[ext]
    if not data.startswith(magic):
        raise UploadError("bad_type")

    stored_name = uuid.uuid4().hex + ".bin"
    directory = case_dir(case_id)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / stored_name).write_bytes(_fernet().encrypt(data))
    return {
        "stored_name": stored_name,
        "content_type": content_type,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def save_generated(case_id: str, data: bytes, content_type: str = DOCX_TYPE) -> dict:
    """Сохранить файл, который создали мы сами (не загрузка клиента): без проверки формата, так же зашифрованно."""
    stored_name = uuid.uuid4().hex + ".bin"
    directory = case_dir(case_id)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / stored_name).write_bytes(_fernet().encrypt(data))
    return {"stored_name": stored_name, "content_type": content_type, "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest()}


def read_decrypted(case_id: str, stored_name: str) -> bytes:
    # stored_name генерируется сервером; проверяем, что это просто имя файла
    if "/" in stored_name or "\\" in stored_name or ".." in stored_name:
        raise FileNotFoundError(stored_name)
    return _fernet().decrypt((case_dir(case_id) / stored_name).read_bytes())


def delete_file(case_id: str, stored_name: str) -> None:
    if "/" in stored_name or "\\" in stored_name or ".." in stored_name:
        return
    path = case_dir(case_id) / stored_name
    if path.exists():
        path.unlink()


def delete_case_files(case_id: str) -> None:
    directory = case_dir(case_id)
    if directory.exists():
        for p in directory.iterdir():
            p.unlink()
        directory.rmdir()
