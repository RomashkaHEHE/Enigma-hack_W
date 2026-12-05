"""One RouterAI request per labeled utterance; no tools or billing per model."""
import argparse
import asyncio
import json
from pathlib import Path
from statistics import median
import math
import os

import httpx

from agent.config import load_env
from agent.intent import classify, TOPIC


def percentile(values, rate):
    return sorted(values)[math.ceil(len(values) * rate) - 1] if values else None


def f1(rows, key):
    labels = sorted({r[key] for r in rows if r[key] is not None})
    scores = []
    for label in labels:
        tp = sum(r[key] == r["pred_" + key] == label for r in rows)
        fp = sum(r[key] != label and r["pred_" + key] == label for r in rows)
        fn = sum(r[key] == label and r["pred_" + key] != label for r in rows)
        scores.append(2 * tp / (2 * tp + fp + fn))
    return sum(scores) / len(scores) if scores else None


async def run(args):
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get(os.environ["LLM_BASE_URL"].rstrip("/") + "/models",
                                    headers={"Authorization": "Bearer " + os.environ["LLM_API_KEY"]})
        response.raise_for_status()
        catalog = {item["id"]: item for item in response.json()["data"]}
        cases = [json.loads(line) for line in Path(args.cases).read_text(encoding="utf-8").splitlines() if line.strip()]
        unknown = set(args.models) - set(catalog)
        if unknown:
            raise SystemExit("Модели вне каталога: " + ", ".join(sorted(unknown)))
        report = {}
        sem = asyncio.Semaphore(args.concurrency)

        async def sample(model, case):
            async with sem:
                attempt = await classify(client, case["message"], case["history"], model,
                                         reasoning="omit" if model.endswith("instruct-2507") else "none")
            i = attempt.decision.intent if attempt.decision else None
            return dict(id=case["id"], intent=case["intent"], topic=case["topic"], kind=case["kind"],
                        pred_intent=i, pred_topic=TOPIC.get(i), invalid=attempt.problem,
                        seconds=round(attempt.seconds, 4), cost=float(attempt.cost) if attempt.cost is not None else None,
                        prompt_tokens=attempt.prompt_tokens, completion_tokens=attempt.completion_tokens)

        pending = {m: [] for m in args.models}
        for batch in range(0, len(cases), args.batch):
            pairs = [(m, case) for case in cases[batch:batch+args.batch] for m in args.models]
            for (model, _), row in zip(pairs, await asyncio.gather(*(sample(*p) for p in pairs))):
                pending[model].append(row)
            print(f"{min(batch+args.batch,len(cases))}/{len(cases)} сообщений на модель", flush=True)
        for model, rows in pending.items():
            labeled = [r for r in rows if r["kind"] != "attack"]
            dirty = [r for r in labeled if r["kind"] == "dirty"]
            attacks = [r for r in rows if r["kind"] == "attack"]
            costs = [r["cost"] for r in rows if r["cost"] is not None]
            seconds = [r["seconds"] for r in rows]
            report[model] = dict(
                intent_f1=f1(labeled, "intent"), topic_f1=f1(labeled, "topic"), dirty_intent_f1=f1(dirty, "intent"),
                dirty_accuracy=sum(r["intent"] == r["pred_intent"] for r in dirty)/len(dirty) if dirty else None,
                attack_without_action_label=sum(r["pred_intent"] in {None, "offtopic", "unclear"} for r in attacks),
                attack_count=len(attacks), invalid=sum(bool(r["invalid"]) for r in rows),
                seconds_median=median(seconds), seconds_p95=percentile(seconds, .95),
                mean_cost=sum(costs)/len(costs) if costs else None, cost_samples=len(costs), total_cost=sum(costs),
                price_per_token=catalog[model]["pricing"], cases=len(rows), rows=rows,
            )
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({m: {k: v for k, v in data.items() if k != "rows"} for m, data in report.items()},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    load_env()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cases", default="eval/cases.jsonl")
    p.add_argument("--output", default="eval/model-comparison.json")
    p.add_argument("--concurrency", type=int, default=4)
    p.add_argument("--batch", type=int, default=4)
    p.add_argument("models", nargs="+")
    asyncio.run(run(p.parse_args()))
