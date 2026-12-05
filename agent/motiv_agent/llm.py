"""Вызов модели через OpenAI-совместимый /chat/completions. Учитывает токены и стоимость (usage.cost у RouterAI, ₽)."""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

import httpx

from . import config


@dataclass
class Usage:
    calls: list[dict] = field(default_factory=list)

    def add(self, model: str, purpose: str, data: dict, ms: float, ok: bool):
        u = (data or {}).get("usage") or {}
        out = (((data or {}).get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        self.calls.append({"model": model, "purpose": purpose, "ms": round(ms), "ok": ok,
                           "prompt_tokens": u.get("prompt_tokens", 0), "completion_tokens": u.get("completion_tokens", 0),
                           "cost_rub": float(u.get("cost") or 0),
                           # начало ответа модели — для режима отладки (в журнал сервера не пишется)
                           "output": out[:300]})

    @property
    def cost_rub(self) -> float:
        return round(sum(c["cost_rub"] for c in self.calls), 6)

    @property
    def tokens(self) -> int:
        return sum(c["prompt_tokens"] + c["completion_tokens"] for c in self.calls)


class LLMError(Exception):
    pass


_client: httpx.AsyncClient | None = None


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(base_url=config.LLM_BASE_URL, timeout=config.LLM_TIMEOUT,
                                    headers={"Authorization": f"Bearer {config.LLM_API_KEY}"} if config.LLM_API_KEY else {})
    return _client


def enabled() -> bool:
    return bool(config.LLM_BASE_URL and config.LLM_MODEL)


async def chat(messages: list[dict], *, model: str | None = None, max_tokens: int = 200, temperature: float = 0.0,
               json_mode: bool = False, timeout: float | None = None, usage: Usage | None = None,
               purpose: str = "", extra: dict | None = None) -> tuple[str, str]:
    """→ (content, finish_reason). Исключение LLMError при сетевой/HTTP-ошибке."""
    if not enabled():
        raise LLMError("модель не настроена")
    model = model or config.LLM_MODEL
    body = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": temperature,
            **config.LLM_EXTRA_BODY, **(extra or {})}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    t0 = time.perf_counter()
    data: dict = {}
    try:
        # общий дедлайн на запрос целиком (таймаут httpx — на каждую операцию чтения)
        t = timeout or config.LLM_TIMEOUT
        r = await asyncio.wait_for(_http().post("/chat/completions", json=body, timeout=t), timeout=t)
        data = r.json() if r.content else {}
        if r.status_code >= 400:
            raise LLMError(f"HTTP {r.status_code}: {str(data)[:200]}")
        ch = (data.get("choices") or [{}])[0]
        content = ((ch.get("message") or {}).get("content")) or ""
        return content, ch.get("finish_reason") or ""
    except (httpx.HTTPError, asyncio.TimeoutError) as e:
        raise LLMError(f"{type(e).__name__}") from e
    finally:
        if usage is not None:
            usage.add(model, purpose, data, (time.perf_counter() - t0) * 1000, bool(data.get("choices")))
