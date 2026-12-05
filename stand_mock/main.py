"""Мок тестового стенда «Мотив» по контракту из team-kit/README.md.

Запуск: cd stand_mock && python -m uvicorn main:app --port 8291
Всё, чего нет в README стенда (формы полей balance/payment/detalization, /sms, журнал, тест-хуки /__mock/*),
придумано здесь и описано в stand_mock/README.md.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import math
import os
import random
import re
import time
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from urllib.parse import parse_qs

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

try:  # запуск как пакета (тесты) или как верхнеуровневого модуля (uvicorn main:app)
    from . import data, kb
except ImportError:  # pragma: no cover
    import data
    import kb

JWT_SECRET = os.getenv("MOCK_JWT_SECRET", "mock-secret-not-for-production").encode()
CODE_TTL = 300          # срок жизни SMS-кода, с
LOGIN_LOCK = 120        # блокировка входа после 5 неверных паролей, с
PAYMENT_TTL = 1800      # срок жизни ссылки на оплату, с


def now() -> float:
    """Текущее время (подменяется в тестах)."""
    return time.time()


# ---------------------------------------------------------------- хранилища (в памяти)
STATES: dict[str, dict] = {}
QUERIES: dict[str, dict] = {}
PAYMENTS: dict[str, dict] = {}
SMS: dict[str, list[dict]] = {}
REFRESH: dict[str, str] = {}
LOGIN: dict[str, dict] = {}
HANDOFFS: list[dict] = []
JOURNAL: list[dict] = []


def get_state(msisdn: str) -> dict:
    if msisdn not in STATES:
        st = data.initial_state(msisdn)
        if st is None:
            raise StandError(400, 10110, "Абонент не найден")
        STATES[msisdn] = st
    return STATES[msisdn]


def reset_subscriber(msisdn: str) -> None:
    STATES.pop(msisdn, None)
    SMS.pop(msisdn, None)
    for store in (QUERIES, PAYMENTS):
        for k in [k for k, v in store.items() if v["msisdn"] == msisdn]:
            del store[k]


class StandError(Exception):
    def __init__(self, status: int, code: int, message: str, **extra):
        self.status, self.code, self.message, self.extra = status, code, message, extra


# ---------------------------------------------------------------- JWT (HS256 на hmac)
def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def make_jwt(payload: dict) -> str:
    head = _b64u(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = _b64u(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode())
    sig = _b64u(hmac.new(JWT_SECRET, f"{head}.{body}".encode(), hashlib.sha256).digest())
    return f"{head}.{body}.{sig}"


def decode_jwt(token: str, verify: bool = True) -> dict | None:
    try:
        head, body, sig = token.split(".")
        if verify:
            good = _b64u(hmac.new(JWT_SECRET, f"{head}.{body}".encode(), hashlib.sha256).digest())
            if not hmac.compare_digest(good, sig):
                return None
        return json.loads(_unb64u(body))
    except Exception:  # noqa: BLE001
        return None


def token_ttl() -> int:
    return int(os.getenv("MOCK_TOKEN_TTL", "4999"))


def issue_tokens(st: dict) -> dict:
    payload = {"username": st["msisdn"], "subscriber_number": st["msisdn"], "full_name": st["full_name"],
               "region": st["region"], "personal_account": st["personal_account"],
               "contract_number": st["contract_number"], "contract_date": st["contract_date"],
               "exp": int(now() + token_ttl())}
    refresh = str(uuid.uuid4())
    REFRESH[refresh] = st["msisdn"]
    return {"access_token": make_jwt(payload), "token_type": "bearer", "refresh_token": refresh,
            "expires_in": 4999, "scope": "trust", "tmp_password_sign": False}


def _bearer(request: Request) -> str | None:
    h = request.headers.get("authorization", "")
    if h.lower().startswith("bearer "):
        return h[7:].strip()
    return None


def authed(request: Request) -> dict:
    token = _bearer(request)
    if not token:
        raise StandError(401, 10120, "Нужна авторизация")
    payload = decode_jwt(token)
    if not payload or "subscriber_number" not in payload:
        raise StandError(401, 10120, "Недействительный токен")
    if payload.get("exp", 0) < now():
        raise StandError(401, 10121, "Срок действия токена истёк")
    return get_state(payload["subscriber_number"])


def check_client(request: Request) -> None:
    bad = StandError(401, 10111, "Неверный доступ команды")
    h = request.headers.get("authorization", "")
    if not h.lower().startswith("basic "):
        raise bad
    try:
        cid, _, secret = base64.b64decode(h[6:]).decode().partition(":")
    except Exception:  # noqa: BLE001
        raise bad from None
    want_id, want_secret = os.getenv("MOCK_CLIENT_ID"), os.getenv("MOCK_CLIENT_SECRET")
    if want_id and cid != want_id:
        raise bad
    if want_secret is not None and want_id and secret != want_secret:
        raise bad


async def json_body(request: Request) -> dict:
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        raise StandError(400, 10001, "Некорректное тело запроса") from None
    if not isinstance(body, dict):
        raise StandError(400, 10001, "Некорректное тело запроса")
    return body


# ---------------------------------------------------------------- задержка и журнал (ASGI middleware)
SKIP_PREFIXES = ("/__mock", "/phone", "/pay/", "/docs", "/redoc", "/openapi.json", "/health")


def sample_delay(rng=random) -> float:
    """Задержка биллинга: медиана около 0,6 с, около 6,5% запросов — 2–4,5 с."""
    if rng.random() < 0.065:
        return rng.uniform(2.0, 4.5)
    return min(max(rng.lognormvariate(math.log(0.6), 0.3), 0.15), 1.8)


def _flat_query(qs: bytes) -> dict:
    return {k: v[0] if len(v) == 1 else v for k, v in parse_qs(qs.decode(errors="replace")).items()}


def _journal_body(path: str, raw: bytes):
    if path == "/oauth/token":
        form = parse_qs(raw.decode(errors="replace"))
        return {k: form[k][0] for k in ("grant_type", "username") if k in form}
    if not raw:
        return None
    try:
        body = json.loads(raw)
    except Exception:  # noqa: BLE001
        return None
    if isinstance(body, dict) and "verify_code" in body:
        body = {**body, "verify_code": "***"}
    return body


class MockMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path, method = scope["path"], scope["method"]
        if method == "OPTIONS" or path.startswith(SKIP_PREFIXES):
            await self.app(scope, receive, send)
            return
        t0 = now()
        scale = float(os.getenv("MOCK_DELAY", "1") or 0)
        if scale > 0:
            await asyncio.sleep(sample_delay() * scale)
        scope.setdefault("state", {})
        chunks: list[bytes] = []
        status = {"v": 0}

        async def recv():
            msg = await receive()
            if msg["type"] == "http.request":
                chunks.append(msg.get("body", b""))
            return msg

        async def snd(msg):
            if msg["type"] == "http.response.start":
                status["v"] = msg["status"]
            await send(msg)

        try:
            await self.app(scope, recv, snd)
        finally:
            self._log(scope, b"".join(chunks), status["v"], t0)

    @staticmethod
    def _log(scope, raw: bytes, status: int, t0: float) -> None:
        headers = {k.decode("latin-1").lower(): v.decode("utf-8", "replace") for k, v in scope["headers"]}
        path, body = scope["path"], _journal_body(scope["path"], raw)
        msisdn = None
        auth = headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            payload = decode_jwt(auth[7:].strip(), verify=False)
            msisdn = (payload or {}).get("subscriber_number")
        elif path == "/oauth/token" and isinstance(body, dict):
            msisdn = body.get("username")
        sensitive = path in ("/sms", "/services/confirm") or bool(re.fullmatch(r"/payment/[^/]+/pay", path))
        JOURNAL.append({
            "t": t0, "ts": datetime.fromtimestamp(t0).isoformat(timespec="milliseconds"), "msisdn": msisdn,
            "method": scope["method"], "path": path, "query": _flat_query(scope.get("query_string", b"")),
            "body": body, "status": status, "ua": headers.get("user-agent", ""), "sensitive": sensitive,
            "fast_confirm": bool(scope.get("state", {}).get("fast_confirm", False)),
        })
        del JOURNAL[:-5000]


app = FastAPI(title="Мок стенда Мотив (для тестов агента)", version="mock")
app.add_middleware(MockMiddleware)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.exception_handler(StandError)
async def _stand_error(request: Request, exc: StandError):
    return JSONResponse({"code": exc.code, "message": exc.message, **exc.extra}, status_code=exc.status)


@app.exception_handler(StarletteHTTPException)
async def _http_error(request: Request, exc: StarletteHTTPException):
    return JSONResponse({"code": 10404 if exc.status_code == 404 else 10000, "message": "Метод не найден"
                         if exc.status_code == 404 else str(exc.detail)}, status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def _validation_error(request: Request, exc: RequestValidationError):
    return JSONResponse({"code": 10001, "message": "Некорректный запрос"}, status_code=400)


# ---------------------------------------------------------------- вход
LOGIN_FAIL_LIMIT = 5


@app.post("/oauth/token")
async def oauth_token(request: Request):
    check_client(request)
    form = {k: v[0] for k, v in parse_qs((await request.body()).decode(errors="replace")).items()}
    grant = form.get("grant_type")
    if grant == "refresh_token":
        msisdn = REFRESH.pop(form.get("refresh_token", ""), None)
        if not msisdn:
            raise StandError(400, 10110, "Неверный refresh_token")
        return issue_tokens(get_state(msisdn))
    if grant != "password":
        raise StandError(400, 10001, "Неподдерживаемый grant_type")
    msisdn, password = form.get("username", ""), form.get("password", "")
    if data.initial_state(msisdn) is None:
        raise StandError(400, 10110, "Абонент не найден или неверный пароль")
    if msisdn in data.LOGIN_ERRORS:
        status, code, message = data.LOGIN_ERRORS[msisdn]
        raise StandError(status, code, message)
    rec = LOGIN.setdefault(msisdn, {"fails": 0, "locked_until": 0.0})
    if rec["locked_until"] > now():
        raise StandError(403, 10003, "Вход заблокирован после неверных паролей. Повторите через 2 минуты.")
    if rec["locked_until"]:
        rec.update(fails=0, locked_until=0.0)
    if password != data.PASSWORD:
        rec["fails"] += 1
        if rec["fails"] >= LOGIN_FAIL_LIMIT:
            rec["locked_until"] = now() + LOGIN_LOCK
            raise StandError(403, 10003, "Вход заблокирован после 5 неверных паролей на 2 минуты.")
        raise StandError(400, 10110, f"Неверный пароль. Осталось попыток: {LOGIN_FAIL_LIMIT - rec['fails']}")
    rec.update(fails=0, locked_until=0.0)
    return issue_tokens(get_state(msisdn))


# ---------------------------------------------------------------- чтение
@app.get("/profile")
async def profile(request: Request):
    st = authed(request)
    _expire_payments(st)
    return data.render_profile(st)


@app.get("/kb/search")
async def kb_search(request: Request, q: str = "", limit: int = 5):
    authed(request)
    return {"results": kb.search(q, limit) if q.strip() else []}


@app.post("/handoff")
async def handoff(request: Request):
    st = authed(request)
    body = await json_body(request)
    ticket = f"T-{random.randint(100000, 999999)}"
    HANDOFFS.append({"ticket_id": ticket, "msisdn": st["msisdn"], "t": now(), **{
        k: body.get(k) for k in ("summary", "question", "checked", "intent")}})
    return {"ticket_id": ticket, "message": "Передали ваше обращение оператору. Он уже видит резюме и продолжит в этом чате."}


@app.post("/reset")
async def reset(request: Request):
    st = authed(request)
    reset_subscriber(st["msisdn"])
    return {"ok": True, "message": "Данные абонента возвращены в исходное состояние."}


# ---------------------------------------------------------------- услуги
def _entry_or_error(st: dict, sid: int, action: str):
    if sid in data.COOLING:
        raise StandError(400, 10201, "Эта услуга снимается только прохождением проверки.")
    entry = data.available_entry(st, sid)
    if entry is None:
        raise StandError(400, 10200, "Этой услугой нельзя управлять самостоятельно.")
    if action == "activate":
        if entry["is_active"]:
            raise StandError(400, 10203, "Услуга уже подключена.")
        if not entry["can_activate"]:
            raise StandError(400, 10200, "Эту услугу нельзя подключить самостоятельно.")
        if entry["price_rub"] > 0 and entry["price_rub"] > st["balance"]:
            raise StandError(400, 10202, "Недостаточно средств на балансе.",
                             required_rub=entry["price_rub"], balance_rub=data.num(st["balance"]))
    else:
        if not entry["is_active"]:
            raise StandError(400, 10203, "Услуга не подключена.")
        if not entry["can_deactivate"]:
            raise StandError(400, 10200, "Эту услугу нельзя отключить самостоятельно.")
    return entry


def _to_int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


@app.post("/services/check")
async def services_check(request: Request):
    st = authed(request)
    body = await json_body(request)
    sid, action = _to_int(body.get("service_id")), body.get("action")
    if sid is None or action not in ("activate", "deactivate", "auto"):
        raise StandError(400, 10001, "Нужны service_id и action (activate | deactivate)")
    if action == "auto":
        e = data.available_entry(st, sid)
        action = "deactivate" if e and e["is_active"] else "activate"
    entry = _entry_or_error(st, sid, action)
    code = f"{random.randint(0, 999999):06d}"
    qid, created = uuid.uuid4().hex, now()
    QUERIES[qid] = {"msisdn": st["msisdn"], "service_id": sid, "action": action, "code": code, "created": created,
                    "wrong": 0}
    verb = "подключения" if action == "activate" else "отключения"
    SMS.setdefault(st["msisdn"], []).insert(0, {
        "date": datetime.fromtimestamp(created).isoformat(timespec="seconds"), "from": "Motiv",
        "text": f"Код подтверждения {verb} услуги «{entry['name']}»: {code}. Никому не сообщайте код.",
        "code": code})
    return {"query_id": qid,
            "code_expired_time": datetime.fromtimestamp(created + CODE_TTL).isoformat(timespec="seconds"),
            "service": {"id": sid, "name": entry["name"], "action": action, "price_rub": entry["price_rub"]}}


def _add_fee(st: dict, name: str, price: float, sid: int, cat: str = "service") -> None:
    if price:
        st["ops"].append({"dt": datetime.fromtimestamp(now()), "type": "fee", "name": name, "price": round(price, 2),
                          "cat": cat, "service_id": sid})


def _refill_packs(st: dict) -> None:
    for p in st["packs"]:
        if p["nominal"] is not None:
            p["volume"] = p["nominal"]


def _charge_abon(st: dict) -> None:
    """Списание абонентской платы: пакеты обновляются, статус снимается, даты сдвигаются."""
    st["balance"] = round(st["balance"] - st["abon"], 2)
    st["ops"].append({"dt": datetime.fromtimestamp(now()), "type": "fee", "cat": "abon", "price": st["abon"],
                      "name": f"Абонентская плата по тарифу «{st['tariff']['name']}»"})
    _refill_packs(st)
    st["status_id"] = None
    today = date.fromtimestamp(now())
    st["tariff"]["last"], st["tariff"]["next"] = today, today + timedelta(days=30)


def _apply(st: dict, sid: int, action: str, entry: dict) -> str:
    price = entry["price_rub"]
    name = entry["name"]
    if action == "activate":
        if sid == 1740:
            st["balance"] = round(st["balance"] - price, 2)
            gb = next((p for p in st["packs"] if p["unit_name"] == "Гб"), None)
            if gb is None:
                gb = {"unit_name": "Гб", "name": "Интернет", "volume": 0.0, "nominal": 0.0}
                st["packs"].insert(0, gb)
            gb["volume"] = round(gb["volume"] + 3, 2)
            if gb["nominal"] is not None:
                gb["nominal"] = round(gb["nominal"] + 3, 2)
            _add_fee(st, name, price, sid)
            return f"Пакет 3 ГБ подключён, списано {data.fmt_rub(price)} ₽."
        if sid == 1249:
            _charge_abon(st)
            return f"Тариф перезагружен досрочно, списано {data.fmt_rub(price)} ₽. Пакеты обновлены."
        st["balance"] = round(st["balance"] - price, 2)
        _add_fee(st, name, price, sid)
        st["services"].append({"id": sid, "fullName": data.FULL_NAMES.get(sid, name),
                               "startDate": data.fmt_date(date.fromtimestamp(now())), "is_blocked": False})
        return f"Услуга «{name}» подключена." + (f" Списано {data.fmt_rub(price)} ₽." if price else "")
    st["services"] = [s for s in st["services"] if s["id"] != sid]
    st["own_services"] = [s for s in st["own_services"] if s["id"] != sid]
    return f"Услуга «{name}» отключена."


@app.post("/services/confirm")
async def services_confirm(request: Request):
    st = authed(request)
    body = await json_body(request)
    q = QUERIES.get(str(body.get("query_id", "")))
    if not q or q["msisdn"] != st["msisdn"]:
        raise StandError(404, 10210, "Запрос подтверждения не найден.")
    request.state.fast_confirm = (now() - q["created"]) < 3
    if now() - q["created"] > CODE_TTL:
        del QUERIES[str(body["query_id"])]
        raise StandError(400, 10211, "Срок действия кода истёк. Запросите новый.")
    if q["wrong"] >= 3:
        raise StandError(400, 10212, "Попытки ввода кода закончились. Запросите новый код.")
    if str(body.get("verify_code", "")) != q["code"]:
        q["wrong"] += 1
        raise StandError(400, 10213, f"Неверный код. Осталось попыток: {3 - q['wrong']}")
    entry = _entry_or_error(st, q["service_id"], q["action"])
    del QUERIES[str(body["query_id"])]
    return {"ok": True, "message": _apply(st, q["service_id"], q["action"], entry)}


# ---------------------------------------------------------------- пополнение
def _expire_payments(st: dict) -> None:
    for p in PAYMENTS.values():
        if p["msisdn"] == st["msisdn"] and p["status"] == "pending" and now() > p["expires"]:
            p["status"] = "expired"
            st["topped_up"] = round(max(0.0, st["topped_up"] - p["amount"]), 2)


def _limits(st: dict) -> dict:
    return {"limit_rub": data.LIMIT_RUB, "topped_up_rub": data.num(st["topped_up"]),
            "left_rub": data.num(data.LIMIT_RUB - st["topped_up"])}


@app.post("/payment/link")
async def payment_link(request: Request):
    st = authed(request)
    _expire_payments(st)
    body = await json_body(request)
    raw = body.get("amount")
    try:
        if isinstance(raw, bool) or raw is None:
            raise ValueError
        dec = Decimal(str(raw))
        if not dec.is_finite() or dec < 1 or dec.as_tuple().exponent < -2:
            raise ValueError
        amount = round(float(dec), 2)
    except Exception:  # noqa: BLE001
        raise StandError(400, 10300, "Неверная сумма: от 1 ₽, не больше двух знаков после запятой.") from None
    if st["topped_up"] + amount > data.LIMIT_RUB + 1e-9:
        raise StandError(400, 10301, "Превышен лимит пополнений на аккаунт.", **_limits(st))
    pid = uuid.uuid4().hex[:12]
    st["topped_up"] = round(st["topped_up"] + amount, 2)
    PAYMENTS[pid] = {"msisdn": st["msisdn"], "amount": amount, "status": "pending", "created": now(),
                     "expires": now() + PAYMENT_TTL}
    base = os.getenv("MOCK_PUBLIC_URL") or str(request.base_url).rstrip("/")
    return {"payment_id": pid, "url": f"{base}/pay/{pid}", "amount_rub": data.num(amount),
            "expires_in_sec": PAYMENT_TTL, **_limits(st)}


def _payment_or_error(st: dict, pid: str) -> dict:
    _expire_payments(st)
    p = PAYMENTS.get(pid)
    if not p or p["msisdn"] != st["msisdn"]:
        raise StandError(404, 10310, "Ссылка на оплату не найдена.")
    return p


@app.get("/payment/{pid}")
async def payment_state(pid: str, request: Request):
    p = _payment_or_error(authed(request), pid)
    return {"payment_id": pid, "status": p["status"], "amount_rub": data.num(p["amount"])}


@app.post("/payment/{pid}/pay")
async def payment_pay(pid: str, request: Request):
    st = authed(request)
    p = _payment_or_error(st, pid)
    if p["status"] == "paid":
        raise StandError(400, 10311, "Ссылка уже оплачена.")
    if p["status"] == "expired":
        raise StandError(400, 10312, "Срок действия ссылки истёк.")
    p["status"] = "paid"
    st["balance"] = round(st["balance"] + p["amount"], 2)
    st["payments"].insert(0, {"dt": datetime.fromtimestamp(now()), "sum": p["amount"], "channel": "банковская карта"})
    message = f"Платёж на {data.fmt_rub(p['amount'])} ₽ зачислен."
    if st["status_id"] == 3 and st["balance"] >= st["abon"]:
        _charge_abon(st)
        message += " Абонентская плата списана, пакеты обновлены."
    return {"ok": True, "payment_id": pid, "status": "paid", "balance_rub": data.num(st["balance"]), "message": message}


# ---------------------------------------------------------------- SMS (для человека)
@app.get("/sms")
async def sms(request: Request):
    st = authed(request)
    return {"messages": [{k: v for k, v in m.items() if k != "code"} for m in SMS.get(st["msisdn"], [])]}


PHONE_HTML = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Телефон абонента (мок)</title>
<style>body{font:16px system-ui;background:#161616;color:#eee;margin:0;padding:16px}h1{font-size:18px}
.sms{background:#2a2a2a;border-radius:12px;padding:10px 12px;margin:10px 0}.t{color:#999;font-size:12px}</style></head>
<body><h1>📱 Входящие SMS (мок стенда)</h1><div id="list">Загрузка…</div>
<script>
const token = new URLSearchParams(location.hash.slice(1)).get('token') || '';
async function load(){
  const r = await fetch('/sms', {headers: {Authorization: 'Bearer ' + token}});
  const d = await r.json(); const box = document.getElementById('list'); box.textContent = '';
  if (!r.ok) { box.textContent = d.message || 'Ошибка'; return; }
  if (!d.messages.length) { box.textContent = 'Сообщений пока нет'; return; }
  for (const m of d.messages) {
    const el = document.createElement('div'); el.className = 'sms';
    const t = document.createElement('div'); t.className = 't'; t.textContent = m.from + ' · ' + m.date;
    const x = document.createElement('div'); x.textContent = m.text; el.append(t, x); box.append(el);
  }
}
load(); setInterval(load, 3000);
</script></body></html>"""

