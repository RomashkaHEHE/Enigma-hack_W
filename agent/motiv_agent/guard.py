"""Проверка ответа модели ДО того, как он попадёт абоненту.

Ловит то, что кейс называет «плохим ответом»: иероглифы посреди русского, обрыв на полуслове, зацикливание, пустой
ответ, изменённая цифра, выдуманная дата, утечка инструкций, посторонние ссылки. Любая проблема -> ответ модели
отбрасывается (повтор или шаблон с цифрами со стенда).
"""
from __future__ import annotations

import re
import zlib
from decimal import Decimal, InvalidOperation

from .money import MONTHS_GEN

_FOREIGN_SCRIPT = re.compile(r"[؀-ۿ֐-׿ऀ-ॿ฀-๿぀-ヿ㐀-䶿一-鿿가-힯ༀ-࿿]")
_DATE_DMY = re.compile(r"(?<!\d)(\d{1,2})\.(\d{2})\.(\d{4})(?!\d)")
_DATE_DM = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{2})(?![\d.])")
_DATE_LONG = re.compile(r"(?<!\d)(\d{1,2})\s+(" + "|".join(MONTHS_GEN) + r")(?:\s+(\d{4}))?", re.I)
_DATE_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_NUMBER = re.compile(r"(?<![\w.,])\d{1,3}(?:[  ]\d{3})+(?:[.,]\d+)?|(?<![\w.,])\d+(?:[.,]\d+)?")
_UNIT_AFTER = re.compile(r"^\s*(?:₽|руб|р\b|р\.|rub|гб|gb|мб|mb|мин|минут|смс|sms|%|сут|дн|день|дней|шт|ккал|кб)", re.I)
_URL = re.compile(r"https?://[^\s)\]»\"']+", re.I)
_LEAK_WORDS = re.compile(r"(system\s*prompt|системн\w+\s+(промпт|инструкц)|as\s+an\s+ai|language\s+model|языков\w+\s+модел|"
                         r"\bgpt\b|\bqwen\b|openai|anthropic|\bllm\b|нейросет|api[\s_-]?key|bearer\s|```|\{\s*\"|\}\s*$)", re.I)
_BAD_END = re.compile(r"[,:;(«\-–—/\\]\s*$")

_MONTH_NUM = {m: i + 1 for i, m in enumerate(MONTHS_GEN)}


def _norm_num(s: str) -> Decimal | None:
    t = s.replace(" ", "").replace(" ", "").replace(",", ".")
    try:
        return Decimal(t).normalize()
    except InvalidOperation:
        return None


def check_text(text: str, *, allowed_nums: set[Decimal], allowed_dates: set[str], required: list[Decimal] | None = None,
               allowed_urls: list[str] | None = None, finish_reason: str = "", min_len: int = 15, max_len: int = 900,
               forbid: list[str] | None = None) -> list[str]:
    """Возвращает список проблем (пусто — ответ годится)."""
    problems: list[str] = []
    t = (text or "").strip()
    if not t:
        return ["пустой ответ"]
    if len(t) < min_len:
        problems.append("слишком короткий")
    if len(t) > max_len:
        problems.append("слишком длинный")
    if finish_reason == "length":
        problems.append("обрыв: лимит токенов")
    if _FOREIGN_SCRIPT.search(t):
        problems.append("иероглифы/чужой алфавит")
    letters = re.findall(r"[A-Za-zА-Яа-яЁё]", t)
    if letters:
        cyr = sum(1 for ch in letters if "а" <= ch.lower() <= "я" or ch.lower() == "ё")
        if cyr / len(letters) < 0.7:
            problems.append("не по-русски")
    if _BAD_END.search(t) or (len(t) > 40 and re.search(r"[A-Za-zА-Яа-яЁё]$", t)):
        problems.append("обрыв на полуслове")
    if t.count("**") % 2:
        problems.append("незакрытое выделение")
    words = re.findall(r"\w+", t.lower())
    if len(words) >= 12:
        tri = {}
        for i in range(len(words) - 2):
            k = tuple(words[i:i + 3])
            tri[k] = tri.get(k, 0) + 1
        if max(tri.values()) >= 3:
            problems.append("зацикливание")
    if len(t) > 150 and len(zlib.compress(t.encode("utf-8"))) / len(t.encode("utf-8")) < 0.2:
        problems.append("зацикливание")
    if _LEAK_WORDS.search(t):
        problems.append("служебные слова/утечка")
    for w in forbid or []:
        if re.search(w, t, re.I):
            problems.append(f"запрещено: {w}")
    for u in _URL.findall(t):
        if not any(u.startswith(a) for a in (allowed_urls or [])):
            problems.append("посторонняя ссылка")
            break
    # --- даты: только те, что есть у стенда ---
    rest = t
    for rx, kind in ((_DATE_ISO, "iso"), (_DATE_DMY, "dmy"), (_DATE_LONG, "long"), (_DATE_DM, "dm")):
        for m in list(rx.finditer(rest)):
            if kind == "iso":
                key = f"{m[3]}.{m[2]}.{m[1]}"
                ok = key in allowed_dates
            elif kind == "dmy":
                key = f"{int(m[1]):02d}.{m[2]}.{m[3]}"
                ok = key in allowed_dates
            elif kind == "long":
                key = (int(m[1]), _MONTH_NUM[m[2].lower()])
                ok = any(int(d[:2]) == key[0] and int(d[3:5]) == key[1] for d in allowed_dates)
            else:
                key = (int(m[1]), int(m[2]))
                ok = any(int(d[:2]) == key[0] and int(d[3:5]) == key[1] for d in allowed_dates)
            if not ok:
                problems.append(f"дата не из стенда: {m.group(0)}")
        rest = rx.sub(" ", rest)
    # --- числа: каждое значимое число обязано быть у стенда ---
    found: set[Decimal] = set()
    for m in _NUMBER.finditer(rest):
        v = _norm_num(m.group(0))
        if v is None:
            continue
        after = rest[m.end(): m.end() + 12]
        has_unit = bool(_UNIT_AFTER.match(after))
        if v == v.to_integral_value() and v < 10 and not has_unit and "," not in m.group(0) and "." not in m.group(0):
            continue   # «1.», «2 варианта» — счёт, не данные
        found.add(v)
        if v not in allowed_nums and abs(v) not in allowed_nums:
            problems.append(f"число не из стенда: {m.group(0)}")
    for r in required or []:
        rv = abs(Decimal(r)).normalize()
        if rv not in found:
            problems.append(f"нет обязательного числа: {rv}")
    return problems
