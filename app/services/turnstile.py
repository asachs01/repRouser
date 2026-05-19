import httpx

_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


async def verify_turnstile(token: str, secret: str) -> bool:
    """Verify a Cloudflare Turnstile token. When secret is empty (dev/test), pass."""
    if not secret:
        return True
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(_VERIFY_URL, data={"secret": secret, "response": token})
        resp.raise_for_status()
        return bool(resp.json().get("success"))
