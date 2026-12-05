"""Локальный запуск без Docker: мок стенда (или живой стенд), агент и, по флагу --app, приложение.

    python scripts/run_local.py                 # мок :8102 + агент :8101
    python scripts/run_local.py --app           # + приложение :3101 (npm start, нужен npm ci в app/)
    python scripts/run_local.py --live          # живой стенд, если в env-файле есть CLIENT_ID/CLIENT_SECRET
    python scripts/run_local.py --env-file ../../.env

Env-файл читается только для имён ниже; значения не печатаются.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEYS = ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL", "LLM_ESCALATION_MODEL", "LLM_WRITER_MODEL", "LLM_EXTRA_BODY",
        "STAND_URL", "CLIENT_ID", "CLIENT_SECRET", "RULES_FIRST", "WHITELIST_URL", "COOLING_CHECK_URL",
        "AGENT_DEBUG_EVENTS", "AGENT_DEBUG_HEADER", "AGENT_CLASSIFY_ENDPOINT")
PIDS = ROOT / ".local" / "run_local.pids"   # stop_local.ps1 останавливает только эти процессы


def read_env(path: Path) -> dict:
    out = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                if k.strip() in KEYS and v.strip():
                    out[k.strip()] = v.strip().strip('"')
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    default_env = ROOT / ".env" if (ROOT / ".env").exists() else ROOT.parents[1] / ".env"
    ap.add_argument("--env-file", default=str(default_env))
    ap.add_argument("--app", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--mock-latency", default="real")
    ap.add_argument("--agent-port", default="8101")
    ap.add_argument("--mock-port", default="8102")
    ap.add_argument("--app-port", default="3101")
    a = ap.parse_args()
    env = {**os.environ, **read_env(Path(a.env_file)), "PYTHONIOENCODING": "utf-8"}
    env.setdefault("AGENT_DEBUG_HEADER", "1")   # локально разбор хода доступен; в проде по умолчанию выключен
    procs = []
    live = a.live and env.get("CLIENT_ID") and env.get("CLIENT_SECRET")
    if a.live and not live:
        print("CLIENT_ID/CLIENT_SECRET не найдены — запускаю мок стенда")
    if not live:
        env["STAND_URL"] = f"http://localhost:{a.mock_port}"
        env["CLIENT_ID"] = "demo"  # мок не принимает доступ живого стенда
        env["CLIENT_SECRET"] = "demo"
        procs.append(subprocess.Popen([sys.executable, "-m", "uvicorn", "mock_stand.app:app", "--port", a.mock_port,
                                       "--log-level", "warning"], cwd=ROOT,
                                      env={**env, "MOCK_LATENCY": a.mock_latency, "MOCK_CLIENT_ID": env["CLIENT_ID"],
                                           "MOCK_CLIENT_SECRET": env["CLIENT_SECRET"]}))
    procs.append(subprocess.Popen([sys.executable, "-m", "uvicorn", "motiv_agent.main:app", "--port", a.agent_port],
                                  cwd=ROOT / "agent", env=env))
    if a.app:
        npm = "npm.cmd" if os.name == "nt" else "npm"
        # Секрет команды в сборку не кладём: вход идёт через шлюз агента /stand/oauth/token
        app_env = {k: v for k, v in env.items() if k not in ("CLIENT_SECRET", "LLM_API_KEY")}
        procs.append(subprocess.Popen([npm, "start"], cwd=ROOT / "app", env={
            **app_env, "PORT": a.app_port, "BROWSER": "none", "REACT_APP_STAND_URL": env["STAND_URL"],
            "REACT_APP_CLIENT_ID": "", "REACT_APP_CLIENT_SECRET": "",
            "REACT_APP_AUTH_URL": f"http://localhost:{a.agent_port}/stand/oauth/token",
            "REACT_APP_AGENT_URL": f"http://localhost:{a.agent_port}/chat"}))
    PIDS.parent.mkdir(exist_ok=True)
    PIDS.write_text("\n".join(str(p.pid) for p in procs), encoding="utf-8")
    print(f"Стенд: {env['STAND_URL']} ({'живой' if live else 'мок'}); агент: http://localhost:{a.agent_port}"
          + (f"; приложение: http://localhost:{a.app_port}" if a.app else ""))
    try:
        while all(p.poll() is None for p in procs):
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            p.terminate()


if __name__ == "__main__":
    main()
