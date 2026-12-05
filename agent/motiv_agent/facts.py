"""Разбор профиля стенда в факты. Все цифры, которые видит абонент, берутся отсюда.

Разбор защитный: числа могут прийти строкой («313», «133,54»), полей может не быть.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime

# Коды услуг из регламента — правила, а не модель
SVC_MOBILE_INTERNET = 1244
SVC_COOLING = (2207, 2208)
SVC_AFFORDABLE_INTERNET = 2027
SVC_PACK_3GB = 1740
SVC_EARLY_RELOAD = 1249


def num(x) -> float | None:
    if x is None or isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x) if math.isfinite(float(x)) else None
    s = str(x).strip().replace(" ", "").replace(" ", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def money(x: float) -> str:
    """133.54 → «133,54 ₽», 313.0 → «313 ₽», -87.62 → «−87,62 ₽»."""
    x = round(float(x), 2)
    neg = x < 0
    s = f"{abs(x):,.2f}".replace(",", " ").replace(".", ",")
    if s.endswith(",00"):
        s = s[:-3]
    return ("−" if neg else "") + s + " ₽"


def amount_plain(x: float) -> str:
    x = round(float(x), 2)
    s = f"{x:.2f}".replace(".", ",")
    return s[:-3] if s.endswith(",00") else s


def volume(x: float | None, unit: str) -> str:
    if x is None:
        return "—"
    v = round(float(x), 2)
    s = (f"{v:g}" if v == int(v) else f"{v:.2f}".rstrip("0").rstrip(".")).replace(".", ",")
    u = {"Гб": "ГБ", "Мин": "мин", "SMS": "SMS"}.get(unit, unit)
    return f"{s} {u}"


def ru_date(s) -> str:
    """«2026-11-20T00:00:00» → «20.11.2026»; «(17.11.26)» → «17.11.26»; иначе как есть."""
    s = str(s or "").strip().strip("()")
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return f"{s[8:10]}.{s[5:7]}.{s[0:4]}"
    return s


def iso_to_ru(s: str | None) -> str | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).strftime("%d.%m.%Y")
    except ValueError:
        return str(s)


@dataclass
class Pack:
    unit: str
    volume: float | None
    nominal: float | None


@dataclass
class Facts:
    msisdn: str | None
    full_name: str | None
    region: str | None
    tariff_name: str | None
    last_charge: str | None
    next_charge: str | None
    balance: float | None
    abon: float | None
    status_id: int | None
    charge_date: str | None
    services: list[dict]
    packs: list[Pack]
    payments: list[dict]
    operations: list[dict]
    categories: list[dict]
    restriction: bool
    available: list[dict]
    payment_limit: dict
    raw: dict = field(repr=False, default_factory=dict)

    # --- производные признаки ---
    def has_service(self, sid: int) -> bool:
        return any(int(num(s.get("id")) or -1) == sid for s in self.services)

    def service_active(self, sid: int) -> bool:
        return any(int(num(s.get("id")) or -1) == sid and not s.get("is_blocked") for s in self.services)

    def pack(self, unit: str) -> Pack | None:
        for p in self.packs:
            if (p.unit or "").lower() == unit.lower():
                return p
        return None

    @property
    def gb_left(self) -> float | None:
        p = self.pack("Гб")
        return p.volume if p else None

    @property
    def gb_zero(self) -> bool:
        v = self.gb_left
        return v is not None and v <= 0

    def available_by_id(self, sid: int) -> dict | None:
        return next((s for s in self.available if int(num(s.get("id")) or -1) == sid), None)

    def service_price(self, sid: int) -> float | None:
        s = self.available_by_id(sid)
        p = num(s.get("price_rub")) if s else None
        if sid == SVC_EARLY_RELOAD and p is None:
            return self.abon
        return p


def parse(profile: dict) -> Facts:
    p = profile or {}
    billing = p.get("billing") or {}
    plan = ((billing.get("tariff") or {}).get("tariffPlan")) or {}
    bal_items = billing.get("balance") or []
    bal_vals = [num(b.get("sum")) for b in bal_items if isinstance(b, dict)]
    balance = round(sum(v for v in bal_vals if v is not None), 2) if any(v is not None for v in bal_vals) else None
    svc = billing.get("services") or {}
    services = [s for s in (svc.get("service") or []) + (svc.get("ownTariffService") or []) if isinstance(s, dict)]
    packs = [Pack(r.get("unit_name") or "", num(r.get("volume")), num(r.get("nominal")))
             for r in (billing.get("resourcePack") or []) if isinstance(r, dict)]
    roaming = p.get("roaming") or {}
    abon = num((((roaming.get("tariff") or {}).get("constructor")) or {}).get("abon"))
    sid = roaming.get("status_id")
    owner = p.get("owner") or {}
    det = p.get("detalization") or {}
    return Facts(
        msisdn=str(owner.get("msisdn")) if owner.get("msisdn") else None,
        full_name=owner.get("full_name"),
        region=(owner.get("region") or {}).get("name") if isinstance(owner.get("region"), dict) else owner.get("region"),
        tariff_name=plan.get("name"),
        last_charge=plan.get("lastChargeDate"),
        next_charge=plan.get("nextChargeDate") or iso_to_ru(roaming.get("charge_date")),
        balance=balance,
        abon=abon,
        status_id=int(num(sid)) if num(sid) is not None else None,
        charge_date=iso_to_ru(roaming.get("charge_date")),
        services=services,
        packs=packs,
        payments=[x for x in (billing.get("payment") or []) if isinstance(x, dict)],
        operations=[x for x in (det.get("operations") or []) if isinstance(x, dict)],
        categories=[x for x in (det.get("categories") or []) if isinstance(x, dict)],
        restriction=bool(p.get("regional_restriction")),
        available=[x for x in (p.get("available_services") or []) if isinstance(x, dict)],
        payment_limit=p.get("payment_limit") or {},
        raw=p,
    )


_NUM_RE = re.compile(r"(?<![\w])[-−]?\d[\d  ]*(?:[.,]\d+)?")


_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{2,4})(?!\d)|(?<!\d)(\d{4})-(\d{2})-(\d{2})")


def numbers_in_text(text: str) -> list[float]:
    """Числа из текста. Даты разбираются на день, месяц и год, чтобы «21.09.2026» не стало числом 21,09."""
    out = []
    text = text or ""
    for m in _DATE_RE.finditer(text):
        out += [float(int(g)) for g in m.groups() if g]
    text = _DATE_RE.sub(" ", text)
    for m in _NUM_RE.finditer(text):
        tok = m.group(0).replace("−", "-").replace(" ", " ").strip()
        # «1 234,56» — пробел внутри числа допустим только перед группой из 3 цифр
        parts = tok.split(" ")
        if len(parts) > 1 and not all(len(x.split(",")[0].split(".")[0]) == 3 for x in parts[1:]):
            for x in parts:
                v = num(x)
                if v is not None:
                    out.append(round(abs(v), 2))
            continue
        v = num(tok)
        if v is not None:
            out.append(round(abs(v), 2))
    return out


def allowed_numbers(obj, acc: set | None = None) -> set[float]:
    """Все числа, встречающиеся в ответе стенда (значения и числа внутри строк, включая части дат)."""
    acc = set() if acc is None else acc
    if isinstance(obj, dict):
        for v in obj.values():
            allowed_numbers(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            allowed_numbers(v, acc)
    elif isinstance(obj, bool) or obj is None:
        pass
    elif isinstance(obj, (int, float)):
        acc.add(round(abs(float(obj)), 2))
    else:
        s = str(obj)
        for v in numbers_in_text(s):
            acc.add(v)
        for part in re.findall(r"\d+", s):
            acc.add(float(int(part)))
    return acc
