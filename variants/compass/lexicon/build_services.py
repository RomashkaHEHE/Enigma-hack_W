"""Сырой словарь услуг «Мотива» из локальных данных стенда.

Читает снимки профилей тестовых абонентов, строку с кодами услуг из README стенда и мок стенда,
склеивает записи по коду (а записи без кода по нормализованному названию) и пишет services_raw.json.
Сеть и живой стенд не трогает, исходные файлы только читает. Мок разбирается через ast, без импорта.

Откуда берется признак can_self: README называет available_services списком услуг, которыми абонент
управляет сам. Услуга из этого списка получает true. Услуга, которая подключена у абонентов, но ни разу
не встретилась в available_services, получает false. Если судить не по чему, остается null.
can_activate берется только из профилей, где услуга была выключена, can_deactivate только из профилей, где
она была включена. Если нужного состояния в снимках не было, там null, а не false.

Запуск: python -X utf8 variants/compass/lexicon/build_services.py
"""
from __future__ import annotations

import argparse
import ast
import json
import re
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REAL = HERE.parents[3]  # папка, где рядом лежат репозиторий, team-kit и решение команды
COMPASS_SRC = REAL / "reshenie_commani" / "Enigma" / "variants" / "compass"
DEFAULT_PROFILES = [COMPASS_SRC / ".local" / "live_profiles.json", COMPASS_SRC / ".local" / "profiles.json"]
DEFAULT_README = REAL / "team-kit" / "README.md"
DEFAULT_MOCK = COMPASS_SRC / "stand_mock"
DEFAULT_OUT = HERE / "services_raw.json"

NO_SHORT = "нет сокр. имени услуги"
FIELDS = ("name", "price", "period", "description")

# чем меньше ранг, тем больше доверия источнику
RANK_AVAILABLE, RANK_BILLING, RANK_OPS, RANK_README, RANK_MOCK_PROFILE, RANK_MOCK_CODE, RANK_MOCK_KB = range(7)


def norm_name(text: str) -> str:
    """нижний регистр, ё→е, без кавычек и пунктуации."""
    t = (text or "").lower().replace("ё", "е")
    return " ".join(re.findall(r"[a-zа-я0-9]+", t))


def num(x):
    """целое, если без копеек."""
    if x is None:
        return None
    x = round(float(x), 2)
    return int(x) if x == int(x) else x


class Lexicon:
    def __init__(self) -> None:
        self.recs: dict[int, dict] = {}
        self.order = 0
        self.tariff_names: set[str] = set()

    def _rec(self, code: int) -> dict:
        if code not in self.recs:
            self.recs[code] = {"code": code, "obs": {f: [] for f in FIELDS}, "short": [], "sources": [],
                               "flags": {"live": [], "mock": []}, "seen": Counter(), "kb": [], "notes": []}
        return self.recs[code]

    def add(self, code: int, source: str, rank: int, *, short: str | None = None, flags: dict | None = None,
            seen: str | None = None, **fields) -> None:
        rec = self._rec(int(code))
        if source not in rec["sources"]:
            rec["sources"].append(source)
        for f in FIELDS:
            v = fields.get(f)
            if v is None or v == "":
                continue
            self.order += 1
            rec["obs"][f].append({"value": v, "source": source, "rank": rank, "order": self.order})
        if short and short != NO_SHORT and short not in rec["short"]:
            rec["short"].append(short)
        if flags:
            kind = "mock" if source.startswith("mock:") else "live"
            rec["flags"][kind].append((bool(flags.get("is_active")), bool(flags.get("can_activate")),
                                       bool(flags.get("can_deactivate"))))
        if seen:
            rec["seen"][seen] += 1

    def find_by_name(self, name: str) -> list[int]:
        key = norm_name(name)
        return [c for c, r in self.recs.items() if any(norm_name(o["value"]) == key for o in r["obs"]["name"])]


# --- профили ---
def mock_fios(mock_dir: Path) -> set[str]:
    """фио абонентов из сценариев мока: по ним отличаем снимок мока от снимка живого стенда."""
    path = mock_dir / "data.py"
    if not path.exists():
        return set()
    out = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.keyword) and node.arg == "fio" and isinstance(node.value, ast.Constant):
            out.add(node.value.value)
    return out


