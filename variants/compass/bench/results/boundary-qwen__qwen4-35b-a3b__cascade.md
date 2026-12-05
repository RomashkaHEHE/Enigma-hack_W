# Бенч границ: qwen/qwen4-35b-a3b + mistralai/mistral-small-3.2-24b-instruct

2026-12-06, 66 сообщений, по 3 прогона, метка большинством. Macro-F1 0.9577 (95% бутстреп 0.8893–0.9983), accuracy 0.9394, стоимость 1.3964 ₽.

| граница | верно сообщений | обе стороны пары верно |
|---|---|---|
| 8-2 | 11/12 | 5/6 |
| 9-14 | 12/14 | 6/7 |
| 9-4 | 13/14 | 6/7 |
| 9-8 | 16/16 | 8/8 |
| control | 10/10 | – |

| эталон | ответ модели (прогоны) | спорное | сообщение |
|---|---|---|---|
| tariff_info | package_limit, package_limit, package_limit |  | напомните, сколько у меня минут и гигов в тарифе |
| disable_service | other_motiv, other_motiv, other_motiv |  | как убрать переадресацию |
| activate_service | other_motiv, other_motiv, other_motiv |  | как включить переадресацию |
| dispute_charge | disable_service, disable_service, disable_service |  | отключите подписку на иви и верните деньги за месяц |
| change_tariff | change_tariff, change_tariff, disable_service |  | отключите пакет и переведите меня на тариф без интернета |
