"""Tests for storage service pure functions."""
from app.services.storage import pending_audio_key


def test_pending_audio_key():
    assert pending_audio_key("user1", "official1") == "audio/pending/user1/official1.webm"
