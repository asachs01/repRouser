from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    redis_url: str = "redis://localhost:6379/0"
    session_secret: str
    base_url: str = "http://localhost:8000"

    anthropic_api_key: str = ""
    postmark_token: str = ""
    postmark_from_email: str = "no-reply@reprouser.org"
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""
    turnstile_secret: str = ""
    turnstile_site_key: str = ""
    openstates_api_key: str = ""

    spaces_key: str = ""
    spaces_secret: str = ""
    spaces_bucket: str = "reprouser-audio"
    spaces_region: str = "nyc3"
    spaces_endpoint: str = "https://nyc3.digitaloceanspaces.com"

    daily_send_cap: int = 20
    use_fake_adapters: bool = False


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