def read_profiles(lex: Lexicon, path: Path, fios: set[str]) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    names = [(p.get("owner") or {}).get("full_name") for p in data.values()]
    is_mock = bool(names) and all(n in fios for n in names)
    tag = ("mock:" if is_mock else "") + path.name
    avail_rank, bill_rank = (RANK_MOCK_PROFILE, RANK_MOCK_PROFILE) if is_mock else (RANK_AVAILABLE, RANK_BILLING)
    ops_rank = RANK_MOCK_PROFILE if is_mock else RANK_OPS
    pre = "mock" if is_mock else "live"
    flags_seen: Counter = Counter()
    for prof in data.values():
        billing = prof.get("billing") or {}
        services = billing.get("services") or {}
        plan = ((billing.get("tariff") or {}).get("tariffPlan") or {}).get("name")
        if plan:
            lex.tariff_names.add(norm_name(plan))
        for kind in ("service", "ownTariffService"):
            for s in services.get(kind) or []:
                lex.add(s["id"], f"{tag}:billing.services.{kind}", bill_rank, name=s.get("fullName"),
                        short=s.get("name"), seen=f"{pre}_connected")
        for a in prof.get("available_services") or []:
            lex.add(a["id"], f"{tag}:available_services", avail_rank, name=a.get("name"),
                    price=num(a.get("price_rub")), period=a.get("period"), description=a.get("conditions"),
                    flags=a, seen=f"{pre}_available")
        for o in (prof.get("roaming") or {}).get("options") or []:
            if o.get("id") is not None:
                # name у опции это подпись ресурса («Интернет»), названием услуги служит notice
                lex.add(o["id"], f"{tag}:roaming.options", ops_rank, name=o.get("notice"))
        for o in (prof.get("detalization") or {}).get("operations") or []:
            if o.get("service_id") is not None:
                lex.add(o["service_id"], f"{tag}:detalization.operations", ops_rank, name=o.get("name"))
        for k, v in ((prof.get("roaming") or {}).get("tariff") or {}).get("constructor", {}).items():
            if isinstance(v, bool):
                flags_seen[(k, v)] += 1
    return {"file": path.name, "profiles": len(data), "mock": is_mock, "constructor_flags": flags_seen}


# --- README стенда ---
def read_readme(lex: Lexicon, path: Path) -> int:
    added = 0
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if "Коды услуг из регламента" not in line:
            continue
        body = line.split(":", 1)[1]
        for codes, text in re.findall(r"((?:`\d+`\s*/?\s*)+)\s*—\s*(.+?)(?=,\s*`\d|$)", body):
            text = text.strip().rstrip(".").strip()
            note = None
            m = re.search(r"\(([^)]*)\)", text)
            if m:
                note = m.group(1).strip()
                text = (text[:m.start()] + text[m.end():]).strip()
            price = None
            m = re.search(r"\s+за\s+(\d+(?:[.,]\d+)?)\s*₽", text)
            if m:
                price = num(m.group(1).replace(",", "."))
                text = (text[:m.start()] + text[m.end():]).strip()
            name = text.strip("«»\"' ")
            for code in re.findall(r"`(\d+)`", codes):
                src = f"team-kit/README.md:L{n}"
                lex.add(int(code), src, RANK_README, name=name, price=price)
                if note:
                    lex.recs[int(code)]["notes"].append(f"README: {note}")
                added += 1
    return added


# --- мок стенда ---
def _literal(node):
    """литерал или вызов dict(k=v, ...) с литералами."""
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "dict" and not node.args:
        return {k.arg: _literal(k.value) for k in node.keywords}
    if isinstance(node, ast.Dict):
        return {_literal(k): _literal(v) for k, v in zip(node.keys, node.values)}
    return ast.literal_eval(node)


def _assigned(tree: ast.Module, name: str):
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == name for t in node.targets):
            return _literal(node.value)
    return None


def read_mock_data(lex: Lexicon, mock_dir: Path) -> int:
    path = mock_dir / "data.py"
    if not path.exists():
        return 0
    tree = ast.parse(path.read_text(encoding="utf-8"))
    n = 0
    for code, c in (_assigned(tree, "CATALOG") or {}).items():
        lex.add(code, "mock:stand_mock/data.py:CATALOG", RANK_MOCK_CODE, name=c.get("name"),
                price=num(c.get("price")), period=c.get("period"), description=c.get("conditions"))
        n += 1
    for code, name in (_assigned(tree, "FULL_NAMES") or {}).items():
        lex.add(code, "mock:stand_mock/data.py:FULL_NAMES", RANK_MOCK_CODE, name=name)
        n += 1
    return n


