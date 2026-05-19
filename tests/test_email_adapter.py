"""Tests for PostmarkEmailSender pure methods (no network)."""
import pytest
from app.adapters.email import PostmarkEmailSender


@pytest.fixture
def sender(monkeypatch):
    """Return a PostmarkEmailSender with dummy settings (no network)."""
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///./test.db")
    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    return PostmarkEmailSender()


def test_build_payload(sender):
    payload = sender._build_payload(
        to="rep@example.gov",
        reply_to="citizen@example.com",
        subject="Please vote yes",
        body="Dear Representative,\n\nPlease vote yes.",
    )
    assert payload["To"] == "rep@example.gov"
    assert payload["ReplyTo"] == "citizen@example.com"
    assert payload["Subject"] == "Please vote yes"
    assert payload["TextBody"] == "Dear Representative,\n\nPlease vote yes."
    assert payload["MessageStream"] == "outbound"
    assert "From" in payload


def test_parse_response_success(sender):
    result = sender._parse_response(
        status_code=200,
        data={"ErrorCode": 0, "MessageID": "abc-123", "Message": "OK"},
    )
    assert result.accepted is True
    assert result.provider_message_id == "abc-123"
    assert result.error is None


def test_parse_response_failure(sender):
    result = sender._parse_response(
        status_code=422,
        data={"ErrorCode": 300, "Message": "Invalid token"},
    )
    assert result.accepted is False
    assert result.provider_message_id is None
    assert result.error == "Invalid token"


def test_parse_response_non_json_body(sender):
    """Non-JSON response (e.g. 5xx HTML) degrades to accepted=False."""
    result = sender._parse_response(status_code=502, data={})
    assert result.accepted is False
    assert result.provider_message_id is None
