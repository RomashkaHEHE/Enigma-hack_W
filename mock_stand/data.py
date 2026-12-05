"""Тестовые абоненты мока стенда.

Профили — снимки GET /profile учебного стенда от 05.12.2026 (абоненты 9000000001–9000000011, данные вымышленные
организаторами). Если стенд недоступен, мок отдаёт эти же данные и ведёт себя по контракту team-kit/README.md.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

PASSWORD = "motiv2026"
SNAPSHOTS = Path(__file__).parent / "snapshots"

SUBSCRIBERS: dict[str, dict] = {
    p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(SNAPSHOTS.glob("9*.json"))
}

# Ошибки входа — тексты с учебного стенда
LOGIN_ERRORS = {
    "9000000012": (403, 10003, "Номер отключен. Для повторного подключения обратитесь в офис продаж"),
    "9000000013": (403, 10030, "Ошибка: пользователь корпоративной связи"),
}


def fresh(msisdn: str) -> dict:
    return copy.deepcopy(SUBSCRIBERS[msisdn])
