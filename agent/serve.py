"""Точка входа для uvicorn: `uvicorn serve:app --port 8201` (то же приложение, что и `motiv_agent.main:app`)."""
from motiv_agent.main import app  # noqa: F401
