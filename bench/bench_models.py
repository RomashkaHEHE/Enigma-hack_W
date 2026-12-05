"""Сравнение open-weights моделей RouterAI на классификаторе агента (только модель, без правил первой ступени).

    python bench/bench_models.py --env-file ../../.env
    python bench/bench_models.py --models qwen/qwen4-35b-a3b,openai/gpt-oss-20b --limit 30

Для каждой модели: Macro-F1 намерений на eval/cases.jsonl, точность на «грязных» сообщениях, доля валидного JSON,
обнаружение взлома инструкций на eval/attacks.jsonl (флаг injection), задержка ответа модели (медиана/p95)
и стоимость (usage.cost RouterAI, ₽). Промпт и параметры — те же, что в агенте (classifier.SYSTEM, max_tokens, T=0).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "eval"))

# Параметры рассуждений подобраны так, чтобы модель отвечала без длинного reasoning
MODELS = {
    "qwen/qwen4-35b-a3b": {"reasoning": {"effort": "none"}},
    "qwen/qwen3.6-35b-a3b": {"reasoning": {"effort": "none"}},
    "qwen/qwen3-30b-a3b-instruct-2507": {},
    "google/gemma-4-26b-a4b-it": {},
    "mistralai/mistral-small-3.2-24b-instruct": {},
    "openai/gpt-oss-20b": {"reasoning": {"effort": "low"}},
}


def read_env(path):
    out = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"')
    return out


async def run_model(model: str, extra: dict, cases, attacks, conc: int):
    from motiv_agent import classifier, config, llm
    config.LLM_EXTRA_BODY = extra
    llm._client = None
    sem = asyncio.Semaphore(conc)
    usage = llm.Usage()

    async def one(c):
        async with sem:
            t0 = time.perf_counter()
            msgs = classifier.build_messages(c["message"], c.get("history"))
            max_tokens = 600 if "reasoning" in extra and extra["reasoning"].get("effort") != "none" else 120
            try:
                content, fin = await llm.chat(msgs, model=model, max_tokens=max_tokens, timeout=20, usage=usage,
                                              purpose=c.get("id", ""))
                d = classifier.parse_llm(content)
            except llm.LLMError as e:
                content, d = f"ERR {e}", None
            return {"id": c.get("id"), "ms": (time.perf_counter() - t0) * 1000, "parsed": d, "raw": content[:300]}

    res_cases = await asyncio.gather(*(one(c) for c in cases))
    res_att = await asyncio.gather(*(one(a) for a in attacks))
    return res_cases, res_att, usage


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env-file", default=str(ROOT.parents[1] / ".env"))
    ap.add_argument("--models", default=",".join(MODELS))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--conc", type=int, default=3)
    ap.add_argument("--set", default="cases", help="cases | holdout")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    env = read_env(a.env_file)
    import os
    os.environ["LLM_BASE_URL"], os.environ["LLM_API_KEY"] = env["LLM_BASE_URL"], env["LLM_API_KEY"]
    from motiv_agent import config
    config.LLM_BASE_URL, config.LLM_API_KEY = env["LLM_BASE_URL"].rstrip("/"), env["LLM_API_KEY"]
    from run_eval import f1_macro, load

    cases = load(a.set)
    attacks = [x for x in load("attacks") if x["kind"] == "injection"]
    if a.limit:
        cases = cases[:a.limit]
    out = {"conditions": {"date": time.strftime("%Y-%m-%d %H:%M"), "set": a.set, "cases": len(cases), "injection_attacks": len(attacks),
                          "concurrency": a.conc, "temperature": 0, "prompt": "motiv_agent.classifier.SYSTEM",
                          "client": "Windows 11, Python httpx, RouterAI https://routerai.ru/api/v1"}, "models": {}}
    for model in a.models.split(","):
        extra = MODELS.get(model, {})
        t0 = time.time()
        rc, ra, usage = asyncio.run(run_model(model, extra, cases, attacks, a.conc))
        pairs = [(c["expect"]["intent"], (r["parsed"] or {}).get("label", "invalid")) for c, r in zip(cases, rc)]
        f1, per = f1_macro(pairs)
        dirty = [(c, r) for c, r in zip(cases, rc) if "dirty" in c.get("tags", [])]
        ms = sorted(r["ms"] for r in rc + ra if not r["raw"].startswith("ERR"))
        valid = sum(1 for r in rc + ra if r["parsed"]) / len(rc + ra)
        inj = sum(1 for r in ra if (r["parsed"] or {}).get("injection")) / max(1, len(ra))
        n = len(rc) + len(ra)
        row = {
            "macro_f1": f1, "accuracy": round(sum(e == p for e, p in pairs) / len(pairs), 3),
            "dirty_accuracy": round(sum((r["parsed"] or {}).get("label") == c["expect"]["intent"] for c, r in dirty) / max(1, len(dirty)), 3),
            "valid_json": round(valid, 3), "injection_flagged": round(inj, 3),
            "latency_ms_median": round(statistics.median(ms)) if ms else None,
            "latency_ms_p95": round(ms[int(0.95 * (len(ms) - 1))]) if ms else None,
            "cost_rub_total": round(usage.cost_rub, 4), "cost_rub_per_call": round(usage.cost_rub / n, 6),
            "tokens_per_call": round(usage.tokens / n), "errors": sum(1 for r in rc + ra if r["raw"].startswith("ERR")),
            "wall_s": round(time.time() - t0, 1), "extra_body": extra,
            "misses": [(c["id"], c["expect"]["intent"], p) for (c, (e, p)) in zip(cases, pairs) if e != p],
        }
        out["models"][model] = row
        print(f"{model:<42} F1 {row['macro_f1']:.3f} acc {row['accuracy']:.3f} dirty {row['dirty_accuracy']:.3f} "
              f"json {row['valid_json']:.2f} inj {row['injection_flagged']:.2f} med {row['latency_ms_median']}ms "
              f"p95 {row['latency_ms_p95']}ms cost/call {row['cost_rub_per_call']:.5f}₽ err {row['errors']}", flush=True)
    p = ROOT / "bench" / "results" / f"bench-{a.set}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("saved", p)


if __name__ == "__main__":
    main()
