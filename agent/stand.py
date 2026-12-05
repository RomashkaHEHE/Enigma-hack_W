"""Read-only client for the chat. The browser gateway is a separate capability."""
import os

import httpx


class Stand:
    def __init__(self, client: httpx.AsyncClient, bearer):
        self.client = client
        self.bearer = bearer
        self.base = os.getenv("STAND_URL", "http://127.0.0.1:8302").rstrip("/")

    async def _read(self, path, **params):
        r = await self.client.get(self.base + path, params=params,
                                  headers={"Authorization": self.bearer}, timeout=7)
        r.raise_for_status()
        data = r.json()
        if not isinstance(data, dict):
            raise ValueError("Invalid stand payload")
        return data

    async def profile(self):
        return await self._read("/profile")

    async def kb(self, query):
        return (await self._read("/kb/search", q=query, limit=5)).get("results") or []
