"""Профиль абонента со стенда -> нормализованные факты. Парсер терпимый: нет поля — нет факта (None), не ошибка.

Контракт полей — в team-kit/README.md (раздел `GET /profile`). Поля, которых там нет (элементы balance, payment,
detalization.operations), читаются по нескольким вероятным именам: если живой стенд назовёт их иначе, пострадают
только карточки списаний/платежей, а не диагностика.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from .money import fmt_date, parse_date, to_decimal

SVC_MOBILE_INTERNET = 1244
SVC_COOLDOWN = (2207, 2208)
SVC_AVAILABLE_INTERNET = 2027
SVC_PACK_3GB = 1740
SVC_EARLY_RELOAD = 1249
FEE_NOT_CHARGED = 3


def _pick(d: dict, *names, default=None):
    for n in names:
        if isinstance(d, dict) and d.get(n) not in (None, ""):
            return d[n]
    return default


def _list(x) -> list:
    return x if isinstance(x, list) else []


@dataclass
class Service:
    id: int
    name: str
    start: str = ""
    blocked: bool = False


@dataclass
class Pack:
    unit: str
    name: str
    volume: Decimal | None
    nominal: Decimal | None


@dataclass
class Available:
    id: int
    name: str
    price: Decimal | None
    period: str
    conditions: str
    is_active: bool
    can_activate: bool
    can_deactivate: bool


@dataclass
class Operation:
    date: str
    type: str
    name: str
    price: Decimal | None
    service_id: int | None


@dataclass
class Payment:
    date: str
    sum: Decimal | None
    channel: str


@dataclass
class Profile:
    raw: dict
    msisdn: str = ""
    full_name: str = ""
    region: str = ""
    tariff_name: str = ""
    last_charge: date | None = None
    next_charge: date | None = None
    balance: Decimal | None = None
    abon: Decimal | None = None
    status_id: int | None = None
    regional_restriction: bool = False
    services: list[Service] = field(default_factory=list)
    packs: list[Pack] = field(default_factory=list)
    available: list[Available] = field(default_factory=list)
    operations: list[Operation] = field(default_factory=list)
    categories: list[tuple[str, Decimal | None]] = field(default_factory=list)
    payments: list[Payment] = field(default_factory=list)
    limit_left: Decimal | None = None

    # --- удобные вычисляемые свойства (только чтение данных стенда) ---
    def service_ids(self) -> set[int]:
        return {s.id for s in self.services if not s.blocked}

    def has_service(self, sid: int) -> bool:
        return sid in self.service_ids()

    def service(self, sid: int) -> Service | None:
        return next((s for s in self.services if s.id == sid), None)

    def avail(self, sid: int) -> Available | None:
        return next((a for a in self.available if a.id == sid), None)

    def internet_packs(self) -> list[Pack]:
        return [p for p in self.packs if p.unit.lower() in ("гб", "gb", "гбайт")]

    def gb_left(self) -> Decimal | None:
        """Остаток интернета, ГБ. None — пакета с гигабайтами нет вовсе."""
        ps = [p for p in self.internet_packs() if p.volume is not None]
        return sum((p.volume for p in ps), Decimal(0)) if ps else None

    def gb_exhausted(self) -> bool:
        """Пакет интернета исчерпан: пакет с ограничением есть, остаток 0. Безлимит (nominal=None) не считается."""
        ps = [p for p in self.internet_packs() if p.volume is not None and p.nominal not in (None, Decimal(0))]
        return bool(ps) and sum((p.volume for p in ps), Decimal(0)) <= 0

    def pack(self, unit: str) -> Pack | None:
        return next((p for p in self.packs if p.unit.lower() == unit.lower()), None)


def parse_profile(raw: dict) -> Profile:
    p = Profile(raw=raw if isinstance(raw, dict) else {})
    raw = p.raw
    owner = raw.get("owner") or {}
    p.msisdn = str(_pick(owner, "msisdn", "number", "subscriber_number", default=""))
    p.full_name = str(_pick(owner, "full_name", "fio", "name", default=""))
    reg = _pick(owner, "region", default="")
    p.region = reg.get("name", "") if isinstance(reg, dict) else str(reg)

    b = raw.get("billing") or {}
    plan = ((b.get("tariff") or {}).get("tariffPlan")) or {}
    p.tariff_name = str(_pick(plan, "name", "fullName", "title", default=""))
    p.last_charge = parse_date(plan.get("lastChargeDate"))
    p.next_charge = parse_date(plan.get("nextChargeDate"))

    bal = [to_decimal(_pick(x, "sum", "balance", "amount")) for x in _list(b.get("balance")) if isinstance(x, dict)]
    bal = [x for x in bal if x is not None]
    p.balance = sum(bal, Decimal(0)) if bal else None

    roaming = raw.get("roaming") or {}
    p.abon = to_decimal((((roaming.get("tariff") or {}).get("constructor")) or {}).get("abon"))
    sid = roaming.get("status_id")
    p.status_id = int(sid) if isinstance(sid, (int, float, str)) and str(sid).lstrip("-").isdigit() else None
    if p.next_charge is None:
        p.next_charge = parse_date(roaming.get("charge_date"))
    p.regional_restriction = bool(raw.get("regional_restriction"))

    svc = b.get("services") or {}
    for key in ("service", "ownTariffService"):
        for s in _list(svc.get(key)):
            if isinstance(s, dict) and str(s.get("id", "")).lstrip("-").isdigit():
                p.services.append(Service(int(s["id"]), str(_pick(s, "fullName", "name", default="")),
                                          str(s.get("startDate") or ""), bool(s.get("is_blocked"))))
    for r in _list(b.get("resourcePack")):
        if isinstance(r, dict):
            p.packs.append(Pack(str(r.get("unit_name") or ""), str(_pick(r, "name", "fullName", default="")),
                                to_decimal(r.get("volume")), to_decimal(r.get("nominal"))))
    for a in _list(raw.get("available_services")):
        if isinstance(a, dict) and str(a.get("id", "")).lstrip("-").isdigit():
            p.available.append(Available(int(a["id"]), str(a.get("name") or ""), to_decimal(a.get("price_rub")),
                                         str(a.get("period") or ""), str(a.get("conditions") or ""),
                                         bool(a.get("is_active")), bool(a.get("can_activate")),
                                         bool(a.get("can_deactivate"))))
    det = raw.get("detalization") or {}
    for o in _list(det.get("operations")):
        if isinstance(o, dict):
            osid = o.get("service_id")
            p.operations.append(Operation(
                str(_pick(o, "date", "datetime", "time", default="")), str(o.get("type") or ""),
                str(_pick(o, "name", "title", "description", "service_name", default="")),
                to_decimal(_pick(o, "price", "sum", "amount")),
                int(osid) if isinstance(osid, (int, str)) and str(osid).isdigit() else None))
    for c in _list(det.get("categories")):
        if isinstance(c, dict):
            p.categories.append((str(_pick(c, "name", "category", "title", default="")),
                                 to_decimal(_pick(c, "sum", "amount", "price"))))
    for x in _list(b.get("payment")):
        if isinstance(x, dict):
            p.payments.append(Payment(str(_pick(x, "date", "datetime", "time", default="")),
                                      to_decimal(_pick(x, "sum", "amount")),
                                      str(_pick(x, "channel", "method", "type", default=""))))
    p.limit_left = to_decimal((raw.get("payment_limit") or {}).get("left_rub"))
    return p


# --- множество «разрешённых» чисел и дат: всё, что есть в ответе стенда ---
_NUM = re.compile(r"\d+(?:[.,]\d+)?")
_DATE_DMY = re.compile(r"(?<!\d)(\d{2})\.(\d{2})\.(\d{4})(?!\d)")
_DATE_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_DATE_DMY2 = re.compile(r"(?<!\d)(\d{2})\.(\d{2})\.(\d{2})(?![\d.])")      # «(17.11.26)» в платежах


def _walk(o):
    if isinstance(o, dict):
        for v in o.values():
            yield from _walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v)
    else:
        yield o


def allowed_numbers(raw: dict, *extra) -> tuple[set[Decimal], set[str]]:
    """Числа и даты из ответа стенда (+ посчитанные кодом `extra`). Модель не может добавить своё."""
    nums: set[Decimal] = set()
    dates: set[str] = set()

    def add(d: Decimal | None):
        if d is not None:
            nums.add(abs(d).normalize())
            nums.add(abs(d))

    for v in _walk(raw):
        if isinstance(v, bool) or v is None:
            continue
        if isinstance(v, (int, float)):
            add(to_decimal(v))
            continue
        s = str(v)
        for m in _DATE_DMY.finditer(s):
            dates.add(f"{m[1]}.{m[2]}.{m[3]}")
            for g in m.groups():
                add(Decimal(g))
        for m in _DATE_DMY2.finditer(s):
            dates.add(f"{m[1]}.{m[2]}.20{m[3]}")
        for m in _DATE_ISO.finditer(s):
            dates.add(f"{m[3]}.{m[2]}.{m[1]}")
            for g in m.groups():
                add(Decimal(g))
        for m in _NUM.finditer(s):
            add(to_decimal(m[0]))
    for e in extra:
        if isinstance(e, (list, tuple, set)):
            for x in e:
                add(to_decimal(x))
        else:
            add(to_decimal(e))
    return nums, dates


def raw_dump(raw: dict) -> str:
    return json.dumps(raw, ensure_ascii=False)
