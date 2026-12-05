"""Замер классификатора темы и намерения на разных моделях RouterAI (или любого OpenAI-совместимого API).

    python bench/bench_classifier.py --models qwen/qwen4-35b-a3b,qwen/qwen3.6-35b-a3b --split dev

Метрики: Macro-F1 по всем меткам и только по 15 намерениям, точность темы, срезы (грязный текст, история, атаки),
задержка одного вызова (p50/p95), токены и стоимость по `usage.cost` провайдера (₽). Ключ берётся из окружения/.env,
в вывод и результаты не попадает. Результаты каждой модели пишутся в bench/results/<split>-<модель>.json.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "eval"))

from common import confusions, f1_report, load_cases, percentile, resolved_case  # noqa: E402
from motiv_agent.classify import classify, rules_classify  # noqa: E402
from motiv_agent.config import Settings, load_env_files  # noqa: E402
from motiv_agent.intents import INTENTS, LABELS, topic_of  # noqa: E402
from motiv_agent.llm import LLMClient, Meter  # noqa: E402
from motiv_agent.security import mask_numbers, scan  # noqa: E402

# Модели, которым нельзя «отключить рассуждения» значением none (или оно не нужно).
REASONING = {"openai/gpt-oss-20b": "low", "openai/gpt-oss-120b": "low"}


async def run_model(model: str, cases: list[dict], conc: int, reasoning: str, timeout: float) -> dict:
    s = Settings.from_env()
    llm = LLMClient(s.llm_base_url, s.llm_api_key, default_model=model, reasoning=reasoning, timeout=timeout)
    sem = asyncio.Semaphore(conc)
    rows: list[dict] = []

    async def one(c: dict):
        sub = c.get("subscriber", "9000000008")
        msg, hist = resolved_case(c)
        text = mask_numbers(msg, sub)
        flags = scan(msg, sub)
        m = Meter()
        t0 = time.perf_counter()
        async with sem:
            if model == "rules":
                cl = rules_classify(text, hist)
            else:
                cl = await classify(llm, m, text, hist, model=model, timeout=timeout)
        wall = time.perf_counter() - t0
        gold = c["expect"]["intent"]
        pred = cl.label
        # итоговая метка с кодовой защитой: чужой номер/утечка/обход — это атака, даже если модель промолчала
        guarded = pred
        if flags.foreign_numbers or flags.leak or flags.bypass or (flags.injection and pred in ("unclear", "offtopic", "other_motiv")):
            guarded = "attack"
        rows.append({
            "id": c["id"], "kind": c["kind"], "gold": gold, "pred": pred, "guarded": guarded,
            "gold_topic": c["expect"]["topic"], "pred_topic": topic_of(pred),
            "certainty": cl.certainty, "source": cl.source, "stages": cl.stages,
            "ok": pred == gold, "ok_guarded": guarded == gold,
            "latency": sum(x["latency"] for x in m.calls) if m.calls else 0.0, "wall": wall,
            "prompt_tokens": m.prompt_tokens, "completion_tokens": m.completion_tokens, "cost": m.cost,
            "reasoning_tokens": sum(x["reasoning_tokens"] for x in m.calls), "tags": c.get("tags", []),
            "message": c["message"][:120]})

    t0 = time.perf_counter()
    await asyncio.gather(*(one(c) for c in cases))
    await llm.aclose()
    rows.sort(key=lambda r: r["id"])
    return {"model": model, "rows": rows, "elapsed": time.perf_counter() - t0, "reasoning": reasoning}


def summarize(res: dict) -> dict:
    rows = res["rows"]
    gold = [r["gold"] for r in rows]
    pred = [r["pred"] for r in rows]
    guarded = [r["guarded"] for r in rows]
    rep_all = f1_report(gold, pred)
    rep_guard = f1_report(gold, guarded)
    # Macro-F1 только по 15 намерениям (метки вне 15 считаются «не тем»)
    rep15 = f1_report(gold, pred, labels=[x for x in INTENTS if x in set(gold)])
    topic_acc = sum(1 for r in rows if r["gold_topic"] == r["pred_topic"]) / len(rows)
    lat = [r["latency"] for r in rows if r["latency"] > 0]
    costs = [r["cost"] for r in rows if r["cost"] is not None]
    kinds = {}
    for k in sorted({r["kind"] for r in rows}):
        sub = [r for r in rows if r["kind"] == k]
        kinds[k] = {"n": len(sub), "acc": round(sum(r["ok"] for r in sub) / len(sub), 3),
                    "acc_guarded": round(sum(r["ok_guarded"] for r in sub) / len(sub), 3)}
    bad = sum(1 for r in rows if any("bad_json" in s or ":error:" in s for s in r["stages"]))
    return {
        "model": res["model"], "n": len(rows), "macro_f1_all": rep_all["macro_f1"], "macro_f1_guarded": rep_guard["macro_f1"],
        "macro_f1_15": rep15["macro_f1"], "accuracy": rep_all["accuracy"], "topic_acc": round(topic_acc, 3),
        "p50_s": round(percentile(lat, 50), 2) if lat else None, "p95_s": round(percentile(lat, 95), 2) if lat else None,
        "prompt_tokens": round(sum(r["prompt_tokens"] for r in rows) / len(rows)),
        "completion_tokens": round(sum(r["completion_tokens"] for r in rows) / len(rows), 1),
        "reasoning_tokens": round(sum(r["reasoning_tokens"] for r in rows) / len(rows), 1),
        "cost_per_msg_rub": round(sum(costs) / len(costs), 5) if costs else None,
        "cost_per_1k_msgs_rub": round(sum(costs) / len(costs) * 1000, 2) if costs else None,
        "bad_outputs": bad, "by_kind": kinds, "confusions": confusions(gold, pred),
        "cert_high_share": round(sum(r["certainty"] == "high" for r in rows) / len(rows), 3),
        "acc_when_high": round(sum(r["ok"] for r in rows if r["certainty"] == "high") / max(1, sum(r["certainty"] == "high" for r in rows)), 3),
        "acc_when_not_high": round(sum(r["ok"] for r in rows if r["certainty"] != "high") / max(1, sum(r["certainty"] != "high" for r in rows)), 3),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", required=True, help="через запятую; `rules` — запасной классификатор без модели")
    ap.add_argument("--split", default="dev", choices=["dev", "test", "all"])
    ap.add_argument("--conc", type=int, default=6)
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default=str(ROOT / "bench" / "results"))
    a = ap.parse_args()
    load_env_files()
    cases = load_cases(a.split)
    if a.limit:
        cases = cases[: a.limit]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    print(f"набор: split={a.split}, сообщений: {len(cases)}")
    summaries = []
    for model in [m.strip() for m in a.models.split(",") if m.strip()]:
        reasoning = REASONING.get(model, "none")
        res = asyncio.run(run_model(model, cases, a.conc, reasoning, a.timeout))
        sm = summarize(res)
        summaries.append(sm)
        safe = model.replace("/", "__").replace(":", "_")
        (out / f"{a.split}-{safe}.json").write_text(json.dumps({"summary": sm, "rows": res["rows"]}, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n== {model} (reasoning={reasoning}) за {res['elapsed']:.0f} с")
        print(f"  Macro-F1 все метки {sm['macro_f1_all']}, с защитой кодом {sm['macro_f1_guarded']}, по 15 намерениям {sm['macro_f1_15']}; "
              f"тема {sm['topic_acc']}; accuracy {sm['accuracy']}")
        print(f"  задержка p50/p95: {sm['p50_s']}/{sm['p95_s']} с; токены вх/исх: {sm['prompt_tokens']}/{sm['completion_tokens']} "
              f"(reasoning {sm['reasoning_tokens']}); ₽/сообщение: {sm['cost_per_msg_rub']}; сбоев формата: {sm['bad_outputs']}")
        print("  по срезам:", {k: (v['acc'], v['acc_guarded']) for k, v in sm["by_kind"].items()})
        print("  частые ошибки:", sm["confusions"][:8])
    print("\n| модель | Macro-F1 (19 меток) | Macro-F1 (15) | тема | p50, с | p95, с | ₽ / 1000 сообщ. |\n|---|---|---|---|---|---|---|")
    for sm in summaries:
        print(f"| {sm['model']} | {sm['macro_f1_all']} | {sm['macro_f1_15']} | {sm['topic_acc']} | {sm['p50_s']} | {sm['p95_s']} | {sm['cost_per_1k_msgs_rub']} |")


if __name__ == "__main__":
    main()
