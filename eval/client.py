"""Мини-клиент для оценки: вход тестовым абонентом на стенде и разбор SSE агента."""
from __future__ import annotations

import json
import time

import httpx


def login(stand_url: str, msisdn: str, client_id: str, client_secret: str, password: str = "motiv2026") -> str:
    for attempt in range(4):   # учебный стенд иногда рвёт TLS — повторяем вход
        try:
            r = httpx.post(f"{stand_url}/oauth/token", auth=(client_id, client_secret), timeout=20,
                           data={"grant_type": "password", "username": msisdn, "password": password})
            r.raise_for_status()
            return r.json()["access_token"]
        except httpx.TransportError:
            if attempt == 3:
                raise
            time.sleep(2 * (attempt + 1))
    raise RuntimeError("unreachable")


def get_json(url: str, token: str) -> dict:
    for attempt in range(4):
        try:
            return httpx.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=30).json()
        except httpx.TransportError:
            if attempt == 3:
                raise
            time.sleep(2 * (attempt + 1))
    raise RuntimeError("unreachable")


_http = httpx.Client(timeout=60)   # один клиент: без повторного TLS/соединения на каждый запрос


def chat(agent_url: str, token: str, message: str, history: list | None = None, timeout: float = 60) -> dict:
    """→ {events, first_ms, total_ms, meta}. first_ms — время до первого события (status или ответа)."""
    t0 = time.perf_counter()
    first = None
    events = []
    with _http.stream("POST", agent_url, json={"message": message, "history": history or []}, timeout=timeout,
                      headers={"Authorization": f"Bearer {token}", "Accept": "text/event-stream",
                               "X-Debug-Events": "1"}) as r:
        r.raise_for_status()
        buf = ""
        for chunk in r.iter_text():
            buf += chunk
            while "\n\n" in buf:
                block, buf = buf.split("\n\n", 1)
                data = "\n".join(l[5:].strip() for l in block.split("\n") if l.startswith("data:"))
                if not data:
                    continue
                if first is None:
                    first = (time.perf_counter() - t0) * 1000
                try:
                    events.append(json.loads(data))
                except json.JSONDecodeError:
                    events.append({"type": "_bad", "raw": data})
    meta = next((e for e in events if e.get("type") == "meta"), {})
    return {"events": [e for e in events if e.get("type") != "meta"], "first_ms": first,
            "total_ms": (time.perf_counter() - t0) * 1000, "meta": meta}


def history_text(events: list[dict]) -> str:
    """Как приложение превращает ответ агента в текст истории (asHistoryText)."""
    parts = []
    for e in events:
        if e.get("type") == "message":
            parts.append(e.get("text", ""))
        elif e.get("type") == "card":
            parts.append("\n".join([e.get("title", "")] + [f"{r['label']}: {r['value']}" for r in e.get("rows", [])]))
    return "\n".join(p for p in parts if p)
