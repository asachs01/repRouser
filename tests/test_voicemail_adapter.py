"""Tests for TwilioVoicemailDeliverer pure methods (no network)."""
import pytest
from app.adapters.voicemail import TwilioVoicemailDeliverer


@pytest.fixture
def deliverer(monkeypatch):
    """Return a TwilioVoicemailDeliverer with dummy settings (no network)."""
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///./test.db")
    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    return TwilioVoicemailDeliverer()


def test_build_twiml(deliverer):
    twiml = deliverer._build_twiml(
        audio_url="https://example.com/audio.webm",
        intro_text="Hello, this is a message from your constituent.",
    )
    assert "<Say>" in twiml
    assert "Hello, this is a message from your constituent." in twiml
    assert "<Play>" in twiml
    assert "https://example.com/audio.webm" in twiml
    assert "<Response>" in twiml


def test_build_twiml_escapes_xml_special_chars(deliverer):
    twiml = deliverer._build_twiml(
        audio_url="https://example.com/audio.webm",
        intro_text="Hello & goodbye",
    )
    assert "&amp;" in twiml
    assert "Hello & goodbye" not in twiml


def test_parse_status_machine(deliverer):
    assert deliverer._parse_status("completed", "machine_start") == "machine"


def test_parse_status_machine_end(deliverer):
    assert deliverer._parse_status("completed", "machine_end_behavior_tone") == "machine"


def test_parse_status_human(deliverer):
    assert deliverer._parse_status("completed", "human") == "human"


def test_parse_status_completed_no_answered_by(deliverer):
    assert deliverer._parse_status("completed") == "completed"


def test_parse_status_no_answer(deliverer):
    assert deliverer._parse_status("no-answer") == "no-answer"


def test_parse_status_busy(deliverer):
    assert deliverer._parse_status("busy") == "busy"


def test_parse_status_failed(deliverer):
    assert deliverer._parse_status("failed") == "failed"


def test_parse_status_canceled(deliverer):
    assert deliverer._parse_status("canceled") == "failed"


def test_parse_status_unknown(deliverer):
    assert deliverer._parse_status("queued") == "queued"
