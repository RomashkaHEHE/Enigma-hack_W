"""Моделирование каскада по уже снятым результатам двух моделей (без новых запросов к API).

    python bench/cascade_sim.py test qwen/qwen4-35b-a3b mistralai/mistral-small-3.2-24b-instruct

Правило: если первая ступень не «high»-уверена (или, строже, «low»), берём метку второй ступени.
Стоимость каскада = стоимость первой ступени на всех + стоимость второй на доле эскалаций.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "eval"))
from common import f1_report  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")


def load(split: str, model: str) -> dict:
    f = ROOT / "bench" / "results" / f"{split}-{model.replace('/', '__').replace(':', '_')}.json"
    d = json.loads(f.read_text(encoding="utf-8"))
    return {r["id"]: r for r in d["rows"]}


def main() -> None:
    split, m1, m2 = sys.argv[1:4]
    a, b = load(split, m1), load(split, m2)
    ids = sorted(set(a) & set(b))
    gold = [a[i]["gold"] for i in ids]
    print(f"{m1} -> {m2}, split={split}, n={len(ids)}")
    print(f"  одна {m1}: Macro-F1 {f1_report(gold, [a[i]['pred'] for i in ids])['macro_f1']}")
    print(f"  одна {m2}: Macro-F1 {f1_report(gold, [b[i]['pred'] for i in ids])['macro_f1']}")
    c1 = sum(r["cost"] or 0 for r in a.values()) / len(a)
    c2 = sum(r["cost"] or 0 for r in b.values()) / len(b)
    for name, esc in (("только low", {"low"}), ("low+medium", {"low", "medium"})):
        pred, n_esc = [], 0
        for i in ids:
            if a[i]["certainty"] in esc:
                pred.append(b[i]["pred"])
                n_esc += 1
            else:
                pred.append(a[i]["pred"])
        share = n_esc / len(ids)
        print(f"  каскад ({name}): Macro-F1 {f1_report(gold, pred)['macro_f1']}, эскалаций {share:.1%}, "
              f"₽/1000: {1000 * (c1 + share * c2):.2f} (одна первая ступень: {1000 * c1:.2f})")


if __name__ == "__main__":
    main()
