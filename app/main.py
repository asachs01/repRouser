from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from app.config import get_settings
from app.routers import accounts, onboarding, compose, dashboard

settings = get_settings()
app = FastAPI(title="repRouser")
app.add_middleware(SessionMiddleware, secret_key=settings.session_secret)
app.mount("/static", StaticFiles(directory="app/static"), name="static")


@app.get("/health")
async def health():
    return {"status": "ok"}


app.include_router(accounts.router)
app.include_router(onboarding.router)
app.include_router(compose.router)
app.include_router(dashboard.router)