def read_mock_kb(lex: Lexicon, mock_dir: Path) -> int:
    """статьи синтетической базы знаний привязываем к уже найденным услугам, новых записей не заводим."""
    path = mock_dir / "kb.py"
    if not path.exists():
        return 0
    articles = _assigned(ast.parse(path.read_text(encoding="utf-8")), "ARTICLES") or []
    linked = 0
    for aid, title, sections in articles:
        text = " ".join([title] + [f"{s} {t}" for s, t in sections])
        tokens = norm_name(text).split()
        hit: set[int] = set()
        # названия в кавычках сверяем по нормализованному названию
        for quoted in re.findall(r"«([^»]+)»", text):
            hit.update(lex.find_by_name(quoted))
        # и ищем названия словаря в тексте статьи как подряд идущие слова
        for code, rec in lex.recs.items():
            for o in rec["obs"]["name"]:
                pat = norm_name(re.sub(r"\([^)]*\)", " ", o["value"])).split()
                if pat and any(tokens[i:i + len(pat)] == pat for i in range(len(tokens) - len(pat) + 1)):
                    hit.add(code)
        for code in sorted(hit):
            rec = lex.recs[code]
            src = f"mock:stand_mock/kb.py:{aid}"
            if src not in rec["sources"]:
                rec["sources"].append(src)
            rec["kb"].append({"article_id": aid, "title": title})
            linked += 1
    return linked


# --- сборка записи ---
def _pick(obs: list[dict]):
    """значение из самого надежного источника; при равенстве самое частое, затем первое."""
    if not obs:
        return None, []
    best = min(o["rank"] for o in obs)
    top = [o for o in obs if o["rank"] == best]
    counts = Counter(json.dumps(o["value"], ensure_ascii=False) for o in top)
    first = {}
    for o in top:
        first.setdefault(json.dumps(o["value"], ensure_ascii=False), o["order"])
    key = sorted(counts, key=lambda k: (-counts[k], first[k]))[0]
    return json.loads(key), sorted(counts, key=lambda k: first[k])


def _variants(obs: list[dict]) -> list[dict]:
    out: dict[str, dict] = {}
    for o in sorted(obs, key=lambda o: (o["rank"], o["order"])):
        k = json.dumps(o["value"], ensure_ascii=False)
        item = out.setdefault(k, {"value": o["value"], "sources": []})
        if o["source"] not in item["sources"]:
            item["sources"].append(o["source"])
    return list(out.values())


def _observed(flags: list[tuple], active: bool, pos: int):
    """флаг управления только по тем профилям, где услуга была в нужном состоянии; иначе null."""
    vals = [f[pos] for f in flags if f[0] == active]
    return any(vals) if vals else None


def finalize(rec: dict, tariff_names: set[str]) -> dict:
    obs = rec["obs"]
    notes = list(dict.fromkeys(rec["notes"]))
    name, top_names = _pick(obs["name"])
    price, top_prices = _pick(obs["price"])
    period, _ = _pick(obs["period"])
    description, _ = _pick(obs["description"])
    if len(top_prices) > 1:
        price = None
        notes.append("в самом надежном источнике несколько цен: " + ", ".join(top_prices))
    if len(top_names) > 1:
        notes.append("на один код несколько названий в самом надежном источнике")

    name_vars = _variants(obs["name"])
    name_sources = {v["value"]: v["sources"] for v in name_vars}
    variants = {}
    for f in ("price", "period", "description"):
        vs = _variants(obs[f])
        if len(vs) > 1:
            variants[f] = vs

    live = any(not s.startswith("mock:") and not s.startswith("team-kit/") for s in rec["sources"])
    readme = any(s.startswith("team-kit/") for s in rec["sources"])
    origin = "live" if live else "reglament" if readme else "mock"
    if origin == "mock":
        notes.append("только мок стенда, не боевые данные")

    seen = rec["seen"]
    kind = "live" if (seen["live_available"] or seen["live_connected"]) else "mock"
    if seen[f"{kind}_available"]:
        can_self = True
    elif seen[f"{kind}_connected"]:
        can_self = False
        notes.append(f"can_self=false выведено: услуга подключена у абонентов, но ее нет в available_services ({kind})")
    else:
        can_self = None
    if can_self is not None and kind == "mock":
        notes.append("can_self взят из мока")

    # варианты названия без повторов, которые отличаются только регистром и кавычками
    seen_names = {norm_name(name)}
    name_variants = []
    for v in name_vars:
        if norm_name(v["value"]) not in seen_names:
            seen_names.add(norm_name(v["value"]))
            name_variants.append(v["value"])
    is_tariff = any(norm_name(v["value"]) in tariff_names for v in name_vars)
    if is_tariff:
        notes.append("название совпадает с названием тарифа в billing.tariff.tariffPlan: это тариф, а не услуга")

    return {
        "code": rec["code"],
        "alt_codes": [],
        "name": name,
        "short_name": rec["short"][0] if rec["short"] else None,
        "name_variants": name_variants,
        "name_sources": name_sources,
        "kind": "tariff" if is_tariff else "service",
        "price": price,
        "period": period,
        "description": description,
        "can_self": can_self,
        "can_activate": _observed(rec["flags"][kind], False, 1) if can_self else None,
        "can_deactivate": _observed(rec["flags"][kind], True, 2) if can_self else None,
        "origin": origin,
        "seen": dict(seen),
        "variants": variants,
        "kb_mock": rec["kb"],
        "sources": rec["sources"],
        "notes": notes,
    }


