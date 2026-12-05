"""Synthetic stand for offline tests. All accounts and messages exist only in this process."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import base64
import html
import secrets
import time
from urllib.parse import parse_qs

from fastapi import FastAPI, Header, Request
from fastapi.responses import HTMLResponse, JSONResponse

app = FastAPI(title="Локальный мок биллинга")
AUTH = "Basic " + base64.b64encode(b"mock:mock").decode()
USERS = {}
TOKENS = {}
REFRESH = {}
QUERIES = {}
INBOX = {}
TICKETS = {}
PAYMENTS = {}
SERVICES = {
    1244: ("Мобильный интернет", 0, "бесплатно", "Базовая услуга доступа в интернет."),
    1740: ("Пакет интернета 3 ГБ", 230, "разово", "3 ГБ действуют до следующего списания."),
    1249: ("Досрочная перезагрузка тарифа", 313, "разово", "Списывается абонплата, пакеты обновляются."),
    2027: ("Доступный интернет", 0, "бесплатно", "Работают только Госуслуги и ВКонтакте."),
    5: ("Роуминг", 0, "бесплатно", "Звонки и интернет по условиям роуминга."),
    113: ("Переадресация", 12, "в месяц", "Переадресация вызовов."),
    2101: ("Мелодия вместо гудка", 3, "в сутки", "Мелодия для звонящих."),
    2102: ("Контент-подписка «Гороскоп дня»", 15, "в сутки", "Ежедневная SMS с гороскопом."),
}


def make_profile(user):
    i = int(user[-2:])
    active = {5}
    if i not in (6, 9):
        active.add(1244)
    if i in (2, 10):
        active.add(2207 if i == 2 else 2208)
    if i == 7:
        active.add(2027)
    if i == 11:
        active.update((2101, 2102))
    gb = 0 if i in (3, 4, 10) else 22.8
    b = {1: 212.4, 2: 156, 3: 120, 4: 540, 5: -50, 7: 88.9, 8: 640, 9: -30, 11: 34}.get(i, 640)
    operations = [{"date": "2026-12-01T03:00:05", "type": "fee", "name": SERVICES[s][0],
                   "service_id": s, "price": SERVICES[s][1]} for s in (2101, 2102)] if i == 11 else [
                      {"date":"2026-11-20T05:30:01", "type":"fee", "name":"Абонентская плата", "price":313}]
    return {
        "owner": {"msisdn": user, "full_name": "Тестовый абонент", "region": {"id": 1, "name": "Свердловская область"}},
        "regional_restriction": i == 1,
        "billing": {
            "tariff": {"tariffPlan": {"name": "Свой тариф", "lastChargeDate": "20.11.2026", "nextChargeDate": "20.12.2026"}},
            "balance": [{"sum": b}], "services": {"service": [{"id": s, "fullName": SERVICES.get(s, ("Охлаждение SIM",))[0],
                                                               "is_blocked": False} for s in sorted(active)], "ownTariffService": []},
            "resourcePack": [{"unit_name": u, "volume": v, "nominal": cap} for u, v, cap in [("Гб",gb,40),("Мин",120,300),("SMS",40,100)]],
            "payment": [{"date": "(17.11.26)", "sum": "300", "type": "Система быстрых платежей"}],
        },
        "roaming": {"tariff": {"constructor": {"abon": "313"}}, "charge_date": "2026-12-20", **({"status_id": 3} if i == 3 else {})},
        "detalization": {"categories": [], "operations": operations},
        "payment_limit": {"limit_rub": 15000, "topped_up_rub": 0, "left_rub": 15000},
    }


def service_list(p):
    active = {x["id"] for x in p["billing"]["services"]["service"]}
    return [{"id": sid, "name": name, "price_rub": price, "period": period, "conditions": conditions,
             "is_active": sid in active, "can_activate": sid not in active and sid != 2102,
             "can_deactivate": sid in active and sid not in (1740, 1249, 2102)}
            for sid, (name, price, period, conditions) in SERVICES.items()]


def err(code, text, status=400, **extra):
    return JSONResponse({"code": code, "message": text, **extra}, status_code=status)


def subscriber(auth):
    if auth and auth.startswith("Bearer "):
        return TOKENS.get(auth[7:])
    return None


@app.post("/oauth/token")
async def token(request: Request, authorization: str = Header(default="")):
    if authorization != AUTH:
        return err(10111, "Неверные данные команды.", 401)
    form = parse_qs((await request.body()).decode())
    g = form.get("grant_type", [""])[0]
    if g == "refresh_token":
        user = REFRESH.pop(form.get("refresh_token", [""])[0], None)
    else:
        user = form.get("username", [""])[0] if form.get("password") == ["motiv2026"] else None
    if g not in {"password", "refresh_token"} or user not in {f"90000000{i:02}" for i in range(1,14)}:
        return err(10110, "Проверьте номер и пароль.")
    if user.endswith("12"):
        return err(10003, "Номер отключён.", 403)
    if user.endswith("13"):
        return err(10030, "Корпоративный номер.", 403)
    a, r = secrets.token_urlsafe(27), secrets.token_urlsafe(27)
    TOKENS[a], REFRESH[r] = user, user
    USERS.setdefault(user, make_profile(user))
    return {"access_token": a, "refresh_token": r, "token_type": "bearer", "expires_in": 4999}


@app.get("/profile")
async def profile(authorization: str = Header(default="")):
    user = subscriber(authorization)
    if not user:
        return err(10121, "Войдите снова.", 401)
    p = deepcopy(USERS[user])
    p["available_services"] = service_list(p)
    return p


@app.get("/kb/search")
async def kb(q: str, limit: int = 5, authorization: str = Header(default="")):
    if not subscriber(authorization):
        return err(10121, "Войдите снова.", 401)
    ql = q.casefold()
    rows = []
    if "роуминг" in ql:
        rows.append(("Роуминг", "В роуминге действуют условия роуминга."))
    if "apn" in ql:
        rows.append(("Мобильный Интернет", "Для доступа в Интернет используйте точку доступа (APN): inet.ycc.ru."))
    if "раздача" in ql:
        rows.append(("Режим модема", "Откройте настройки точки доступа или режим модема для раздачи интернета по Wi-Fi."))
    return {"query": q, "results": [{"article_id": j + 1, "title": t, "section": "Мок", "text": s, "score": 1, "url": None}
                                    for j, (t, s) in enumerate(rows[:limit])]}


@app.post("/handoff")
async def handoff(request: Request, authorization: str = Header(default="")):
    user = subscriber(authorization)
    if not user:
        return err(10121, "Войдите снова.", 401)
    data = await request.json()
    if not data.get("summary") or not data.get("question"):
        return err(10110, "Нужны вопрос и резюме.")
    ident = secrets.token_hex(4)
    TICKETS[ident] = (user, data)
    return {"ticket_id": ident, "message": "Обращение принято локальным стендом."}


@app.post("/services/check")
async def check(request: Request, authorization: str = Header(default="")):
    user = subscriber(authorization)
    if not user:
        return err(10121, "Войдите снова.", 401)
    data = await request.json()
    sid, action = data.get("service_id"), data.get("action")
    p = USERS[user]
    item = next((s for s in service_list(p) if s["id"] == sid), None)
    if sid in (2207, 2208):
        return err(10201, "Нужна проверка SIM.")
    if not item or action not in ("activate", "deactivate"):
        return err(10200, "Действие недоступно.")
    if (action == "activate") == item["is_active"]:
        return err(10203, "Услуга уже в этом состоянии.")
    if not item["can_" + action]:
        return err(10200, "Действие недоступно.")
    balance = p["billing"]["balance"][0]["sum"]
    if action == "activate" and item["price_rub"] > 0 and balance < item["price_rub"]:
        return err(10202, "Недостаточно средств.", required_rub=item["price_rub"], balance_rub=balance)
    query, code = secrets.token_urlsafe(18), f"{secrets.randbelow(1000000):06d}"
    QUERIES[query] = {"user": user, "item": item, "action": action, "code": code,
                      "expires": time.monotonic() + 300, "tries": 3}
    INBOX.setdefault(user, []).insert(0, {"text": "Код подтверждения: " + code})
    return {"query_id": query, "code_expired_time": 300, "service": item}


@app.post("/services/confirm")
async def confirm(request: Request, authorization: str = Header(default="")):
    user = subscriber(authorization)
    if not user:
        return err(10121, "Войдите снова.", 401)
    data = await request.json()
    query = data.get("query_id")
    q = QUERIES.get(query)
    if not q or q["user"] != user:
        return err(10210, "Запрос не найден.")
    if q["expires"] < time.monotonic():
        return err(10211, "Код истёк.")
    if q["tries"] <= 0:
        return err(10212, "Попытки закончились.")
    if data.get("verify_code") != q["code"]:
        q["tries"] -= 1
        return err(10213 if q["tries"] else 10212, "Неверный код.")
    del QUERIES[query]
    p, sid = USERS[user], q["item"]["id"]
    b = p["billing"]
    item = next(x for x in service_list(p) if x["id"] == sid)
    if not item["can_" + q["action"]]:
        return err(10203, "Услуга уже в этом состоянии.")
    if q["action"] == "activate":
        price = item["price_rub"]
        old = b["balance"][0]["sum"]
        if price > 0 and old < price:
            return err(10202, "Недостаточно средств.")
        b["balance"][0]["sum"] = float(Decimal(str(old)) - Decimal(str(price)))
        b["services"]["service"].append({"id": sid, "fullName": item["name"], "is_blocked": False})
        if sid in (1740, 1249):
            gb = next(x for x in b["resourcePack"] if x["unit_name"] == "Гб")
            gb["volume"] = gb["volume"] + 3 if sid == 1740 else gb["nominal"]
        if price:
            p["detalization"]["operations"].insert(0, {"date": datetime.now(timezone.utc).isoformat(), "name": item["name"],
                                                     "type": "fee", "price": price, "service_id": sid})
        text = "Услуга подключена."
    else:
        b["services"]["service"] = [s for s in b["services"]["service"] if s["id"] != sid]
        text = "Услуга отключена."
    return {"ok": True, "message": text}


@app.get("/mock-inbox")
async def mock_inbox(authorization: str = Header(default="")):
    user = subscriber(authorization)
    return {"messages": INBOX.get(user, [])[:10]} if user else err(10121, "Войдите снова.", 401)


@app.get("/phone", response_class=HTMLResponse)
async def phone():
    return """<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Тестовый телефон</title><h1>Входящие</h1><p id="messages">Загрузка…</p>
