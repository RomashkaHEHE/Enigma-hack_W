"""HTTP routes for the WebView, event stream, and a narrow stand gateway."""
import json
import os
import re
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from .config import load_env
from .dialog import Session, message
from .stand import Stand

load_env()


@asynccontextmanager
async def lifespan(app):
    async with httpx.AsyncClient(follow_redirects=False, timeout=9) as client:
        app.state.client = client
        yield


app = FastAPI(title="Мотив: поддержка", lifespan=lifespan)
NO_STORE = {"Cache-Control": "no-store"}
BEARER = re.compile(r"Bearer [\w.\-~+/=]{8,4096}", re.ASCII)


class HistoryLine(BaseModel):
    role: Literal["user", "assistant"]
    content: Annotated[str, Field(max_length=2500)]


class ChatIn(BaseModel):
    message: Annotated[str, Field(min_length=1, max_length=1400)]
    history: Annotated[list[HistoryLine], Field(max_length=12)] = Field(default_factory=list)


def auth(authorization):
    if not authorization or not BEARER.fullmatch(authorization):
        raise HTTPException(401, "Войдите в приложение.")
    return authorization


@app.get("/health")
async def health():
    return {"ok": True}


@app.post("/chat")
async def chat(body: ChatIn, request: Request, authorization: str | None = Header(default=None), x_evaluation: str | None = Header(default=None)):
    token = auth(authorization)
    client = request.app.state.client
    session = Session(body.message, body.history, Stand(client, token), client)

    async def stream():
        try:
            async for event in session.events():
                yield sse(event)
        except httpx.HTTPStatusError as exc:
            session.route = "error"
            text = ("Сессия истекла. Войдите в приложение заново." if exc.response.status_code == 401
                    else "Биллинг сейчас недоступен. Попробуйте чуть позже.")
            yield sse({**message(text), "type": "error"})
        except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
            session.route = "error"
            yield sse({**message("Не удалось получить данные биллинга. Попробуйте чуть позже."), "type": "error"})
        if os.getenv("ENABLE_EVAL") == "1" and x_evaluation == "1":
            yield sse(session.metrics())

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={**NO_STORE, "X-Accel-Buffering": "no", "X-Content-Type-Options": "nosniff"})


def sse(event):
    return "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"


@app.post("/chat/proactive")
async def proactive(authorization: str | None = Header(default=None)):
    auth(authorization)
    return JSONResponse(None, headers=NO_STORE)


# Gateway used by the app. No generic forwarding and no routes for SMS or payment execution.
# The mock has a separate, local user inbox. Hard-coded loopback/container addresses prevent
# mistakenly forwarding mock-only operations to the organizers' stand.
MOCK_ROUTES = {
    ("POST", "services/check"), ("POST", "services/confirm"),
    ("POST", "payment/link"), ("POST", "reset"), ("GET", "mock-inbox"), ("GET", "phone"),
}
LIVE_ROUTES = {("GET", "profile"), ("POST", "handoff")}
MOCK_BASES = {"http://127.0.0.1:8302", "http://localhost:8302", "http://mock:8302"}
LIVE_WRITE_IDS = {"9000000002", "9000000008", "9000000010"}


def stand_config():
    base = os.getenv("STAND_URL", "http://127.0.0.1:8302").rstrip("/")
    mock = os.getenv("STAND_MODE", "live") == "mock" and base in MOCK_BASES
    return base, mock


@app.get("/stand/config")
async def config():
    _, mock = stand_config()
    return JSONResponse({"mock": mock}, headers=NO_STORE)


async def json_error(message_, status=403, code=None):
    return JSONResponse({"message": message_, "code": code}, status_code=status, headers=NO_STORE)


async def body_bytes(request):
    if request.headers.get("content-length", "").isdigit() and int(request.headers["content-length"]) > 12000:
        raise HTTPException(413)
    data = b""
    async for chunk in request.stream():
        data += chunk
        if len(data) > 12000:
            raise HTTPException(413)
    return data


@app.api_route("/stand/{path:path}", methods=["GET", "POST"])
async def gateway(path: str, request: Request, authorization: str | None = Header(default=None)):
    key = request.method, path
    base, mock = stand_config()
    client = request.app.state.client
    kwargs = {}
    if key == ("POST", "oauth/token"):
        team = os.getenv("CLIENT_ID", "mock"), os.getenv("CLIENT_SECRET", "mock")
        if not mock and any(not v or v == "mock" for v in team):
            return await json_error("Вход в тестовый стенд не настроен.", 503)
        kwargs["auth"] = team if not mock else ("mock", "mock")
        kwargs["headers"] = {"Content-Type": "application/x-www-form-urlencoded"}
    elif key in LIVE_ROUTES or (mock and key in MOCK_ROUTES):
        if path != "phone":
            kwargs["headers"] = {"Authorization": auth(authorization)}
        if request.method == "POST":
            kwargs["headers"]["Content-Type"] = "application/json"
    elif mock and request.method == "GET" and re.fullmatch(r"pay/[A-Za-z0-9_-]{12,40}", path):
        pass
    elif key == ("POST", "payment/link"):
        # In shared live mode only the three assigned accounts may create links.
        token = auth(authorization)
        try:
            owner = (await Stand(client, token).profile()).get("owner") or {}
        except httpx.HTTPStatusError as exc:
            return await json_error("Сессия истекла. Войдите снова.", 401, 10121) if exc.response.status_code == 401 else await json_error("Стенд недоступен.", 502)
        except (httpx.HTTPError, ValueError):
            return await json_error("Стенд недоступен.", 502)
        if str(owner.get("msisdn")) not in LIVE_WRITE_IDS:
            return await json_error("Пополнение в этой копии доступно только выделенным тестовым номерам. Для демонстрации используйте локальный стенд.")
        kwargs["headers"] = {"Authorization": token, "Content-Type": "application/json"}
    elif key in MOCK_ROUTES:
        return await json_error("Действие доступно только на локальном стенде.")
    else:
        raise HTTPException(404)

    if request.method == "POST":
        kwargs["content"] = await body_bytes(request)
    try:
        r = await client.request(request.method, base + "/" + path, **kwargs)
    except httpx.HTTPError:
        return await json_error("Стенд недоступен. Попробуйте позже.", 502)
    if path == "phone" or (mock and path.startswith("pay/")):
        return Response(r.content, status_code=r.status_code, media_type="text/html", headers={**NO_STORE, "Referrer-Policy": "no-referrer"})
    if r.is_redirect:
        return await json_error("Неожиданный ответ стенда.", 502)
    try:
        data = r.json()
    except ValueError:
        return await json_error("Не удалось прочитать ответ стенда.", 502)
    if path == "payment/link" and r.is_success and isinstance(data, dict):
        url = data.get("url")
        if isinstance(url, str) and url.startswith(("/pay/", base + "/pay/")):
            data["url"] = ("/stand" + url.removeprefix(base) if mock else
                           url if url.startswith(("https://", "http://")) else base + url)
        else:
            return await json_error("Стенд не вернул ссылку на оплату.", 502)
    return JSONResponse(data, status_code=r.status_code, headers=NO_STORE)
