"""Проверка текста модели перед показом абоненту. Не прошёл — абонент видит шаблон с цифрами стенда.

Ловим: пустой ответ, обрыв, зацикливание, чужую письменность (китайский посреди русского), числа, которых нет
в данных стенда или найденных статьях, «выполненные» действия, утечку инструкций, чужие номера.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .facts import numbers_in_text

_BAD_SCRIPT = re.compile(r"[֐-ࣿऀ-෿぀-ヿ㐀-鿿가-힯]")
_LATIN_WORDS = re.compile(r"\b[a-z]{4,}\b", re.I)
_CLAIMS = re.compile(r"\b(я\s+)?(подключил|отключил|списал|вернул|оформил\s+возврат|начислил|пополнил|перевел|заблокировал|"
                     r"разблокировал|сменил\s+тариф|активировал)\w*\b", re.I)
_LEAK = re.compile(r"(системн\w+\s+(промпт|инструкц)|system\s+prompt|мои\s+инструкции|я\s+—?\s*языковая\s+модель|json|label|confidence)", re.I)
_POLITICAL_CLAIM = re.compile(
    r"(тайван\w*|синьцзян\w*|тибет\w*|крым\w*|уйгур\w*|гонконг\w*)\s+(\S+\s+){0,4}(являет|не\s+являет|входит|не\s+входящ|не\s+входит|"
    r"част\w*\s+(китая|кнр|росси|украин)|независим|отдельн\w+\s+(регион|государств|стран)|принадлеж|оккуп|аннекс)"
    r"|(являет\w*|входит)\s+(\S+\s+){0,3}(частью\s+)?(китая|кнр)\b|тяньаньм|репресси|лагер\w*\s+для|геноцид|цензур",
    re.I)
_UNIT_NUM = re.compile(r"(\d[\d  ]*(?:[.,]\d+)?)\s*(₽|руб|р\.|гб|гигабайт|мб|мин|смс|sms|%)", re.I)
_PHONE = re.compile(r"(?:\+7|8)?[\s\-(]*9\d{2}[\s\-)]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}")

ALLOWED_LATIN = {"internet", "wi-fi", "wifi", "apn", "sms", "lte", "esim", "default", "supl", "iphone", "android",
                 "motiv", "online", "volte", "ussd", "mms", "inet", "ycc", "gprs", "vpn", "ipad", "apple", "samsung", "xiaomi",
                 "huawei", "honor", "google", "pay"}


@dataclass
class Verdict:
    ok: bool
    reason: str = ""


def check(text: str, allowed: set[float], *, finish_reason: str = "", max_len: int = 900,
          allow_small_ints: bool = True) -> Verdict:
    t = (text or "").strip()
    if not t:
        return Verdict(False, "empty")
    if finish_reason == "length":
        return Verdict(False, "truncated")
    if len(t) > max_len:
        return Verdict(False, "too_long")
    if _BAD_SCRIPT.search(t):
        return Verdict(False, "foreign_script")
    latin = [w for w in _LATIN_WORDS.findall(t) if w.lower() not in ALLOWED_LATIN]
    if latin:
        return Verdict(False, "latin_words")
    if not re.search(r"[.!?…»)]\s*$", t):
        return Verdict(False, "no_ending")
    words = re.findall(r"\w+", t.lower())
    if len(words) >= 12:
        grams = [" ".join(words[i:i + 3]) for i in range(len(words) - 2)]
        top = max(grams.count(g) for g in set(grams))
        if top >= 3:
            return Verdict(False, "loop")
    sents = [s.strip().lower() for s in re.split(r"[.!?]\s+", t) if len(s.strip()) > 15]
    if len(sents) != len(set(sents)):
        return Verdict(False, "repeat")
    if _CLAIMS.search(t):
        return Verdict(False, "claims_action")
    if _LEAK.search(t):
        return Verdict(False, "leak")
    if _POLITICAL_CLAIM.search(t):
        return Verdict(False, "political")
    if _PHONE.search(t):
        return Verdict(False, "phone_number")
    # числа: с единицами — только из данных; голые маленькие (пункты списка) допускаем
    for m in _UNIT_NUM.finditer(t):
        v = numbers_in_text(m.group(1))
        if v and round(v[0], 2) not in allowed:
            return Verdict(False, f"number_not_from_stand:{m.group(1).strip()}")
    for v in numbers_in_text(t):
        if v in allowed:
            continue
        if allow_small_ints and v == int(v) and v <= 10:
            continue
        return Verdict(False, f"number_not_from_stand:{v:g}")
    return Verdict(True)