<script>
const token = new URLSearchParams(location.hash.slice(1)).get('token');
history.replaceState(null, '', location.pathname);
fetch('/stand/mock-inbox', {headers: {Authorization: 'Bearer '+ token}}).then(r => r.json()).then(data => {
  document.getElementById('messages').textContent = data.messages?.map(m=>m.text).join(' • ') || 'Нет сообщений';
}).catch(() => {document.getElementById('messages').textContent = 'Не удалось прочитать сообщения';});
</script></html>"""


@app.post("/reset")
async def reset(authorization: str = Header(default="")):
    user = subscriber(authorization)
    if not user:
        return err(10121, "Войдите снова.", 401)
    USERS[user] = make_profile(user)
    INBOX.pop(user, None)
    for k in [k for k, v in QUERIES.items() if v["user"] == user]:
        del QUERIES[k]
    return {"ok": True}


@app.post("/payment/link")
async def payment_link(request: Request, authorization: str = Header(default="")):
    user = subscriber(authorization)
    if not user:
        return err(10121, "Войдите снова.", 401)
    raw = (await request.json()).get("amount")
    try:
        value = Decimal(str(raw))
        if not value.is_finite() or value < 1 or value.as_tuple().exponent < -2:
            raise ValueError()
    except (ValueError, ArithmeticError):
        return err(10300, "Введите сумму от 1 ₽ с точностью до копейки.")
    if value > USERS[user]["payment_limit"]["left_rub"]:
        return err(10301, "Превышен лимит.")
    ident = secrets.token_urlsafe(18)
    PAYMENTS[ident] = value
    return {"amount_rub": float(value), "url": "/pay/" + ident, "payment_id": ident, "expires_in_sec": 1800,
            **USERS[user]["payment_limit"]}


@app.get("/pay/{ident}", response_class=HTMLResponse)
async def payment(ident: str):
    value = PAYMENTS.get(ident)
    if value is None:
        return HTMLResponse("Ссылка не найдена", status_code=404)
    return "<!doctype html><meta charset=utf-8><title>Мок оплаты</title><p>Демонстрационная сумма: " + html.escape(str(value)) + " ₽. Платёж не выполняется.</p>"
