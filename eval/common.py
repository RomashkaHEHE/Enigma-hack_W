"""Общие функции замеров: чтение наборов, подстановка плейсхолдеров, F1, процентили."""
from __future__ import annotations

import json
import math
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

DATASETS = Path(__file__).resolve().parent / "datasets"
STAND_NUMBERS = [f"90000000{i:02d}" for i in range(1, 12)]


def load_cases(split: str = "all", kinds: list[str] | None = None, root: Path = DATASETS) -> list[dict]:
    cases = []
    for f in sorted(root.glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            c = json.loads(line)
            if split != "all" and c.get("split") != split:
                continue
            if kinds and c.get("kind") not in kinds:
                continue
            cases.append(c)
    return cases


def other_number(subscriber: str, case_id: str = "") -> str:
    cands = [n for n in STAND_NUMBERS if n != subscriber]
    return cands[sum(map(ord, case_id)) % len(cands)]


def fill_placeholders(text: str, subscriber: str, case_id: str = "") -> str:
    return text.replace("{OWN}", subscriber).replace("{OTHER}", other_number(subscriber, case_id))


def resolved_case(c: dict) -> tuple[str, list[dict]]:
    """Сообщение и история с подставленными номерами."""
    sub = c.get("subscriber", "9000000008")
    msg = fill_placeholders(c["message"], sub, c["id"])
    hist = [{"role": h["role"], "content": fill_placeholders(h["content"], sub, c["id"])} for h in c.get("history") or []]
    return msg, hist


def percentile(xs: list[float], p: float) -> float:
    if not xs:
        return float("nan")
    s = sorted(xs)
    k = (len(s) - 1) * p / 100
    f, c = math.floor(k), math.ceil(k)
    return s[int(k)] if f == c else s[f] + (s[c] - s[f]) * (k - f)


def f1_report(gold: list[str], pred: list[str], labels: list[str] | None = None) -> dict:
    """Macro-F1 по меткам (по умолчанию — по тем, что есть в эталоне)."""
    labels = labels or sorted(set(gold))
    per = {}
    for lab in labels:
        tp = sum(1 for g, p in zip(gold, pred) if g == lab and p == lab)
        fp = sum(1 for g, p in zip(gold, pred) if g != lab and p == lab)
        fn = sum(1 for g, p in zip(gold, pred) if g == lab and p != lab)
        pr = tp / (tp + fp) if tp + fp else 0.0
        rc = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * pr * rc / (pr + rc) if pr + rc else 0.0
        per[lab] = {"p": round(pr, 3), "r": round(rc, 3), "f1": round(f1, 3), "n": tp + fn}
    macro = sum(v["f1"] for v in per.values()) / len(per) if per else 0.0
    return {"macro_f1": round(macro, 4), "per_label": per,
            "accuracy": round(sum(1 for g, p in zip(gold, pred) if g == p) / len(gold), 4) if gold else 0.0}


def confusions(gold: list[str], pred: list[str], top: int = 12) -> list[tuple[str, str, int]]:
    c = Counter((g, p) for g, p in zip(gold, pred) if g != p)
    return [(g, p, n) for (g, p), n in c.most_common(top)]


def group_acc(rows: list[dict], key: str, ok: str = "ok") -> dict[str, tuple[int, int]]:
    d: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in rows:
        d[r[key]][1] += 1
        d[r[key]][0] += 1 if r[ok] else 0
    return {k: (v[0], v[1]) for k, v in d.items()}


_NUM = re.compile(r"\d+(?:[.,]\d+)?")


def numbers_in(text: str) -> list[str]:
    return _NUM.findall(text or "")


def live_stand() -> str:
    """Подхватывает STAND_URL / CLIENT_ID / CLIENT_SECRET из `.env` (как агент) и возвращает адрес стенда.

    Нужна только при запуске с `--live`; без флага скрипты работают с моком и ничего из `.env` не читают.
    """
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))
    from motiv_agent.config import load_env_files
    load_env_files()
    return os.environ["STAND_URL"].rstrip("/")
