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

# Ссылки для причин 1 и 2.
# WHITELIST_URL — из статьи «Белые списки» базы знаний стенда (/kb/search «белые списки», проверено 05.12.2026).
# COOLING_CHECK_URL — ЗАГЛУШКА (главная сайта): в базе знаний адреса капчи нет, заменить на страницу проверки Мотива.
WHITELIST_URL = _env("WHITELIST_URL", "https://whitelist.motivtelecom.ru/")
COOLING_CHECK_URL = _env("COOLING_CHECK_URL", "https://motivtelecom.ru/")
# Точка доступа — из статьи «Мобильный Интернет» базы знаний стенда (05.12.2026)
APN_NAME = _env("APN_NAME", "inet.ycc.ru")

# Режим отладки: служебное событие {"type":"meta"} в конце ответа (тема, намерение, маршрут, вызовы модели и стенда).
# AGENT_DEBUG_EVENTS=1 — всегда; иначе по заголовку X-Debug-Events: 1, если он не запрещён (AGENT_DEBUG_HEADER=0 в проде).
# Секретов и данных профиля в meta нет: только метки, времена, токены и стоимость.
DEBUG_EVENTS = _env("AGENT_DEBUG_EVENTS", "0") == "1"
DEBUG_HEADER_ALLOWED = _env("AGENT_DEBUG_HEADER", "0") == "1"
# /classify — служебный метод для перекрёстной оценки: вызывает модель без входа абонента, поэтому по умолчанию выключен
CLASSIFY_ENDPOINT = _env("AGENT_CLASSIFY_ENDPOINT", "0") == "1"

# Доступ команды к стенду — только для шлюза входа /stand/oauth/token. Агенту для чтения он не нужен.
CLIENT_ID = _env("CLIENT_ID")
CLIENT_SECRET = _env("CLIENT_SECRET")

USER_AGENT = "motiv-agent/0.2"
