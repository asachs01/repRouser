from typing import Protocol
from dataclasses import dataclass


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
    """Real implementation — filled in by Task 11."""

    async def send(self, to: str, reply_to: str, subject: str, body: str) -> EmailResult:
        raise NotImplementedError
