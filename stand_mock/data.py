"""Данные мока стенда: каталог услуг, сценарии абонентов, сборка и отрисовка профиля.

Схема профиля описана в README мока. Всё, чего нет в README стенда, придумано здесь
(имена полей в balance/payment/detalization/operations — предположения).
"""
from __future__ import annotations

import random
from datetime import date, datetime, timedelta

PASSWORD = "motiv2026"
LIMIT_RUB = 15000

COOLING = (2207, 2208)
DEFAULT_MANAGED = [1740, 1249, 1244, 2027, 5]
SUBS_MANAGED = [5101, 5102]

# Каталог услуг, которыми абонент управляет сам. price для 1249 подставляется из абонплаты.
CATALOG = {
    1740: dict(name="Пакет 3 ГБ", price=230, period="разово",
               conditions="Дополнительный пакет 3 ГБ интернета. 230 ₽ списываются с баланса сразу при подключении. "
                          "Пакет можно подключать повторно."),
    1249: dict(name="Досрочная перезагрузка тарифа", price=None, period="разово",
               conditions="Пакеты тарифа обновляются сразу, не дожидаясь даты списания. Стоит как абонентская плата, "
                          "следующее списание сдвигается."),
    1244: dict(name="Мобильный интернет", price=0, period="бессрочно",
               conditions="Доступ в мобильный интернет по условиям тарифа. Подключение бесплатное."),
    2027: dict(name="Доступный интернет", price=0, period="бессрочно",
               conditions="Режим с ограниченным доступом: работают только Госуслуги и ВКонтакте. "
                          "После отключения доступ в интернет возвращается полностью."),
    5: dict(name="Роуминг", price=0, period="бессрочно",
            conditions="Пользование сетью партнёров вне домашнего региона. Подключение и отключение бесплатные."),
    5101: dict(name="Подписка «Музыка»", price=199, period="в месяц",
               conditions="Музыкальный сервис. 199 ₽ списываются каждый месяц. Отключить можно в любой момент."),
    5102: dict(name="Антивирус", price=99, period="в месяц",
               conditions="Защита от вредоносных ссылок. 99 ₽ списываются каждый месяц. Отключить можно в любой момент."),
}

FULL_NAMES = {
    1244: "Мобильный интернет",
    2207: "Период охлаждения SIM-карты",
    2208: "Период охлаждения SIM-карты (повторный)",
    2027: "Доступный интернет",
    5: "Роуминг",
    5101: "Подписка «Музыка»",
    5102: "Антивирус",
}

CAT_NAMES = {"abon": "Абонентская плата", "service": "Платные услуги и подписки", "call": "Звонки", "sms": "SMS"}

# Эталонная причина по регламенту «Не работает интернет» (для тестов и проверок).
EXPECTED_REASON = {
    "9000000001": 1, "9000000002": 2, "9000000003": 3, "9000000004": 4, "9000000005": 5, "9000000006": 6,
    "9000000007": 7, "9000000008": 8, "9000000009": 5, "9000000010": 2, "9000000011": 8,
    "9000000101": 1, "9000000102": 2, "9000000103": 3, "9000000104": 4, "9000000105": 5, "9000000106": 6,
    "9000000107": 7, "9000000108": 8, "9000000109": 5, "9000000110": 3, "9000000111": 8, "9000000112": 1,
}

LOGIN_ERRORS = {
    "9000000012": (403, 10003, "Номер отключён. Обратитесь в поддержку."),
    "9000000013": (403, 10030, "Корпоративные абоненты в приложении не поддерживаются."),
}

REGIONS = {
    66: "Свердловская область", 31: "Белгородская область", 46: "Курская область", 23: "Краснодарский край",
    59: "Пермский край", 74: "Челябинская область", 72: "Тюменская область", 56: "Оренбургская область",
}


def _pay(days_ago: int, amount: float, channel: str = "банковская карта") -> dict:
    return {"days_ago": days_ago, "sum": amount, "channel": channel}


