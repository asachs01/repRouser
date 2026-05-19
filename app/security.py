import json
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from itsdangerous import URLSafeTimedSerializer, BadSignature

_ph = PasswordHasher()


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return _ph.verify(hashed, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def make_token(payload: dict, secret: str) -> str:
    return URLSafeTimedSerializer(secret).dumps(json.dumps(payload))


def read_token(token: str, secret: str, max_age: int = 86400) -> dict | None:
    try:
        raw = URLSafeTimedSerializer(secret).loads(token, max_age=max_age)
        return json.loads(raw)
    except (BadSignature, ValueError):
        return None
