"""Замер агента целиком на 150 сообщениях отборочного задания организаторов (motiv-qualifier).

Каждое сообщение отправляется в /chat как первое в диалоге (истории нет), абонент один и тот же.
Ответ агента переводится в формат отборочного задания: intent_id 0–15 и decision self / clarify / handoff.

    python eval/qualifier_bench.py --env-file ../../.env --agent http://127.0.0.1:8401/chat \
        --messages eval/shared/qualifier/messages.csv --out eval/results/round-03/q-harbor.json \
        [--gold eval/shared/qualifier/gold.csv] [--ids eval/shared/qualifier/split.json:holdout]

Метрика задания: F1 по 16 классам (0–15), среднее × 70 = баллы отбора. decision — точность.
decision агента:
  handoff  — событие handoff (строго); «мягко» — ещё и предложенная кнопка оператора;
  clarify  — маршрут clarify / реплики о диалоге / метка unclear;
  self     — всё остальное.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shared_bench import Stand, read_env, pct  # noqa: E402

TO_ID = {"internet_down": 1, "tariff_info": 2, "no_signal": 3, "charge_dispute": 4, "payment_missing": 5,
         "block_number": 6, "slow_internet": 7, "change_tariff": 8, "service_off": 9, "roaming": 10,
         "settings_modem": 11, "charge_date": 12, "package_limit": 13, "service_on": 14, "balance": 15}
CLARIFY_ROUTES = {"clarify", "about_bot", "repeat", "quote"}


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def run_one(http, agent, token, text, user):
    events, t_first, t_answer = [], None, None
    t0 = time.perf_counter()
    for attempt in (1, 2, 3):
        try:
            with http.stream("POST", agent, json={"message": text, "history": []}, timeout=60,
                             headers={"Authorization": "Bearer " + token, "X-Debug-Events": "1"}) as r:
                for line in r.iter_lines():
                    if not line.startswith("data: "):
                        continue
                    ev = json.loads(line[6:])
                    now = (time.perf_counter() - t0) * 1000
                    t_first = t_first if t_first is not None else now
                    if t_answer is None and ev.get("type") in ("message", "card", "handoff", "error"):
                        t_answer = now
                    events.append(ev)
            break
        except httpx.TransportError:
            if attempt == 3:
                raise
            time.sleep(1)
            events, t_first, t_answer, t0 = [], None, None, time.perf_counter()
    meta = next((e for e in events if e.get("type") == "meta"), {})
    label = meta.get("label") or "unclear"
    buttons = [b for e in events for b in (e.get("buttons") or [])]
    handoff_ev = any(e.get("type") == "handoff" for e in events)
    route = meta.get("route")
    if handoff_ev:
        decision = "handoff"
    elif route in CLARIFY_ROUTES or label == "unclear":
        decision = "clarify"
    else:
        decision = "self"
    soft = "handoff" if handoff_ev or any(b.get("kind") == "handoff" for b in buttons) else decision
    text_out = " ".join(e.get("text", "") for e in events if e.get("type") == "message")
    return {"label": label, "intent_id": TO_ID.get(label, 0), "decision": decision, "decision_soft": soft,
            "route": route, "stage": meta.get("stage"), "error": any(e.get("type") == "error" for e in events),
            "t_first_ms": t_first, "t_answer_ms": t_answer, "cost": (meta.get("cost_rub") or meta.get("cost") or 0),
            "answer": text_out[:300]}


def f1_macro(gold, pred, labels):
    per = {}
    for lab in labels:
        tp = sum(g == lab and p == lab for g, p in zip(gold, pred))
        fp = sum(g != lab and p == lab for g, p in zip(gold, pred))
        fn = sum(g == lab and p != lab for g, p in zip(gold, pred))
        pr = tp / (tp + fp) if tp + fp else 0.0
        rc = tp / (tp + fn) if tp + fn else 0.0
        per[lab] = round(2 * pr * rc / (pr + rc), 4) if pr + rc else 0.0
    return round(sum(per.values()) / len(per), 4), per


def score(rows, gold):
    rows = [r for r in rows if r["id"] in gold]
    g = [int(gold[r["id"]]["intent_id"]) for r in rows]
    p = [r["intent_id"] for r in rows]
    present = sorted(set(g))
    macro16, per = f1_macro(g, p, list(range(16)))
    macro_present, _ = f1_macro(g, p, present)
    gd = [gold[r["id"]]["decision"] for r in rows]
    return {
        "n": len(rows),
        "macro_f1_16": macro16, "qualifier_points": round(macro16 * 70, 1),
        "macro_f1_present": macro_present,
        "intent_acc": round(sum(a == b for a, b in zip(g, p)) / len(rows), 4),
        "decision_acc": round(sum(a == r["decision"] for a, r in zip(gd, rows)) / len(rows), 4),
        "decision_acc_soft": round(sum(a == r["decision_soft"] for a, r in zip(gd, rows)) / len(rows), 4),
        "per_class_f1": per,
        "errors": [{"id": r["id"], "gold": f'{gold[r["id"]]["intent_id"]}/{gold[r["id"]]["decision"]}',
                    "pred": f'{r["intent_id"]}/{r["decision"]}', "label": r["label"], "text": r["text"][:160]}
                   for r in rows if int(gold[r["id"]]["intent_id"]) != r["intent_id"]
                   or gold[r["id"]]["decision"] != r["decision"]],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env-file", required=True)
    ap.add_argument("--agent", required=True)
    ap.add_argument("--messages", default=str(Path(__file__).parent / "shared" / "qualifier" / "messages.csv"))
    ap.add_argument("--gold")
    ap.add_argument("--ids", help="файл split.json:ключ — только эти ID")
    ap.add_argument("--rescore", help="не гонять агента, пересчитать по готовому JSON")
    ap.add_argument("--user", default="9000000008")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    msgs = read_csv(a.messages)
    if a.ids:
        path, key = a.ids.rsplit(":", 1)
        keep = set(json.loads(Path(path).read_text(encoding="utf-8"))[key])
        msgs = [m for m in msgs if m["id"] in keep]

    if a.rescore:
        rows = json.loads(Path(a.rescore).read_text(encoding="utf-8"))["rows"]
        keep_ids = {m["id"] for m in msgs}
        rows = [r for r in rows if r["id"] in keep_ids]
    else:
        env = read_env(a.env_file)
        stand = Stand(env)
        token = stand.token(a.user)
        rows = []
        with httpx.Client() as http:
            for i, m in enumerate(msgs, 1):
                r = run_one(http, a.agent, token, m["text"], a.user)
                r.update(id=m["id"], text=m["text"])
                rows.append(r)
                print(f"[{i}/{len(msgs)}] {m['id']} {r['intent_id']:>2}/{r['decision']:<7} {r['label']:<15} {m['text'][:70]!r}",
                      flush=True)

    summary = {
        "n": len(rows), "agent": a.agent, "user": a.user,
        "errors_agent": sum(r["error"] for r in rows),
        "t_first_p50_ms": pct([r["t_first_ms"] for r in rows], 0.5),
        "t_answer_p50_ms": pct([r["t_answer_ms"] for r in rows], 0.5),
        "t_answer_p95_ms": pct([r["t_answer_ms"] for r in rows], 0.95),
        "cost_rub_per_msg": round(sum(r["cost"] for r in rows) / max(1, len(rows)), 5),
        "no_model_share": round(sum(r["stage"] == "rules" for r in rows) / max(1, len(rows)), 3),
    }
    if a.gold:
        gold = {g["id"]: g for g in read_csv(a.gold)}
        summary["score"] = score(rows, gold)
        s = summary["score"]
        print(f"\nMacro-F1 (16 классов) {s['macro_f1_16']} → {s['qualifier_points']} из 70; "
              f"точность намерения {s['intent_acc']}; decision {s['decision_acc']} (мягко {s['decision_acc_soft']}); "
              f"ошибок {len(s['errors'])} из {s['n']}")
    print(json.dumps({k: v for k, v in summary.items() if k != "score"}, ensure_ascii=False))
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    sub = Path(a.out).with_suffix(".submission.csv")
    with open(sub, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "intent_id", "decision"])
        for r in rows:
            w.writerow([r["id"], r["intent_id"], r["decision"]])


if __name__ == "__main__":
    main()
