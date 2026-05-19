from typing import Protocol
from dataclasses import dataclass


@dataclass
class CallResult:
    connected: bool
    provider_call_id: str | None
    outcome: str
    error: str | None


class VoicemailDeliverer(Protocol):
    async def deliver(self, to_number: str, audio_url: str, intro_text: str) -> CallResult: ...


class FakeVoicemailDeliverer:
    def __init__(self):
        self.calls: list[dict] = []

    async def deliver(self, to_number: str, audio_url: str, intro_text: str) -> CallResult:
        self.calls.append({"to_number": to_number, "audio_url": audio_url, "intro_text": intro_text})
        return CallResult(connected=True, provider_call_id="fake-call-1", outcome="machine", error=None)


class TwilioVoicemailDeliverer:
    """Real implementation — filled in by Task 11."""

    async def deliver(self, to_number: str, audio_url: str, intro_text: str) -> CallResult:
        raise NotImplementedError
