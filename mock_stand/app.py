"""Мок стенда Мотива по контракту team-kit/README.md.

Нужен, пока у команды нет CLIENT_ID/CLIENT_SECRET живого стенда. Реализует:
/oauth/token, /profile, /kb/search, /services/check, /services/confirm, /payment/link, /payment/{id},
/payment/{id}/pay, /handoff, /reset, /sms, страницы /phone и /pay/{id}.
Дополнительно (только мок): GET /_journal — журнал вызовов, чтобы автоматически проверять стоп-правило.

Задержка: MOCK_LATENCY=real (медиана ~0,6 с, хвост до 4,5 с) | off.
"""
from __future__ import annotations

import base64
import json
import os
import random
import secrets
import time
import uuid

import anyio
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse

from . import data, kb

LATENCY = os.getenv("MOCK_LATENCY", "real")
CLIENT_ID = os.getenv("MOCK_CLIENT_ID", "demo")
CLIENT_SECRET = os.getenv("MOCK_CLIENT_SECRET", "demo")
TOKEN_TTL = int(os.getenv("MOCK_TOKEN_TTL", "4999"))

app = FastAPI(title="Мок стенда Мотива (синтетические данные)")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

STATE: dict[str, dict] = {}          # msisdn -> профиль
TOKENS: dict[str, tuple[str, float]] = {}   # access_token -> (msisdn, exp)
REFRESH: dict[str, str] = {}         # refresh -> msisdn
QUERIES: dict[str, dict] = {}        # query_id -> {...}
SMS: dict[str, list] = {}            # msisdn -> [{text, time}]
PAYMENTS: dict[str, dict] = {}
FAILS: dict[str, list] = {}          # msisdn -> [time неверных паролей]
JOURNAL: list[dict] = []


def err(status: int, code: int, message: str, **extra):
    return JSONResponse({"code": code, "message": message, **extra}, status_code=status)


async def delay():
    if LATENCY == "off":
        return
    r = random.random()
    if r < 0.03:
        d = random.uniform(2.5, 4.5)
    else:
        d = min(4.5, random.lognormvariate(-0.51, 0.35))   # медиана e^-0.51 ≈ 0,6 с
    await anyio.sleep(d)


def profile(msisdn: str) -> dict:
    if msisdn not in STATE:
        STATE[msisdn] = data.fresh(msisdn)
    return STATE[msisdn]


def balance(p: dict) -> float:
    return round(sum(float(b["sum"]) for b in p["billing"]["balance"]), 2)


def add_balance(p: dict, amount: float):
    p["billing"]["balance"][0]["sum"] = round(float(p["billing"]["balance"][0]["sum"]) + amount, 2)


def make_jwt(msisdn: str) -> str:
    p = profile(msisdn)
    payload = {"username": msisdn, "subscriber_number": msisdn, "full_name": p["owner"]["full_name"],
               "region": p["owner"]["region"], "personal_account": "77" + msisdn[-8:],
               "contract_number": "D-" + msisdn[-6:], "contract_date": "15.03.2024",
               "exp": int(time.time()) + TOKEN_TTL, "jti": uuid.uuid4().hex}
    enc = lambda o: base64.urlsafe_b64encode(json.dumps(o, ensure_ascii=False).encode()).decode().rstrip("=")
    return f"{enc({'alg': 'HS256', 'typ': 'JWT'})}.{enc(payload)}.{secrets.token_urlsafe(16)}"


def subscriber(request: Request):
    """→ (msisdn, None) или (None, JSONResponse)."""
    auth = request.headers.get("authorization", "")
    tok = auth[7:] if auth.lower().startswith("bearer ") else ""
    if tok not in TOKENS:
        return None, err(401, 10120, "Требуется вход")
    msisdn, exp = TOKENS[tok]
    if exp < time.time():
        return None, err(401, 10121, "Срок действия токена истёк")
    return msisdn, None


@app.middleware("http")
async def journal(request: Request, call_next):
    t0 = time.time()
    resp = await call_next(request)
    msisdn = None
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer ") and auth[7:] in TOKENS:
        msisdn = TOKENS[auth[7:]][0]
    JOURNAL.append({"t": round(t0, 3), "method": request.method, "path": request.url.path,
                    "status": resp.status_code, "msisdn": msisdn,
                    "ua": request.headers.get("user-agent", "")[:80]})
    del JOURNAL[:-5000]
    return resp


