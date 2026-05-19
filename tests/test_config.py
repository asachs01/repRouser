from app.config import Settings


def test_settings_load_from_env(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://x/y")
    monkeypatch.setenv("SESSION_SECRET", "secret")
    s = Settings(_env_file=None)
    assert s.database_url == "postgresql+asyncpg://x/y"
    assert s.daily_send_cap == 20
