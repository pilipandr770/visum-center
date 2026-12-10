import os
import re
import sys
import tempfile
from pathlib import Path

# Окружение должно быть задано ДО импорта приложения
_tmp = tempfile.mkdtemp(prefix="vc-test-")
os.environ["DATA_DIR"] = _tmp
os.environ["APP_ENV"] = "dev"
os.environ.pop("ANTHROPIC_API_KEY", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import security  # noqa: E402
from app.db import init_db  # noqa: E402
from app.main import app  # noqa: E402

init_db()  # TestClient без контекстного менеджера не запускает lifespan

PASSWORD = "correct-horse-battery"
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\nSECRET-PASSPORT-CONTENT\n%%EOF"


def csrf_from(html: str) -> str:
    return re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)


class Session:
    """Обёртка над TestClient: хранит cookie и умеет брать актуальный CSRF."""

    def __init__(self):
        # большинство проверок написаны по русским текстам; язык по умолчанию (de) проверяется отдельно
        self.c = TestClient(app, follow_redirects=False, headers={"Accept-Language": "ru"})

    def token(self, path="/") -> str:
        return csrf_from(self.c.get(path).text)

    def post_form(self, path, data=None, files=None, token_from="/"):
        data = dict(data or {})
        data["csrf_token"] = self.token(token_from)
        return self.c.post(path, data=data, files=files)

    def post_json(self, path, payload, token_from="/"):
        return self.c.post(path, json=payload, headers={"X-CSRF-Token": self.token(token_from)})

    def register(self, email, password=PASSWORD):
        return self.post_form(
            "/register",
            {"email": email, "password": password, "full_name": "Test", "consent": "1"},
            token_from="/register",
        )


@pytest.fixture(autouse=True)
def _reset_limiters():
    for lim in security.ALL_LIMITERS:
        lim.reset()
    yield


@pytest.fixture
def make_session():
    sessions = []

    def factory():
        s = Session()
        sessions.append(s)
        return s

    yield factory
    for s in sessions:
        s.c.close()
