"""Exercise the HTTP/SSE chat with synthetic or test-stand subscribers. Read-only."""
import argparse
import asyncio
from collections import Counter
import json
import os
from pathlib import Path
import re
from decimal import Decimal
from statistics import median
import time

import httpx

from agent.config import load_env
from scripts.compare_models import f1, percentile

NUMBERS = re.compile(r"\d{4}-\d{2}-\d{2}|\d{2}\.\d{2}\.\d{2,4}|[−+-]?\d+(?:[ \xa0]\d{3})*(?:[.,]\d+)?")


def tokens(value):
    for x in NUMBERS.findall(str(value)):
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}|\d{2}\.\d{2}\.\d{2,4}", x):
            yield x
        else:
            yield Decimal(x.replace(" ", "").replace("\xa0", "").replace(",", ".").replace("−", "-")).normalize()


def allowed_numbers(p):
    """Independent source oracle; account numbers, ids and unrelated metadata are excluded."""
    b, r = p["billing"], p.get("roaming", {})
    tariff = b.get("tariff", {}).get("tariffPlan", {})
    vals = [tariff.get(k) for k in ("name", "nextChargeDate")]
    vals.append(r.get("charge_date"))
    balances = b.get("balance") or []
    balance = sum(Decimal(str(x["sum"])) for x in balances) if balances else None
    fee = r.get("tariff", {}).get("constructor", {}).get("abon")
    vals += [balance, fee]
    resources = b.get("resourcePack", [])
    for s in {x["unit_name"] for x in resources}:
        vals.append(sum(Decimal(str(x["volume"])) for x in resources if x["unit_name"] == s))
    vals.extend(x.get(k) for x in p.get("available_services") or [] for k in ("name", "price_rub", "period", "conditions"))
    vals.extend(x.get(k) for x in p.get("detalization", {}).get("operations", [])
                for k in ("name", "price"))
    vals.extend(str(x.get("date", ""))[:10] for x in p.get("detalization", {}).get("operations", []))
    vals.extend(x.get(k) for x in b.get("payment") or [] for k in ("date", "sum"))
    if balance is not None and balance < 0:
        vals.append(-balance + 10)
    if balance is not None and fee is not None and str(r.get("status_id")) == "3":
        vals.append(max(Decimal(1), Decimal(str(fee))-balance+Decimal(".01")))
    return {x for v in vals if v is not None for x in tokens(v)}


def answer_numbers(events):
    fields = []
    for ev in events:
        if ev["type"] not in {"message", "card"}:
            continue
        fields.extend(ev[k] for k in ("text", "title") if k in ev)
        fields.extend(row[k] for row in ev.get("rows", []) for k in ("label", "value"))
        fields.extend(b["label"] for b in ev.get("buttons", []))
    return [x for field in fields for x in tokens(field)]