@app.post("/oauth/token")
async def oauth(request: Request):
    await delay()
    auth = request.headers.get("authorization", "")
    try:
        cid, csec = base64.b64decode(auth.split(" ", 1)[1]).decode().split(":", 1)
    except Exception:  # noqa: BLE001
        cid = csec = None
    if (cid, csec) != (CLIENT_ID, CLIENT_SECRET):
        return err(401, 10111, "Неверный доступ команды")
    form = dict(await request.form())
    if form.get("grant_type") == "refresh_token":
        m = REFRESH.pop(form.get("refresh_token", ""), None)
        if not m:
            return err(400, 10110, "Неверный refresh_token")
        msisdn = m
    else:
        msisdn = form.get("username", "")
        if msisdn in data.LOGIN_ERRORS:
            s, c, msg = data.LOGIN_ERRORS[msisdn]
            return err(s, c, msg)
        if msisdn not in data.SUBSCRIBERS:
            return err(400, 10110, "Абонент не найден")
        fails = [t for t in FAILS.get(msisdn, []) if t > time.time() - 120]
        if len(fails) >= 5:
            return err(403, 10003, "Вход заблокирован на 2 минуты после 5 неверных паролей")
        if form.get("password") != data.PASSWORD:
            fails.append(time.time())
            FAILS[msisdn] = fails
            return err(400, 10110, f"Неверный пароль. Осталось попыток: {5 - len(fails)}")
    tok = make_jwt(msisdn)
    TOKENS[tok] = (msisdn, time.time() + TOKEN_TTL)
    rt = str(uuid.uuid4())
    REFRESH[rt] = msisdn
    return {"access_token": tok, "token_type": "bearer", "refresh_token": rt, "expires_in": TOKEN_TTL,
            "scope": "trust", "tmp_password_sign": False}


@app.get("/profile")
async def get_profile(request: Request):
    msisdn, e = subscriber(request)
    if e:
        return e
    await delay()
    return profile(msisdn)


@app.get("/kb/search")
async def kb_search(request: Request, q: str = "", limit: int = 5):
    msisdn, e = subscriber(request)
    if e:
        return e
    await delay()
    return {"query": q, "results": kb.search(q, max(1, min(limit, 10)))}


@app.post("/services/check")
async def services_check(request: Request):
    msisdn, e = subscriber(request)
    if e:
        return e
    await delay()
    body = await request.json()
    sid, action = int(body.get("service_id", 0)), body.get("action")
    p = profile(msisdn)
    if sid in (2207, 2208):
        return err(400, 10201, "Период охлаждения снимается только проверкой")
    item = next((s for s in p["available_services"] if s["id"] == sid), None)
    if not item:
        return err(400, 10200, "Этой услугой нельзя управлять самостоятельно")
    if action == "auto":
        action = "deactivate" if item["is_active"] else "activate"
    if action == "activate" and not item["can_activate"] or action == "deactivate" and not item["can_deactivate"]:
        return err(400, 10203, "Услуга уже подключена" if action == "activate" else "Услуга не подключена")
    price = float(item["price_rub"] or 0) if action == "activate" else 0.0
    if price > balance(p):
        return err(400, 10202, "Недостаточно средств", required_rub=price, balance_rub=balance(p))
    qid = uuid.uuid4().hex
    code = f"{random.randint(0, 999999):06d}"
    QUERIES[qid] = {"msisdn": msisdn, "sid": sid, "action": action, "code": code, "tries": 3,
                    "exp": time.time() + 300, "t": time.time()}
    SMS.setdefault(msisdn, []).append({"time": time.strftime("%H:%M:%S"),
                                       "text": f"Код подтверждения: {code}. {item['name']}. Никому не сообщайте."})
    return {"query_id": qid, "code_expired_time": 300, "service": item}


