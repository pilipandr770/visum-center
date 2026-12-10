"""Расчёт финансового плана из цифр анкеты: капиталбедарф, Rentabilitätsvorschau на 3 года и
Liquiditätsplan на 12 месяцев. Числа считает программа, а не ИИ: модель только поясняет таблицы.

Упрощения (их же пишем в документе): суммы без НДС и до налогов на прибыль, амортизация линейно за 3 года,
кредит — аннуитет с ежемесячным платежом с первого месяца.
"""
import re

from .catalog import parse_number

LABELS = {
    "de": {
        "capital": "Kapitalbedarf und Finanzierung", "invest": "Investitionen", "reserve": "Anlaufreserve (3 Monate Fixkosten und Entnahmen)",
        "need": "Kapitalbedarf gesamt", "own": "Eigenkapital", "loan": "Kredit", "gap": "Finanzierungslücke (−) / Überdeckung (+)",
        "profit": "Rentabilitätsvorschau", "year": "Jahr", "revenue": "Umsatz", "variable": "Variable Kosten",
        "gross": "Rohertrag", "fixed": "Fixkosten", "staff": "Personalkosten", "depr": "Abschreibungen",
        "interest": "Zinsen", "ebt": "Ergebnis vor Steuern", "draw": "Privatentnahmen", "rest": "Ergebnis nach Entnahmen",
        "liq": "Liquiditätsplan (erstes Jahr)", "month": "Monat", "in": "Einzahlungen", "out": "Auszahlungen",
        "repay": "Kreditrate", "balance": "Kontostand Monatsende",
        "note": "Alle Beträge in Euro, netto, vor Ertragsteuern. Abschreibung linear über 3 Jahre (vereinfacht).",
    },
    "en": {
        "capital": "Capital requirement and financing", "invest": "Investments", "reserve": "Start-up reserve (3 months of fixed costs and drawings)",
        "need": "Total capital requirement", "own": "Own funds", "loan": "Loan", "gap": "Funding gap (−) / surplus (+)",
        "profit": "Profitability forecast", "year": "Year", "revenue": "Revenue", "variable": "Variable costs",
        "gross": "Gross profit", "fixed": "Fixed costs", "staff": "Staff costs", "depr": "Depreciation",
        "interest": "Interest", "ebt": "Result before taxes", "draw": "Owner's drawings", "rest": "Result after drawings",
        "liq": "Liquidity plan (first year)", "month": "Month", "in": "Cash in", "out": "Cash out",
        "repay": "Loan instalment", "balance": "Balance at month end",
        "note": "All amounts in euro, net, before income taxes. Straight-line depreciation over 3 years (simplified).",
    },
    "ru": {
        "capital": "Потребность в капитале и финансирование", "invest": "Вложения", "reserve": "Резерв на старт (3 месяца постоянных расходов и изъятий)",
        "need": "Потребность в капитале всего", "own": "Собственные средства", "loan": "Кредит", "gap": "Нехватка (−) / избыток (+) финансирования",
        "profit": "Прогноз рентабельности", "year": "Год", "revenue": "Выручка", "variable": "Переменные затраты",
        "gross": "Валовая прибыль", "fixed": "Постоянные расходы", "staff": "Зарплаты", "depr": "Амортизация",
        "interest": "Проценты", "ebt": "Результат до налогов", "draw": "Изъятия на жизнь", "rest": "Результат после изъятий",
        "liq": "План ликвидности (первый год)", "month": "Месяц", "in": "Поступления", "out": "Выплаты",
        "repay": "Платёж по кредиту", "balance": "Остаток на конец месяца",
        "note": "Все суммы в евро, без НДС, до налога на прибыль. Амортизация линейно за 3 года (упрощённо).",
    },
}

LINE_RE = re.compile(r"^\s*(.+?)\s*[:=–-]\s*([\d.,\s]+)\s*(?:€|eur|euro)?\s*$", re.IGNORECASE)


def parse_items(text: str) -> list[tuple[str, float]]:
    """«Аренда: 900» по строкам → [(статья, сумма)]. Строки без суммы пропускаются."""
    items = []
    for line in (text or "").splitlines():
        m = LINE_RE.match(line)
        if not m:
            continue
        try:
            items.append((m.group(1).strip()[:80], float(parse_number(m.group(2)))))
        except ValueError:
            continue
    return items


def _num(answers: dict, key: str, default: float = 0.0) -> float:
    try:
        return float(parse_number(str(answers.get(key, "")))) if answers.get(key) not in (None, "") else default
    except ValueError:
        return default


def _annuity(principal: float, rate_pct: float, years: float) -> float:
    n = int(round(years * 12))
    if principal <= 0 or n <= 0:
        return 0.0
    r = rate_pct / 100 / 12
    return principal / n if r == 0 else principal * r / (1 - (1 + r) ** -n)


