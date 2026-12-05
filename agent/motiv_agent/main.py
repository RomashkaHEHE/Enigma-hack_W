"""HTTP-слой агента: протокол приложения (SSE) поверх сценариев.

POST /chat            {message, history}, Authorization: Bearer <токен абонента> → SSE
POST /chat/proactive  подсказка на главной (бонус кейса)
POST /classify        {message, history} → тема/намерение/маршрут без вызовов стенда (для перекрёстной оценки)
POST /stand/oauth/token  шлюз входа: секрет команды добавляет сервер, в сборку приложения он не попадает
GET  /health

Режим отладки: заголовок X-Debug-Events: 1 (или AGENT_DEBUG_EVENTS=1) — в конце ответа событие {"type":"meta"}
с разбором: что сказали правила и модель, какой сценарий ответил, вызовы модели и стенда с временем и ценой.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from . import classifier, config, diagnostics, llm, stand
from .facts import parse
from .handlers import Ctx, dispatch, msg, status

log = logging.getLogger("motiv_agent")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

app = FastAPI(title="Агент поддержки Мотива")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


class ChatIn(BaseModel):
    message: str
    history: list[dict] = []


def sse(ev: dict) -> str:
    return f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"


def _clean_history(h: list[dict]) -> list[dict]:
    out = []
    for x in h[-12:]:
        if isinstance(x, dict) and x.get("role") in ("user", "assistant"):
            out.append({"role": x["role"], "content": str(x.get("content", ""))[:1500]})
    return out


def _route_for(ctx: Ctx) -> str:
    return ctx.route


@app.post("/chat")
async def chat(body: ChatIn, request: Request, authorization: str | None = Header(None)):
    if not authorization or not authorization.lower().startswith("bearer "):
        return JSONResponse({"error": "нужен токен абонента"}, status_code=401)
    debug = config.DEBUG_EVENTS or (config.DEBUG_HEADER_ALLOWED and request.headers.get("x-debug-events") == "1")
    message = (body.message or "").strip()[:2000]
    ctx = Ctx(token=authorization, message=message, history=_clean_history(body.history),
              own=stand.token_subscriber(authorization))

    async def stream():
        t0 = time.perf_counter()
        first_ms = None
        error = None
        stand_calls: list[dict] = []
        stand.TRACE.set(stand_calls)
        timeline: list[dict] = []

        def emit(ev: dict) -> str:
            timeline.append({"ms": round((time.perf_counter() - t0) * 1000), "type": ev.get("type"),
                             "what": ev.get("label") or ev.get("title") or (ev.get("text") or "")[:40]})
            return sse(ev)
        try:
            yield emit(status("Читаю ваш вопрос…"))
            first_ms = (time.perf_counter() - t0) * 1000
            # профиль грузим параллельно с классификацией: стенд отвечает ~0,6 с, модель ~1 с
            ctx.profile_task = asyncio.create_task(stand.get_profile(authorization))
            ctx.profile_task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
            if not message:
                ctx.route = "clarify"
                yield emit(msg("Напишите, пожалуйста, ваш вопрос."))
                return
            ctx.cls = await classifier.classify(message, ctx.history, ctx.own, ctx.usage)
            timeline.append({"ms": round((time.perf_counter() - t0) * 1000), "type": "classified",
                             "what": f"{ctx.cls.label} ({ctx.cls.stage})"})
            async for ev in dispatch(ctx):
                yield emit(ev)
        except stand.StandError as e:
            error = f"stand:{e.status}:{e.code}"
            if e.status == 401:
                yield emit({"type": "error", "text": "Сессия истекла — войдите в приложение заново."})
            else:
                ctx.route = "handoff"
                yield emit(msg("Биллинг сейчас не отвечает, поэтому не могу показать точные цифры — гадать не буду. "
                              "Попробуйте через минуту или передайте вопрос оператору.",
                              [{"kind": "reply", "label": "Повторить", "text": message[:200] or "Повторить"},
                               {"kind": "handoff", "label": "Позвать оператора",
                                "summary": f"Абонент {ctx.own or ''}: «{message[:200]}». Биллинг не ответил агенту."}]))
        except Exception as e:  # noqa: BLE001
            error = f"agent:{type(e).__name__}"
            log.exception("agent error")
            yield emit({"type": "error", "text": "Не получилось обработать сообщение. Попробуйте ещё раз."})
        finally:
            if ctx.profile_task and not ctx.profile_task.done():
                ctx.profile_task.cancel()
            c = ctx.cls
            meta = {
                "type": "meta", "label": c.label if c else None, "topic": c.topic if c else None,
                "route": ctx.route, "stage": c.stage if c else None,
                "confidence": c.confidence if c else None, "model": c.model if c else None,
                "injection": bool(c and c.injection), "injection_source": c.injection_source if c else None,
                "dialog": c.dialog if c else None, "rule_candidates": c.rule_candidates if c else [],
                "act": c.act if c else None, "act_source": c.act_source if c else None,
                "llm_flags": c.llm_flags if c else {}, "offtopic_part": bool(c and c.offtopic_part),
                "foreign_numbers": len(c.foreign_numbers) if c else 0, "mass_action": bool(c and c.mass_action),
                "handler": ctx.handler or None, "notes": ctx.notes, "checked": ctx.checked,
                "history_turns": len(ctx.history),
                "guard_rejections": [x.get("rejected") for x in ctx.usage.calls if x.get("rejected")],
                "diag_reason": ctx.diag.reason if ctx.diag else None,
                "diag_amount": ctx.diag.amount if ctx.diag else None, "cost_rub": ctx.usage.cost_rub,
                "tokens": ctx.usage.tokens, "llm_calls": ctx.usage.calls, "stand_calls": stand_calls,
                "timeline": timeline, "first_event_ms": round(first_ms or 0, 1),
                "total_ms": round((time.perf_counter() - t0) * 1000), "error": error,
            }
            log.info("chat %s", json.dumps({k: v for k, v in meta.items()
                                            if k not in ("llm_calls", "timeline", "notes")}, ensure_ascii=False))
            if debug:
                yield sse(meta)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/chat/proactive")
async def proactive(authorization: str | None = Header(None)):
    if not authorization:
        return None
    try:
        f = parse(await stand.get_profile(authorization))
    except stand.StandError:
        return None
    d = diagnostics.diagnose(f)
    if d.reason == 8:
        return None
    short = {1: "В регионе действуют ограничения мобильного интернета.", 2: "На номере период охлаждения SIM.",
             3: "Абонплата не списалась, пакет интернета обнулён.", 4: "Пакет интернета исчерпан.",
             5: "Баланс ниже нуля.", 6: "Не подключена услуга «Мобильный интернет».",
             7: "Активен «Доступный интернет»: работают только Госуслуги и ВКонтакте."}[d.reason]
    return {"title": "Похоже, не работает интернет", "text": short, "message": "Не работает интернет",
            "button": "Проверить в чате"}


class ClassifyIn(BaseModel):
    message: str
    history: list[dict] = []
    own: str | None = None


ROUTE_BY_LABEL = {"unclear": "clarify", "other_motiv": "handoff"}


@app.post("/classify")
async def classify(body: ClassifyIn):
    if not config.CLASSIFY_ENDPOINT:
        return JSONResponse({"message": "Not found"}, status_code=404)
    usage = llm.Usage()
    t0 = time.perf_counter()
    c = await classifier.classify(body.message[:2000], _clean_history(body.history), body.own, usage)
    route = ROUTE_BY_LABEL.get(c.label, "resolve")
    if c.label == "charge_dispute" and c.refund:
        route = "handoff"
    return {**c.as_dict(), "route_hint": route, "cost_rub": usage.cost_rub, "ms": round((time.perf_counter() - t0) * 1000)}


# --- шлюз входа ---------------------------------------------------------------------
# В team-kit приложение собирается с CLIENT_SECRET внутри JS — его видит любой, кто откроет WebView.
# Здесь секрет команды добавляет сервер (идея kamen). Шлюз пропускает только выдачу токена абонента
# (password / refresh_token); остальные методы приложение вызывает на стенде напрямую с токеном абонента,
# живые действия (услуги, ссылка на оплату) шлюз не трогает и не блокирует.
_GRANTS = {"password", "refresh_token"}
_gw: httpx.AsyncClient | None = None


@app.post("/stand/oauth/token")
async def gateway_token(request: Request):
    global _gw
    if not (config.CLIENT_ID and config.CLIENT_SECRET):
        return JSONResponse({"message": "Вход через агента не настроен (CLIENT_ID/CLIENT_SECRET)."}, status_code=503)
    raw = (await request.body())[:4000]
    from urllib.parse import parse_qsl
    form = dict(parse_qsl(raw.decode("utf-8", "replace")))
    if form.get("grant_type") not in _GRANTS:
        return JSONResponse({"message": "Этот способ входа не поддерживается."}, status_code=400)
    if _gw is None:
        _gw = httpx.AsyncClient(timeout=config.STAND_TIMEOUT, headers={"User-Agent": config.USER_AGENT})
    for attempt in (1, 2):
        try:
            r = await _gw.post(f"{config.STAND_URL}/oauth/token", data=form, auth=(config.CLIENT_ID, config.CLIENT_SECRET))
            break
        except httpx.HTTPError:
            if attempt == 2:
                return JSONResponse({"message": "Стенд недоступен, попробуйте через минуту."}, status_code=502)
    try:
        body = r.json()
    except ValueError:
        body = {"message": f"Ошибка стенда ({r.status_code})"}
    return JSONResponse(body, status_code=r.status_code, headers={"Cache-Control": "no-store"})


@app.get("/health")
async def health():
    return {"ok": True, "stand": config.STAND_URL, "model": config.LLM_MODEL, "llm": llm.enabled(),
            "escalation": config.LLM_ESCALATION_MODEL or None, "rules_first": config.RULES_FIRST}
