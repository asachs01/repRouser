import pytest
from app.adapters.geocoder import FakeGeocoder
from app.adapters.email import FakeEmailSender
from app.adapters.voicemail import FakeVoicemailDeliverer
from app.adapters.claude import FakeDrafter
from app.adapters.roster import FakeRoster


@pytest.mark.asyncio
async def test_fake_geocoder_returns_result():
    r = await FakeGeocoder().lookup("1 Main", "Town", "NJ", "07001")
    assert r.matched is True and "federal_house" in r.districts


@pytest.mark.asyncio
async def test_fake_email_records_send():
    s = FakeEmailSender()
    res = await s.send("rep@gov", "me@x.com", "Subj", "Body")
    assert res.accepted is True
    assert len(s.sent) == 1


@pytest.mark.asyncio
async def test_fake_voicemail_records_call():
    d = FakeVoicemailDeliverer()
    res = await d.deliver("+15551234567", "https://x/audio.mp3", "intro")
    assert res.connected is True


@pytest.mark.asyncio
async def test_fake_drafter_includes_names():
    body = await FakeDrafter().draft("issue", "Sen. X", "US Senate", "Jane Doe", "NJ")
    assert "Sen. X" in body and "Jane Doe" in body


@pytest.mark.asyncio
async def test_fake_roster_returns_entries():
    assert len(await FakeRoster().fetch_all()) == 2
