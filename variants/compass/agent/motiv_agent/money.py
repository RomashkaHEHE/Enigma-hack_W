"""Деньги, числа и даты: разбор значений стенда и вывод в русском формате. Всё через Decimal, без float."""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")

MONTHS_GEN = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
              "ноября", "декабря"]


def to_decimal(x) -> Decimal | None:
    """313, 313.0, "313", "−45,3", "1 234,50 ₽" -> Decimal; всё остальное -> None."""
    if x is None or isinstance(x, bool):
        return None
    if isinstance(x, Decimal):
        return x
    if isinstance(x, (int, float)):
        try:
            return Decimal(str(x))
        except InvalidOperation:
            return None
    s = str(x).strip().replace("−", "-").replace(" ", "").replace(" ", "")
    s = s.replace(",", ".")
    m = re.fullmatch(r"[-+]?\d+(?:\.\d+)?", s)
    if m:
        return Decimal(s)
    m = re.match(r"[-+]?\d+(?:\.\d+)?", s)
    if m and re.fullmatch(r"[^\d]*", s[m.end():]) is not None and len(s[m.end():]) <= 5:
        return Decimal(m.group(0))
    return None


def q2(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def fmt_num(x: Decimal, *, keep_cents: bool = False) -> str:
    """313 -> «313», 133.5 -> «133,5»? Нет: деньги всегда с двумя знаками, если дробные; целые — без копеек."""
    x = Decimal(x)
    if keep_cents or x != x.to_integral_value():
        return f"{q2(x):f}".replace(".", ",")
    return str(int(x))


def fmt_rub(x: Decimal) -> str:
    return f"{fmt_num(x)} ₽"


def fmt_gb(x: Decimal) -> str:
    """Гигабайты: 12.4 -> «12,4», 15 -> «15», 0 -> «0». Не больше двух знаков."""
    x = Decimal(x)
    if x == x.to_integral_value():
        return str(int(x))
    return f"{x.quantize(CENT).normalize():f}".replace(".", ",")


def parse_date(s) -> date | None:
    """«20.12.2026», «2026-12-20», «2026-12-20T03:10:00» -> date."""
    if not s:
        return None
    s = str(s).strip()
    m = re.match(r"(\d{2})\.(\d{2})\.(\d{4})", s)
    try:
        if m:
            return date(int(m[3]), int(m[2]), int(m[1]))
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
        if m:
            return date(int(m[1]), int(m[2]), int(m[3]))
        m = re.match(r"\(?(\d{2})\.(\d{2})\.(\d{2})\)?$", s)         # «(17.11.26)»
        if m:
            return date(2000 + int(m[3]), int(m[2]), int(m[1]))
    except ValueError:
        return None
    return None


def fmt_date(d: date | None) -> str:
    return d.strftime("%d.%m.%Y") if d else ""


def fmt_date_long(d: date | None) -> str:
    return f"{d.day} {MONTHS_GEN[d.month - 1]}" if d else ""


def parse_datetime(s) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        d = parse_date(s)
        return datetime(d.year, d.month, d.day) if d else None
