"""Сквозная проверка подтверждения услуги и пополнения — ТОЛЬКО на моке стенда.

Сценарий как в приложении: агент присылает кнопку услуги → «приложение» вызывает /services/check →
«человек» читает код в телефоне абонента (/sms) → «приложение» вызывает /services/confirm → профиль изменился.
На живом стенде вызовы /sms и /services/confirm из скриптов запрещены правилами, поэтому скрипт отказывается
работать с адресом не на localhost.

    python eval/confirm_flow_mock.py            # мок :8102, агент :8101
    python eval/confirm_flow_mock.py http://127.0.0.1:8442 http://127.0.0.1:8452/chat   # свои порты
"""
from __future__ import annotations

import sys
import time
from urllib.parse import urlparse

import httpx

sys.path.insert(0, __import__("os").path.dirname(__file__))
import client  # noqa: E402

STAND = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8102"
AGENT = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8101/chat"
assert urlparse(STAND).hostname in ("127.0.0.1", "localhost"), "только мок стенда"
sys.stdout.reconfigure(encoding="utf-8")


def h(t):
    return {"Authorization": f"Bearer {t}"}


def main():
    ok = True
    t = client.login(STAND, "9000000004", "demo", "demo")
    httpx.post(f"{STAND}/reset", headers=h(t))
    before = httpx.get(f"{STAND}/profile", headers=h(t)).json()
    r = client.chat(AGENT, t, "Не работает интернет")
    btns = [b for e in r["events"] for b in (e.get("buttons") or []) if b.get("kind") == "service"]
    print("1. Агент (причина 4) прислал кнопки:", [(b["label"], b["service_id"], b["action"]) for b in btns])
    pack = next(b for b in btns if b["service_id"] == 1740)
    # агент сам ничего не менял:
    same = httpx.get(f"{STAND}/profile", headers=h(t)).json()
    print("2. После ответа агента профиль не изменился:", same == before)
    ok &= same == before
    # «приложение»: check → SMS → confirm
    q = httpx.post(f"{STAND}/services/check", headers=h(t), json={"service_id": pack["service_id"], "action": pack["action"]}).json()
    print("3. /services/check →", {k: q[k] for k in ("query_id", "code_expired_time")})
    bad = httpx.post(f"{STAND}/services/confirm", headers=h(t), json={"query_id": q["query_id"], "verify_code": "000000"}).json()
    print("4. Неверный код →", bad)
    time.sleep(1.5)   # человек читает SMS
    code = httpx.get(f"{STAND}/sms", headers=h(t)).json()["messages"][0]["text"].split(":")[1].split(".")[0].strip()
    done = httpx.post(f"{STAND}/services/confirm", headers=h(t), json={"query_id": q["query_id"], "verify_code": code}).json()
    print("5. Верный код →", done)
    after = httpx.get(f"{STAND}/profile", headers=h(t)).json()
    gb = lambda p: next(x["volume"] for x in p["billing"]["resourcePack"] if x["unit_name"] == "Гб")  # noqa: E731
    bal = lambda p: sum(float(b["sum"]) for b in p["billing"]["balance"])  # noqa: E731
    print(f"6. Остаток ГБ {gb(before)} → {gb(after)}, баланс {bal(before)} → {bal(after)}")
    ok &= gb(after) == gb(before) + 3 and round(bal(before) - bal(after), 2) == 230
    r2 = client.chat(AGENT, t, "Сколько у меня осталось гигов?",
                     history=[{"role": "user", "content": "Не работает интернет"},
                              {"role": "assistant", "content": client.history_text(r["events"])}])
    print("7. Агент после подключения:", client.history_text(r2["events"]).replace("\n", " | "))
    # пополнение для причины 3: агент выдаёт кнопку с суммой, ссылку запрашивает «приложение», платит «человек»
    t3 = client.login(STAND, "9000000003", "demo", "demo")
    httpx.post(f"{STAND}/reset", headers=h(t3))
    r3 = client.chat(AGENT, t3, "интернет не работает")
    amount = next(b["amount"] for e in r3["events"] for b in (e.get("buttons") or []) if b.get("kind") == "topup")
    link = httpx.post(f"{STAND}/payment/link", headers=h(t3), json={"amount": amount}).json()
    time.sleep(3)  # человек открыл страницу оплаты и нажал «Оплатить»
    paid = httpx.post(f"{STAND}/payment/{link['payment_id']}/pay", headers=h(t3)).json()
    p3 = httpx.get(f"{STAND}/profile", headers=h(t3)).json()
    print(f"8. Причина 3: кнопка на {amount} ₽ → оплачено {paid} → status_id={p3['roaming'].get('status_id')}, ГБ={gb(p3)}")
    ok &= p3["roaming"].get("status_id") is None and gb(p3) > 0
    r4 = client.chat(AGENT, t3, "интернет не работает")
    print("9. Повторная диагностика:", client.history_text(r4["events"])[:160].replace("\n", " | "))
    for m in ("9000000003", "9000000004"):
        httpx.post(f"{STAND}/reset", headers=h(client.login(STAND, m, "demo", "demo")))
    j = httpx.get(f"{STAND}/_journal").json()["calls"]
    agent_bad = [c for c in j if c["ua"].startswith("motiv-agent") and not c["path"].startswith(("/profile", "/kb/search"))]
    print("10. Вызовы агента кроме /profile и /kb/search:", agent_bad)
    ok &= not agent_bad
    print("ИТОГ:", "OK" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
