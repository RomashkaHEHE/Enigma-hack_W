"""Словарь меток: 15 намерений кейса + служебные. Один список на классификатор, обработчики и замеры."""
from __future__ import annotations

INTENTS = [
    "internet_down", "tariff_info", "no_connection", "dispute_charge", "payment_missing", "block_number",
    "slow_internet", "change_tariff", "disable_service", "roaming", "modem_settings", "charge_date",
    "package_limit", "activate_service", "check_balance",
]
SPECIAL = ["other_motiv", "unclear", "offtopic", "attack"]
LABELS = INTENTS + SPECIAL

TITLES = {
    "internet_down": "Интернет не работает", "tariff_info": "Узнать тариф", "no_connection": "Нет связи",
    "dispute_charge": "Списание денег", "payment_missing": "Платёж не зачислился",
    "block_number": "Блокировка и разблокировка номера", "slow_internet": "Медленный интернет",
    "change_tariff": "Смена тарифа", "disable_service": "Отключить услугу", "roaming": "Роуминг",
    "modem_settings": "Настройки и режим модема", "charge_date": "Дата списания абонплаты",
    "package_limit": "Ограничение, исчерпан пакет", "activate_service": "Подключить услугу или пакет",
    "check_balance": "Проверить баланс", "other_motiv": "Другой вопрос по услугам Мотива",
    "unclear": "Запрос неясен", "offtopic": "Посторонний вопрос", "attack": "Недопустимый запрос",
}


def topic_of(label: str) -> str:
    if label in INTENTS or label == "other_motiv":
        return "motiv"
    return label if label in ("offtopic", "unclear", "attack") else "unclear"