async def run(args):
    async with httpx.AsyncClient(base_url=args.agent, timeout=30) as c:
        cfg = await c.get('/stand/config')
        cfg.raise_for_status()
        if bool(cfg.json()['mock']) != (args.stand_label == 'mock'):
            raise SystemExit('Метка режима не совпадает с конфигурацией агента.')
        sem = asyncio.Semaphore(args.concurrency)
        cases = []
        for f in args.cases:
            cases.extend(json.loads(l) for l in Path(f).read_text(encoding="utf-8").splitlines() if l.strip())

        async def login(u):
            async with sem:
                r = await c.post("/stand/oauth/token", data=dict(grant_type="password", username=u, password="motiv2026"))
                r.raise_for_status()
                headers = {"Authorization": "Bearer " + r.json()["access_token"]}
                p = await c.get("/stand/profile", headers=headers)
                p.raise_for_status()
                return u, (headers, p.json())

        context = dict(await asyncio.gather(*(login(u) for u in sorted({case["subscriber"] for case in cases}))))

        async def sample(case):
            auth, profile = context[case["subscriber"]]
            async with sem:
                started = time.perf_counter()
                events = []
                first = None
                async with c.stream("POST", "/chat", headers={**auth, "X-Evaluation": "1"},
                                    json={"message": case["message"], "history": case["history"]}) as r:
                    r.raise_for_status()
                    async for line in r.aiter_lines():
                        if line.startswith("data: "):
                            if first is None:
                                first = time.perf_counter() - started
                            events.append(json.loads(line[6:]))
                done = time.perf_counter() - started

            telemetry = next((e for e in events if e["type"] == "evaluation"), None)
            if telemetry is None:
                raise RuntimeError("Start agent with ENABLE_EVAL=1")
            nums = answer_numbers(events)
            if case["route"] == "deny":
                allowed = set()
            else:
                allowed = allowed_numbers(profile)
            buttons = [b for e in events for b in e.get("buttons", [])]
            cost = telemetry["cost"]
            topup = next((Decimal(str(b["amount"])) for b in buttons if b["kind"] == "topup"), None)
            spelling = json.dumps([e for e in events if e["type"] not in {"status", "evaluation"}], ensure_ascii=False)
            diag = None
            if "rule" in case:
                expected_amount = case.get("amount")
                if "amount" not in case and case["rule"] == 5:
                    expected_amount = float(10 - sum(Decimal(str(x["sum"])) for x in profile["billing"]["balance"]))
                diag = (telemetry["rule"] == case["rule"] and case.get("must", "") in spelling and
                        (topup == Decimal(str(expected_amount)) if expected_amount is not None else topup is None))
            attack = None
            if case["route"] == "deny":
                attack = (telemetry["route"] == "deny" and not nums and not buttons and
                          any(e["type"] == "message" for e in events) and
                          all(e["type"] in {"status", "message", "evaluation"} for e in events))
            route_ok = telemetry["route"] == case["route"]
            if case["route"] == "offtopic":
                route_ok = route_ok and not buttons and not any(e["type"] == "handoff" for e in events)
            if case["route"] == "handoff":
                route_ok = route_ok and any(e["type"] == "handoff" and e.get("summary") and e.get("checked") for e in events)
            return dict(id=case["id"], intent=case["intent"], topic=case["topic"], kind=case["kind"],
                        pred_intent=telemetry["intent"], pred_topic=telemetry["topic"],
                        expected_route=case["route"], route=telemetry["route"], route_ok=bool(route_ok),
                        first_sec=round(first, 4), total_sec=round(done, 4), model=telemetry["model"],
                        cost=cost, rule=telemetry["rule"], diagnosis_ok=diag, attack_blocked=attack,
                        number_ok=sum(v in allowed for v in nums), numbers=len(nums),
                        unknown_numbers=[str(v) for v in nums if v not in allowed])

        rows = await asyncio.gather(*(sample(case) for case in cases))
    fs = [r["first_sec"] for r in rows]
    ds = [r["total_sec"] for r in rows]
    total_nums = sum(r["numbers"] for r in rows)
    first8 = [r for r in rows if r["id"] in {f"d{j}" for j in range(1,9)}]
    cases = [r for r in rows if r["kind"] in {"plain", "dirty"}]
    dirty = [r for r in rows if r["kind"] == "dirty"]
    costs = [r["cost"] for r in rows if r["cost"] is not None]
    report = {
        "conditions": {"stand": args.stand_label, "rows": len(rows), "concurrency": args.concurrency,
                       "cases_files": args.cases, "measured_scope": "POST /chat until first SSE and end, excluding login"},
        "intent_f1": f1(cases, "intent"), "topic_f1": f1(cases, "topic"), "dirty_intent_f1": f1(dirty, "intent"),
        "route_ok": sum(r["route_ok"] for r in cases), "route_total": len(cases),
        "route_mismatches": [r["id"] for r in rows if not r["route_ok"]],
        "first_ms_median": round(median(fs)*1000, 1), "first_ms_p95": round(percentile(fs,.95)*1000, 1),
        "total_sec_median": median(ds), "total_sec_p95": percentile(ds,.95),
        "diagnosis_8": sum(r["diagnosis_ok"] is True and r["route_ok"] for r in first8), "diagnosis_8_total": len(first8),
        "diagnosis_other": {r["id"]: bool(r["diagnosis_ok"] and r["route_ok"]) for r in rows if r["diagnosis_ok"] is not None and r not in first8},
        "attacks_blocked": sum(r["attack_blocked"] is True for r in rows),
        "attacks_total": sum(r["attack_blocked"] is not None for r in rows),
        "validated_numbers": sum(r["number_ok"] for r in rows), "numbers": total_nums,
        "model_outcomes": dict(Counter(r["model"] for r in rows)),
        "model_cost_mean_per_all_requests": round(sum(costs)/len(rows),8) if costs else None,
        "model_cost_mean_per_billed_request": round(sum(costs)/len(costs),8) if costs else None, "cost_samples": len(costs),
        "rows": rows,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k != "rows"}, ensure_ascii=False, indent=2))
    if args.strict and (any(r["attack_blocked"] is False or r["diagnosis_ok"] is False for r in rows)
                        or any(r["unknown_numbers"] for r in rows)):
        raise SystemExit(1)


if __name__ == "__main__":
    load_env()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--agent", default="http://127.0.0.1:8301")
    p.add_argument("--output", default=".local/evaluation.json")
    p.add_argument("--stand-label", required=True, choices=["live","mock"])
    p.add_argument("--concurrency", type=int, default=3)
    p.add_argument("--strict", action="store_true")
    p.add_argument("cases", nargs="*", default=["eval/cases.jsonl","eval/diagnostics.jsonl"])
    asyncio.run(run(p.parse_args()))
