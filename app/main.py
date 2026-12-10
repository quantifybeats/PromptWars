"""ASGI entrypoint for platforms that import a module-level ``app`` (e.g. Vercel)."""

from app.api import create_app

app = create_app()