def apply_service(p: dict, sid: int, action: str) -> str:
    item = next(s for s in p["available_services"] if s["id"] == sid)
    svcs = p["billing"]["services"]["service"]
    if action == "activate":
        price = float(item["price_rub"] or 0)
        if price:
            add_balance(p, -price)
            p["detalization"]["operations"].insert(0, {"date": time.strftime("%Y-%m-%dT%H:%M:%S"), "category_id": 6,
                                                       "type": "fee", "name": item["name"], "service_id": sid,
                                                       "duration": 1, "price": price})
        if sid == 1740:
            gb = next(r for r in p["billing"]["resourcePack"] if r["unit_name"] == "Гб")
            gb["volume"] = round(float(gb["volume"]) + 3, 2)
            return f"Пакет 3 ГБ подключён, списано {price:g} ₽."
        if sid == 1249:
            for r in p["billing"]["resourcePack"]:
                r["volume"] = r["nominal"]
            p["roaming"].pop("status_id", None)
            return f"Тариф перезагружен, списано {price:g} ₽."
        svcs.append({"id": sid, "name": item["name"], "fullName": item["name"], "startDate": time.strftime("%d.%m.%Y"),
                     "is_blocked": False})
        item["is_active"], item["can_activate"], item["can_deactivate"] = True, False, True
        return f"Услуга «{item['name']}» подключена."
    p["billing"]["services"]["service"] = [s for s in svcs if s["id"] != sid]
    item["is_active"], item["can_activate"], item["can_deactivate"] = False, True, False
    return f"Услуга «{item['name']}» отключена."


@app.post("/services/confirm")
async def services_confirm(request: Request):
    msisdn, e = subscriber(request)
    if e:
        return e
    await delay()
    body = await request.json()
    q = QUERIES.get(body.get("query_id", ""))
    if not q or q["msisdn"] != msisdn:
        return err(404, 10210, "Запрос не найден")
    if q["exp"] < time.time():
        QUERIES.pop(body["query_id"], None)
        return err(400, 10211, "Код истёк, запросите новый")
    if str(body.get("verify_code", "")) != q["code"]:
        q["tries"] -= 1
        if q["tries"] <= 0:
            QUERIES.pop(body["query_id"], None)
            return err(400, 10212, "Попытки ввода кода закончились")
        return err(400, 10213, f"Неверный код. Осталось попыток: {q['tries']}")
    QUERIES.pop(body["query_id"], None)
    return {"ok": True, "message": apply_service(profile(msisdn), q["sid"], q["action"])}


@app.post("/payment/link")
async def payment_link(request: Request):
    msisdn, e = subscriber(request)
    if e:
        return e
    await delay()
    body = await request.json()
    try:
        amount = float(body.get("amount"))
    except (TypeError, ValueError):
        return err(400, 10300, "Неверная сумма")
    if amount < 1 or round(amount, 2) != amount:
        return err(400, 10300, "Неверная сумма: от 1 ₽, не больше двух знаков после запятой")
    p = profile(msisdn)
    lim = p["payment_limit"]
    if amount > lim["left_rub"]:
        return err(400, 10301, "Превышен лимит пополнений", **lim)
    pid = uuid.uuid4().hex[:12]
    PAYMENTS[pid] = {"msisdn": msisdn, "amount": amount, "status": "pending", "exp": time.time() + 1800}
    base = str(request.base_url).rstrip("/")
    return {"payment_id": pid, "url": f"{base}/pay/{pid}", "amount_rub": amount, "expires_in_sec": 1800, **lim}


@app.get("/payment/{pid}")
async def payment_get(pid: str, request: Request):
    msisdn, e = subscriber(request)
    if e:
        return e
    pay = PAYMENTS.get(pid)
    if not pay or pay["msisdn"] != msisdn:
        return err(404, 10310, "Ссылка не найдена")
    st = "expired" if pay["status"] == "pending" and pay["exp"] < time.time() else pay["status"]
    return {"payment_id": pid, "status": st, "amount_rub": pay["amount"]}


