"""Регламент «Не работает интернет»: 8 причин строго сверху вниз, первая сработавшая — ответ.

Только правила: суммы, коды услуг и кнопки считаются здесь, модель в диагностике не участвует.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_CEILING, Decimal

from . import config
from .facts import (SVC_AFFORDABLE_INTERNET, SVC_COOLING, SVC_EARLY_RELOAD, SVC_MOBILE_INTERNET, SVC_PACK_3GB, Facts,
                    amount_plain, money, volume)

# (номер причины, статус для SSE, короткое имя для резюме оператору)
STEPS = [
    (1, "Проверяю ограничения в регионе…", "региональные ограничения"),
    (2, "Проверяю период охлаждения SIM…", "период охлаждения SIM"),
    (3, "Проверяю списание абонплаты…", "списание абонплаты"),
    (4, "Проверяю остаток интернета…", "остаток пакета ГБ"),
    (5, "Проверяю баланс…", "баланс"),
    (6, "Проверяю услугу «Мобильный интернет»…", "услуга «Мобильный интернет»"),
    (7, "Проверяю «Доступный интернет»…", "услуга «Доступный интернет»"),
    (8, "Проверяю, что ограничений нет…", "ограничений в данных нет"),
]

REASON_CODES = {1: "whitelist", 2: "cooling", 3: "abon_not_charged", 4: "pack_exhausted", 5: "negative_balance",
                6: "no_mobile_internet", 7: "affordable_internet", 8: "all_ok"}


@dataclass
class Diagnosis:
    reason: int
    code: str
    text: str
    buttons: list[dict] = field(default_factory=list)
    amount: float | None = None          # сумма пополнения, если нужна
    checked: list[str] = field(default_factory=list)
    card: dict | None = None


def _ceil2(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), rounding=ROUND_CEILING)


def topup_abon_not_charged(abon: float, balance: float) -> float:
    """Причина 3: минимум (абонплата − баланс + 0,01) ₽. Не меньше 1 ₽ — минимальная сумма ссылки на стенде."""
    a = _ceil2(Decimal(str(abon)) - Decimal(str(balance)) + Decimal("0.01"))
    return float(max(a, Decimal("1.00")))


def topup_negative(balance: float) -> float:
    """Причина 5: минимум (минус + 10) ₽."""
    return float(_ceil2(abs(Decimal(str(balance))) + Decimal("10")))


def topup_button(amount: float) -> dict:
    return {"kind": "topup", "label": f"Пополнить на {amount_plain(amount)} ₽", "amount": amount}


def service_button(f: Facts, sid: int, action: str, label: str) -> dict | None:
    """Кнопку услуги даём, только если стенд разрешает это действие (available_services)."""
    item = f.available_by_id(sid)
    if not item:
        return None
    if action == "activate" and item.get("can_activate") is False:
        return None
    if action == "deactivate" and item.get("can_deactivate") is False:
        return None
    return {"kind": "service", "label": label, "service_id": sid, "action": action}


def check(f: Facts, reason: int) -> bool:
    if reason == 1:
        return f.restriction
    if reason == 2:
        return any(f.has_service(s) for s in SVC_COOLING)
    if reason == 3:
        return f.gb_zero and f.status_id == 3
    if reason == 4:
        return f.gb_zero
    if reason == 5:
        return f.balance is not None and f.balance < 0
    if reason == 6:
        return not f.service_active(SVC_MOBILE_INTERNET)
    if reason == 7:
        return f.has_service(SVC_AFFORDABLE_INTERNET)
    return True


def diagnose(f: Facts) -> Diagnosis:
    checked: list[str] = []
    for reason, _status, short in STEPS:
        checked.append(short)
        if check(f, reason):
            d = _explain(f, reason)
            d.checked = checked
            return d
    raise AssertionError("unreachable")


def _explain(f: Facts, reason: int) -> Diagnosis:
    code = REASON_CODES[reason]
    if reason == 1:
        btn = ([{"kind": "link", "label": "Список доступных сервисов", "url": config.WHITELIST_URL}] if config.WHITELIST_URL
               else [{"kind": "reply", "label": "Какие сервисы работают?", "text": "Какие сервисы работают при белых списках?"}])
        return Diagnosis(reason, code, (
            "В вашем регионе сейчас действуют **ограничения мобильного интернета** («белые списки»). "
            "Пока они действуют, открываются только сервисы из списка доступных. Звонки и SMS работают.\n"
            "Срок снятия ограничений оператор не знает, честно сказать дату не можем. Пока можно пользоваться Wi‑Fi."), btn)
    if reason == 2:
        btn = [{"kind": "link", "label": "Пройти проверку", "url": config.COOLING_CHECK_URL}]
        return Diagnosis(reason, code, (
            "На номере включён **период охлаждения SIM-карты**: интернет ограничен, пока вы не подтвердите, что номером "
            "пользуетесь вы. Пройдите короткую проверку (капча) — ограничение снимется автоматически.\n"
            "Проверка открывается только через мобильную сеть: перед ней отключите Wi‑Fi и VPN."), btn)
    if reason == 3:
        amount = topup_abon_not_charged(f.abon or 0, f.balance or 0)
        text = (f"Интернет не работает, потому что **абонплата {money(f.abon or 0)} не списалась**: на балансе "
                f"{money(f.balance or 0)}, пакет ГБ обнулён.\n"
                f"1. Пополните баланс минимум на **{money(amount)}** — абонплата спишется, пакеты обновятся.\n"
                f"2. Затем включите и выключите **«Авиарежим»**, чтобы телефон заново подключился к сети.")
        card = {"title": "Почему нет интернета", "rows": [
            {"label": "Абонплата", "value": money(f.abon or 0)},
            {"label": "Баланс", "value": money(f.balance or 0)},
            {"label": "Остаток интернета", "value": volume(f.gb_left, "Гб")},
            {"label": "Пополнить минимум на", "value": money(amount)},
        ]}
        return Diagnosis(reason, code, text, [topup_button(amount)], amount=amount, card=card)
    if reason == 4:
        btns = []
        reload_price = f.service_price(SVC_EARLY_RELOAD)
        pack_price = f.service_price(SVC_PACK_3GB)
        b = service_button(f, SVC_EARLY_RELOAD, "activate",
                           f"Перезагрузить тариф за {amount_plain(reload_price)} ₽" if reload_price else "Перезагрузить тариф")
        if b:
            btns.append(b)
        b = service_button(f, SVC_PACK_3GB, "activate",
                           f"Подключить 3 ГБ за {amount_plain(pack_price)} ₽" if pack_price else "Подключить 3 ГБ")
        if b:
            btns.append(b)
        opts = []
        if reload_price:
            opts.append(f"перезагрузить тариф досрочно за **{money(reload_price)}** (это стоимость абонплаты, пакеты обновятся сразу)")
        if pack_price:
            opts.append(f"подключить пакет **3 ГБ за {money(pack_price)}**")
        text = (f"Пакет интернета **исчерпан**: осталось {volume(f.gb_left, 'Гб')}. Скорость снижена до даты списания "
                f"абонплаты **{f.next_charge or '—'}**, тогда пакет обновится.")
        if opts:
            text += "\nЕсли интернет нужен сейчас, можно " + " или ".join(opts) + "."
        return Diagnosis(reason, code, text, btns)
    if reason == 5:
        amount = topup_negative(f.balance or 0)
        text = (f"Баланс **{money(f.balance or 0)}** — ниже нуля, поэтому интернет приостановлен.\n"
                f"Пополните баланс минимум на **{money(amount)}**, и интернет заработает.")
        return Diagnosis(reason, code, text, [topup_button(amount)], amount=amount)
    if reason == 6:
        b = service_button(f, SVC_MOBILE_INTERNET, "activate", "Подключить «Мобильный интернет»")
        text = "На номере **не подключена услуга «Мобильный интернет»** — без неё передача данных не работает."
        if b and f.service_price(SVC_MOBILE_INTERNET) == 0:
            text += " Подключение бесплатное."
        text += (" Нажмите кнопку: приложение покажет условия, а код подтверждения придёт в SMS." if b else
                 " Подключить её самостоятельно нельзя — поможет оператор.")
        return Diagnosis(reason, code, text, [b] if b else [])
    if reason == 7:
        b = service_button(f, SVC_AFFORDABLE_INTERNET, "deactivate", "Отключить «Доступный интернет»")
        text = ("У вас активна услуга **«Доступный интернет»**: в этом режиме работают только **Госуслуги и ВКонтакте**. "
                "Чтобы открывались остальные сайты, услугу нужно отключить.")
        return Diagnosis(reason, code, text, [b] if b else [])
    # 8 — всё в норме
    text = ("По данным биллинга ограничений нет: баланс " + money(f.balance or 0) +
            (f", осталось {volume(f.gb_left, 'Гб')}" if f.gb_left is not None else "") +
            ", «Мобильный интернет» подключён.\n"
            "Проверьте настройки точки доступа (APN):\n"
            f"• APN: **{config.APN_NAME}**, имя пользователя и пароль — пустые;\n"
            "• включите «Мобильные данные» и перезагрузите телефон.\n"
            "Если не поможет — передам вопрос оператору с результатами проверки.")
    return Diagnosis(8, code, text, [
        {"kind": "reply", "label": "Не помогло", "text": "Не помогло, интернет так и не работает"},
        {"kind": "reply", "label": "Заработало", "text": "Спасибо, заработало"},
    ])


# Маркер в тексте ответа причины 8: по нему в истории узнаём, что APN уже предлагали
APN_MARKER = "Проверьте настройки точки доступа (APN)"
