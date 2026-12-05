"""Small OpenAI-compatible client for project code and experiment scripts."""

import argparse
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


ROUTERAI_URL = "https://routerai.ru/api/v1"
CONFIG_KEYS = ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL")


class LLMError(RuntimeError):
    """A configuration or provider error safe to display in the CLI."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _settings(env_file):
    values = {}
    try:
        lines = Path(env_file).read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        lines = []
    for line in lines:
        key, sep, value = line.strip().partition("=")
        key, value = key.strip(), value.strip()
        if sep and key in CONFIG_KEYS:
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
                value = value[1:-1]
            values[key] = value
    return {key: os.environ.get(key, values.get(key, "")).strip() for key in CONFIG_KEYS}


@dataclass(frozen=True)
class LLMClient:
    base_url: str = ROUTERAI_URL
    api_key: str = field(default="", repr=False)
    model: str = ""
    timeout: float = 120

    @classmethod
    def from_env(cls, env_file=Path(__file__).with_name(".env")):
        values = _settings(env_file)
        return cls(values["LLM_BASE_URL"] or ROUTERAI_URL,
                   values["LLM_API_KEY"], values["LLM_MODEL"])

    def _request(self, path, payload=None):
        try:
            url = urlsplit(self.base_url)
            host = url.hostname
        except ValueError:
            raise LLMError("Некорректный LLM_BASE_URL.") from None
        local_http = url.scheme == "http" and host in {"127.0.0.1", "::1", "localhost"}
        if (not host or (url.scheme != "https" and not local_http)
                or url.username is not None or url.query or url.fragment):
            raise LLMError("LLM_BASE_URL должен быть HTTPS-адресом API без логина и параметров.")

        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = Request(self.base_url.rstrip("/") + path, data=body, headers=headers)
        try:
            with build_opener(_NoRedirect()).open(request, timeout=self.timeout) as response:
                data = json.load(response)
        except HTTPError as exc:
            exc.close()
            hint = {
                401: " Проверь LLM_API_KEY.",
                402: " Проверь баланс провайдера.",
                403: " Проверь права ключа.",
                429: " Достигнут лимит запросов.",
            }.get(exc.code, "")
            raise LLMError(f"Провайдер вернул HTTP {exc.code}.{hint}") from None
        except (URLError, TimeoutError):
            raise LLMError("Не удалось получить ответ от провайдера. Проверь сеть и LLM_BASE_URL.") from None
        except (ValueError, UnicodeError):
            raise LLMError("Провайдер вернул некорректный JSON.") from None
        if not isinstance(data, dict):
            raise LLMError("Ответ провайдера должен быть объектом JSON.")
        return data

    def models(self):
        models = self._request("/models").get("data")
        if not isinstance(models, list):
            raise LLMError("В ответе провайдера нет списка моделей.")
        return models

    def chat(self, messages, *, model=None, **options):
        """Return the full completion, including choices and usage."""
        selected = model or self.model
        if not selected:
            raise LLMError("Укажи модель через --model или LLM_MODEL.")
        if not self.api_key or self.api_key.startswith("[REDACTED:"):
            raise LLMError("Задай действующий LLM_API_KEY в .env или переменных среды.")
        if options.get("stream"):
            raise LLMError("Клиент поддерживает запросы без потоковой передачи.")
        result = self._request(
            "/chat/completions", {"model": selected, "messages": messages, **options}
        )
        if not result.get("choices"):
            raise LLMError("Провайдер не вернул вариантов ответа (choices).")
        return result


def main(argv=None):
    # Windows terminals can otherwise fail when stdout is redirected to a file.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Запросы к моделям через RouterAI")
    commands = parser.add_subparsers(dest="command", required=True)
    models = commands.add_parser("models", help="показать ID моделей из каталога")
    models.add_argument("--filter", default="", help="подстрока в ID модели")
    chat = commands.add_parser("chat", help="отправить сообщение модели")
    chat.add_argument("prompt")
    chat.add_argument("--model")
    chat.add_argument("--json", action="store_true", help="показать полный ответ, включая usage")
    args = parser.parse_args(argv)
    try:
        client = LLMClient.from_env()
        if args.command == "models":
            for item in client.models():
                if isinstance(item, dict) and isinstance(item.get("id"), str):
                    if args.filter.casefold() in item["id"].casefold():
                        print(item["id"])
        else:
            result = client.chat([{"role": "user", "content": args.prompt}], model=args.model)
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                try:
                    content = result["choices"][0]["message"]["content"]
                except (KeyError, IndexError, TypeError):
                    content = None
                if not isinstance(content, str) or not content:
                    raise LLMError("Нет текстового ответа. Используй --json для полного результата.")
                print(content)
    except (LLMError, OSError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