def compute(answers: dict) -> dict:
    own = _num(answers, "own_funds")
    loan = _num(answers, "loan_amount")
    rate = _num(answers, "loan_rate")
    years = _num(answers, "loan_years", 5.0) or 5.0
    invest_items = parse_items(answers.get("investments", ""))
    fixed_items = parse_items(answers.get("fixed_costs", ""))
    invest = sum(v for _, v in invest_items)
    fixed_m = sum(v for _, v in fixed_items)
    staff_m = _num(answers, "staff_costs")
    draw_m = _num(answers, "owner_draw")
    rev1 = _num(answers, "revenue_month1")
    g_m = _num(answers, "revenue_growth") / 100
    g_y = _num(answers, "revenue_growth_y23", 10.0) / 100
    var_pct = min(_num(answers, "variable_costs"), 100.0) / 100

    revenue_months = [rev1 * (1 + g_m) ** i for i in range(12)]
    payment = _annuity(loan, rate, years)

    # проценты по годам из графика погашения
    interest_years, balance_loan, r = [0.0, 0.0, 0.0], loan, rate / 100 / 12
    for m in range(36):
        if balance_loan <= 0:
            break
        i = balance_loan * r
        interest_years[m // 12] += i
        balance_loan -= (payment - i)

    y1 = sum(revenue_months)
    revenue_years = [y1, y1 * (1 + g_y), y1 * (1 + g_y) ** 2]
    depr = invest / 3
    profit = []
    for idx, rev in enumerate(revenue_years):
        variable = rev * var_pct
        ebt = rev - variable - fixed_m * 12 - staff_m * 12 - depr - interest_years[idx]
        profit.append({
            "revenue": rev, "variable": variable, "gross": rev - variable, "fixed": fixed_m * 12, "staff": staff_m * 12,
            "depr": depr, "interest": interest_years[idx], "ebt": ebt, "draw": draw_m * 12, "rest": ebt - draw_m * 12,
        })

    reserve = 3 * (fixed_m + staff_m + draw_m)
    need = invest + reserve
    liquidity, cash = [], own + loan - invest
    for m, rev in enumerate(revenue_months, start=1):
        cash_in = rev
        cash_out = rev * var_pct + fixed_m + staff_m + draw_m + payment
        cash += cash_in - cash_out
        liquidity.append({"month": m, "in": cash_in, "out": cash_out, "repay": payment, "balance": cash})

    return {
        "invest_items": invest_items, "fixed_items": fixed_items, "invest": invest, "reserve": reserve, "need": need,
        "own": own, "loan": loan, "gap": own + loan - need, "profit": profit, "liquidity": liquidity,
        "min_balance": min(x["balance"] for x in liquidity), "break_even_year": next(
            (i + 1 for i, p in enumerate(profit) if p["rest"] >= 0), None),
    }


def eur(v: float) -> str:
    return f"{v:,.0f} €".replace(",", " ")


def tables(fin: dict, lang: str) -> list[dict]:
    """Таблицы для документа и для подсказки модели: [{title, header, rows}]."""
    L = LABELS.get(lang, LABELS["de"])
    cap_rows = [[f"{L['invest']}: {name}", eur(v)] for name, v in fin["invest_items"]]
    cap_rows += [[L["reserve"], eur(fin["reserve"])], [L["need"], eur(fin["need"])],
                 [L["own"], eur(fin["own"])], [L["loan"], eur(fin["loan"])], [L["gap"], eur(fin["gap"])]]
    keys = ("revenue", "variable", "gross", "fixed", "staff", "depr", "interest", "ebt", "draw", "rest")
    prof_rows = [[L[k]] + [eur(p[k]) for p in fin["profit"]] for k in keys]
    liq_rows = [[str(x["month"]), eur(x["in"]), eur(x["out"]), eur(x["repay"]), eur(x["balance"])] for x in fin["liquidity"]]
    return [
        {"title": L["capital"], "header": ["", "€"], "rows": cap_rows},
        {"title": L["profit"], "header": [""] + [f"{L['year']} {i}" for i in (1, 2, 3)], "rows": prof_rows},
        {"title": L["liq"], "header": [L["month"], L["in"], L["out"], L["repay"], L["balance"]], "rows": liq_rows},
    ]


def as_text(fin: dict, lang: str) -> str:
    out = []
    for t in tables(fin, lang):
        out.append(t["title"])
        out.append(" | ".join(t["header"]))
        out += [" | ".join(r) for r in t["rows"]]
        out.append("")
    out.append(LABELS.get(lang, LABELS["de"])["note"])
    return "\n".join(out)
