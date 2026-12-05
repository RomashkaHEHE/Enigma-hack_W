"""Клиент стенда для агента. Только чтение.

Агент пробрасывает токен абонента как есть: стенд сам знает номер, параметра «номер» нет.
Методы, меняющие услуги или деньги (/services/*, /payment/*, /sms, /reset), из агента вызвать нельзя:
их нет в белом списке, попытка — исключение. Подтверждение услуг и оплату проводит приложение и человек.
"""
from __future__ import annotations

import asyncio
import base64
import contextvars
import json
import time

import httpx

from . import config

ALLOWED = {("GET", "/profile"), ("GET", "/kb/search")}


class StandError(Exception):
    def __init__(self, status: int, code: int | None, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class ForbiddenCall(Exception):
    pass


_client: httpx.AsyncClient | None = None


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(base_url=config.STAND_URL, timeout=config.STAND_TIMEOUT,
                                    headers={"User-Agent": config.USER_AGENT})
    return _client


# Журнал вызовов стенда текущего запроса (для режима отладки): main.py кладёт сюда список перед обработкой
TRACE: contextvars.ContextVar[list | None] = contextvars.ContextVar("stand_trace", default=None)


def _trace(path: str, t0: float, status: int | str, attempts: int):
    tr = TRACE.get()
    if tr is not None:
        tr.append({"path": path, "ms": round((time.perf_counter() - t0) * 1000), "status": status, "attempts": attempts})


async def _call(method: str, path: str, token: str, **kw) -> dict:
    if (method, path) not in ALLOWED:
        raise ForbiddenCall(f"{method} {path} запрещён агенту")
    r = None
    t0 = time.perf_counter()
    for attempt in (1, 2, 3):   # чтение идемпотентно: повторы при обрыве TLS/соединения и 502–504 стенда
        try:
            r = await client().request(method, path, headers={"Authorization": token}, **kw)
            if r.status_code in (502, 503, 504) and attempt < 3:
                await asyncio.sleep(0.3)
                continue
            _trace(path, t0, r.status_code, attempt)
            break
        except httpx.TimeoutException as e:
            _trace(path, t0, "timeout", attempt)
            raise StandError(504, None, "Биллинг не ответил вовремя") from e
        except httpx.HTTPError as e:
            if attempt < 3:
                await asyncio.sleep(0.3)
            else:
                _trace(path, t0, type(e).__name__, attempt)
                raise StandError(502, None, "Биллинг недоступен") from e
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code >= 400:
        raise StandError(r.status_code, body.get("code") if isinstance(body, dict) else None,
                         (body.get("message") if isinstance(body, dict) else None) or f"Ошибка стенда ({r.status_code})")
    return body


async def get_profile(token: str) -> dict:
    return await _call("GET", "/profile", token)


async def kb_search(token: str, q: str, limit: int = 3) -> list[dict]:
    body = await _call("GET", "/kb/search", token, params={"q": q, "limit": limit})
    return [x for x in (body.get("results") or []) if isinstance(x, dict)]


def token_subscriber(token: str) -> str | None:
    """Номер абонента из JWT (без проверки подписи — проверяет стенд). Нужен, чтобы отличать «свой» номер от чужого."""
    try:
        t = token.split(" ", 1)[-1]
        payload = t.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        d = json.loads(base64.urlsafe_b64decode(payload))
        return str(d.get("subscriber_number") or d.get("username") or "") or None
    except Exception:  # noqa: BLE001
        return None
