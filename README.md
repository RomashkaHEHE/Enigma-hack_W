# ENIGMA HACK 2026 — решение команды

Здесь общий клиент для вызова моделей из приложения, скриптов и независимых экспериментов. Само приложение пока не добавлено.

## RouterAI

Клиент использует [OpenAI-совместимый API RouterAI](https://routerai.ru/docs/guides) с базовым адресом `https://routerai.ru/api/v1`. Нужен Python 3.10+; устанавливать пакеты не требуется.

1. Создай `.env` рядом с [`.env.example`](.env.example) по его образцу. Укажи действующий `LLM_API_KEY` и при желании `LLM_MODEL`. Переменные среды имеют приоритет над файлом. `.env` исключён из Git; его можно настроить отдельно в каждой рабочей копии или передать переменные из окружения.
2. Выбери точный ID модели из каталога, а затем вызови её:

   ```powershell
   python -m llm models --filter openai/
   $model = 'ID из каталога'
   python -m llm chat --model $model "Ответь одним словом: готов?"
   ```

Для запроса через CLI флаг `--json` возвращает полный ответ, включая сведения об использовании токенов, когда API их присылает. Из кода:

```python
from llm import LLMClient

client = LLMClient.from_env()
reply = client.chat([{"role": "user", "content": "Привет!"}], model="ID из каталога")
print(reply["choices"][0]["message"]["content"])
```

Те же три переменные `LLM_BASE_URL`, `LLM_API_KEY` и `LLM_MODEL` понимает стартовый `team-kit`. Для запуска его примера задай их в файле конфигурации этого проекта; клиент из этого репозитория для примера не нужен.

Если этот репозиторий открыт внутри папки Enigma, требования и стартовый комплект находятся рядом: `../knowledge/project/` и `../artifacts/case/participant-kit/team-kit/`.
