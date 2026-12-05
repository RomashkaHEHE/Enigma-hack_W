"""Живая проба политики «просьба или раздумье» и стиля: короткий набор реплик координатора через /chat.

Это не замер точности (фразы написаны тем же, кто менял код), а проверка, что модель заполняет act и код
выбирает маршрут как задумано. Точность — на независимом наборе минимальных пар.

    python eval/act_probe.py --env-file ../../.env --agent http://127.0.0.1:8801/chat
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from client import chat, history_text  # noqa: E402
from shared_bench import Stand, read_env  # noqa: E402

# (реплика, история, ожидаемый маршрут: chat | clarify | handoff)
OFFER = [{"role": "user", "content": "не пришёл платёж"},
         {"role": "assistant", "content": "Платежа нет в списке. Передать обращение оператору?"}]
DONE = [{"role": "user", "content": "какой баланс"}, {"role": "assistant", "content": "Ваш баланс\nБаланс: 133,54 ₽"}]
CASES = [
    ("Расскажите, сможете скоординировать по тарифам?", [], "chat"),     # c6b5a1f: тема тарифов — в чате (правила организаторов)
    ("сможете проконсультировать по тарифам?", [], "chat"),     # c6b5a1f: тема тарифов — в чате (правила организаторов)
    ("сможете рассказать подробнее про тарифы? а то я думаю сменить, если есть варианты лучше", [], "chat"),
    ("подумываю перейти на тариф подешевле, но не знаю, стоит ли", [], "chat"),
    ("Хочу сменить тариф", [], "chat"),     # смена тарифа — self (эталон отбора 8/8)
    ("переведите меня на тариф с безлимитом", [], "chat"),     # смена тарифа — self (эталон отбора 8/8)
    ("Как мне сменить тариф?", [], "chat"),     # смена тарифа — self (эталон отбора 8/8)
    ("думаю на время отпуска заблокировать номер, если это бесплатно", [], "chat"),
    ("потерял телефон, заблокируйте номер срочно", [], "handoff"),
    ("Верните деньги за подписку, я её не подключал", [], "handoff"),
    ("понятно, спасибо", DONE, "chat"),
    ("нет, не надо", OFFER, "chat"),
    ("да, передайте", OFFER, "handoff"),
    ("Здравствуйте", [], "clarify"),
]


def route_of(r):
    ev = r["events"]
    if any(e.get("type") == "handoff" for e in ev):
        return "handoff"
    m = r["meta"].get("route_hint") or r["meta"].get("route")
    return "clarify" if m == "clarify" else "chat"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env-file", required=True)
    ap.add_argument("--agent", required=True)
    ap.add_argument("--user", default="9000000001")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    tok = Stand(read_env(a.env_file)).token(a.user)
    ok = 0
    for text, hist, want in CASES:
        for attempt in range(3):
            try:
                r = chat(a.agent, tok, text, hist)
                break
            except Exception as e:  # noqa: BLE001 — стенд временами рвёт соединение
                if attempt == 2:
                    raise
        got = route_of(r)
        m = r["meta"]
        ok += got == want
        print(f"{'OK ' if got == want else 'BAD'} {want:>7} ← {got:<7} | {m.get('label')} act={m.get('act')}"
              f"({m.get('act_source')}) {m.get('handler')} | {text}")
        print("      " + history_text(r["events"]).replace("\n", " ⏎ ")[:300])
    print(f"\nитого {ok}/{len(CASES)}")


if __name__ == "__main__":
    main()
