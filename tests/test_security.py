from app.security import hash_password, verify_password, make_token, read_token


def test_password_roundtrip():
    h = hash_password("hunter2")
    assert h != "hunter2"
    assert verify_password("hunter2", h) is True
    assert verify_password("wrong", h) is False


def test_token_roundtrip():
    token = make_token({"user_id": "abc"}, "secret")
    assert read_token(token, "secret") == {"user_id": "abc"}


def test_tampered_token_rejected():
    assert read_token("garbage", "secret") is None
