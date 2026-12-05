"""Покрытие словаря услуг: какую долю упоминаний услуг в сообщениях абонентов он узнает.

Берет services_raw.json, ищет официальные названия услуг в двух корпусах (реальные обращения с нашими
метками и набор граничных пар), отдельно собирает группы слов рядом с маркерами услуги, которые словарь
не узнал. Пишет coverage.md и coverage.json. Только stdlib, без морфологического анализатора:
основа слова получается обрезкой окончаний.

Словарь с вариантами названий (services.jsonl) подключается через --lexicon: тогда в поиск идут name и aliases.
--no-draft убирает варианты с source=draft, --no-corpus убирает варианты, взятые из тех же сообщений.
--compare считает подряд сырой словарь и словарь с вариантами и дописывает в отчет раздел сравнения.

Запуск: python -X utf8 variants/compass/lexicon/coverage.py --compare
Один режим, без перезаписи общего отчета:
        python -X utf8 variants/compass/lexicon/coverage.py --lexicon variants/compass/lexicon/services.jsonl
        --no-draft --out-dir <папка>
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REAL = HERE.parents[3]
DEFAULT_LEXICON = HERE / "services_raw.json"
DEFAULT_ALIASES = HERE / "services.jsonl"
DEFAULT_MESSAGES = REAL.parent / "messages.csv"
DEFAULT_LABELS = REAL.parent / "submission.csv"
DEFAULT_BOUNDARY = HERE.parent / "eval" / "boundary" / "boundary.jsonl"

CLASS_DISABLE, CLASS_ACTIVATE = "9", "14"
EXPECT_TO_CLASS = {"disable_service": CLASS_DISABLE, "activate_service": CLASS_ACTIVATE}

# маркеры из постановки; убер* и отпиш* добавлены как формы тех же глаголов (убрать, отписать)
NOUN_MARKERS = ("услуг", "подписк", "подписок", "пакет", "опци", "функци")
VERB_MARKERS = ("отключ", "подключ", "убра", "убер", "включ", "отпис", "отпиш")

# запись сокращений кириллицей приводим к виду из названий услуг
EQUIV = {"смс": "sms", "ммс": "mms"}

PREPS = {"на", "от", "с", "со", "за", "по", "в", "во", "к", "ко", "для", "у", "об", "о", "из", "до", "без",
         "при", "про", "под", "над", "вместо"}
LEAD_PREPS = {"на", "от", "с", "со", "за"}  # предлог сразу после маркера остается в цитате
# слова, на которых группа обрывается
CUT = {"и", "а", "но", "или", "что", "чтобы", "чтоб", "если", "хотя", "потому", "так", "как", "это", "то",
       "я", "он", "она", "оно", "они", "его", "ее", "их", "вы", "вам", "вас", "мы", "нам", "ты", "не", "нет",
       "да", "ли", "же", "бы", "уже", "тоже", "только", "больше", "очень", "сейчас", "сегодня", "вчера",
       "завтра", "спасибо", "можно", "нужно", "надо", "могу", "есть", "будет", "ничего", "сам", "сама", "само",
       "выше", "снова", "опять", "почему", "когда", "где", "сколько", "каждый", "каждую"}
CUT_PREFIX = ("котор", "хоте", "хочу", "хотел", "здравств", "добр")
# слова, которые пропускаем в начале группы и на которых обрываем в середине
FILLER = {"мне", "меня", "мной", "пожалуйста", "пжлст", "пож", "эту", "этот", "эти", "эта", "такой", "такую",
          "ваш", "ваша", "вашу", "ваше", "ваши", "вашем", "вашей", "мой", "моя", "мою", "мое", "мои", "моем",
          "свой", "свою", "еще", "раз", "сами", "какой", "какую", "какие", "какая", "какое", "всякие", "всяких"}
# объекты, которые заведомо не услуга; отключается флагом --keep-generic
GENERIC_PREFIX = ("тариф", "номер", "симк", "телефон", "деньг", "баланс")
GENERIC_EXACT = {"сим", "sim"}

ENDINGS = sorted([
    "ями", "ами", "ого", "его", "ому", "ему", "ыми", "ими", "ией", "иях", "иям", "ться", "ите", "ете", "йте",
    "ать", "ять", "еть", "ить", "ают", "яют", "ует", "ает", "ешь", "ой", "ей", "ом", "ем", "ам", "ям", "ах",
    "ях", "ов", "ев", "ия", "ие", "ий", "ии", "ию", "ый", "ая", "яя", "ое", "ее", "ые", "ых", "их", "ую",
    "юю", "ут", "ют", "ат", "ят", "ть", "ла", "ло", "ли", "а", "я", "у", "ю", "ы", "и", "е", "о", "ь", "й"],
    key=len, reverse=True)
ADJ_ENDINGS = ("ый", "ий", "ой", "ая", "яя", "ую", "юю", "ое", "ее", "ые", "ых", "ого", "его", "ому", "ему",
               "ыми", "ими")
VERB_ENDINGS = ("ить", "ать", "ять", "уть", "ыть", "оть", "ться", "тись", "ите", "йте")

_WORD = re.compile(r"[a-zа-я0-9]+")
_SPLIT = re.compile(r"[.,!?;:()\n\r…]+")
_QUOTED = re.compile(r"[«\"“„]([^«»\"“”„]{2,60})[»\"”“]")


def normalize(text: str) -> str:
    """нижний регистр, ё→е, знак рубля словом; пунктуация уходит при разбиении на слова."""
    return (text or "").lower().replace("ё", "е").replace("₽", " руб ")


def stem(word: str) -> str:
    w = EQUIV.get(word, word)
    if len(w) <= 4 or not re.search(r"[а-я]", w):
        return w
    for e in ENDINGS:
        if w.endswith(e) and len(w) - len(e) >= 3:
            return w[: -len(e)]
    return w


def segments(text: str) -> list[list[str]]:
    """сообщение как список отрезков между знаками препинания; отрезок это список слов."""
    return [s for s in (_WORD.findall(part) for part in _SPLIT.split(normalize(text))) if s]


def marker_kind(tok: str) -> str | None:
    if tok.startswith(NOUN_MARKERS):
        return "noun"
    if tok.startswith(VERB_MARKERS):
        return "verb"
    return None


def verb_like(tok: str) -> bool:
    return len(tok) > 4 and tok.endswith(VERB_ENDINGS) and tok != "сеть" and not tok.endswith("ость")


def is_cut(tok: str) -> bool:
    return tok in CUT or tok.startswith(CUT_PREFIX)


# --- словарь ---
def source_class(sources: list[str]) -> str:
    if any(not s.startswith("mock:") and not s.startswith("team-kit/") for s in sources):
        return "live"
    return "reglament" if any(s.startswith("team-kit/") for s in sources) else "mock"


def name_forms(name: str) -> list[str]:
    """полное название без пояснения в скобках и отдельно часть в кавычках, если в ней больше одного слова."""
    forms = [re.sub(r"\([^)]*\)", " ", name)]
    # одно слово из кавычек («Музыка») само по себе слишком общее: ловит «гудок с музыкой»
    forms += [q for q in re.findall(r"«([^»]+)»", name) if len(q.split()) > 1]
    return forms


SOURCES = ("name", "stand", "kb", "user", "corpus", "draft")  # от самого надежного источника формы к догадке
LEVELS = ("code_live", "code_mock", "flag", "null")  # насколько подтвержден код совпавшей записи


def level_of(code, origin: str) -> str:
    if isinstance(code, int) and origin != "unknown":
        return "code_mock" if origin == "mock" else "code_live"
    return "flag" if isinstance(code, str) else "null"


def load_lexicon(path: Path, with_tariffs: bool = False, raw_path: Path = DEFAULT_LEXICON,
                 skip: tuple[str, ...] = ()) -> tuple[list[dict], list[dict], dict[str, set]]:
    """записи, формы названий для поиска и основы, которые встречаются в названиях только одной услуги.

    .json это сырой словарь: в поиск идут все названия из name_sources. .jsonl это словарь с вариантами:
    в поиск идут name и aliases, кроме источников из skip. Происхождение записи (live или mock) для .jsonl
    берется из сырого словаря по коду; у флагов тарифа и записей без кода его нет."""
    aliased = path.suffix == ".jsonl"
    if aliased:
        raw_origin = {r["code"]: r["origin"] for r in json.loads(raw_path.read_text(encoding="utf-8"))}
        items = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    else:
        items = json.loads(path.read_text(encoding="utf-8"))
    records, forms, owners = [], [], defaultdict(set)
    for n, r in enumerate(items, 1):
        code = r["code"]
        if aliased:
            origin = raw_origin.get(code, "unknown") if isinstance(code, int) else "flag" if code else "none"
            aliases = sorted(r.get("aliases") or [], key=lambda a: SOURCES.index(a["source"]))
            names = [(f, origin, "name") for f in name_forms(r["name"] or "")]
            names += [(a["text"], origin, a["source"]) for a in aliases if a["source"] not in skip]
            label = r["name"] or "без названия: " + (aliases[0]["text"] if aliases else "?")
        else:
            origin = r["origin"]
            names = [(f, source_class(src), "name") for name, src in r["name_sources"].items()
                     for f in name_forms(name)]
            label = r["name"]
        rec = {"rid": code if code is not None else f"null#{n}", "code": code, "name": label, "origin": origin,
               "can_self": r.get("can_self"), "level": level_of(code, origin),
               "used": with_tariffs or r.get("kind") != "tariff"}
        records.append(rec)
        if not rec["used"]:
            continue
        seen = set()
        for form, form_origin, source in names:
            toks = [t for seg in segments(form) for t in seg]
            stems = tuple(sorted(stem(t) for t in toks if t not in PREPS))
            if not stems:
                continue
            for t in toks:
                if len(t) >= 4 and t not in PREPS and not t.isdigit() and not t.endswith(ADJ_ENDINGS) \
                        and marker_kind(t) is None:
                    owners[stem(t)].add(rec["rid"])
            if (stems, form_origin) in seen:
                continue
            seen.add((stems, form_origin))
            forms.append({"rid": rec["rid"], "code": code, "name": label, "form": " ".join(form.split()),
                          "stems": stems, "origin": form_origin, "record_origin": origin,
                          "can_self": rec["can_self"], "source": source, "level": rec["level"]})
    distinctive = {s: codes for s, codes in owners.items() if len(codes) == 1}
    return records, forms, distinctive


# --- поиск ---
def find_matches(seg: list[str], forms: list[dict]) -> list[dict]:
    """название найдено, если все его основы стоят в отрезке подряд; предлоги и порядок слов не важны."""
    idx = [i for i, t in enumerate(seg) if t not in PREPS]
    stems = [stem(seg[i]) for i in idx]
    out = []
    for f in forms:
        n = len(f["stems"])
        for k in range(len(stems) - n + 1):
            if tuple(sorted(stems[k:k + n])) == f["stems"]:
                span = set(range(idx[k], idx[k + n - 1] + 1))
                out.append({"rid": f["rid"], "code": f["code"], "name": f["name"], "form": f["form"],
                            "origin": f["origin"], "record_origin": f["record_origin"], "can_self": f["can_self"],
                            "source": f["source"], "level": f["level"], "span": span,
                            "text": " ".join(seg[idx[k]: idx[k + n - 1] + 1])})
    return out


def take_after(seg: list[str], i: int, limit: int) -> list[int]:
    """слова после маркера: пропускаем вводные, держим один предлог в начале, обрываем на границе."""
    j = i + 1
    while j < len(seg) and seg[j] in FILLER:
        j += 1
    picked: list[int] = []
    if j < len(seg) and seg[j] in LEAD_PREPS:
        picked.append(j)
        j += 1
    content = 0
    while j < len(seg) and content < limit:
        t = seg[j]
        if is_cut(t) or t in FILLER or marker_kind(t) or verb_like(t) or (t in PREPS and t not in LEAD_PREPS):
            break
        picked.append(j)
        content += 1
        j += 1
    while picked and seg[picked[-1]] in PREPS:
        picked.pop()
    return picked


def candidates_in(seg: list[str], matched: set[int], distinctive: dict[str, set[int]], keep_generic: bool
                  ) -> tuple[list[dict], int, int]:
    """группы слов у маркеров. Возвращает кандидатов и два счетчика: маркеров всего и маркеров без названия."""
    out, markers, unnamed = [], 0, 0
    for i, tok in enumerate(seg):
        kind = marker_kind(tok)
        if not kind:
            continue
        markers += 1
        if kind == "verb":
            # если рядом стоит слово-маркер (отключить услугу Х), группу соберет оно
            near = seg[max(0, i - 2): i] + seg[i + 1: i + 5]
            if any(marker_kind(t) == "noun" for t in near):
                continue
        picked = take_after(seg, i, 3 if kind == "noun" else 4)
        if not picked and i > 0:
            prev = seg[i - 1]
            ok = not (is_cut(prev) or prev in FILLER or prev in PREPS or marker_kind(prev) or verb_like(prev))
            if ok and (kind == "verb" or prev.endswith(ADJ_ENDINGS)):
                picked = [i - 1]
        if not picked:
            unnamed += 1
            continue
        if matched & set(picked):
            continue  # это название словарь уже узнал
        content = [seg[k] for k in picked if seg[k] not in PREPS]
        if not content:
            unnamed += 1
            continue
        head = content[0]
        if not keep_generic and (head.startswith(GENERIC_PREFIX) or head in GENERIC_EXACT):
            continue
        lo, hi = min(picked + [i]), max(picked + [i])
        near_codes = sorted({c for t in content for c in distinctive.get(stem(t), ())}, key=str)
        first = next(k for k in picked if seg[k] not in PREPS)  # предлог в начале в название группы не идет
        out.append({"key": " ".join(stem(t) for t in content),
                    "words": " ".join(seg[k] for k in picked if k >= first),
                    "phrase": " ".join(seg[lo:hi + 1]), "marker": tok, "marker_kind": kind,
                    "near_codes": near_codes})
    return out, markers, unnamed


def analyze(row: dict, forms: list[dict], distinctive: dict[str, set[int]], keep_generic: bool) -> dict:
    text = row["text"]
    matches, cands, markers, unnamed = [], [], Counter(), 0
    for seg in segments(text):
        found = find_matches(seg, forms)
        matched = set().union(*(m["span"] for m in found)) if found else set()
        for m in found:
            m.pop("span")
            if not any(x["rid"] == m["rid"] and x["text"] == m["text"] for x in matches):
                matches.append(m)
        got, _, miss = candidates_in(seg, matched, distinctive, keep_generic)
        cands += got
        unnamed += miss
        for t in seg:
            if marker_kind(t):
                markers[marker_kind(t)] += 1
    quoted = [q.strip() for q in _QUOTED.findall(text or "")]
    has_marker = bool(markers)
    dict_any = bool(matches)
    dict_live = any(m["origin"] in ("live", "reglament") for m in matches)
    # лучший уровень кода и самый надежный источник среди совпавших форм
    dict_level = min((m["level"] for m in matches), key=LEVELS.index, default=None)
    dict_source = min((m["source"] for m in matches), key=SOURCES.index, default=None)
    if not has_marker:
        status = "no_marker"
    elif dict_any:
        status = "dict"
    elif cands:
        status = "candidate"
    else:
        status = "unnamed"
    return {**row, "has_marker": has_marker, "has_noun_marker": markers["noun"] > 0,
            "has_verb_marker": markers["verb"] > 0, "dict_any": dict_any, "dict_live": dict_live,
            "dict_level": dict_level, "dict_source": dict_source, "matches": matches, "candidates": cands, "unnamed_markers": unnamed, "quoted": quoted,
            "status": status}


# --- корпуса ---
def read_messages(messages: Path, labels: Path) -> list[dict]:
    lab = {}
    if labels.exists():
        with labels.open(encoding="utf-8-sig", newline="") as f:
            lab = {r["id"]: r for r in csv.DictReader(f)}
    with messages.open(encoding="utf-8-sig", newline="") as f:
        return [{"corpus": "messages", "id": r["id"], "text": r["text"],
                 "cls": (lab.get(r["id"]) or {}).get("intent_id", ""),
                 "label": (lab.get(r["id"]) or {}).get("intent_id", "")} for r in csv.DictReader(f)]


def read_boundary(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            c = json.loads(line)
            rows.append({"corpus": "boundary", "id": c["id"], "text": c["message"],
                         "cls": EXPECT_TO_CLASS.get(c["expect"], ""), "label": c["expect"]})
    return rows


def summarize(rows: list[dict]) -> dict:
    def block(rs: list[dict]) -> dict:
        mk = [r for r in rs if r["has_marker"]]
        return {
            "messages": len(rs),
            "with_marker": len(mk),
            "with_noun_marker": sum(r["has_noun_marker"] for r in rs),
            "verb_marker_only": sum(r["has_verb_marker"] and not r["has_noun_marker"] for r in rs),
            "marker_dict_any": sum(r["dict_any"] for r in mk),
            "marker_dict_live": sum(r["dict_live"] for r in mk),
            "marker_dict_level": {lv: sum(r["dict_level"] == lv for r in mk) for lv in LEVELS},
            "marker_dict_source": {s: sum(r["dict_source"] == s for r in mk) for s in SOURCES},
            "marker_candidate": sum(r["status"] == "candidate" for r in mk),
            "marker_unnamed": sum(r["status"] == "unnamed" for r in mk),
            "no_marker": len(rs) - len(mk),
            "no_marker_dict_any": sum(r["dict_any"] for r in rs if not r["has_marker"]),
            "dict_any": sum(r["dict_any"] for r in rs),
            "dict_live": sum(r["dict_live"] for r in rs),
        }
    return {"all": block(rows),
            "class_9": block([r for r in rows if r["cls"] == CLASS_DISABLE]),
            "class_14": block([r for r in rows if r["cls"] == CLASS_ACTIVATE]),
            "other": block([r for r in rows if r["cls"] not in (CLASS_DISABLE, CLASS_ACTIVATE)])}


def group_candidates(rows: list[dict]) -> list[dict]:
    """одинаковые группы слов склеиваем по основам; повтор текста в двух корпусах считаем одним сообщением."""
    groups: dict[str, dict] = {}
    for r in rows:
        for c in r["candidates"]:
            g = groups.setdefault(c["key"], {"key": c["key"], "words": c["words"], "near_codes": set(), "items": [],
                                             "texts": set(), "in_target": False, "real": False})
            g["near_codes"].update(c["near_codes"])
            g["texts"].add(" ".join(normalize(r["text"]).split()))
            g["in_target"] = g["in_target"] or r["cls"] in (CLASS_DISABLE, CLASS_ACTIVATE)
            g["real"] = g["real"] or r["corpus"] == "messages"
            if not any(i["id"] == r["id"] for i in g["items"]):
                g["items"].append({"id": r["id"], "corpus": r["corpus"], "cls": r["cls"], "label": r["label"],
                                   "phrase": c["phrase"], "quote": r["text"]})
    out = []
    for g in groups.values():
        out.append({"key": g["key"], "words": g["words"], "messages": len(g["texts"]),
                    "in_target_class": g["in_target"], "in_real_messages": g["real"],
                    "near_codes": sorted(g["near_codes"], key=str), "items": g["items"]})
    # частые выше; при равенстве сначала классы 9 и 14, потом реальные обращения
    out.sort(key=lambda g: (-g["messages"], not g["in_target_class"], not g["in_real_messages"], g["items"][0]["id"]))
    return out


# --- отчет ---
def pct(a: int, b: int) -> str:
    return f"{a} из {b} ({100 * a / b:.0f}%)" if b else "0 из 0"


def cut(text: str, n: int = 110) -> str:
    t = " ".join((text or "").split()).replace("|", "/")
    return t if len(t) <= n else t[: n - 1] + "…"


CORPUS_TITLE = {"messages": "Реальные обращения (messages.csv, метки из submission.csv)",
                "boundary": "Граничные пары (boundary.jsonl, поле expect)"}
ROW_TITLE = {"all": "все сообщения", "class_9": "класс 9, отключить", "class_14": "класс 14, подключить",
             "other": "остальные классы"}


def hit_codes(matches: list[dict]) -> str:
    return ", ".join(dict.fromkeys("без кода" if m["code"] is None else str(m["code"]) for m in matches)) or "нет"


def render(result: dict, top: int) -> str:
    L: list[str] = []
    lex = result["lexicon"]
    if lex["aliased"]:
        what = ("официальное название и варианты из aliases ("
                + ", ".join(f"{s}: {n}" for s, n in lex["forms_by_source"].items() if n)
                + ("; пропущены источники: " + ", ".join(lex["skip"]) if lex["skip"] else "") + "). ")
    else:
        what = "полное название без пояснения в скобках, часть в кавычках и варианты из других источников. "
    L += ["# Покрытие словаря услуг", "",
          f"Словарь: {lex['records']} записей из `{lex['file']}`, из них {lex['records_mock_only']} есть только "
          f"в моке стенда. В поиске участвуют {lex['records_used']} записей (тарифы пропущены) и {lex['forms']} форм "
          f"названий: {what}"
          "Сокращения биллинга (МИ, ВКД, ПЕРВ) в поиск не входят.", "",
          "Название считается найденным, когда все его слова стоят в сообщении подряд, между знаками препинания. "
          "Слова сравниваются по основе (обрезка окончаний), предлоги и порядок слов не учитываются, «смс» и «ммс» "
          "приравнены к SMS и MMS. Морфологический анализатор не подключался, поэтому чередования в основе "
          "(гудок и гудка) не ловятся.", "",
          "Упоминанием услуги по маркерам считается сообщение, где есть слово на "
          + ", ".join(f"`{m}*`" for m in NOUN_MARKERS) + " или глагол на "
          + ", ".join(f"`{m}*`" for m in VERB_MARKERS) + ". Формы `убер*`, `отпиш*` и `подписок` добавлены к списку "
          "из постановки как формы тех же слов. Глагольные маркеры шумят: под них попадает «подключить тариф» и "
          "«нет подключения к интернету», поэтому рядом показан счет только по словам-маркерам.", ""]

    L += ["## Главные цифры", ""]
    for name in result["corpora"]:
        s = result["corpora"][name]["summary"]
        a = s["all"]
        L += [f"**{CORPUS_TITLE[name]}.** Маркер услуги есть в {pct(a['with_marker'], a['messages'])} сообщений. "
              f"Словарь узнал услугу в {pct(a['marker_dict_any'], a['with_marker'])} из них, а без записей, которые "
              f"есть только в моке, в {pct(a['marker_dict_live'], a['with_marker'])}. Среди сообщений с маркером "
              f"словарь узнал: класс 9, {pct(s['class_9']['marker_dict_any'], s['class_9']['with_marker'])}; "
              f"класс 14, {pct(s['class_14']['marker_dict_any'], s['class_14']['with_marker'])}.", ""]
    L += ["Метки в `submission.csv` это наши ответы классификатора, а не эталон, поэтому состав классов 9 и 14 в "
          "реальных обращениях приблизительный. В граничных парах класс взят из эталонного поля `expect`. "
          f"Одинаковых текстов в двух корпусах: {result['duplicate_texts']}; при подсчете кандидатов такой текст "
          "считается одним сообщением.", ""]

    for name in result["corpora"]:
        s = result["corpora"][name]["summary"]
        L += [f"## {CORPUS_TITLE[name]}", "",
              "| Группа | Сообщений | С маркером | из них слово-маркер | только глагол | Словарь узнал | без мока "
              "| Есть кандидат вне словаря | Маркер без названия | Без маркера | из них словарь узнал |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
        for key in ("all", "class_9", "class_14", "other"):
            b = s[key]
            L.append(f"| {ROW_TITLE[key]} | {b['messages']} | {b['with_marker']} | {b['with_noun_marker']} | "
                     f"{b['verb_marker_only']} | {pct(b['marker_dict_any'], b['with_marker'])} | "
                     f"{pct(b['marker_dict_live'], b['with_marker'])} | {b['marker_candidate']} | "
                     f"{b['marker_unnamed']} | {b['no_marker']} | {b['no_marker_dict_any']} |")
        L += ["", "«Словарь узнал», «есть кандидат» и «маркер без названия» считаются среди сообщений с маркером "
              "и в сумме дают их число: сначала проверяется словарь, потом кандидаты.", ""]

    L += ["## Какие записи словаря сработали", "",
          "| Код | Услуга | Источник записи | Сам абонент | messages | boundary | Пример |", "|---|---|---|---|---|---|---|"]
    for h in result["record_hits"]:
        can = {True: "да", False: "нет", None: "?"}[h["can_self"]]
        code = "нет" if h["code"] is None else h["code"]
        L.append(f"| {code} | {h['name']} | {h['record_origin']} | {can} | {h['messages']} | {h['boundary']} | "
                 f"{h['example_id']}: {cut(h['example'], 70)} |")
    L += ["", f"Ни разу не встретились {len(result['records_never_matched'])} записей: "
          + ", ".join(f"{'без кода' if r['code'] is None else r['code']} «{r['name']}»"
                      for r in result["records_never_matched"]) + ".", ""]

    L += ["## Кандидаты в услуги, которых нет в словаре", "",
          f"Разных групп слов: {len(result['candidates'])}. Группы склеены по основам слов. Колонка «близко к» "
          "показывает запись словаря, с которой у группы есть общее редкое слово: это подсказка для проверки, а "
          "не совпадение. Объекты, которые заведомо не услуга (тариф, номер, сим, телефон, деньги, баланс), убраны.",
          "", f"### Топ {top}: сначала частые, при равенстве классы 9 и 14, потом реальные обращения", "",
          "| Группа слов | Сообщений | Близко к | id | Класс | Цитата |", "|---|---|---|---|---|---|"]
    for g in result["candidates"][:top]:
        it = g["items"][0]
        L.append(f"| {g['words']} | {g['messages']} | {', '.join(map(str, g['near_codes'])) or 'нет'} | "
                 f"{', '.join(i['id'] for i in g['items'])} | {it['cls'] or it['label']} | {cut(it['quote'])} |")
    for title, flt in (("### Все кандидаты из классов 9 и 14", True), ("### Кандидаты из остальных классов", False)):
        L += ["", title, "", "| Группа слов | Вместе с маркером | Близко к | id | Класс | Цитата |",
              "|---|---|---|---|---|---|"]
        for g in result["candidates"]:
            for it in g["items"]:
                if (it["cls"] in (CLASS_DISABLE, CLASS_ACTIVATE)) == flt:
                    L.append(f"| {g['words']} | {it['phrase']} | {', '.join(map(str, g['near_codes'])) or 'нет'} | "
                             f"{it['id']} | {it['cls'] or it['label']} | {cut(it['quote'])} |")

    L += ["", "## Классы 9 и 14, где маркеров нет или услуга не названа", "",
          "Эти сообщения словарь и маркеры пропускают целиком. Здесь стоит искать новые маркеры и разговорные "
          "названия.", "", "| id | Класс | Что случилось | Словарь | Сообщение |", "|---|---|---|---|---|"]
    for r in result["target_gaps"]:
        what = {"no_marker": "нет маркера", "unnamed": "маркер есть, услуга не названа"}[r["status"]]
        L.append(f"| {r['id']} | {r['cls']} | {what} | {hit_codes(r['matches'])} | {cut(r['text'])} |")

    L += ["", "## Названия в кавычках", "",
          "То, что абоненты сами взяли в кавычки. Это самый чистый признак названия услуги.", "",
          "| id | В кавычках | Словарь |", "|---|---|---|"]
    for q in result["quoted"]:
        L.append(f"| {q['id']} | {q['quoted']} | {q['codes'] or 'нет'} |")
    L.append("")
    return "\n".join(L)


# --- расчет одного режима и сравнение режимов ---
def evaluate(path: Path, lexicon: tuple, corpora: dict[str, list[dict]], skip: tuple[str, ...], settings: dict
             ) -> dict:
    records, forms, distinctive = lexicon
    by_source = Counter(f["source"] for f in forms)
    used = {f["rid"] for f in forms}
    result = {"lexicon": {"file": path.name, "aliased": path.suffix == ".jsonl", "skip": list(skip),
                          "records": len(records),
                          "records_mock_only": sum(r["origin"] == "mock" for r in records),
                          "records_used": len(used), "forms": len(forms),
                          "forms_by_source": {s: by_source[s] for s in SOURCES}},
              "settings": settings, "corpora": {}}
    all_rows: list[dict] = []
    for name, rows in corpora.items():
        done = [analyze(r, forms, distinctive, settings["keep_generic"]) for r in rows]
        all_rows += done
        result["corpora"][name] = {"summary": summarize(done), "messages": done}

    hits: dict = {}
    for r in all_rows:
        for rid in dict.fromkeys(m["rid"] for m in r["matches"]):
            m = next(x for x in r["matches"] if x["rid"] == rid)
            h = hits.setdefault(rid, {"code": m["code"], "name": m["name"], "record_origin": m["record_origin"],
                                      "can_self": m["can_self"], "messages": 0, "boundary": 0,
                                      "example_id": r["id"], "example": r["text"]})
            h[r["corpus"]] += 1
    result["record_hits"] = sorted(hits.values(), key=lambda h: -(h["messages"] + h["boundary"]))
    result["records_never_matched"] = [{"code": r["code"], "name": r["name"]} for r in records
                                       if r["rid"] in used and r["rid"] not in hits]
    texts = Counter(" ".join(normalize(r["text"]).split()) for r in all_rows)
    result["duplicate_texts"] = sum(1 for n in texts.values() if n > 1)
    result["candidates"] = group_candidates(all_rows)
    result["target_gaps"] = [{k: r[k] for k in ("id", "corpus", "cls", "label", "status", "text", "matches")}
                             for r in all_rows
                             if r["cls"] in (CLASS_DISABLE, CLASS_ACTIVATE) and r["status"] in ("no_marker", "unnamed")]
    result["quoted"] = [{"id": r["id"], "quoted": q,
                         "codes": ", ".join(sorted({str(m["rid"]) for seg in segments(q)
                                                    for m in find_matches(seg, forms)}))}
                        for r in all_rows for q in r["quoted"]]
    return result


MODES = (("raw", "сырой словарь, только официальные названия", ()),
         ("no_draft", "с aliases без draft (name, stand, corpus)", ("draft",)),
         ("full", "с aliases вместе с draft", ()),
         ("no_corpus", "справочно: с aliases без corpus (name, stand, draft)", ("corpus",)))


def compare(aliases: Path, raw_path: Path, corpora: dict[str, list[dict]], settings: dict) -> dict:
    """четыре прогона подряд: сырой словарь и словарь с вариантами при разных наборах источников."""
    items = [json.loads(line) for line in aliases.read_text(encoding="utf-8").splitlines() if line.strip()]
    runs = {}
    for key, _, skip in MODES:
        path = raw_path if key == "raw" else aliases
        lexicon = load_lexicon(path, settings["with_tariffs"], raw_path, skip)
        res = evaluate(path, lexicon, corpora, skip, settings)
        runs[key] = (res, {r["id"]: r for c in res["corpora"].values() for r in c["messages"]}, lexicon[0])

    def gained(better: str, worse: str) -> list[dict]:
        """сообщения, которые узнаны в одном режиме и не узнаны в другом."""
        return [{"id": i, "corpus": r["corpus"], "cls": r["cls"] or r["label"], "has_marker": r["has_marker"],
                 "forms": sorted({m["form"] for m in r["matches"]}), "text": r["text"]}
                for i, r in runs[better][1].items() if r["dict_any"] and not runs[worse][1][i]["dict_any"]]

    full, full_rows, full_records = runs["full"]
    alias_sources = Counter(a["source"] for x in items for a in x.get("aliases") or [])
    return {
        "file": aliases.name,
        "records": len(items),
        "records_by_level": {lv: sum(r["level"] == lv for r in full_records if r["used"]) for lv in LEVELS},
        "aliases_by_source": {s: alias_sources[s] for s in SOURCES[1:]},
        "modes": [{"key": key, "title": title, "lexicon": runs[key][0]["lexicon"],
                   "summary": {n: c["summary"] for n, c in runs[key][0]["corpora"].items()},
                   "recognized": [i for i, r in runs[key][1].items() if r["dict_any"]]} for key, title, _ in MODES],
        "only_draft": gained("full", "no_draft"),
        "only_corpus": gained("full", "no_corpus"),
        "no_code": [{"id": i, "corpus": r["corpus"], "cls": r["cls"] or r["label"], "level": r["dict_level"],
                     "has_marker": r["has_marker"], "text": r["text"],
                     "matches": [{"form": m["form"], "source": m["source"], "code": m["code"], "name": m["name"]}
                                 for m in r["matches"]]}
                    for i, r in full_rows.items() if r["dict_level"] in ("flag", "null")],
        "candidates": full["candidates"],
        "target_gaps": full["target_gaps"],
    }


def num(a: int, b: int) -> str:
    return f"{a} ({100 * a / b:.0f}%)" if b else "0"


def render_compare(cmp: dict) -> str:
    lv, src = cmp["records_by_level"], cmp["aliases_by_source"]
    L = ["## Сравнение режимов: словарь с вариантами названий", "",
         f"Словарь с вариантами: `{cmp['file']}`, записей {cmp['records']}. Из них с кодом стенда {lv['code_live']}, "
         f"с кодом только из мока {lv['code_mock']}, флагов конструктора тарифа {lv['flag']} (код это имя флага, "
         f"не подтвержден), без кода {lv['null']} (`code: null`, в данных стенда не найдено). Вариантов в aliases: "
         + ", ".join(f"{s} {n}" for s, n in src.items()) + ".", "",
         "Режимы: сырой словарь (как в разделах выше), словарь с aliases без draft, словарь с aliases вместе с "
         "draft. Четвертая строка справочная: aliases без corpus-вариантов.", "",
         "**Как читать.** Corpus-варианты взяты из тех же сообщений, на которых считается покрытие. Рост покрытия "
         "от них ожидаем и ничего не доказывает: это проверка того, что вариант записан и ищется, а не оценка "
         "качества словаря. Честная оценка возможна только на обращениях, которых при сборке словаря не видели. "
         "Набор boundary к тому же написан вручную, а не собран из обращений.", ""]
    for name in cmp["modes"][0]["summary"]:
        L += [f"### {CORPUS_TITLE[name]}", "",
              "| Режим | Форм в поиске | С маркером | Словарь узнал | код стенда | код только из мока | флаг тарифа "
              "| code: null | Класс 9 | Класс 14 | Кандидат вне словаря | Маркер без названия | Узнал без маркера |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for m in cmp["modes"]:
            s = m["summary"][name]
            a, d = s["all"], s["all"]["marker_dict_level"]
            L.append(f"| {m['title']} | {m['lexicon']['forms']} | {a['with_marker']} | "
                     f"{num(a['marker_dict_any'], a['with_marker'])} | {d['code_live']} | {d['code_mock']} | "
                     f"{d['flag']} | {d['null']} | "
                     f"{s['class_9']['marker_dict_any']} из {s['class_9']['with_marker']} | "
                     f"{s['class_14']['marker_dict_any']} из {s['class_14']['with_marker']} | "
                     f"{a['marker_candidate']} | {a['marker_unnamed']} | {a['no_marker_dict_any']} |")
        L.append("")
    L += ["«Словарь узнал» считается среди сообщений с маркером. Колонки «код стенда», «код только из мока», «флаг "
          "тарифа» и `code: null` делят узнанные сообщения по лучшей из совпавших записей и в сумме дают «словарь "
          "узнал». Узнать вариант из записи без кода значит узнать название, но не услугу стенда: отвечать по "
          "такой записи нечем.", ""]

    full = next(m for m in cmp["modes"] if m["key"] == "full")
    by = Counter()
    for s in full["summary"].values():
        by.update(s["all"]["marker_dict_source"])
    L += ["В режиме с draft узнанные сообщения с маркером по самому надежному источнику совпавшей формы: "
          + ", ".join(f"{s} {by[s]}" for s in SOURCES) + ".", ""]

    def ids(items: list[dict]) -> str:
        return ", ".join(i["id"] for i in items) or "нет"

    od, oc = cmp["only_draft"], cmp["only_corpus"]
    L.append(f"Только благодаря draft-вариантам узнано сообщений: {len(od)}"
             + (f" ({ids(od)})." if od else ". При сборке словаря каждый вариант, который нашелся в этих сообщениях, "
                "записан как corpus, поэтому draft-вариантам здесь совпадать не с чем. Их пользу покажут только "
                "новые обращения."))
    L += ["", f"Только благодаря corpus-вариантам узнано сообщений: {len(oc)} ({ids(oc)}).", ""]

    L += ["### Название узнано, но кода стенда нет", "",
          "Режим с draft. Совпала только запись-флаг тарифа или запись с `code: null`.", "",
          "| id | Класс | Маркер | Совпавший вариант | Источник | Запись | Сообщение |", "|---|---|---|---|---|---|---|"]
    for r in cmp["no_code"]:
        m = r["matches"][0]
        rec = "code: null" if m["code"] is None else f"флаг {m['code']}"
        L.append(f"| {r['id']} | {r['cls']} | {'да' if r['has_marker'] else 'нет'} | "
                 f"{'; '.join(dict.fromkeys(x['form'] for x in r['matches']))} | {m['source']} | {rec} | "
                 f"{cut(r['text'], 80)} |")

    L += ["", "### Оставшиеся нераспознанные кандидаты", "",
          f"Режим с draft. Групп слов у маркеров, которые словарь не узнал: {len(cmp['candidates'])}.", "",
          "| Группа слов | Вместе с маркером | id | Класс | Цитата |", "|---|---|---|---|---|"]
    for g in cmp["candidates"]:
        for it in g["items"]:
            L.append(f"| {g['words']} | {it['phrase']} | {it['id']} | {it['cls'] or it['label']} | "
                     f"{cut(it['quote'])} |")

    L += ["", "### Классы 9 и 14, где маркеров нет или услуга не названа", "", "Режим с draft.", "",
          "| id | Класс | Что случилось | Словарь | Сообщение |", "|---|---|---|---|---|"]
    for r in cmp["target_gaps"]:
        what = {"no_marker": "нет маркера", "unnamed": "маркер есть, услуга не названа"}[r["status"]]
        L.append(f"| {r['id']} | {r['cls']} | {what} | {hit_codes(r['matches'])} | {cut(r['text'])} |")
    L.append("")
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser(description="Покрытие словаря услуг на сообщениях абонентов")
    ap.add_argument("--lexicon", type=Path, default=DEFAULT_LEXICON,
                    help="services_raw.json или services.jsonl с вариантами названий")
    ap.add_argument("--raw", type=Path, default=DEFAULT_LEXICON,
                    help="сырой словарь: происхождение записей для .jsonl и база для --compare")
    ap.add_argument("--no-draft", action="store_true", help="не брать варианты с source=draft")
    ap.add_argument("--no-corpus", action="store_true", help="не брать варианты с source=corpus")
    ap.add_argument("--compare", type=Path, nargs="?", const=DEFAULT_ALIASES, default=None,
                    help="дописать сравнение режимов для словаря с вариантами (по умолчанию services.jsonl)")
    ap.add_argument("--messages", type=Path, default=DEFAULT_MESSAGES)
    ap.add_argument("--labels", type=Path, default=DEFAULT_LABELS)
    ap.add_argument("--boundary", type=Path, default=DEFAULT_BOUNDARY)
    ap.add_argument("--corpus", choices=["all", "messages", "boundary"], default="all")
    ap.add_argument("--out-dir", type=Path, default=HERE)
    ap.add_argument("--top", type=int, default=10, help="сколько кандидатов показать в верхней таблице")
    ap.add_argument("--with-tariffs", action="store_true", help="искать и записи, помеченные как тариф")
    ap.add_argument("--keep-generic", action="store_true", help="не убирать объекты вроде «тариф» и «номер»")
    args = ap.parse_args()

    skip = tuple(s for s, off in (("draft", args.no_draft), ("corpus", args.no_corpus)) if off)
    if skip and args.lexicon.suffix != ".jsonl":
        ap.error("--no-draft и --no-corpus работают только со словарем .jsonl (--lexicon services.jsonl)")
    corpora = {}
    if args.corpus in ("all", "messages"):
        corpora["messages"] = read_messages(args.messages, args.labels)
    if args.corpus in ("all", "boundary"):
        corpora["boundary"] = read_boundary(args.boundary)

    settings = {"noun_markers": NOUN_MARKERS, "verb_markers": VERB_MARKERS, "morphology": "stdlib stem",
                "with_tariffs": args.with_tariffs, "keep_generic": args.keep_generic}
    lexicon = load_lexicon(args.lexicon, args.with_tariffs, args.raw, skip)
    result = evaluate(args.lexicon, lexicon, corpora, skip, settings)
    report = render(result, args.top)
    if args.compare:
        result["compare"] = compare(args.compare, args.raw, corpora, settings)
        report += "\n" + render_compare(result["compare"])

    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "coverage.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                                encoding="utf-8")
    (args.out_dir / "coverage.md").write_text(report, encoding="utf-8")

    lex = result["lexicon"]
    print(f"словарь {lex['file']}: форм {lex['forms']} ("
          + ", ".join(f"{s} {n}" for s, n in lex["forms_by_source"].items() if n)
          + (f"; без {', '.join(skip)}" if skip else "") + ")")
    for name in result["corpora"]:
        s = result["corpora"][name]["summary"]
        print(f"[{name}]")
        d = s["all"]["marker_dict_level"]
        print("  узнанные с маркером по записи: " + ", ".join(f"{lv} {d[lv]}" for lv in LEVELS))
        for key in ("all", "class_9", "class_14"):
            b = s[key]
            print(f"  {ROW_TITLE[key]}: сообщений {b['messages']}, с маркером {b['with_marker']}, словарь узнал "
                  f"{pct(b['marker_dict_any'], b['with_marker'])}, без мока {pct(b['marker_dict_live'], b['with_marker'])}, "
                  f"кандидат {b['marker_candidate']}, без названия {b['marker_unnamed']}, без маркера {b['no_marker']}")
    print(f"кандидатов вне словаря: {len(result['candidates'])}; топ {args.top}:")
    for g in result["candidates"][:args.top]:
        print(f"  {g['messages']}  {g['words']}  [{', '.join(i['id'] for i in g['items'])}]")
    if args.compare:
        print("сравнение режимов (узнал среди сообщений с маркером):")
        for m in result["compare"]["modes"]:
            cells = [f"{n} {pct(s['all']['marker_dict_any'], s['all']['with_marker'])}"
                     for n, s in m["summary"].items()]
            print(f"  {m['title']}: форм {m['lexicon']['forms']}; " + "; ".join(cells))
    print("отчет:", args.out_dir / "coverage.md", "и coverage.json")


if __name__ == "__main__":
    main()
