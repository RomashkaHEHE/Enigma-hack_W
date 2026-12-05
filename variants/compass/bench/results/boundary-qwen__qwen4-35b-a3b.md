# Бенч границ: qwen/qwen4-35b-a3b

2026-12-06, 66 сообщений, по 3 прогона, метка большинством. Macro-F1 0.9761 (95% бутстреп 0.9253–0.9947), accuracy 0.9242, стоимость 1.3628 ₽.

| граница | верно сообщений | обе стороны пары верно |
|---|---|---|
| 8-2 | 12/12 | 6/6 |
| 9-14 | 11/14 | 5/7 |
| 9-4 | 13/14 | 6/7 |
| 9-8 | 15/16 | 7/8 |
| control | 10/10 | – |

| эталон | ответ модели (прогоны) | спорное | сообщение |
|---|---|---|---|
| tariff_info | package_limit, tariff_info, tariff_info |  | напомните, сколько у меня минут и гигов в тарифе |
| disable_service | other_motiv, other_motiv, other_motiv |  | как убрать переадресацию |
| activate_service | other_motiv, other_motiv, other_motiv |  | как включить переадресацию |
| activate_service | other_motiv, other_motiv, unclear |  | вкл антивирус |
| dispute_charge | disable_service, disable_service, disable_service |  | отключите подписку на иви и верните деньги за месяц |
| change_tariff | change_tariff, disable_service, disable_service |  | отключите пакет и переведите меня на тариф без интернета |
