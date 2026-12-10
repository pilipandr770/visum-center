"""Каталог как на действующем сайте: визы по странам, консульские услуги, цены и оформление заказа."""
import secrets

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import catalog, insurance
from .db import get_db
from .models import Case, InsuranceClick, User
from .web import audit, csrf_guard, flash, optional_user, render, require_user

router = APIRouter()

MAX_TRAVELERS = 6
INSURANCE_SOURCES = {"page", "country", "consular", "case"}


@router.get("/visa")
def visa_index(request: Request, user: User | None = Depends(optional_user)):
    return render(request, "visa_index.html", user=user, countries=catalog.COUNTRIES, min_price=catalog.min_price)


@router.get("/visa/{country_key}")
def visa_country(country_key: str, request: Request, user: User | None = Depends(optional_user)):
    country = catalog.get_country(country_key)
    if country is None:
        raise HTTPException(status_code=404, detail="not found")
    products = [catalog.get_service(p["key"]) for p in country["products"]]
    return render(request, "visa_country.html", user=user, country=country, products=products,
                  option_label=catalog.option_label)


@router.get("/consular")
def consular(request: Request, user: User | None = Depends(optional_user)):
    return render(request, "consular.html", user=user, groups=catalog.CONSULAR_GROUPS)


@router.get("/documents")
def documents(request: Request, user: User | None = Depends(optional_user)):
    return render(request, "documents.html", user=user, groups=catalog.DOCUMENT_GROUPS, services=catalog.CATALOG,
                  option_label=catalog.option_label)


@router.get("/insurance")
def insurance_page(request: Request, user: User | None = Depends(optional_user)):
    return render(request, "insurance.html", user=user)


@router.get("/go/insurance/{key}")
def insurance_go(key: str, request: Request, case: str = "", user: User | None = Depends(optional_user),
                 db: Session = Depends(get_db)):
    """Посчитать переход и увести к страховщику. Адрес берётся только из каталога: не открытый редирект."""
    offer = insurance.BY_KEY.get(key)
    if offer is None:
        raise HTTPException(status_code=404, detail="not found")
    source = request.query_params.get("from", "")
    source = source if source in INSURANCE_SOURCES else "other"
    case_id = None
    if case and user is not None:
        case_id = db.scalar(select(Case.id).where(Case.id == case, Case.user_id == user.id))
    click = InsuranceClick(offer_key=key, source=source, user_id=user.id if user else None, case_id=case_id)
    db.add(click)
    db.commit()
    return RedirectResponse(insurance.target_url(offer, click.id), status_code=302,
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.get("/prices")
def prices(request: Request, user: User | None = Depends(optional_user)):
    return render(request, "prices.html", user=user, countries=catalog.COUNTRIES, groups=catalog.CONSULAR_GROUPS,
                  doc_groups=catalog.DOCUMENT_GROUPS, services=catalog.CATALOG, option_label=catalog.option_label)


def _order_target(key: str, option: str | None) -> tuple[dict, dict | None]:
    svc = catalog.get_service(key)
    if svc is None:
        raise HTTPException(status_code=404, detail="not found")
    opt = catalog.get_option(svc, option)
    if svc.get("options") and not svc.get("price_on_request") and opt is None:
        opt = svc["options"][0]
    return svc, opt


@router.get("/order/{key}")
def order_form(key: str, request: Request, option: str = "", user: User | None = Depends(optional_user)):
    svc, opt = _order_target(key, option or None)
    if user is None:
        nxt = f"/order/{svc['key']}" + (f"?option={opt['key']}" if opt else "")
        return RedirectResponse(f"/register?next={nxt}", status_code=303)
    if user.is_staff:
        return RedirectResponse("/admin", status_code=303)
    country = catalog.get_country(svc.get("country", ""))
    return render(request, "order.html", user=user, svc=svc, opt=opt, country=country,
                  option_label=catalog.option_label, max_travelers=MAX_TRAVELERS)


@router.post("/order/{key}", dependencies=[Depends(csrf_guard)])
def order_create(
    key: str,
    request: Request,
    option: str = Form(""),
    travelers: int = Form(1),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    if user.is_staff:
        raise HTTPException(status_code=404, detail="not found")
    svc, opt = _order_target(key, option or None)
    travelers = max(1, min(travelers, MAX_TRAVELERS))
    order_ref = secrets.token_hex(4).upper()
    created = []
    for _ in range(travelers):
        case = Case(
            user_id=user.id, service_key=svc["key"], status="draft", answers={},
            option_key=opt["key"] if opt else None, price_eur=opt.get("price") if opt else None,
            order_ref=order_ref,
        )
        db.add(case)
        created.append(case)
    db.commit()
    audit(db, "order_created", user_id=user.id, case_id=created[0].id, detail=f"{svc['code'] if 'code' in svc else svc['key']}:{len(created)}")
    flash(request, "order_created")
    return RedirectResponse(f"/cases/{created[0].id}", status_code=303)
