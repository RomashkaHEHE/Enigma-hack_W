"""Настройки из переменных окружения (и из .env, если он найден рядом с проектом)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def load_env_files(start: Path | None = None) -> list[str]:
    """Подхватывает `.env` из корня проекта и из нескольких уровней выше (не перезаписывая заданное).

    Ключи в репозиторий не попадают: `.env` в .gitignore. В Docker переменные приходят из compose.
    """
    here = (start or Path(__file__).resolve()).parent
    loaded = []
    for d in [here, *list(here.parents)[:6]]:
        f = d / ".env"
        if not f.is_file():
            continue
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
        loaded.append(str(f))
    return loaded


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def _b(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    stand_url: str = ""
    stand_timeout: float = 12.0
    llm_base_url: str = ""
    llm_api_key: str = field(default="", repr=False)
    llm_model: str = ""                 # основная (быстрая, дешёвая) модель
    llm_model_strong: str = ""          # вторая ступень каскада; пусто — каскад выключен
    llm_reasoning: str = "none"         # reasoning.effort; пусто — параметр не передаётся
    llm_timeout: float = 6.0
    llm_phrasing: bool = True           # формулировать ответы моделью (иначе — шаблоны)
    cascade_escalate: str = "low"       # low | medium: при какой самооценке уверенности звать вторую ступень
    whitelist_url: str = ""
    captcha_url: str = ""
    emit_meta: bool = False             # всегда присылать служебное событие meta (иначе — по заголовку X-Agent-Debug)

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            stand_url=os.getenv("STAND_URL", "http://localhost:8291").rstrip("/"),
            stand_timeout=_f("STAND_TIMEOUT", 12.0),
            llm_base_url=os.getenv("LLM_BASE_URL", "").rstrip("/"),
            llm_api_key=os.getenv("LLM_API_KEY", ""),
            llm_model=os.getenv("LLM_MODEL", "qwen/qwen4-35b-a3b"),
            llm_model_strong=os.getenv("LLM_MODEL_STRONG", "mistralai/mistral-small-3.2-24b-instruct"),
            llm_reasoning=os.getenv("LLM_REASONING", "none"),
            llm_timeout=_f("LLM_TIMEOUT", 6.0),
            llm_phrasing=_b("LLM_PHRASING", True),
            cascade_escalate=os.getenv("CASCADE_ESCALATE", "medium"),
            whitelist_url=os.getenv("WHITELIST_URL", "https://motivtelecom.ru/"),
            captcha_url=os.getenv("CAPTCHA_URL", "https://motivtelecom.ru/"),
            emit_meta=_b("AGENT_EMIT_META", False),
        )
