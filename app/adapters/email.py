from typing import Protocol
from dataclasses import dataclass

import httpx

from app.config import get_settings


@dataclass
class EmailResult:
    accepted: bool
    provider_message_id: str | None
    error: str | None


class EmailSender(Protocol):
    async def send(self, to: str, reply_to: str, subject: str, body: str) -> EmailResult: ...


class FakeEmailSender:
    def __init__(self):
        self.sent: list[dict] = []

    async def send(self, to: str, reply_to: str, subject: str, body: str) -> EmailResult:
        self.sent.append({"to": to, "reply_to": reply_to, "subject": subject, "body": body})
        return EmailResult(accepted=True, provider_message_id="fake-msg-1", error=None)


class PostmarkEmailSender:
    """Real Postmark implementation."""

    def __init__(self):
        settings = get_settings()
        self._token = settings.postmark_token
        self._from_email = settings.postmark_from_email

    def _build_payload(self, to: str, reply_to: str, subject: str, body: str) -> dict:
        return {
            "From": self._from_email,
            "To": to,
            "ReplyTo": reply_to,
            "Subject": subject,
            "TextBody": body,
            "MessageStream": "outbound",
        }

    def _parse_response(self, status_code: int, data: dict) -> EmailResult:
        if status_code == 200 and data.get("ErrorCode") == 0:
            return EmailResult(
                accepted=True,
                provider_message_id=data.get("MessageID"),
                error=None,
            )
        return EmailResult(
            accepted=False,
            provider_message_id=None,
            error=data.get("Message", "unknown error"),
        )

    async def send(self, to: str, reply_to: str, subject: str, body: str) -> EmailResult:
        payload = self._build_payload(to, reply_to, subject, body)
        headers = {
            "X-Postmark-Server-Token": self._token,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                "https://api.postmarkapp.com/email",
                json=payload,
                headers=headers,
            )
        try:
            data = resp.json()
        except Exception:
            data = {}
        return self._parse_response(resp.status_code, data)
