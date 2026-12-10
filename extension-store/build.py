"""Собирает ZIP для Chrome Web Store: папка extension/ без localhost в host_permissions.
Запуск: python extension-store/build.py  → extension-store/visumcenter-extension-<версия>.zip"""
import json
import pathlib
import zipfile

root = pathlib.Path(__file__).resolve().parent.parent
src = root / "extension"
manifest = json.loads((src / "manifest.json").read_text(encoding="utf-8"))
manifest["host_permissions"] = [h for h in manifest["host_permissions"] if "localhost" not in h]
out = root / "extension-store" / f"visumcenter-extension-{manifest['version']}.zip"
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for f in sorted(src.iterdir()):
        if f.name == "manifest.json":
            z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        elif f.is_file():
            z.write(f, f.name)
print(out)
