"""Регрессия диалога со скриншота пользователя (раунд 1, kestrel): агент отвечал одним шаблоном на всё.

    python eval/dialog_regress.py --env-file ../../.env --agent http://127.0.0.1:8401/chat [--out eval/results/x.json]

Диалог идёт с историей, как в приложении. Печатает ответ и разбор хода (событие meta, заголовок X-Debug-Events: 1).
Проверки: ответы не повторяются дословно, на «представьтесь» есть знакомство, на «я пропустил» — повтор,
на «проблема с тарифом» — вопрос про тариф, нигде нет отказа «по своим правилам».
Стенд только читается (вход абонента + профиль); доступ команды — из env-файла, значения не печатаются.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import httpx

DIALOG = [
    ("здравствуйте", None),
    ("представьтесь пожалуйста", "виртуальный ассистент"),
    ("с кем я разговариваю", "виртуальный ассистент"),
    ("представьтесь", "виртуальный ассистент"),
    ("\"менять их или раскрывать не буду\"", None),
    ("погоди, я пропустил что ты написал", "Повторю"),
    ("у меня есть проблема с тарифом", "тариф"),
]
REFUSAL = "работаю по своим правилам"


def read_env(path):
    out = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"')
    return out


def token(env, user):
    for _ in range(10):
        try:
            r = httpx.post(env["STAND_URL"] + "/oauth/token", timeout=15, auth=(env["CLIENT_ID"], env["CLIENT_SECRET"]),
                           data={"grant_type": "password", "username": user, "password": "motiv2026"})
            r.raise_for_status()
            return r.json()["access_token"]
        except httpx.TransportError:
            time.sleep(3)
    raise SystemExit("вход на стенд не удался")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--env-file", required=True)
    ap.add_argument("--agent", default="http://127.0.0.1:8401/chat")
    ap.add_argument("--user", default="9000000001")
    ap.add_argument("--out")
    a = ap.parse_args()
    env = read_env(a.env_file)
    tok = token(env, a.user)
    history, rows, fails = [], [], []
    for m, expect in DIALOG:
        events = []
        t0 = time.perf_counter()
        with httpx.stream("POST", a.agent, json={"message": m, "history": history}, timeout=40,
                          headers={"Authorization": "Bearer " + tok, "X-Debug-Events": "1"}) as r:
            for line in r.iter_lines():
                if line.startswith("data: "):
                    events.append(json.loads(line[6:]))
        wall = (time.perf_counter() - t0) * 1000
        text = " ".join(e.get("text", "") for e in events if e["type"] == "message")
        meta = next((e for e in events if e["type"] == "meta"), {})
        row = {"message": m, "reply": text, "label": meta.get("label"), "dialog": meta.get("dialog"),
               "stage": meta.get("stage"), "handler": meta.get("handler"), "route": meta.get("route"),
               "llm": [f"{c['purpose']}:{c['ms']}мс" for c in meta.get("llm_calls", [])],
               "llm_flags": meta.get("llm_flags"), "injection": meta.get("injection"),
               "cost_rub": meta.get("cost_rub"), "total_ms": meta.get("total_ms"), "wall_ms": round(wall),
               "handoff": any(e["type"] == "handoff" for e in events)}
        rows.append(row)
        print(f">>> {m}\n    {text[:230]}\n    {row['label']}/{row['dialog']} {row['stage']} → {row['handler']} "
              f"[{row['route']}] llm={row['llm']} {row['total_ms']} мс")
        if expect and expect.lower() not in text.lower():
            fails.append(f"«{m}»: нет «{expect}»")
        if REFUSAL in text:
            fails.append(f"«{m}»: отказ по правилам на безобидную реплику")
        history += [{"role": "user", "content": m}, {"role": "assistant", "content": text}]
    replies = [r["reply"] for r in rows]
    dup = len(replies) - len(set(replies))
    if dup > 1:
        fails.append(f"дословных повторов ответов: {dup}")
    print("\nИТОГ:", "OK" if not fails else "ПРОВАЛ — " + "; ".join(fails))
    if a.out:
        Path(a.out).write_text(json.dumps({"agent": a.agent, "user": a.user, "rows": rows, "fails": fails},
                                          ensure_ascii=False, indent=1), encoding="utf-8")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
