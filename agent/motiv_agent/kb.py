"""База знаний: запрос к `GET /kb/search` и проверка, что ответ опирается на найденные фрагменты."""
from __future__ import annotations

import re
from dataclasses import dataclass

_SYNTH = re.compile(r"\[\s*синтетическая[^\]]*\]\s*", re.I)
_STOP = {"пожалуйста", "подскажу", "можно", "также", "после", "чтобы", "могу", "нужно", "когда", "который", "которая",
         "этого", "этой", "здесь", "вашего", "ваших", "вашей", "ваша", "ваши", "ваше", "вашем", "вашу", "информации",
         "рекомендую", "советую", "уточню", "кроме", "более", "очень", "статье", "статьи", "статьях", "ответ",
         "вопрос", "вопросу", "подробнее", "точной", "точную", "совсем"}

KB_QUERY = {
    "roaming": "международный роуминг",
    "modem_settings": "раздача интернета точка доступа",
}
# служебные слова вопроса: поиск BM25 по ним находит случайные статьи («сим-карта», «работает»)
_QUERY_STOP = {"работает", "работают", "можно", "ли", "моя", "мой", "моё", "мои", "мне", "меня", "как", "что", "где", "когда", "почему",
               "какой", "какая", "какие", "нужно", "хочу", "хотел", "хотела", "подскажите", "пожалуйста", "скажите", "есть", "это",
               "сим-карта", "сим-карты", "симка", "симки", "симкарта", "карта", "карты", "номер", "номера", "телефон", "телефона",
               "будет", "быть", "если", "или", "для", "при", "вот", "уже", "ещё", "еще", "очень", "просто", "привет", "здравствуйте",
               "добрый", "день", "вечер", "утро", "поездке", "поездка", "поездки", "услуга", "услуги", "включить", "настроить"}


@dataclass
class Fragment:
    title: str
    section: str
    text: str
    score: float


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", _SYNTH.sub("", text or "")).strip()


def to_fragments(results: list[dict], limit: int = 3, max_chars: int = 420) -> list[Fragment]:
    out = []
    for r in results[:limit]:
        t = clean(str(r.get("text") or ""))
        if not t:
            continue
        if len(t) > max_chars:
            t = t[: max_chars].rsplit(" ", 1)[0] + "…"
        out.append(Fragment(clean(str(r.get("title") or "")), clean(str(r.get("section") or "")), t,
                            float(r.get("score") or 0)))
    return out


def build_query(label: str, text: str, history: list[dict]) -> str:
    """Запрос в БЗ: слова намерения + суть сообщения без служебных слов (+ прошлый вопрос абонента для коротких уточнений)."""
    base = KB_QUERY.get(label, "")

    def content(t: str) -> list[str]:
        t = re.sub(r"<[^>]+>|[^\w\s-]", " ", t or "")
        return [w for w in t.split() if len(w) > 2 and w.lower() not in _QUERY_STOP][:8]

    words = content(text)
    if len(words) < 2:
        prev = [h["content"] for h in (history or []) if h.get("role") == "user" and h.get("content")]
        if prev:
            words = content(prev[-1]) + words
    return (base + " " + " ".join(words)).strip()


_APN = re.compile(r"APN|точк\w+\s+доступа", re.I)


def excerpt(fragments: list[Fragment], pattern: re.Pattern = _APN, max_chars: int = 230) -> str:
    """Короткая выдержка по теме (например, настройки APN) из найденных статей — а не весь абзац статьи."""
    for f in fragments:
        m = pattern.search(f.text)
        if not m:
            continue
        start = f.text.rfind(". ", 0, m.start())
        start = 0 if start < 0 else start + 2
        chunk = f.text[start: start + max_chars]
        if len(f.text) - start > max_chars:
            close = chunk.rfind(")")
            chunk = chunk[: close + 1] if close > 60 else chunk.rsplit(" ", 1)[0].rstrip(",;:") + "…"
        return chunk.strip()
    return ""


def _stems(s: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[а-яёa-z]{5,}", (s or "").lower()) if w not in _STOP}


def grounding_ratio(answer: str, fragments: list[Fragment], user_text: str = "") -> float:
    """Доля значимых слов ответа (по основам), которые есть во фрагментах/вопросе/фактах."""
    ans = _stems(answer)
    if not ans:
        return 1.0
    src = set()
    for f in fragments:
        src |= _stems(f.title + " " + f.section + " " + f.text)
    src |= _stems(user_text)
    return len(ans & src) / len(ans)


GROUNDING_MIN = 0.45


def grounded(answer: str, fragments: list[Fragment], user_text: str = "", threshold: float = GROUNDING_MIN) -> bool:
    """Ответ опирается на найденное: большинство значимых слов есть во фрагментах/вопросе (по основам)."""
    return grounding_ratio(answer, fragments, user_text) >= threshold
