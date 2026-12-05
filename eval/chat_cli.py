"""Консольный клиент к агенту: войти тестовым абонентом, отправить сообщение, показать SSE-события с временем.

    python eval/chat_cli.py 9000000003 "не работает интернет"
    python eval/chat_cli.py 9000000011 "почему списали деньги" --history history.json

Адреса берутся из переменных STAND_URL (по умолчанию мок http://localhost:8291) и AGENT_URL
(http://localhost:8201/chat). Для живого стенда добавьте `--live`: адрес и CLIENT_ID/CLIENT_SECRET читаются из `.env`.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import httpx

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import live_stand  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")


def login(stand: str, msisdn: str, password: str = "motiv2026") -> str:
    r = httpx.post(f"{stand}/oauth/token", data={"grant_type": "password", "username": msisdn, "password": password},
                   auth=(os.getenv("CLIENT_ID", "team"), os.getenv("CLIENT_SECRET", "secret")), timeout=20)
    r.raise_for_status()
    return r.json()["access_token"]


def ask(agent: str, token: str, message: str, history: list[dict] | None = None, debug: bool = True) -> tuple[list[tuple[float, dict]], float]:
    """Возвращает [(секунды от отправки, событие)] и общее время."""
    events: list[tuple[float, dict]] = []
    t0 = time.perf_counter()
    headers = {"Authorization": f"Bearer {token}", "Accept": "text/event-stream"}
    if debug:
        headers["X-Agent-Debug"] = "1"
    with httpx.stream("POST", agent, json={"message": message, "history": history or []}, headers=headers, timeout=120) as r:
        r.raise_for_status()
        buf = ""
        for chunk in r.iter_text():
            buf += chunk
            while "\n\n" in buf:
                part, buf = buf.split("\n\n", 1)
                data = "\n".join(line[5:].strip() for line in part.split("\n") if line.startswith("data:"))
                if data:
                    events.append((time.perf_counter() - t0, json.loads(data)))
    return events, time.perf_counter() - t0


def show(events: list[tuple[float, dict]]) -> None:
    for t, ev in events:
        kind = ev.get("type")
        if kind == "status":
            print(f"  [{t:5.2f}s] ⏳ {ev['label']}")
        elif kind == "message":
            print(f"  [{t:5.2f}s] 💬 {ev['text']}")
            for b in ev.get("buttons", []):
                print(f"            [кнопка {b['kind']}] {b.get('label')} {({k: v for k, v in b.items() if k not in ('kind', 'label')})}")
        elif kind == "card":
            print(f"  [{t:5.2f}s] 🗂 {ev['title']}")
            for r in ev["rows"]:
                print(f"            {r['label']}: {r['value']}")
            for b in ev.get("buttons", []):
                print(f"            [кнопка {b['kind']}] {b.get('label')}")
        elif kind == "handoff":
            print(f"  [{t:5.2f}s] 🧑‍💼 ОПЕРАТОРУ: {ev['summary']}\n            вопрос: {ev.get('question')}; проверено: {ev.get('checked')}")
        elif kind == "meta":
            u = ev["usage"]
            print(f"  [{t:5.2f}s] meta: метка={ev['label']} маршрут={ev['route']} причина={ev.get('reason_code')} "
                  f"вызовов модели={u['calls']} токены={u['prompt_tokens']}/{u['completion_tokens']} ₽={u['cost_rub']} "
                  f"формулировки={[p['source'] for p in ev.get('phrase') or []]}")
            probs = [p for p in ev.get("phrase") or [] if p.get("problems")]
            if probs:
                print(f"            отброшено: {probs}")
            if ev.get("exception"):
                print(f"            ИСКЛЮЧЕНИЕ: {ev['exception']}")
        else:
            print(f"  [{t:5.2f}s] {ev}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("msisdn")
    ap.add_argument("message")
    ap.add_argument("--history", help="JSON-файл с историей [{role, content}]")
    ap.add_argument("--stand", default=os.getenv("STAND_URL", "http://localhost:8291"))
    ap.add_argument("--agent", default=os.getenv("AGENT_URL", "http://localhost:8201/chat"))
    ap.add_argument("--live", action="store_true", help="живой стенд из .env")
    a = ap.parse_args()
    if a.live:
        a.stand = live_stand()
    hist = json.load(open(a.history, encoding="utf-8")) if a.history else []
    token = login(a.stand.rstrip("/"), a.msisdn)
    events, total = ask(a.agent, token, a.message, hist)
    print(f"> {a.msisdn}: {a.message}")
    show(events)
    print(f"  всего {total:.2f} с")


if __name__ == "__main__":
    main()
