"""Расширение Chrome: ключи сотрудника, API дел для заполнения порталов, скачивание."""
import io
import re
import uuid
import zipfile

from .test_admin import _admin
from .test_submission import _case


def _token(admin):
    html = admin.post_form("/admin/extension/token", {"label": "Office"}, token_from="/admin/extension").text
    return re.search(r'data-copy="(vcx_[^"]+)"', html).group(1)


def test_token_and_case_api(make_session):
    client, cid = _case(make_session)
    admin = _admin(make_session)
    tok = _token(admin)
    h = {"Authorization": f"Bearer {tok}"}
    c = make_session().c  # без cookies: только ключ
    assert c.get("/api/ext/me", headers=h).json()["email"]
    found = c.get("/api/ext/cases", params={"q": cid[:8]}, headers=h).json()["cases"]
    assert [x["id"] for x in found] == [cid]
    data = c.get(f"/api/ext/cases/{cid}", headers=h).json()
    assert data["values"]["last_name_latin"] == "MUSTER" and data["portal"]["url"].startswith("https://esta")
    assert data["values"]["email"].endswith("@example.com")
    doc = data["documents"][0]
    assert c.get(f"/api/ext/cases/{cid}/documents/{doc['id']}", headers=h).content.startswith(b"\x89PNG")
    # без ключа, с чужим ключом и с ключом клиента-сессии — нельзя
    assert c.get("/api/ext/cases", headers={"Authorization": "Bearer vcx_wrong"}).status_code == 401
    assert client.c.get("/api/ext/cases").status_code == 401
    # отзыв
    page = admin.c.get("/admin/extension").text
    tid = re.search(r'/admin/extension/token/([0-9a-f]+)/revoke', page).group(1)
    admin.post_form(f"/admin/extension/token/{tid}/revoke", token_from="/admin/extension")
    assert c.get("/api/ext/me", headers=h).status_code == 401
    assert tok not in admin.c.get("/admin/extension").text  # ключ виден только один раз


def test_extension_zip_and_access(make_session):
    admin = _admin(make_session)
    z = zipfile.ZipFile(io.BytesIO(admin.c.get("/admin/extension.zip").content))
    names = z.namelist()
    assert "visumcenter-extension/manifest.json" in names and "visumcenter-extension/filler.js" in names
    s = make_session()
    s.register(f"e-{uuid.uuid4().hex[:8]}@example.com")
    assert s.c.get("/admin/extension").status_code == 404
    assert s.c.get("/admin/extension.zip").status_code == 404