# Сценарии. Ключи — параметры _build().
SCENARIOS: dict[str, dict] = {
    "9000000001": dict(fio="Иванов Пётр Сергеевич", region_id=31, tariff="Мотив Свободный", tariff_id=5001, abon=313,
                       balance=133.54, gb=(12.4, 15), restriction=True, last_offset=12,
                       payments=[_pay(9, 300.0)]),
    "9000000002": dict(fio="Смирнова Анна Викторовна", region_id=66, tariff="Мотив Старт", tariff_id=5002, abon=349,
                       balance=250.0, gb=(8.1, 12), extra=[2207], last_offset=8,
                       payments=[_pay(5, 500.0, "СБП")]),
    "9000000003": dict(fio="Кузнецов Алексей Игоревич", region_id=66, tariff="Мотив Свободный", tariff_id=5001, abon=313,
                       balance=120.0, gb=(0.0, 15), status3=True, last_offset=30,
                       payments=[_pay(33, 313.0)]),
    "9000000004": dict(fio="Попова Мария Андреевна", region_id=59, tariff="Мотив Лайт", tariff_id=5003, abon=290,
                       balance=360.0, gb=(0.0, 20), last_offset=14,
                       payments=[_pay(14, 290.0, "автоплатёж")]),
    "9000000005": dict(fio="Петров Иван Сергеевич", region_id=66, tariff="Мотив Максимум", tariff_id=5004, abon=349,
                       balance=-45.3, gb=(7.8, 15), last_offset=10,
                       payments=[_pay(25, 300.0)]),
    "9000000006": dict(fio="Соколова Елена Павловна", region_id=74, tariff="Мотив Эконом", tariff_id=5005, abon=290,
                       balance=200.0, gb=(6.0, 12), internet=False, last_offset=6, payments=[]),
    "9000000007": dict(fio="Лебедев Дмитрий Олегович", region_id=72, tariff="Мотив Свободный", tariff_id=5001, abon=313,
                       balance=95.5, gb=(10.0, 15), extra=[2027], last_offset=17,
                       payments=[_pay(17, 313.0, "автоплатёж")]),
    "9000000008": dict(fio="Новикова Ольга Дмитриевна", region_id=66, tariff="Мотив Максимум", tariff_id=5004, abon=420,
                       balance=450.0, gb=(18.7, 30), last_offset=9,
                       payments=[_pay(9, 420.0, "автоплатёж"), _pay(39, 420.0, "автоплатёж")]),
    "9000000009": dict(fio="Морозов Игорь Николаевич", region_id=56, tariff="Мотив Старт", tariff_id=5002, abon=349,
                       balance=-120.75, gb=(5.5, 12), internet=False, internet_in_own=False, last_offset=20,
                       payments=[]),
    "9000000010": dict(fio="Фёдорова Татьяна Ильинична", region_id=23, tariff="Мотив Лайт", tariff_id=5003, abon=290,
                       balance=310.0, gb=(0.0, 20), extra=[2208], last_offset=4, internet_in_own=True,
                       payments=[_pay(4, 290.0)]),
    "9000000011": dict(fio="Васильев Сергей Анатольевич", region_id=66, tariff="Мотив Свободный", tariff_id=5001,
                       abon=313, balance=85.4, gb=(9.3, 15), subs=True, last_offset=7,
                       payments=[_pay(7, 313.0), _pay(37, 313.0)]),
    "9000000012": dict(fio="Отключённый Абонент", region_id=66, tariff="Мотив Эконом", tariff_id=5005, abon=290,
                       balance=0.0, gb=(0.0, 12), last_offset=10, payments=[]),
    "9000000013": dict(fio="ООО «Корпоративный клиент»", region_id=66, tariff="Мотив Бизнес", tariff_id=5009, abon=990,
                       balance=5000.0, gb=(50.0, 100), last_offset=10, payments=[]),
    # --- расширение мока (не часть контракта): «скрытые» абоненты для проверки обобщения ---
    "9000000101": dict(fio="Орлова Наталья Юрьевна", region_id=46, tariff="Мотив Максимум", tariff_id=5004, abon=420,
                       balance=56.2, gb=(3.3, 30), restriction=True, last_offset=19, payments=[_pay(19, 420.0)]),
    "9000000102": dict(fio="Захаров Михаил Борисович", region_id=23, tariff="Мотив Лайт", tariff_id=5003, abon=290,
                       balance=400.0, gb=(11.0, 20), extra=[2208], last_offset=3, payments=[_pay(3, 290.0)]),
    "9000000103": dict(fio="Белова Ирина Константиновна", region_id=59, tariff="Мотив Старт", tariff_id=5002, abon=349,
                       balance=87.65, gb=(0.0, 12), status3=True, last_offset=30, payments=[]),
    "9000000104": dict(fio="Грачёв Артём Владимирович", region_id=74, tariff="Мотив Максимум", tariff_id=5004, abon=420,
                       balance=305.0, gb=(0.0, 30), last_offset=22, payments=[_pay(22, 420.0)]),
    "9000000105": dict(fio="Тихонова Вера Алексеевна", region_id=72, tariff="Мотив Эконом", tariff_id=5005, abon=290,
                       balance=-312.8, gb=(2.2, 12), last_offset=26, payments=[]),
    "9000000106": dict(fio="Комаров Денис Романович", region_id=56, tariff="Мотив Максимум", tariff_id=5004, abon=420,
                       balance=640.0, gb=(14.0, 30), internet=False, last_offset=11, payments=[_pay(11, 420.0)]),
    "9000000107": dict(fio="Ефимова Галина Степановна", region_id=66, tariff="Мотив Старт", tariff_id=5002, abon=349,
                       balance=18.0, gb=(7.7, 12), extra=[2027], internet_in_own=True, last_offset=15,
                       payments=[_pay(15, 349.0)]),
    "9000000108": dict(fio="Рогов Андрей Петрович", region_id=31, tariff="Мотив Свободный", tariff_id=5001, abon=313,
                       balance=77.0, gb=(1.4, 15), last_offset=13, payments=[_pay(13, 313.0)]),
    "9000000109": dict(fio="Мельников Кирилл Евгеньевич", region_id=23, tariff="Мотив Лайт", tariff_id=5003, abon=290,
                       balance=-9.99, gb=(4.0, 20), internet=False, last_offset=16, payments=[]),
    "9000000110": dict(fio="Крылова Софья Максимовна", region_id=66, tariff="Мотив Старт", tariff_id=5002, abon=349,
                       balance=348.5, gb=(0.0, 12), status3=True, last_offset=30, payments=[]),
    "9000000111": dict(fio="Данилов Егор Тимурович", region_id=72, tariff="Мотив Безлимит", tariff_id=5010, abon=650,
                       balance=210.0, gb=(0, 0), unlimited=True, last_offset=5, payments=[_pay(5, 650.0)]),
    "9000000112": dict(fio="Шестакова Любовь Романовна", region_id=46, tariff="Мотив Эконом", tariff_id=5005, abon=290,
                       balance=-20.0, gb=(6.0, 12), restriction=True, last_offset=21, payments=[]),
}


