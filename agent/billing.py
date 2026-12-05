"""Parse the documented billing fields and choose the first applicable internet rule."""
import re
from decimal import Decimal, InvalidOperation

CENT = Decimal(".01")
SERVICES = {
    1244: r"мобильн\w*\s+интернет\w*",
    1740: r"(?:\b3\b|три)\s*(?:гб|гига\w*)",
    1249: r"перезагруз\w*|обнов\w*\s+пакет",
    2027: r"доступн\w*\s+интернет\w*",
    5: r"роум[и]?нг",
    113: r"переадрес\w*",
    2101: r"мелоди\w*|(?:вместо|замен\w*)\s+гуд[коч]\w*",
    2102: r"гороскоп\w*",
}
CHECKED = (
    "Региональные ограничения", "Охлаждение SIM", "Списание абонплаты",
    "Остаток интернета", "Баланс", "Услуга «Мобильный интернет»", "Услуга «Доступный интернет»",
)
FOLLOWUP = "Проверить точку доступа"


def amount(value):
    try:
        x = Decimal(str(value).strip().replace(",", "."))
        return x if x.is_finite() and abs(x) < Decimal("1e12") else None
    except (ValueError, InvalidOperation):
        return None


def number(x):
    return " ".join(format(x, ",f").rstrip("0").rstrip(".").split()).replace(",", " ").replace(".", ",") if x % 1 else f"{int(x):,}".replace(",", " ")


def money(x):
    return f"{number(x)} ₽"


def row(label, value):
    return {"label": label, "value": str(value)}


def safe_text(value, size=250):
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:size]


class Profile:
    def __init__(self, data):
        self.data = data
        self.billing = data.get("billing") or {}
        self.roaming = data.get("roaming") or {}
        self.plan = (self.billing.get("tariff") or {}).get("tariffPlan") or {}
        self.fee = amount(((self.roaming.get("tariff") or {}).get("constructor") or {}).get("abon"))
        balances = [amount(x.get("sum")) for x in (self.billing.get("balance") or [])]
        self.balance = sum(balances, Decimal(0)) if balances and None not in balances else None
        self.date = self.plan.get("nextChargeDate") or self.roaming.get("charge_date")
        self.packs = {}
        for pack in self.billing.get("resourcePack") or []:
            unit = str(pack.get("unit_name", "")).lower()
            unit = {"гб": "ГБ", "gb": "ГБ", "мин": "мин", "sms": "SMS"}.get(unit)
            volume = amount(pack.get("volume"))
            if unit and volume is not None and volume >= 0:
                self.packs[unit] = self.packs.get(unit, Decimal(0)) + volume
        self.gb = self.packs.get("ГБ")
        all_services = self.billing.get("services")
        self.has_service_data = isinstance(all_services, dict) and any(k in all_services for k in ("service", "ownTariffService"))
        all_services = all_services or {}
        self.active = {str(x.get("id")) for key in ("service", "ownTariffService")
                       for x in (all_services.get(key) or []) if not x.get("is_blocked")}
        self.services = {str(x.get("id")): x for x in data.get("available_services") or []}
        self.owner = str((data.get("owner") or {}).get("msisdn") or "")
        self.operations = (data.get("detalization") or {}).get("operations") or []
        self.payments = self.billing.get("payment") or []

    def diagnosis(self):
        if self.data.get("regional_restriction") is True:
            return 1, None
        if not self.has_service_data or "regional_restriction" not in self.data:
            return None, None
        if self.active & {"2207", "2208"}:
            return 2, None
        if self.gb is None:
            return None, None
        if self.gb == 0 and str(self.roaming.get("status_id")) == "3":
            if self.balance is None or self.fee is None:
                return 3, None
            return 3, max(Decimal(1), (self.fee - self.balance + CENT).quantize(CENT))
        if self.gb == 0:
            return 4, None
        if self.balance is None:
            return None, None
        if self.balance < 0:
            return 5, (-self.balance + 10).quantize(CENT)
        if "1244" not in self.active:
            return 6, None
        if "2027" in self.active:
            return 7, None
        return 8, None

    def tariff_rows(self):
        rows = []
        if name := safe_text(self.plan.get("name")):
            rows.append(row("Тариф", name))
        if self.balance is not None:
            rows.append(row("Баланс", money(self.balance)))
        if self.fee is not None:
            rows.append(row("Абонентская плата", money(self.fee)))
        if self.date:
            rows.append(row("Следующее списание", self.date))
        for unit in ("ГБ", "мин", "SMS"):
            if unit in self.packs:
                rows.append(row({"ГБ": "Интернет", "мин": "Минуты", "SMS": "Сообщения"}[unit], f"{number(self.packs[unit])} {unit}"))
        return rows

    def service(self, sid, action):
        item = self.services.get(str(sid))
        if not item or sid not in SERVICES:
            return None, False
        active = item.get("is_active") is True
        allowed = ((action == "activate" and item.get("can_activate") is True and not active)
                   or (action == "deactivate" and item.get("can_deactivate") is True and active))
        price = amount(item.get("price_rub"))
        return item, allowed and price is not None and price >= 0


def service_ids(text, slot):
    t = text.casefold().replace("ё", "е")
    ids = {sid for sid, reg in SERVICES.items() if re.search(reg, t)}
    if slot:
        ids.update(sid for sid, reg in SERVICES.items() if re.search(reg, slot.casefold()))
    return sorted(ids)
