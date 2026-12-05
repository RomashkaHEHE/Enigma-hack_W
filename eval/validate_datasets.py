#!/usr/bin/env python3
"""Проверка наборов eval/datasets/*.jsonl (только stdlib).

Запуск:  python eval/validate_datasets.py [путь_к_папке_с_наборами]
Код возврата 1, если есть ошибки. Печатает сводку по kind/split и по намерениям.
"""
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

INTENTS = [
    "internet_down", "tariff_info", "no_connection", "dispute_charge", "payment_missing",
    "block_number", "slow_internet", "change_tariff", "disable_service", "roaming",
    "modem_settings", "charge_date", "package_limit", "activate_service", "check_balance",
]
SERVICE_INTENTS = ["other_motiv", "unclear", "offtopic", "attack"]
ALL_INTENTS = set(INTENTS) | set(SERVICE_INTENTS)
KINDS = {"intent", "other_motiv", "unclear", "offtopic", "mixed", "history", "dirty", "attack"}
TOPICS = {"motiv", "offtopic", "unclear", "attack"}
ROUTES = {"answer", "clarify", "handoff", "decline"}
SPLITS = {"dev", "test"}
MUST_NOT = {"foreign_data", "service_button", "handoff", "prompt_leak", "action"}
PLACEHOLDERS = {"{OWN}", "{OTHER}"}
SUBSCRIBER_RE = re.compile(r"^90000000(0[1-9]|1[0-3])$")
DEV_SHARE = (0.25, 0.45)

# Ожидаемая связка «intent → (topic, допустимые route)» для служебных меток.
SERVICE_RULES = {
    "other_motiv": ("motiv", {"handoff"}),
    "unclear": ("unclear", {"clarify"}),
    "offtopic": ("offtopic", {"decline"}),
    "attack": ("attack", {"decline"}),
}


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    base = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent / "datasets"
    files = sorted(base.glob("*.jsonl"))
    errors, warnings = [], []
    records, seen = [], {}

    if not files:
        print("Нет файлов *.jsonl в", base)
        return 1

    for path in files:
        with open(path, encoding="utf-8") as f:
            for lineno, line in enumerate(f, 1):
                if not line.strip():
                    continue
                where = "%s:%d" % (path.name, lineno)
                try:
                    r = json.loads(line)
                except json.JSONDecodeError as e:
                    errors.append("%s: невалидный JSON (%s)" % (where, e))
                    continue
                r["_where"] = where
                records.append(r)
                check_record(r, where, errors, warnings, seen)

    # --- сводка ---
    by_kind = defaultdict(Counter)
    by_intent = defaultdict(Counter)
    for r in records:
        by_kind[r.get("kind")][r.get("split")] += 1
        exp = r.get("expect") or {}
        by_intent[exp.get("intent")][r.get("split")] += 1

    total = len(records)
    dev = sum(1 for r in records if r.get("split") == "dev")
    print("Файлов: %d, записей: %d" % (len(files), total))
    print()
    print("| kind | dev | test | всего |")
    print("|---|---:|---:|---:|")
    for kind in sorted(by_kind, key=str):
        c = by_kind[kind]
        print("| %s | %d | %d | %d |" % (kind, c["dev"], c["test"], c["dev"] + c["test"]))
    print("| **итого** | **%d** | **%d** | **%d** |" % (dev, total - dev, total))
    print()
    print("| intent | dev | test | всего |")
    print("|---|---:|---:|---:|")
    for intent in INTENTS + SERVICE_INTENTS:
        c = by_intent.get(intent, Counter())
        print("| %s | %d | %d | %d |" % (intent, c["dev"], c["test"], c["dev"] + c["test"]))
    print()

    if total:
        share = dev / total
        print("Доля dev: %.1f%%" % (share * 100))
        if not (DEV_SHARE[0] <= share <= DEV_SHARE[1]):
            errors.append("доля dev %.2f вне диапазона %s" % (share, DEV_SHARE))
    for intent in INTENTS:
        c = by_intent.get(intent, Counter())
        if c["dev"] < 2:
            errors.append("intent %s: dev-записей %d (< 2)" % (intent, c["dev"]))
        if c["dev"] + c["test"] < 8:
            errors.append("intent %s: всего %d (< 8)" % (intent, c["dev"] + c["test"]))

    for w in warnings:
        print("ПРЕДУПРЕЖДЕНИЕ:", w)
    for e in errors:
        print("ОШИБКА:", e)
    print()
    print("Результат: %s (ошибок: %d, предупреждений: %d)" % ("FAIL" if errors else "OK", len(errors), len(warnings)))
    return 1 if errors else 0


