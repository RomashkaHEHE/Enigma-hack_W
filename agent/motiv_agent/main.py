"""HTTP-слой агента: POST /chat (SSE по протоколу team-kit), POST /chat/proactive, GET /health.

    cd agent && python -m uvicorn motiv_agent.main:app --port 8201
"""
from __future__ import annotations

import json
import logging
import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import diagnostics as dg
from .config import Settings, load_env_files
from .handlers import Deps, Turn, ev_status
from .llm import LLMClient
from .money import fmt_rub
from .profile import parse_profile
from .stand import StandClient, StandError

load_env_files()
log = logging.getLogger("motiv_agent")
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)       # в адресах запросов к базе знаний — слова из сообщения абонента


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = Settings.from_env()
    llm = LLMClient(s.llm_base_url, s.llm_api_key, default_model=s.llm_model, reasoning=s.llm_reasoning, timeout=s.llm_timeout)
    stand = StandClient(s.stand_url, s.stand_timeout)
    app.state.deps = Deps(s, llm, stand)
    log.info("агент запущен: стенд=%s модель=%s (вторая ступень: %s) рассуждения=%s",
             s.stand_url, s.llm_model or "—", s.llm_model_strong or "нет", s.llm_reasoning or "—")
    yield
    await llm.aclose()
    await stand.aclose()


app = FastAPI(title="Агент поддержки Мотив", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


class ChatIn(BaseModel):
    message: str = ""
    history: list[dict] = Field(default_factory=list)


def sse(ev: dict) -> str:
    return f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"


@app.post("/chat")
async def chat(body: ChatIn, request: Request, authorization: str = Header(...), x_agent_debug: str | None = Header(None)):
    deps: Deps = request.app.state.deps
    turn = Turn(deps, authorization, body.message[:2000], body.history, debug=bool(x_agent_debug))

    async def stream():
        n = 0
        try:
            async for ev in turn.run():
                n += 1
                yield sse(ev)
        except Exception as e:  # noqa: BLE001
            log.exception("сбой потока")
            yield sse({"type": "error", "text": "Что-то пошло не так на моей стороне. Попробуйте ещё раз."})
        if turn.debug:
            yield sse(turn.meta_event())
        m = turn.meta_event()
        log.info("ход: метка=%s маршрут=%s причина=%s вызовов_модели=%s токены=%s/%s ₽=%s время=%.2fс",
                 m["label"], m["route"], m["reason_code"], m["usage"]["calls"], m["usage"]["prompt_tokens"],
                 m["usage"]["completion_tokens"], m["usage"]["cost_rub"], m["total_s"])

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/chat/proactive")
async def proactive(request: Request, authorization: str = Header(...)):
    """Бонус кейса: плашка на главной, если по данным видно, что интернет не работает. Только чтение, без модели."""
    deps: Deps = request.app.state.deps
    try:
        p = parse_profile(await deps.stand.profile(authorization))
        d = dg.diagnose(p, deps.settings, "internet")
    except (StandError, dg.NoData, Exception):  # noqa: BLE001
        return JSONResponse(None)
    if d.reason == dg.R_OK:
        return JSONResponse(None)
    texts = {1: "В вашем регионе действуют ограничения мобильного интернета.", 2: "На SIM действует период охлаждения.",
             3: "Абонентская плата ещё не списана.", 4: "Пакет интернета закончился.", 5: f"Баланс отрицательный: {fmt_rub(p.balance)}." if p.balance is not None else "Баланс отрицательный.",
             6: "Не подключена услуга «Мобильный интернет».", 7: "Включён «Доступный интернет»."}
    return JSONResponse({"title": "Похоже, не работает интернет", "text": texts.get(d.reason, d.title) + " Проверить?",
                         "message": "Не работает интернет", "button": "Проверить"})


@app.get("/health")
async def health(request: Request):
    s: Settings = request.app.state.deps.settings
    return {"ok": True, "model": s.llm_model, "strong_model": s.llm_model_strong or None, "stand": s.stand_url,
            "llm_configured": bool(s.llm_base_url and s.llm_model)}
