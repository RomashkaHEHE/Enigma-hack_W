"""Общие фикстуры: мок стенда в процессе (без сети и задержек), подставная модель."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import httpx
import pytest

os.environ.setdefault("MOCK_DELAY", "0")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))                 # stand_mock
sys.path.insert(0, str(ROOT / "agent"))       # motiv_agent

from fastapi.testclient import TestClient  # noqa: E402

from motiv_agent.config import Settings  # noqa: E402
from motiv_agent.handlers import Deps  # noqa: E402
from motiv_agent.llm import LLMClient, LLMResult  # noqa: E402
from motiv_agent.stand import StandClient  # noqa: E402
from stand_mock import main as mock_main  # noqa: E402

PASSWORD = "motiv2026"


@pytest.fixture(scope="session")
def mock_app():
    return mock_main.app


@pytest.fixture(scope="session")
def tokens(mock_app):
    """Токены тестовых абонентов (в том числе «скрытых» 1xx мока)."""
    out = {}
    with TestClient(mock_app) as c:
        for n in [*range(1, 12), *range(101, 113)]:
            msisdn = f"9000000{n:03d}"
            r = c.post("/oauth/token", data={"grant_type": "password", "username": msisdn, "password": PASSWORD},
                       auth=("t", "s"))
            assert r.status_code == 200, (msisdn, r.text)
            out[msisdn] = r.json()["access_token"]
    return out


@pytest.fixture(scope="session")
def profiles(mock_app, tokens):
    out = {}
    with TestClient(mock_app) as c:
        for msisdn, t in tokens.items():
            r = c.get("/profile", headers={"Authorization": f"Bearer {t}"})
            assert r.status_code == 200
            out[msisdn] = r.json()
    return out


class FakeLLM(LLMClient):
    """Подставная модель: классификатор по ключевым словам, формулировки — из `phrase_text` или факты."""

    def __init__(self, label_for=None, phrase_text: str | None = None, fail: bool = False):
        super().__init__("http://fake", "k", default_model="fake/model")
        self.label_for = label_for or (lambda t: "unclear")
        self.phrase_text = phrase_text
        self.fail = fail
        self.calls: list[list[dict]] = []

    async def chat(self, messages, *, model=None, max_tokens=300, temperature=0.0, json_mode=False, timeout=None,
                   reasoning=None, retries=1):
        from motiv_agent.llm import LLMError
        self.calls.append(messages)
        if self.fail:
            raise LLMError("недоступна")
        if messages[0]["content"].startswith("Ты — классификатор"):
            user = messages[1]["content"].split("Последнее сообщение абонента:")[-1]
            d = {"label": self.label_for(user), "certainty": "high", "refund": False, "service": "", "amount": None,
                 "secondary": "", "also_offtopic": False}
            return LLMResult(json.dumps(d, ensure_ascii=False), "stop", "fake", 900, 30, 0, 0.001, 0.01)
        text = self.phrase_text
        if text is None:       # по умолчанию: пересказать первый факт — числа берутся из фактов, как у хорошей модели
            facts = re.findall(r"^- (.+)$", messages[1]["content"], re.M)
            text = "Вот что я вижу. " + ". ".join(facts[:3]).rstrip(".") + "."
        return LLMResult(text, "stop", "fake", 400, 80, 0, 0.001, 0.01)


def make_deps(mock_app, llm: LLMClient | None = None, **settings) -> Deps:
    s = Settings(stand_url="http://mock", llm_model="fake/model", llm_base_url="http://fake",
                 whitelist_url="https://example.test/white", captcha_url="https://example.test/captcha", **settings)
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=mock_app), base_url="http://mock",
                             headers={"User-Agent": "motiv-agent/test"})
    return Deps(s, llm or FakeLLM(), StandClient("http://mock", client=http))


async def run_turn(deps: Deps, token: str, message: str, history=None) -> list[dict]:
    from motiv_agent.handlers import Turn
    turn = Turn(deps, f"Bearer {token}", message, history or [], debug=True)
    events = [ev async for ev in turn.run()]
    events.append(turn.meta_event())
    return events