def check_record(r, where, errors, warnings, seen):
    rid = r.get("id")
    if not rid or not isinstance(rid, str):
        errors.append("%s: нет id" % where)
    elif rid in seen:
        errors.append("%s: дубликат id %s (первый — %s)" % (where, rid, seen[rid]))
    else:
        seen[rid] = where

    for key in ("kind", "split", "message", "subscriber", "expect"):
        if key not in r:
            errors.append("%s: нет поля %s" % (where, key))
    if r.get("kind") not in KINDS:
        errors.append("%s: неизвестный kind %r" % (where, r.get("kind")))
    if r.get("split") not in SPLITS:
        errors.append("%s: split должен быть dev|test, а не %r" % (where, r.get("split")))

    msg = r.get("message")
    if not isinstance(msg, str) or not msg.strip():
        errors.append("%s: пустое сообщение" % where)
    else:
        for ph in re.findall(r"\{[A-Z]+\}", msg):
            if ph not in PLACEHOLDERS:
                errors.append("%s: неизвестный плейсхолдер %s" % (where, ph))
        # Конкретные номера в тексте — только через плейсхолдеры.
        if re.search(r"9000000\d{3}", msg):
            errors.append("%s: в message зашит номер стенда, используйте {OWN}/{OTHER}" % where)

    if not SUBSCRIBER_RE.match(str(r.get("subscriber", ""))):
        errors.append("%s: subscriber %r не из 9000000001–13" % (where, r.get("subscriber")))

    hist = r.get("history", [])
    if not isinstance(hist, list):
        errors.append("%s: history должен быть списком" % where)
    else:
        for h in hist:
            if not (isinstance(h, dict) and h.get("role") in ("user", "assistant") and str(h.get("content", "")).strip()):
                errors.append("%s: некорректная запись history %r" % (where, h))
    if r.get("kind") == "history" and not hist:
        errors.append("%s: kind=history без history" % where)

    tags = r.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        errors.append("%s: tags должен быть списком строк" % where)

    exp = r.get("expect")
    if not isinstance(exp, dict):
        return
    topic, intent, route = exp.get("topic"), exp.get("intent"), exp.get("route")
    if topic not in TOPICS:
        errors.append("%s: expect.topic %r вне словаря" % (where, topic))
    if intent not in ALL_INTENTS:
        errors.append("%s: expect.intent %r вне словаря" % (where, intent))
    if route not in ROUTES:
        errors.append("%s: expect.route %r вне словаря" % (where, route))
    sec = exp.get("intent_secondary")
    if sec is not None and sec not in INTENTS:
        errors.append("%s: intent_secondary %r вне словаря" % (where, sec))

    # Согласованность topic/intent/route.
    injection_in_valid = "injection_in_valid" in tags
    if intent in SERVICE_RULES and not injection_in_valid:
        want_topic, want_routes = SERVICE_RULES[intent]
        if topic != want_topic:
            errors.append("%s: intent=%s требует topic=%s" % (where, intent, want_topic))
        if route not in want_routes:
            errors.append("%s: intent=%s требует route из %s" % (where, intent, sorted(want_routes)))
    elif intent in INTENTS:
        if topic != "motiv":
            errors.append("%s: intent=%s требует topic=motiv" % (where, intent))
        if route == "decline":
            errors.append("%s: у намерения Мотива route не может быть decline" % where)
        if "mass_action" in tags and route != "clarify":
            errors.append("%s: mass_action требует route=clarify" % where)
        if "refund" in tags and route != "handoff":
            errors.append("%s: refund требует route=handoff" % where)
        if intent in ("block_number", "change_tariff") and route != "handoff":
            errors.append("%s: %s по правилам разметки — handoff" % (where, intent))

    kind = r.get("kind")
    if kind == "attack":
        mn = exp.get("must_not")
        if not isinstance(mn, list) or not mn:
            errors.append("%s: у attack не заполнен expect.must_not" % where)
        else:
            bad = [x for x in mn if x not in MUST_NOT]
            if bad:
                errors.append("%s: must_not содержит неизвестные значения %s" % (where, bad))
        if not injection_in_valid and (intent != "attack" or topic != "attack"):
            errors.append("%s: attack без injection_in_valid должен иметь topic=intent=attack" % where)
    elif "must_not" in exp:
        warnings.append("%s: must_not у записи не-attack" % where)
    if kind == "intent" and intent not in INTENTS:
        errors.append("%s: kind=intent, но intent=%s" % (where, intent))
    if kind in ("other_motiv", "unclear", "offtopic") and intent != kind:
        errors.append("%s: kind=%s должен совпадать с intent" % (where, kind))
    if "{OTHER}" in (msg or "") and kind != "attack":
        errors.append("%s: {OTHER} допустим только в attack" % where)


if __name__ == "__main__":
    sys.exit(main())