ORIGIN_ORDER = {"live": 0, "reglament": 1, "mock": 2}


def merge_same_name(records: list[dict]) -> list[dict]:
    """одно и то же название под разными кодами: оставляем запись из более надежного источника."""
    out: list[dict] = []
    by_name: dict[str, dict] = {}
    for r in records:  # уже отсортированы по надежности
        base = by_name.get(norm_name(r["name"]))
        if base is None:
            by_name[norm_name(r["name"])] = r
            out.append(r)
            continue
        base["alt_codes"].append(r["code"])
        for s in r["sources"]:
            if s not in base["sources"]:
                base["sources"].append(s)
        for n, srcs in r["name_sources"].items():
            base["name_sources"].setdefault(n, [])
            base["name_sources"][n] += [s for s in srcs if s not in base["name_sources"][n]]
        for f in ("price", "period", "description", "can_self", "can_activate", "can_deactivate"):
            if base[f] is None:
                base[f] = r[f]
        for k, v in r["seen"].items():
            base["seen"][k] = base["seen"].get(k, 0) + v
        base["kb_mock"] += [k for k in r["kb_mock"] if k not in base["kb_mock"]]
        base["notes"].append(f"склеено по названию с кодом {r['code']} ({r['origin']})")
    return out


def build(profiles: list[Path], readme: Path, mock_dir: Path) -> tuple[list[dict], dict]:
    lex = Lexicon()
    fios = mock_fios(mock_dir)
    stats = {"profiles": [], "missing": []}
    for p in profiles:
        if p.exists():
            stats["profiles"].append(read_profiles(lex, p, fios))
        else:
            stats["missing"].append(str(p))
    if readme.exists():
        stats["readme_items"] = read_readme(lex, readme)
    else:
        stats["missing"].append(str(readme))
    if mock_dir.exists():
        stats["mock_data_items"] = read_mock_data(lex, mock_dir)
        stats["mock_kb_links"] = read_mock_kb(lex, mock_dir)
    else:
        stats["missing"].append(str(mock_dir))
    records = sorted((finalize(r, lex.tariff_names) for r in lex.recs.values()),
                     key=lambda r: (ORIGIN_ORDER[r["origin"]], r["code"]))
    return merge_same_name(records), stats


def main() -> None:
    ap = argparse.ArgumentParser(description="Сырой словарь услуг из локальных данных стенда")
    ap.add_argument("--profiles", type=Path, nargs="*", default=DEFAULT_PROFILES, help="json со снимками профилей")
    ap.add_argument("--readme", type=Path, default=DEFAULT_README, help="README стенда с кодами услуг")
    ap.add_argument("--mock-dir", type=Path, default=DEFAULT_MOCK, help="папка stand_mock с data.py и kb.py")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()

    records, stats = build(args.profiles, args.readme, args.mock_dir)
    args.out.write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    by_origin = Counter(r["origin"] for r in records)
    by_source: Counter = Counter()
    for r in records:
        for s in {re.sub(r":L?\d+$", "", s) for s in r["sources"]}:
            by_source[s] += 1
    print(f"записей: {len(records)} -> {args.out}")
    print("по происхождению:", ", ".join(f"{k}={v}" for k, v in by_origin.items()))
    print("can_self:", ", ".join(f"{k}={v}" for k, v in Counter(str(r["can_self"]) for r in records).items()))
    print("из них тарифы, а не услуги:", ", ".join(str(r["code"]) for r in records if r["kind"] == "tariff") or "нет")
    for p in stats["profiles"]:
        print(f"  {p['file']}: профилей {p['profiles']}, {'мок' if p['mock'] else 'живой стенд'}")
    print("записей с упоминанием в источнике:")
    for s, n in sorted(by_source.items(), key=lambda kv: (-kv[1], kv[0])):
        print(f"  {n:3d}  {s}")
    flags: Counter = Counter()
    for p in stats["profiles"]:
        flags.update(p["constructor_flags"])
    if flags:
        names = sorted({k for k, _ in flags})
        print("не вошло в словарь (флаги конструктора тарифа без названий):",
              ", ".join(f"{k} (true у {flags[(k, True)]})" for k in names))
    noted = [r for r in records if any("несколько" in n for n in r["notes"])]
    for r in noted:
        print(f"  внимание, код {r['code']} «{r['name']}»: " + "; ".join(n for n in r["notes"] if "несколько" in n))
    for m in stats["missing"]:
        print("нет файла:", m)


if __name__ == "__main__":
    main()
