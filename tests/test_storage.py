"""Tests for storage service pure functions."""
from app.services.storage import audio_key


def test_audio_key():
    assert audio_key("abc") == "audio/abc.webm"


def test_audio_key_with_uuid():
    assert audio_key("550e8400-e29b-41d4-a716-446655440000") == "audio/550e8400-e29b-41d4-a716-446655440000.webm"
