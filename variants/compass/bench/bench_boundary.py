"""Бенч классификатора на границах намерений (минимальные пары 9-8, 9-4, 9-14, 8-2 плюс контроль).

    python -X utf8 bench/bench_boundary.py --models qwen/qwen4-35b-a3b --repeats 3
    python -X utf8 bench/bench_boundary.py --models qwen/qwen4-35b-a3b --cascade   # как в агенте: слабая -> сильная

Набор: eval/boundary/boundary.jsonl (поле expect — эталон, disputed — спорные из нашей сабмиссии).
Каждое сообщение гоняется --repeats раз; итоговая метка — большинство. Считает точность по границам и парам,
путаницы, Macro-F1 по меткам набора с бутстреп-интервалом и список «плавающих» сообщений.
Результат: bench/results/boundary-<модель>.json и .md рядом.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "eval"))

from common import confusions, f1_report  # noqa: E402
from motiv_agent.classify import classify  # noqa: E402
from motiv_agent.config import Settings, load_env_files  # noqa: E402
from motiv_agent.llm import LLMClient, Meter  # noqa: E402

DATA = ROOT / "eval" / "boundary" / "boundary.jsonl"
REASONING = {"openai/gpt-oss-20b": "low", "openai/gpt-oss-120b": "low"}


def load(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


async def run(model: str, strong: str, cases: list[dict], repeats: int, conc: int, timeout: float) -> list[dict]:
    s = Settings.from_env()
    if not s.llm_base_url or not s.llm_api_key:
        # без этого classify молча уходит в rules_classify и бенч меряет правила, а не модель
        sys.exit("нет LLM_BASE_URL или LLM_API_KEY: заполни .env по .env.example")
    llm = LLMClient(s.llm_base_url, s.llm_api_key, default_model=model, reasoning=REASONING.get(model, "none"), timeout=timeout)
    sem = asyncio.Semaphore(conc)
    cost = [0.0]

    async def one(c: dict) -> dict:
        preds, certs, fallback = [], [], 0
        for _ in range(repeats):
            m = Meter()
            async with sem:
                cl = await classify(llm, m, c["message"], [], model=model, strong_model=strong,
                                    escalate_on="medium", timeout=timeout)
            preds.append(cl.label)
            certs.append(cl.certainty)
            fallback += cl.source == "rules"
            cost[0] += m.cost or 0.0
        vote = Counter(preds).most_common(1)[0][0]
        return {**c, "preds": preds, "certs": certs, "pred": vote, "ok": vote == c["expect"],
                "stable": len(set(preds)) == 1, "fallback": fallback}

    rows = await asyncio.gather(*(one(c) for c in cases))
    await llm.aclose()
    for r in rows:
        r["_cost"] = cost[0]
    return list(rows)


def bootstrap(gold: list[str], pred: list[str], n: int = 1000, seed: int = 42) -> tuple[float, float]:
    rnd = random.Random(seed)
    idx = range(len(gold))
    vals = []
    for _ in range(n):
        smp = [rnd.choice(idx) for _ in idx]
        vals.append(f1_report([gold[i] for i in smp], [pred[i] for i in smp])["macro_f1"])
    vals.sort()
    return vals[int(0.025 * n)], vals[int(0.975 * n) - 1]


def summarize(rows: list[dict], model: str) -> dict:
    gold = [r["expect"] for r in rows]
    pred = [r["pred"] for r in rows]
    rep = f1_report(gold, pred)
    lo, hi = bootstrap(gold, pred)
    by_b = defaultdict(lambda: [0, 0])
    for r in rows:
        by_b[r["boundary"]][0] += r["ok"]
        by_b[r["boundary"]][1] += 1
    pairs = defaultdict(list)
    for r in rows:
        if r["pair"]:
            pairs[r["pair"]].append(r["ok"])
    pair_ok = defaultdict(lambda: [0, 0])
    for p, oks in pairs.items():
        b = p.split("-")[0][1:]
        b = {"98": "9-8", "94": "9-4", "914": "9-14", "82": "8-2"}.get(b, b)
        pair_ok[b][0] += all(oks)
        pair_ok[b][1] += 1
    return {
        "model": model, "n": len(rows), "macro_f1": rep["macro_f1"], "ci95": [round(lo, 4), round(hi, 4)],
        "accuracy": rep["accuracy"], "per_label": rep["per_label"],
        "by_boundary": {k: f"{v[0]}/{v[1]}" for k, v in sorted(by_b.items())},
        "pairs_both_ok": {k: f"{v[0]}/{v[1]}" for k, v in sorted(pair_ok.items())},
        "confusions": confusions(gold, pred, top=20),
        "unstable": [r["id"] for r in rows if not r["stable"]],
        "errors": [{"id": r["id"], "msg": r["message"], "gold": r["expect"], "pred": r["preds"], "disputed": r["disputed"]}
                   for r in rows if not r["ok"] or not r["stable"]],
        "cost_rub": round(rows[0]["_cost"], 4) if rows else 0.0,
    }


def to_md(sm: dict, repeats: int, cascade: str) -> str:
    out = [f"# Бенч границ: {sm['model']}{' + ' + cascade if cascade else ''}", "",
           f"{date.today()}, {sm['n']} сообщений, по {repeats} прогона, метка большинством. "
           f"Macro-F1 {sm['macro_f1']} (95% бутстреп {sm['ci95'][0]}–{sm['ci95'][1]}), accuracy {sm['accuracy']}, "
           f"стоимость {sm['cost_rub']} ₽.", "",
           "| граница | верно сообщений | обе стороны пары верно |", "|---|---|---|"]
    for b, v in sm["by_boundary"].items():
        out.append(f"| {b} | {v} | {sm['pairs_both_ok'].get(b, '–')} |")
    out += ["", "| эталон | ответ модели (прогоны) | спорное | сообщение |", "|---|---|---|---|"]
    for e in sm["errors"]:
        out.append(f"| {e['gold']} | {', '.join(e['pred'])} | {'да' if e['disputed'] else ''} | {e['msg']} |")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", required=True)
    ap.add_argument("--cascade", action="store_true", help="как в агенте: при certainty != high вторая модель из LLM_MODEL_STRONG")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--conc", type=int, default=6)
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--data", default=str(DATA))
    ap.add_argument("--out", default=str(ROOT / "bench" / "results"))
    a = ap.parse_args()
    load_env_files()
    cases = load(Path(a.data))
    strong = Settings.from_env().llm_model_strong if a.cascade else ""
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for model in [m.strip() for m in a.models.split(",") if m.strip()]:
        rows = asyncio.run(run(model, strong, cases, a.repeats, a.conc, a.timeout))
        rows.sort(key=lambda r: r["id"])
        fb = sum(r["fallback"] for r in rows)
        if fb:
            print(f"  ВНИМАНИЕ: {fb} из {len(rows) * a.repeats} вызовов ушли в запасные правила (модель упала или вернула мусор)")
        sm = summarize(rows, model)
        safe = model.replace("/", "__").replace(":", "_") + ("__cascade" if strong else "")
        (out / f"boundary-{safe}.json").write_text(
            json.dumps({"summary": sm, "rows": [{k: v for k, v in r.items() if k != "_cost"} for r in rows]},
                       ensure_ascii=False, indent=1), encoding="utf-8")
        (out / f"boundary-{safe}.md").write_text(to_md(sm, a.repeats, strong), encoding="utf-8")
        print(f"== {model}{' + ' + strong if strong else ''}: Macro-F1 {sm['macro_f1']} {sm['ci95']}, acc {sm['accuracy']}, {sm['cost_rub']} ₽")
        print("  границы:", sm["by_boundary"], "пары:", sm["pairs_both_ok"])
        print("  путаницы:", sm["confusions"][:8])
        print("  плавают:", sm["unstable"])


if __name__ == "__main__":
    main()