def fmt_date(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def fmt_rub(x) -> str:
    x = round(float(x), 2)
    return str(int(x)) if x == int(x) else f"{x:.2f}".replace(".", ",")


def num(x):
    """Число для JSON: целое, если без копеек."""
    x = round(float(x), 2)
    return int(x) if x == int(x) else x


def _op(when: datetime, typ: str, name: str, price: float, cat: str, service_id: int | None = None) -> dict:
    op = {"dt": when, "type": typ, "name": name, "price": round(float(price), 2), "cat": cat}
    if service_id is not None:
        op["service_id"] = service_id
    return op


def _svc(sid: int, today: date, days_ago: int) -> dict:
    return {"id": sid, "fullName": FULL_NAMES[sid], "startDate": fmt_date(today - timedelta(days=days_ago)),
            "is_blocked": False}


def _build(msisdn: str, *, fio: str, region_id: int, tariff: str, tariff_id: int, abon: float, balance: float,
           gb=(12.4, 15), minutes=(300, 500), sms=(40, 100), internet=True, internet_in_own=False, extra=(),
           restriction=False, status3=False, subs=False, last_offset=12, payments=(), unlimited=False) -> dict:
    today = date.today()
    rng = random.Random(int(msisdn))
    last = today - timedelta(days=last_offset)
    nxt = last + timedelta(days=30)

    services: list[dict] = []
    own: list[dict] = [
        {"id": 3001, "fullName": "Голосовая связь по тарифу", "startDate": fmt_date(today - timedelta(days=300)),
         "is_blocked": False},
        {"id": 3002, "fullName": "SMS по тарифу", "startDate": fmt_date(today - timedelta(days=300)),
         "is_blocked": False},
    ]
    if internet:
        (own if internet_in_own else services).append(_svc(1244, today, 200))
    for sid in extra:
        (own if (internet_in_own and sid in (2027, 2208)) else services).append(_svc(sid, today, rng.randint(1, 12)))

    packs = []
    if unlimited:
        packs.append({"unit_name": "Гб", "name": "Безлимитный интернет", "volume": 9999.0, "nominal": None})
    else:
        packs.append({"unit_name": "Гб", "name": "Интернет", "volume": float(gb[0]), "nominal": float(gb[1])})
    packs.append({"unit_name": "Мин", "name": "Минуты", "volume": minutes[0], "nominal": minutes[1]})
    packs.append({"unit_name": "SMS", "name": "SMS", "volume": sms[0], "nominal": sms[1]})

    ops: list[dict] = []
    if not status3:
        ops.append(_op(datetime.combine(last, datetime.min.time()) + timedelta(hours=3, minutes=10), "fee",
                       f"Абонентская плата по тарифу «{tariff}»", abon, "abon"))
    for _ in range(rng.randint(4, 6)):
        day = today - timedelta(days=rng.randint(1, 25))
        ops.append(_op(datetime.combine(day, datetime.min.time()) + timedelta(hours=rng.randint(8, 21),
                                                                              minutes=rng.randint(0, 59)),
                       "call", rng.choice(["Исходящий звонок", "Звонок на другой регион", "Исходящий звонок"]),
                       rng.choice([0.0, 0.0, round(rng.uniform(1.5, 14), 2)]), "call"))
    for _ in range(rng.randint(2, 4)):
        day = today - timedelta(days=rng.randint(1, 25))
        ops.append(_op(datetime.combine(day, datetime.min.time()) + timedelta(hours=rng.randint(8, 21),
                                                                              minutes=rng.randint(0, 59)),
                       "sms", "Исходящее SMS", rng.choice([0.0, 2.5, 2.5]), "sms"))
    managed = list(DEFAULT_MANAGED)
    if subs:
        managed += SUBS_MANAGED
        services.append(_svc(5101, today, 40))
        services.append(_svc(5102, today, 70))
        ops.append(_op(datetime.combine(today - timedelta(days=3), datetime.min.time()) + timedelta(hours=3, minutes=10),
                       "fee", "Подписка «Музыка»", 199, "service", 5101))
        ops.append(_op(datetime.combine(today - timedelta(days=9), datetime.min.time()) + timedelta(hours=4, minutes=25),
                       "fee", "Антивирус", 99, "service", 5102))

    pays = []
    for p in payments:
        d = datetime.combine(today - timedelta(days=p["days_ago"]), datetime.min.time()) + timedelta(hours=10, minutes=15)
        pays.append({"dt": d, "sum": p["sum"], "channel": p["channel"]})

    return {
        "msisdn": msisdn, "full_name": fio, "region": {"id": region_id, "name": REGIONS[region_id]},
        "personal_account": "7" + msisdn[-9:], "contract_number": f"МТ-{msisdn[-6:]}", "contract_date": "2023-05-14",
        "tariff": {"id": tariff_id, "name": tariff, "last": last, "next": nxt},
        "abon": float(abon), "balance": round(float(balance), 2),
        "services": services, "own_services": own, "packs": packs, "payments": pays, "ops": ops,
        "status_id": 3 if status3 else None, "restriction": restriction, "managed": managed,
        "topped_up": 0.0,
    }


def initial_state(msisdn: str) -> dict | None:
    spec = SCENARIOS.get(msisdn)
    return _build(msisdn, **spec) if spec else None


# --- чтение состояния ---
def service_ids(st: dict) -> set[int]:
    return {s["id"] for s in st["services"]} | {s["id"] for s in st["own_services"]}


def available_entry(st: dict, sid: int) -> dict | None:
    if sid not in st["managed"]:
        return None
    c = CATALOG[sid]
    active = sid in service_ids(st)
    price = st["abon"] if sid == 1249 else c["price"]
    if sid in (1740, 1249):       # разовые покупки: можно подключать снова
        active, can_act, can_deact = False, True, False
    else:                       # как на живом стенде: 1244, 2027, роуминг и подписки — подключаются и отключаются по состоянию
        can_act, can_deact = not active, active
    return {"id": sid, "name": c["name"], "price_rub": num(price), "period": c["period"], "conditions": c["conditions"],
            "is_active": active, "can_activate": can_act, "can_deactivate": can_deact}


def render_profile(st: dict) -> dict:
    t = st["tariff"]
    today = date.today()
    abon_charge = t["next"]
    ops_sorted = sorted(st["ops"], key=lambda o: o["dt"], reverse=True)
    cats: dict[str, float] = {}
    for o in st["ops"]:
        cats[o["cat"]] = round(cats.get(o["cat"], 0.0) + o["price"], 2)
    categories = [{"name": CAT_NAMES[k], "sum": num(cats[k])} for k in ("abon", "service", "call", "sms") if k in cats]
    operations = []
    for o in ops_sorted:
        item = {"date": o["dt"].strftime("%Y-%m-%dT%H:%M:%S"), "type": o["type"], "name": o["name"],
                "price": num(o["price"])}
        if "service_id" in o:
            item["service_id"] = o["service_id"]
        operations.append(item)
    roaming: dict = {"tariff": {"constructor": {"abon": fmt_rub(st["abon"])}}}
    if st["status_id"] is not None:
        roaming["status_id"] = st["status_id"]
    roaming["charge_date"] = abon_charge.isoformat()
    return {
        "owner": {"msisdn": st["msisdn"], "full_name": st["full_name"], "region": st["region"]["name"]},
        "billing": {
            "tariff": {"tariffPlan": {"id": t["id"], "name": t["name"], "lastChargeDate": fmt_date(t["last"]),
                                      "nextChargeDate": fmt_date(t["next"])}},
            "balance": [{"sum": st["balance"], "currency": "RUB"}],
            "services": {"service": [dict(s) for s in st["services"]],
                         "ownTariffService": [dict(s) for s in st["own_services"]]},
            "resourcePack": [dict(p) for p in st["packs"]],
            "payment": [{"date": p["dt"].strftime("%Y-%m-%dT%H:%M:%S"), "sum": p["sum"], "channel": p["channel"]}
                        for p in sorted(st["payments"], key=lambda p: p["dt"], reverse=True)[:5]],
        },
        "roaming": roaming,
        "detalization": {"period": {"from": (today - timedelta(days=30)).isoformat(), "to": today.isoformat()},
                         "categories": categories, "operations": operations},
        "regional_restriction": st["restriction"],
        "available_services": [available_entry(st, sid) for sid in st["managed"]],
        "payment_limit": {"limit_rub": LIMIT_RUB, "topped_up_rub": num(st["topped_up"]),
                          "left_rub": num(LIMIT_RUB - st["topped_up"])},
    }
