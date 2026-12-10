"""Страховки как допродажа: только партнёрские ссылки, без консультаций (Tippgeber, не § 34d GewO).

Переход идёт через /go/insurance/<key>: считаем клик (для сверки комиссии) и уводим на страницу страховщика.
Ссылки берутся только из services/_insurance.yaml, поэтому открытого редиректа нет.
"""
from urllib.parse import quote

import yaml

from . import config
from .catalog import loc

AUDIENCES = ("outbound", "incoming")


def _load() -> tuple[dict, list[dict]]:
    path = config.SERVICES_DIR / "_insurance.yaml"
    if not path.exists():
        return {}, []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    partners, offers = data.get("partners", {}), data.get("offers", [])
    for o in offers:
        if o.get("audience") not in AUDIENCES or o.get("partner") not in partners or not o["url"].startswith("https://"):
            raise ValueError(f"_insurance.yaml: ошибка в {o.get('key')}")
        o["partner_name"] = partners[o["partner"]]["name"]
    return partners, offers


PARTNERS, OFFERS = _load()
BY_KEY = {o["key"]: o for o in OFFERS}


def offers(audience: str | None = None) -> list[dict]:
    return [o for o in OFFERS if audience is None or o["audience"] == audience]


def affiliated(offer: dict) -> bool:
    return bool(config.AWIN_AFFILIATE_ID and PARTNERS[offer["partner"]].get("awin_mid"))


def target_url(offer: dict, click_ref: str = "") -> str:
    """Партнёрская ссылка Awin, если программа подключена, иначе обычная страница страховщика."""
    mid = PARTNERS[offer["partner"]].get("awin_mid")
    if not (config.AWIN_AFFILIATE_ID and mid):
        return offer["url"]
    url = (f"https://www.awin1.com/cread.php?awinmid={mid}&awinaffid={quote(config.AWIN_AFFILIATE_ID)}"
           f"&ued={quote(offer['url'], safe='')}")
    return url + (f"&clickref={quote(click_ref)}" if click_ref else "")


def digest(lang: str) -> str:
    """Строка для бота: что у нас есть по страховкам и чего мы не делаем."""
    titles = "; ".join(loc(o["title"], lang) for o in OFFERS)
    return (f"- Travel insurance: we do NOT sell, compare or advise on insurance. We only link to partner offers "
            f"({titles}) at /insurance. Never recommend a tariff, never promise discounts.") if OFFERS else ""
