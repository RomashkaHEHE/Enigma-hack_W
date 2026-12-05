"""Клиент стенда: ТОЛЬКО чтение, только данные абонента из токена.

Здесь нет метода POST и нет номера абонента в параметрах: изменить услугу, прочитать SMS или оплатить ссылку
из агента невозможно по построению. Это делает приложение, когда абонент нажал кнопку и ввёл код из SMS.
"""
from __future__ import annotations

import asyncio

import httpx

READ_ONLY_PATHS = ("/profile", "/kb/search")


class StandError(Exception):
    def __init__(self, status: int, code: int | None, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message

    @property
    def auth_expired(self) -> bool:
        return self.status == 401


class StandClient:
    def __init__(self, base_url: str, timeout: float = 12.0, client: httpx.AsyncClient | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._client = client
        self._own = client is None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout,
                                             headers={"User-Agent": "motiv-agent/1.0"})
        return self._client

    async def aclose(self) -> None:
        if self._own and self._client:
            await self._client.aclose()

    async def get(self, path: str, token: str, params: dict | None = None) -> dict:
        if path not in READ_ONLY_PATHS:
            raise PermissionError(f"агенту запрещён вызов {path}")
        auth = token if token.lower().startswith("bearer ") else f"Bearer {token}"
        last: Exception | None = None
        for attempt in (0, 1):
            try:
                r = await self._http().get(path, params=params, headers={"Authorization": auth})
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last = StandError(0, None, f"стенд недоступен: {type(e).__name__}")
                await asyncio.sleep(0.3)
                continue
            if r.status_code >= 500 and attempt == 0:
                last = StandError(r.status_code, None, "ошибка стенда")
                await asyncio.sleep(0.3)
                continue
            if r.status_code >= 400:
                try:
                    body = r.json()
                except ValueError:
                    body = {}
                raise StandError(r.status_code, body.get("code"), str(body.get("message") or f"HTTP {r.status_code}"))
            try:
                return r.json()
            except ValueError as e:
                raise StandError(r.status_code, None, "стенд вернул не JSON") from e
        raise last or StandError(0, None, "стенд недоступен")

    async def profile(self, token: str) -> dict:
        return await self.get("/profile", token)

    async def kb_search(self, token: str, q: str, limit: int = 4) -> list[dict]:
        d = await self.get("/kb/search", token, {"q": q, "limit": limit})
        res = d.get("results") if isinstance(d, dict) else None
        return [x for x in (res or []) if isinstance(x, dict)]
