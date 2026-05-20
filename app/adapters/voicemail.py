from typing import Protocol
from dataclasses import dataclass
from xml.sax.saxutils import escape

import httpx

from app.config import get_settings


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
    """Real Twilio implementation."""

    def __init__(self):
        settings = get_settings()
        self._account_sid = settings.twilio_account_sid
        self._auth_token = settings.twilio_auth_token
        self._from_number = settings.twilio_from_number

    def _build_twiml(self, audio_url: str, intro_text: str) -> str:
        safe_intro = escape(intro_text)
        safe_url = escape(audio_url)
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<Response>"
            f"<Say>{safe_intro}</Say>"
            f"<Play>{safe_url}</Play>"
            "</Response>"
        )

    def _parse_status(self, call_status: str, answered_by: str | None = None) -> str:
        if call_status == "completed":
            if answered_by and answered_by.startswith("machine"):
                return "machine"
            if answered_by == "human":
                return "human"
            return "completed"
        if call_status == "no-answer":
            return "no-answer"
        if call_status == "busy":
            return "busy"
        if call_status in ("failed", "canceled"):
            return "failed"
        return call_status

    async def deliver(self, to_number: str, audio_url: str, intro_text: str) -> CallResult:
        twiml = self._build_twiml(audio_url, intro_text)
        url = f"https://api.twilio.com/2010-04-01/Accounts/{self._account_sid}/Calls.json"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                url,
                auth=(self._account_sid, self._auth_token),
                data={
                    "To": to_number,
                    "From": self._from_number,
                    "Twiml": twiml,
                    "MachineDetection": "DetectMessageEnd",
                },
            )
        try:
            data = resp.json()
        except Exception:
            data = {}
        if resp.is_success:
            return CallResult(
                connected=True,
                provider_call_id=data.get("sid"),
                outcome=self._parse_status(data.get("status", ""), data.get("answered_by")),
                error=None,
            )
        return CallResult(
            connected=False,
            provider_call_id=None,
            outcome="failed",
            error=data.get("message", "twilio error"),
        )
