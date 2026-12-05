"""Диагностика «Не работает интернет» по регламенту из 8 причин. Чистый код: без модели и без сети.

Порядок проверок строго сверху вниз, первая сработавшая причина и есть ответ. Суммы пополнения считаются здесь
(Decimal), модель их не видит и не меняет. Кнопки услуг создаются только если профиль разрешает действие
(`available_services`), а само действие выполняет приложение после нажатия абонента и кода из SMS.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Iterator

from .money import fmt_date, fmt_gb, fmt_rub, q2
from .profile import (FEE_NOT_CHARGED, SVC_AVAILABLE_INTERNET, SVC_COOLDOWN, SVC_EARLY_RELOAD,
                      SVC_MOBILE_INTERNET, SVC_PACK_3GB, Profile)

R_WHITELIST, R_COOLDOWN, R_FEE, R_EXHAUSTED, R_NEGATIVE, R_NO_INTERNET_SVC, R_AVAILABLE_INTERNET, R_OK = range(1, 9)

REASON_CODES = {1: "white_lists", 2: "cooldown", 3: "fee_not_charged", 4: "package_exhausted",
                5: "negative_balance", 6: "no_mobile_internet", 7: "available_internet", 8: "all_ok"}

CHECK_LABELS = {
    1: "Проверяю региональные ограничения…",
    2: "Проверяю период охлаждения SIM…",
    3: "Проверяю, списана ли абонентская плата…",
    4: "Проверяю остаток пакета интернета…",
    5: "Проверяю баланс…",
    6: "Проверяю услугу «Мобильный интернет»…",
    7: "Проверяю «Доступный интернет»…",
    8: "Сверяю остальные настройки…",
}

MIN_TOPUP = Decimal("1")          # стенд: сумма пополнения от 1 ₽ (ошибка 10300)
TOPUP_EXTRA_NEGATIVE = Decimal("10")


class NoData(Exception):
    """В профиле нет данных, без которых нельзя ничего утверждать (честное «не знаю» и оператор)."""


@dataclass
class Diagnosis:
    reason: int
    title: str
    rows: list[tuple[str, str]]
    advice: str                              # шаблонный текст — он же запасной вариант, если модель подвела
    llm_hint: str = ""                       # что важно донести моделью
    topup: Decimal | None = None
    buttons: list[dict] = field(default_factory=list)
    required: list[Decimal] = field(default_factory=list)   # числа, которые обязаны быть в формулировке модели
    checked: list[str] = field(default_factory=list)
    needs_handoff_button: bool = False

    @property
    def code(self) -> str:
        return REASON_CODES[self.reason]


def service_button(p: Profile, sid: int, action: str, label: str) -> dict | None:
    """Кнопка услуги — только если профиль разрешает такое действие самому абоненту."""
    a = p.avail(sid)
    if a is None:
        return None
    if action == "activate" and (not a.can_activate or a.is_active):
        return None
    if action == "deactivate" and (not a.can_deactivate or not a.is_active):
        return None
    return {"kind": "service", "label": label, "service_id": sid, "action": action}


def topup_button(amount: Decimal, label: str | None = None) -> dict:
    amount = q2(amount)
    return {"kind": "topup", "label": label or f"Пополнить на {fmt_rub(amount)}", "amount": float(amount)}


def topup_amount(p: Profile, reason: int) -> Decimal:
    if p.balance is None:
        raise NoData("нет баланса")
    if reason == R_FEE:
        if p.abon is None:
            raise NoData("нет абонентской платы")
        need = p.abon - p.balance + Decimal("0.01")
    else:
        need = -p.balance + TOPUP_EXTRA_NEGATIVE
    return max(q2(need), MIN_TOPUP)


def _hit(p: Profile, n: int, scope: str, cfg) -> Diagnosis | None:
    """Срабатывает ли причина n. scope: internet | voice (для «нет связи» интернет-специфичные пункты пропускаются)."""
    if n == R_WHITELIST and p.regional_restriction:
        btns = [{"kind": "link", "label": "Список доступных сервисов", "url": cfg.whitelist_url}] if cfg.whitelist_url else []
        return Diagnosis(
            1, "Региональные ограничения («белые списки»)",
            [("Причина", "Региональные ограничения"), ("Регион", p.region or "—")],
            "В вашем регионе действуют ограничения мобильного интернета — «белые списки»: работают только сервисы из "
            "специального перечня. Это не поломка номера и не связано с балансом. Срока снятия ограничений нет — "
            "мы не знаем, когда их отменят. Какие сервисы доступны, можно посмотреть по ссылке.",
            "Региональные ограничения («белые списки»): доступны только сервисы из перечня; к балансу и номеру "
            "отношения не имеет; срока снятия нет — скажи об этом честно, ничего не обещай.", None, btns)
    if n == R_COOLDOWN and p.service_ids() & set(SVC_COOLDOWN):
        sid = sorted(p.service_ids() & set(SVC_COOLDOWN))[0]
        s = p.service(sid)
        rows = [("Причина", "Период охлаждения SIM"), ("Услуга", f"{s.name or 'Период охлаждения'} ({sid})")]
        if s.start:
            rows.append(("Действует с", s.start))
        btns = [{"kind": "link", "label": "Пройти проверку", "url": cfg.captcha_url}] if cfg.captcha_url else []
        return Diagnosis(
            2, "Период охлаждения SIM", rows,
            "На вашей SIM-карте действует период охлаждения: доступ в интернет временно ограничен. "
            "Чтобы его снять, нужно пройти проверку — нажмите кнопку ниже.",
            "Период охлаждения SIM временно ограничивает интернет; снимается прохождением проверки (кнопка ниже).",
            None, btns, needs_handoff_button=not btns)
    if scope == "voice" and n in (R_EXHAUSTED, R_NO_INTERNET_SVC, R_AVAILABLE_INTERNET):
        return None
    if n == R_FEE and p.status_id == FEE_NOT_CHARGED and (p.gb_left() is None or p.gb_left() <= 0):
        amt = topup_amount(p, R_FEE)
        abon = p.abon
        return Diagnosis(
            3, "Абонентская плата не списана",
            [("Причина", "Абонентская плата не списана"), ("Абонентская плата", fmt_rub(abon)),
             ("Баланс", fmt_rub(p.balance)), ("Пополнить минимум на", fmt_rub(amt))],
            f"Интернета нет, потому что абонентская плата ещё не списана: на балансе {fmt_rub(p.balance)}, "
            f"а абонплата — {fmt_rub(abon)}. Пополните баланс минимум на {fmt_rub(amt)}: после этого плата "
            "спишется и пакет интернета обновится. Затем на несколько секунд включите и выключите «Авиарежим» "
            "на телефоне, чтобы он заново подключился к сети.",
            f"Абонплата {fmt_rub(abon)} не списана, баланс {fmt_rub(p.balance)}; нужно пополнить минимум на "
            f"{fmt_rub(amt)}, потом включить и выключить авиарежим.",
            amt, [topup_button(amt)], required=[amt, abon, p.balance])
    if n == R_EXHAUSTED and p.gb_exhausted():
        nxt = fmt_date(p.next_charge)
        offers = []
        for sid, verb in ((SVC_EARLY_RELOAD, "Перезагрузить тариф досрочно"), (SVC_PACK_3GB, None)):
            a = p.avail(sid)
            if a is None or not a.can_activate or a.is_active:
                continue
            price = a.price if a.price is not None else (p.abon if sid == SVC_EARLY_RELOAD else None)
            label = (verb or f"Подключить «{a.name}»") + (f" — {fmt_rub(price)}" if price else "")
            b = service_button(p, sid, "activate", label)
            if b:
                offers.append((sid, a, price, b))
        rows = [("Причина", "Пакет интернета исчерпан"), ("Остаток интернета", f"{fmt_gb(p.gb_left() or Decimal(0))} ГБ")]
        if nxt:
            rows.append(("Скорость снижена до", nxt))
        text = "Пакет интернета закончился, поэтому скорость снижена"
        text += f" до даты списания — {nxt}. " if nxt else ". "
        parts = []
        req: list[Decimal] = []
        for sid, a, price, _ in offers:
            if sid == SVC_EARLY_RELOAD:
                parts.append("перезагрузить тариф досрочно" + (f" (стоит как абонплата — {fmt_rub(price)})" if price else ""))
            else:
                parts.append(f"подключить «{a.name}»" + (f" за {fmt_rub(price)}" if price else ""))
            if price:
                req.append(price)
        if parts:
            text += "Можно " + " или ".join(parts) + "."
        btns = [b for *_, b in offers]
        cheapest = min((x[2] for x in offers if x[2]), default=None)
        if cheapest is not None and p.balance is not None and p.balance < cheapest:
            need = max(q2(cheapest - p.balance), MIN_TOPUP)
            text += f" На балансе {fmt_rub(p.balance)} — для самого дешёвого варианта нужно пополнить минимум на {fmt_rub(need)}."
            btns.append(topup_button(need))
            req.append(need)
        return Diagnosis(4, "Пакет интернета исчерпан", rows, text,
                         "Пакет интернета исчерпан; скорость снижена до даты списания. Предложи варианты из блока ФАКТЫ.",
                         None, btns, required=[], needs_handoff_button=not offers)
    if n == R_NEGATIVE and p.balance is not None and p.balance < 0:
        amt = topup_amount(p, R_NEGATIVE)
        return Diagnosis(
            5, "Отрицательный баланс",
            [("Причина", "Отрицательный баланс"), ("Баланс", fmt_rub(p.balance)), ("Пополнить минимум на", fmt_rub(amt))],
            f"Баланс ушёл в минус: {fmt_rub(p.balance)}. Пока он отрицательный, интернет не работает. "
            f"Пополните баланс минимум на {fmt_rub(amt)}.",
            f"Баланс отрицательный ({fmt_rub(p.balance)}); нужно пополнить минимум на {fmt_rub(amt)}.",
            amt, [topup_button(amt)], required=[amt, p.balance])
    if n == R_NO_INTERNET_SVC and not p.has_service(SVC_MOBILE_INTERNET):
        a = p.avail(SVC_MOBILE_INTERNET)
        b = service_button(p, SVC_MOBILE_INTERNET, "activate",
                           "Подключить «Мобильный интернет»" + (f" — {fmt_rub(a.price)}" if a and a.price else ""))
        price = f" Стоимость — {fmt_rub(a.price)}." if a and a.price else ""
        return Diagnosis(
            6, "Не подключён «Мобильный интернет»",
            [("Причина", "Не подключена услуга «Мобильный интернет»")],
            "У вас не подключена услуга «Мобильный интернет» — без неё доступа в сеть нет." + price +
            " Подключить её можно кнопкой ниже: действие подтверждается кодом из SMS.",
            "Услуга «Мобильный интернет» не подключена; её можно подключить кнопкой ниже (подтверждение кодом из SMS).",
            None, [b] if b else [], required=[a.price] if a and a.price else [], needs_handoff_button=b is None)
    if n == R_AVAILABLE_INTERNET and p.has_service(SVC_AVAILABLE_INTERNET):
        s = p.service(SVC_AVAILABLE_INTERNET)
        b = service_button(p, SVC_AVAILABLE_INTERNET, "deactivate", "Отключить «Доступный интернет»")
        return Diagnosis(
            7, "Включён «Доступный интернет»",
            [("Причина", "Включена услуга «Доступный интернет»"), ("Услуга", f"{s.name or 'Доступный интернет'} ({s.id})")],
            "У вас включена услуга «Доступный интернет»: с ней работают только Госуслуги и ВКонтакте. "
            "Если нужен полный доступ в интернет — отключите её кнопкой ниже (действие подтверждается кодом из SMS).",
            "Включён «Доступный интернет»: работают только Госуслуги и ВКонтакте; можно отключить кнопкой ниже.",
            None, [b] if b else [], needs_handoff_button=b is None)
    return None


def iter_checks(p: Profile, cfg, scope: str = "internet") -> Iterator[tuple[int, str, Diagnosis | None]]:
    """Генератор проверок по порядку: (номер, подпись статуса, найденная причина или None). Останавливается на первой."""
    for n in range(1, 8):
        d = _hit(p, n, scope, cfg)
        yield n, CHECK_LABELS[n], d
        if d is not None:
            return
    yield 8, CHECK_LABELS[8], all_ok(p, scope)


def diagnose(p: Profile, cfg, scope: str = "internet") -> Diagnosis:
    last = None
    for _, _, d in iter_checks(p, cfg, scope):
        last = d
        if d is not None and d.reason != R_OK:
            break
    assert last is not None
    return last


def all_ok(p: Profile, scope: str = "internet") -> Diagnosis:
    gb = p.gb_left()
    rows = [("Результат", "Ограничений по вашему номеру нет"), ("Баланс", fmt_rub(p.balance) if p.balance is not None else "—")]
    if gb is not None:
        rows.append(("Остаток интернета", f"{fmt_gb(gb)} ГБ"))
    rows.append(("Мобильный интернет", "подключён" if p.has_service(SVC_MOBILE_INTERNET) else "—"))
    if scope == "voice":
        advice = ("По данным биллинга ограничений нет: баланс положительный, абонентская плата списана. "
                  "Попробуйте включить и выключить «Авиарежим», перезагрузить телефон и переставить SIM-карту. "
                  "Если связи по-прежнему нет — передам обращение оператору вместе с результатами проверок.")
    else:
        advice = ("Проверил по данным биллинга: ограничений нет, абонентская плата списана, баланс положительный, "
                  "пакет интернета не исчерпан, «Мобильный интернет» подключён. Скорее всего, дело в настройках точки "
                  "доступа (APN) на телефоне. Проверьте, что включена передача данных, а APN совпадает с рекомендованным. "
                  "Если не поможет — передам обращение оператору вместе с результатами проверок.")
    return Diagnosis(
        8, "Всё в норме", rows, advice,
        "Биллинг в порядке; остаётся проверить настройки точки доступа (APN) на телефоне; если не поможет — оператор.",
        None, [], required=[], needs_handoff_button=True)


def checks_summary(p: Profile, upto: int) -> list[str]:
    """Что уже проверено (для резюме оператору)."""
    names = {1: "региональные ограничения", 2: "период охлаждения SIM", 3: "списание абонплаты",
             4: "остаток пакета интернета", 5: "баланс", 6: "услуга «Мобильный интернет»", 7: "«Доступный интернет»",
             8: "общее состояние данных"}
    return [names[i] for i in range(1, min(upto, 8) + 1)]
