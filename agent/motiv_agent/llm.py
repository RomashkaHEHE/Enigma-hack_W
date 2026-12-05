"""Клиент OpenAI-совместимого API (RouterAI и любой другой): модель меняется в конфиге.

Считает токены и стоимость, умеет `reasoning.effort`, JSON-режим, повторы и таймауты.
Ответ модели здесь НЕ проверяется по смыслу — это делает guard.py.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field

import httpx


class LLMError(RuntimeError):
    pass


@dataclass
class LLMResult:
    text: str
    finish_reason: str = ""
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cost: float | None = None        # ₽ из usage.cost, если провайдер вернул
    latency: float = 0.0


@dataclass
class Meter:
    """Копит вызовы модели за один диалоговый ход (для стоимости и задержки)."""
    calls: list[dict] = field(default_factory=list)

    def add(self, purpose: str, r: LLMResult) -> None:
        self.calls.append({"purpose": purpose, "model": r.model, "prompt_tokens": r.prompt_tokens,
                           "completion_tokens": r.completion_tokens, "reasoning_tokens": r.reasoning_tokens,
                           "cost": r.cost, "latency": round(r.latency, 3)})

    @property
    def prompt_tokens(self) -> int:
        return sum(c["prompt_tokens"] for c in self.calls)

    @property
    def completion_tokens(self) -> int:
        return sum(c["completion_tokens"] for c in self.calls)

    @property
    def cost(self) -> float | None:
        vals = [c["cost"] for c in self.calls]
        return None if any(v is None for v in vals) or not vals else round(sum(vals), 6)

    def summary(self) -> dict:
        return {"calls": len(self.calls), "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens, "cost_rub": self.cost, "detail": self.calls}


_THINK = re.compile(r"<think>.*?</think>", re.S)


class LLMClient:
    def __init__(self, base_url: str, api_key: str = "", *, default_model: str = "",
                 reasoning: str = "none", timeout: float = 8.0, client: httpx.AsyncClient | None = None):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.default_model = default_model
        self.reasoning = reasoning
        self.timeout = timeout
        self._client = client
        self._own = client is None
        self._no_reasoning_param: set[str] = set()   # модели, на которых параметр reasoning отклонили
        self._no_json_mode: set[str] = set()

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.default_model)

    async def aclose(self) -> None:
        if self._own and self._client:
            await self._client.aclose()

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout + 2,
                                             headers={"User-Agent": "motiv-agent/1.0"})
        return self._client

    async def chat(self, messages: list[dict], *, model: str | None = None, max_tokens: int = 300,
                   temperature: float = 0.0, json_mode: bool = False, timeout: float | None = None,
                   reasoning: str | None = None, retries: int = 1) -> LLMResult:
        model = model or self.default_model
        if not self.base_url or not model:
            raise LLMError("модель не настроена (LLM_BASE_URL/LLM_MODEL)")
        eff = self.reasoning if reasoning is None else reasoning
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        last: Exception | None = None
        attempt = 0
        while attempt <= retries + 2:     # +2: отказ от неподдержанных параметров не тратит повторы
            attempt += 1
            body: dict = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": temperature}
            if json_mode and model not in self._no_json_mode:
                body["response_format"] = {"type": "json_object"}
            if eff and model not in self._no_reasoning_param:
                body["reasoning"] = {"effort": eff}
            t0 = time.perf_counter()
            try:
                r = await self._http().post("/chat/completions", json=body, headers=headers,
                                            timeout=timeout or self.timeout)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last = LLMError(f"сеть/таймаут: {type(e).__name__}")
                retries -= 1
                if retries < 0:
                    break
                continue
            dt = time.perf_counter() - t0
            if r.status_code == 400:
                msg = r.text[:400].lower()
                changed = False
                if "reasoning" in body and ("reasoning" in msg or "effort" in msg or "unsupported" in msg):
                    self._no_reasoning_param.add(model)
                    changed = True
                if "response_format" in body and ("response_format" in msg or "json" in msg):
                    self._no_json_mode.add(model)
                    changed = True
                if changed:
                    last = LLMError("параметр не поддержан, повтор без него")
                    continue
                raise LLMError(f"HTTP 400: {r.text[:200]}")
            if r.status_code in (408, 409, 425, 429) or r.status_code >= 500:
                last = LLMError(f"HTTP {r.status_code}")
                retries -= 1
                if retries < 0:
                    break
                await asyncio.sleep(0.4)
                continue
            if r.status_code >= 400:
                raise LLMError(f"HTTP {r.status_code}: {r.text[:200]}")
            try:
                d = r.json()
                ch = d["choices"][0]
                text = ch["message"].get("content") or ""
            except Exception as e:  # noqa: BLE001
                last = LLMError(f"неожиданный ответ: {e}")
                retries -= 1
                if retries < 0:
                    break
                continue
            u = d.get("usage") or {}
            det = u.get("completion_tokens_details") or {}
            cost = u.get("cost")
            return LLMResult(
                text=_THINK.sub("", text).strip(), finish_reason=str(ch.get("finish_reason") or ""),
                model=d.get("model") or model, prompt_tokens=int(u.get("prompt_tokens") or 0),
                completion_tokens=int(u.get("completion_tokens") or 0),
                reasoning_tokens=int(det.get("reasoning_tokens") or 0),
                cost=float(cost) if isinstance(cost, (int, float)) else None, latency=dt)
        raise LLMError(str(last or "неизвестная ошибка"))


def parse_json_object(text: str) -> dict | None:
    """Достаёт первый JSON-объект из ответа модели (с огрызками до/после, ```json-обёрткой)."""
    if not text:
        return None
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        v = json.loads(t)
        return v if isinstance(v, dict) else None
    except ValueError:
        pass
    i = t.find("{")
    while i != -1:
        depth = 0
        for j in range(i, len(t)):
            if t[j] == "{":
                depth += 1
            elif t[j] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        v = json.loads(t[i:j + 1])
                        if isinstance(v, dict):
                            return v
                    except ValueError:
                        pass
                    break
        i = t.find("{", i + 1)
    return None
