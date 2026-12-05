"""Настройки из окружения. Секреты в код и в Git не попадают."""
from __future__ import annotations

import json
import os


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


STAND_URL = _env("STAND_URL", "http://localhost:8102").rstrip("/")
STAND_TIMEOUT = float(_env("STAND_TIMEOUT", "8"))

LLM_BASE_URL = _env("LLM_BASE_URL").rstrip("/")
LLM_API_KEY = _env("LLM_API_KEY")
# Первая ступень классификатора (дешёвая MoE-модель). Меняется в конфиге.
LLM_MODEL = _env("LLM_MODEL") or "qwen/qwen4-35b-a3b"
# Вторая ступень: только для неуверенных ответов первой ступени. Пусто — каскад выключен.
LLM_ESCALATION_MODEL = _env("LLM_ESCALATION_MODEL")
# Страховка от хвоста задержки: если первая ступень молчит дольше HEDGE_AFTER секунд, параллельно спрашиваем эту модель
LLM_HEDGE_MODEL = _env("LLM_HEDGE_MODEL", "mistralai/mistral-small-3.2-24b-instruct")
HEDGE_AFTER = float(_env("HEDGE_AFTER", "1.8"))
# Модель для формулировок (ответ по базе знаний, граница темы, резюме оператору). По умолчанию — та же.
LLM_WRITER_MODEL = _env("LLM_WRITER_MODEL") or LLM_MODEL
# Доп. параметры запроса JSON-строкой. По умолчанию выключаем рассуждения: иначе Qwen4 тратит лимит на reasoning.
LLM_EXTRA_BODY = json.loads(_env("LLM_EXTRA_BODY") or '{"reasoning": {"effort": "none"}}')
LLM_TIMEOUT = float(_env("LLM_TIMEOUT", "4.5"))
LLM_CLASSIFY_TIMEOUT = float(_env("LLM_CLASSIFY_TIMEOUT", "4"))
# Порог уверенности, ниже которого включается вторая ступень
ESCALATE_BELOW = float(_env("ESCALATE_BELOW", "0.6"))
# Первая ступень на правилах: уверенные случаи без вызова модели (1 — вкл.)
RULES_FIRST = _env("RULES_FIRST", "1") == "1"

# Ссылки для причин 1 и 2. Реальных адресов в комплекте и в базе знаний стенда нет.
# WHITELIST_URL пустой → вместо ссылки кнопка-вопрос, ответ на который собирается из статьи «Белые списки» базы знаний.
# COOLING_CHECK_URL — ЗАГЛУШКА (главная сайта), заменить на страницу капчи Мотива.
WHITELIST_URL = _env("WHITELIST_URL")
COOLING_CHECK_URL = _env("COOLING_CHECK_URL", "https://motivtelecom.ru/")
# Точка доступа — из статьи «Мобильный Интернет» базы знаний стенда (05.12.2026)
APN_NAME = _env("APN_NAME", "inet.ycc.ru")

# Отдавать служебное событие {"type":"meta"} (тема, намерение, маршрут, стоимость). Приложение его игнорирует.
DEBUG_EVENTS = _env("AGENT_DEBUG_EVENTS", "0") == "1"

USER_AGENT = "motiv-agent/0.1"