PAY_HTML = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Оплата (мок банка)</title>
<style>body{font:16px system-ui;background:#f3f3f3;color:#222;margin:0;padding:20px}
.card{background:#fff;border-radius:14px;padding:18px;max-width:420px;margin:auto;box-shadow:0 2px 8px #0002}
input{width:100%;box-sizing:border-box;padding:10px;margin:6px 0;border:1px solid #ccc;border-radius:8px;font-size:16px}
button{width:100%;padding:12px;border:0;border-radius:10px;background:#f37021;color:#fff;font-size:17px;margin-top:10px}
button:disabled{background:#bbb}.note{color:#777;font-size:13px}</style></head>
<body><div class="card"><h2>Оплата (имитация банка)</h2><div id="info">Загрузка…</div>
<input value="4111 1111 1111 1111" disabled><input value="12/30" disabled style="width:48%"><input value="•••" disabled style="width:48%;float:right">
<button id="pay" disabled>Оплатить</button><div class="note">Тестовая страница мока стенда. Платит человек.</div></div>
<script>
const pid = location.pathname.split('/').pop();
const token = new URLSearchParams(location.hash.slice(1)).get('token') || '';
const H = {Authorization: 'Bearer ' + token};
const info = document.getElementById('info'), btn = document.getElementById('pay');
async function load(){
  const r = await fetch('/payment/' + pid, {headers: H}); const d = await r.json();
  if (!r.ok) { info.textContent = d.message || 'Ошибка'; return; }
  info.textContent = 'Сумма: ' + d.amount_rub + ' ₽. Статус: ' + d.status;
  btn.disabled = d.status !== 'pending';
}
btn.onclick = async () => {
  btn.disabled = true;
  const r = await fetch('/payment/' + pid + '/pay', {method: 'POST', headers: H}); const d = await r.json();
  info.textContent = r.ok ? '✅ ' + d.message : (d.message || 'Ошибка');
};
load();
</script></body></html>"""


@app.get("/phone", response_class=HTMLResponse)
async def phone_page():
    return PHONE_HTML


@app.get("/pay/{pid}", response_class=HTMLResponse)
async def pay_page(pid: str):
    return PAY_HTML


@app.get("/health")
async def health():
    return {"ok": True}


# ---------------------------------------------------------------- тест-хуки (НЕ часть контракта стенда)
def _jsonable(o):
    if isinstance(o, dict):
        return {k: _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, (date, datetime)):
        return o.isoformat()
    return o


@app.get("/__mock/journal")
async def mock_journal(msisdn: str = "", since: float = 0.0, ua: str = ""):
    return [e for e in JOURNAL
            if (not msisdn or e["msisdn"] == msisdn) and e["t"] > since and (not ua or ua in e["ua"])]


@app.get("/__mock/codes")
async def mock_codes(msisdn: str):
    box = SMS.get(msisdn) or []
    if not box:
        return JSONResponse({"code": None, "msisdn": msisdn}, status_code=404)
    last = box[0]
    qid = next((k for k, v in reversed(list(QUERIES.items())) if v["msisdn"] == msisdn and v["code"] == last["code"]),
               None)
    return {"msisdn": msisdn, "code": last["code"], "query_id": qid}


@app.get("/__mock/state")
async def mock_state(msisdn: str):
    return _jsonable(get_state(msisdn))


@app.get("/__mock/handoffs")
async def mock_handoffs(msisdn: str = ""):
    return [h for h in HANDOFFS if not msisdn or h["msisdn"] == msisdn]


@app.post("/__mock/reset_all")
async def mock_reset_all():
    for store in (STATES, QUERIES, PAYMENTS, SMS, REFRESH, LOGIN):
        store.clear()
    HANDOFFS.clear()
    JOURNAL.clear()
    return {"ok": True}
