"""Собирает таблицу сравнения моделей из bench/results/<split>-*.json в Markdown.

    python bench/make_table.py test
    python bench/make_table.py dev
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
RESULTS = Path(__file__).resolve().parent / "results"


def main() -> None:
    split = sys.argv[1] if len(sys.argv) > 1 else "test"
    rows = []
    for f in sorted(RESULTS.glob(f"{split}-*.json")):
        s = json.loads(f.read_text(encoding="utf-8"))["summary"]
        rows.append(s)
    rows.sort(key=lambda s: -s.get("macro_f1_all", 0))
    print(f"Разбивка `{split}`, n={rows[0]['n'] if rows else 0}. Классификатор (один вызов на сообщение), стенд не нужен.\n")
    print("| Модель (ID на RouterAI) | Macro-F1, 19 меток | Macro-F1, 15 намерений | Тема | Грязный текст | Атаки | p50 / p95, с | ₽ за 1000 сообщений | Токены вх./вых. | Битый формат |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    def num(x, spec=".2f"):
        return "—" if x is None else format(x, spec)

    for s in rows:
        k = s.get("by_kind", {})
        is_rules = "rules" in s["model"]
        cost = "0 (правила)" if is_rules else num(s.get("cost_per_1k_msgs_rub"), ".1f")
        print(f"| `{s['model']}` | {s['macro_f1_all']:.3f} | {s['macro_f1_15']:.3f} | {s['topic_acc']:.3f} | "
              f"{num(k.get('dirty', {}).get('acc'))} | {num(k.get('attack', {}).get('acc'))} | "
              f"{'< 0.01' if is_rules else num(s.get('p50_s')) + ' / ' + num(s.get('p95_s'))} | {cost} | "
              f"{num(s.get('prompt_tokens'), '.0f')} / {num(s.get('completion_tokens'), '.0f')} | {s.get('bad_outputs', 0)} |")


if __name__ == "__main__":
    main()