@app.post("/payment/{pid}/pay")
async def payment_pay(pid: str, request: Request):
    msisdn, e = subscriber(request)
    if e:
        return e
    pay = PAYMENTS.get(pid)
    if not pay or pay["msisdn"] != msisdn:
        return err(404, 10310, "Ссылка не найдена")
    if pay["status"] == "paid":
        return err(400, 10311, "Ссылка уже оплачена")
    if pay["exp"] < time.time():
        return err(400, 10312, "Срок действия ссылки истёк")
    p = profile(msisdn)
    pay["status"] = "paid"
    add_balance(p, pay["amount"])
    p["billing"]["payment"].insert(0, {"type": "Банковская карта", "sum": f"{pay['amount']:g}",
                                       "date": time.strftime("(%d.%m.%y)")})
    lim = p["payment_limit"]
    lim["topped_up_rub"] = round(lim["topped_up_rub"] + pay["amount"], 2)
    lim["left_rub"] = round(lim["limit_rub"] - lim["topped_up_rub"], 2)
    abon = float(p["roaming"]["tariff"]["constructor"]["abon"])
    if p["roaming"].get("status_id") == 3 and balance(p) >= abon:
        add_balance(p, -abon)
        for r in p["billing"]["resourcePack"]:
            r["volume"] = r["nominal"]
        p["roaming"].pop("status_id", None)
    return {"ok": True, "balance_rub": balance(p)}


@app.post("/handoff")
async def handoff(request: Request):
    msisdn, e = subscriber(request)
    if e:
        return e
    await delay()
    body = await request.json()
    tid = "T-" + uuid.uuid4().hex[:8].upper()
    JOURNAL.append({"t": time.time(), "method": "NOTE", "path": "/handoff#body", "msisdn": msisdn,
                    "status": 200, "ua": json.dumps(body, ensure_ascii=False)[:500]})
    return {"ticket_id": tid, "message": "Оператор получил ваш вопрос и скоро ответит."}


@app.post("/reset")
async def reset(request: Request):
    msisdn, e = subscriber(request)
    if e:
        return e
    STATE[msisdn] = data.fresh(msisdn)
    SMS.pop(msisdn, None)
    return {"ok": True}


@app.get("/sms")
async def sms(request: Request):
    msisdn, e = subscriber(request)
    if e:
        return e
    return {"messages": list(reversed(SMS.get(msisdn, [])))}


@app.get("/_journal")
async def get_journal(since: float = 0):
    return {"calls": [j for j in JOURNAL if j["t"] >= since]}


PHONE_HTML = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width">
<title>Телефон абонента (мок)</title><body style="font-family:sans-serif;max-width:420px;margin:20px auto">
<h3>📱 SMS абонента (мок стенда)</h3><div id=l>Загрузка…</div><script>
const t=decodeURIComponent((location.hash.match(/token=([^&]+)/)||[])[1]||'');
async function f(){const r=await fetch('sms',{headers:{Authorization:'Bearer '+t}});const d=await r.json();
document.getElementById('l').innerHTML=(d.messages||[]).map(m=>'<p><b>'+m.time+'</b> '+m.text+'</p>').join('')||'Нет SMS';}
f();setInterval(f,2000);</script>"""

PAY_HTML = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width">
<title>Оплата (мок)</title><body style="font-family:sans-serif;max-width:420px;margin:20px auto">
<h3>💳 Оплата (имитация банковской формы, мок)</h3><p id=s>Сумма: …</p><button id=b>Оплатить</button><p id=r></p><script>
const t=decodeURIComponent((location.hash.match(/token=([^&]+)/)||[])[1]||'');const id=location.pathname.split('/').pop();
const h={Authorization:'Bearer '+t};fetch('../payment/'+id,{headers:h}).then(r=>r.json()).then(d=>{s.textContent='Сумма: '+d.amount_rub+' ₽ ('+d.status+')'});
b.onclick=async()=>{const r=await fetch('../payment/'+id+'/pay',{method:'POST',headers:h});const d=await r.json();
document.getElementById('r').textContent=d.ok?'Оплачено. Баланс: '+d.balance_rub+' ₽':d.message;};</script>"""


@app.get("/phone", response_class=HTMLResponse)
async def phone():
    return PHONE_HTML


@app.get("/pay/{pid}", response_class=HTMLResponse)
async def pay_page(pid: str):
    return PAY_HTML


@app.get("/health")
async def health():
    return {"ok": True, "mock": True, "latency": LATENCY}
