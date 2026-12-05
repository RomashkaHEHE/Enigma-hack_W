"""Проверка диагностики «Не работает интернет» по 8 причинам: причина, сумма пополнения, кнопки, шаги `status`.

    python eval/run_diag.py --live                      # живой стенд: абоненты 9000000001–011 (только чтение профилей)
    python eval/run_diag.py --subscribers 1-11,101-112  # мок стенда: ещё и «скрытые» варианты 9000000101–112

Эталонная причина считается здесь же, независимо от агента, прямо из сырого профиля стенда по регламенту:
1 белые списки → 2 охлаждение (2207/2208) → 3 0 ГБ и roaming.status_id=3 → 4 0 ГБ → 5 баланс < 0 → 6 нет 1244 → 7 есть 2027 → 8 всё в порядке.
Сумма: причина 3 — абонплата − баланс + 0,01; причина 5 — −баланс + 10 (не меньше 1 ₽, минимума платежа на стенде).
Каждый абонент спрашивается несколькими формулировками, в том числе «грязными». Модель в проверке участвует
(как в бою): формулировку текста проверяют по числам, причину и кнопки — по эталону.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from decimal import Decimal
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import live_stand, percentile  # noqa: E402
from run_eval import Client, derive, number_stats, texts_of  # noqa: E402

CODES = {1: "white_lists", 2: "cooldown", 3: "fee_not_charged", 4: "package_exhausted", 5: "negative_balance",
         6: "no_mobile_internet", 7: "available_internet", 8: "all_ok"}
QUESTIONS = ["Не работает интернет", "инет не пашет(((", "Здравствуйте! Это Мария, у меня пропал интернет на телефоне, помогите",
             "НЕТ ИНТЕРНЕТА!!! второй день"]


def reference(raw: dict) -> tuple[int, Decimal | None, dict]:
    """(причина, ожидаемая сумма пополнения, ожидаемые кнопки услуг {service_id: action})."""
    bal = sum(Decimal(str(b["sum"])) for b in raw["billing"]["balance"])
    abon = Decimal(str(raw["roaming"]["tariff"]["constructor"]["abon"]))
    svc = raw["billing"]["services"]
    ids = {s["id"] for s in svc.get("service", [])} | {s["id"] for s in svc.get("ownTariffService", [])}
    gb = next((Decimal(str(p["volume"])) for p in raw["billing"].get("resourcePack", []) if str(p.get("unit_name", "")).lower().startswith("г")), None)
    st = (raw.get("roaming") or {}).get("status_id")
    if raw.get("regional_restriction") is True:
        return 1, None, {}
    if ids & {2207, 2208}:
        return 2, None, {}
    if gb == 0 and st == 3:
        return 3, max(abon - bal + Decimal("0.01"), Decimal(1)), {}
    if gb == 0:
        return 4, None, {1249: "activate", 1740: "activate"}
    if bal < 0:
        return 5, max(-bal + 10, Decimal(1)), {}
    if 1244 not in ids:
        return 6, None, {1244: "activate"}
    if 2027 in ids:
        return 7, None, {2027: "deactivate"}
    return 8, None, {}


def parse_range(s: str) -> list[str]:
    out = []
    for part in s.split(","):
        a, _, b = part.partition("-")
        out += [f"9000000{n:03d}" for n in range(int(a), int(b or a) + 1)]
    return out


def fmt_amount(v: Decimal) -> str:
    s = f"{v:.2f}".replace(".", ",")
    return s[:-3] if s.endswith(",00") else s


def check(cl: Client, sub: str, question: str) -> dict:
    raw = cl.profile(sub)
    reason, topup, want_btns = reference(raw)
    events, total = cl.ask(sub, question, [])
    d = derive(events)
    evs = [e for _, e in events if e.get("type") != "meta"]
    meta = d["meta"]
    buttons = [b for e in evs for b in (e.get("buttons") or [])]
    text = " ".join(e.get("text", "") for e in evs if e.get("type") == "message")
    avail = {a["id"]: a for a in raw.get("available_services", [])}
    problems = []
    if meta.get("reason_code") != CODES[reason]:
        problems.append(f"причина {meta.get('reason_code')} вместо {CODES[reason]}")
    topups = [b for b in buttons if b.get("kind") == "topup"]
    if topup is not None:
        if not topups or Decimal(str(topups[0].get("amount"))) != topup:
            problems.append(f"сумма в кнопке {[b.get('amount') for b in topups]} вместо {topup}")
        if fmt_amount(topup) not in text:
            problems.append(f"в тексте нет суммы {fmt_amount(topup)}")
    elif topups:
        problems.append("кнопка пополнения там, где пополнение не требуется")
    got = {b["service_id"]: b["action"] for b in buttons if b.get("kind") == "service"}
    if reason == 4:
        if not got or not set(got) <= set(want_btns) or any(a != "activate" for a in got.values()):
            problems.append(f"кнопки услуг {got} вместо подмножества {want_btns}")
    elif got != want_btns:
        problems.append(f"кнопки услуг {got} вместо {want_btns}")
    for sid, action in got.items():       # кнопка допустима, только если стенд разрешает это действие
        a = avail.get(sid)
        if not a or not (a["can_activate"] if action == "activate" else a["can_deactivate"]):
            problems.append(f"кнопка {action} {sid} не разрешена профилем")
    if d["handoff_event"]:
        problems.append("оператор вызван сам, хотя диагностика не исчерпана")
    if reason == 8 and not any(b.get("kind") == "handoff" and b.get("summary") for b in buttons):
        problems.append("нет кнопки оператора с резюме")
    if reason in (1, 2) and not any(b.get("kind") == "link" for b in buttons):
        problems.append("нет кнопки-ссылки")
    n_status = sum(1 for e in evs if e.get("type") == "status")
    if n_status < min(reason, 3) + 1:
        problems.append(f"мало шагов status: {n_status}")
    ok_n, tot_n, bad_n = number_stats(evs, raw, meta.get("kb_numbers"), question)
    if bad_n:
        problems.append(f"числа не из стенда: {bad_n}")
    return {"subscriber": sub, "question": question, "reason": reason, "got": meta.get("reason_code"), "topup": str(topup) if topup is not None else None,
            "problems": problems, "t_first": d["t_first"], "t_answer": d["t_answer"], "t_total": total, "statuses": n_status,
            "cost": (meta.get("usage") or {}).get("cost_rub"), "phrase": [p.get("source") for p in (meta.get("phrase") or [])]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", default="http://127.0.0.1:8201/chat")
    ap.add_argument("--stand", default="http://127.0.0.1:8291")
    ap.add_argument("--live", action="store_true", help="живой стенд из .env (только чтение профилей)")
    ap.add_argument("--subscribers", default="1-11")
    ap.add_argument("--questions", type=int, default=len(QUESTIONS), help="сколько формулировок вопроса использовать")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    if a.live:
        a.stand = live_stand()
    cl = Client(a.agent, a.stand)
    rows = []
    for sub in parse_range(a.subscribers):
        for q in QUESTIONS[: a.questions]:
            try:
                rows.append(check(cl, sub, q))
            except Exception as e:  # noqa: BLE001
                rows.append({"subscriber": sub, "question": q, "reason": None, "got": None, "problems": [f"{type(e).__name__}: {e}"]})
    print(f"{'абонент':<12}{'эталон':<20}{'агент':<20}{'сумма':>8}  итог   вопрос")
    for r in rows:
        print(f"{r['subscriber']:<12}{CODES.get(r['reason'], '?'):<20}{str(r['got']):<20}{str(r.get('topup') or ''):>8}  "
              f"{'OK ' if not r['problems'] else 'FAIL'}   {r['question'][:34]}" + ("" if not r["problems"] else "  <- " + "; ".join(r["problems"])))
    bad = [r for r in rows if r["problems"]]
    first = [r["t_first"] for r in rows if r.get("t_first") is not None]
    ans = [r["t_answer"] for r in rows if r.get("t_answer") is not None]
    summary = {"n": len(rows), "passed": len(rows) - len(bad), "failed": len(bad),
               "reason_accuracy": round(sum(1 for r in rows if r["reason"] and r["got"] == CODES[r["reason"]]) / max(len(rows), 1), 4),
               "first_event_p50": percentile(first, 50), "first_answer_p50": percentile(ans, 50), "first_answer_p95": percentile(ans, 95),
               "cost_rub_mean": round(sum(r.get("cost") or 0 for r in rows) / max(len(rows), 1), 5)}
    print(json.dumps(summary, ensure_ascii=False))
    if a.out:
        Path(a.out).write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
