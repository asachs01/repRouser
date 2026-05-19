from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from app.config import get_settings
from app.routers import accounts, onboarding, compose, dashboard, webhooks

app = FastAPI(title="repRouser")
app.add_middleware(SessionMiddleware, secret_key=get_settings().session_secret)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


@app.get("/health")
def health():
    return {"status": "ok"}


app.include_router(accounts.router)
app.include_router(onboarding.router)
app.include_router(compose.router)
app.include_router(dashboard.router)
app.include_router(webhooks.router)
