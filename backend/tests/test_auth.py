import time
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException

from app import auth, repo
from app.db import init_pool, close_pool

ISSUER = "https://test-app.clerk.accounts.dev"


@pytest.fixture
def rsa_keys():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("CLERK_ISSUER", ISSUER)
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://localhost:3000")


def make_token(private_key, **overrides):
    now = int(time.time())
    claims = {"sub": "user_123", "iss": ISSUER, "iat": now, "exp": now + 60, "azp": "http://localhost:3000"}
    claims.update(overrides)
    return jwt.encode(claims, private_key, algorithm="RS256")


def test_valid_token_accepted(monkeypatch, rsa_keys):
    monkeypatch.setattr(auth, "get_signing_key", lambda t: rsa_keys.public_key())
    claims = auth.verify_token(make_token(rsa_keys))
    assert claims["sub"] == "user_123"


@pytest.mark.parametrize("bad", [
    {"exp": int(time.time()) - 3600},             # expired
    {"iss": "https://evil.example"},              # wrong issuer
    {"azp": "https://evil.example"},              # wrong origin
])
def test_bad_tokens_rejected(monkeypatch, rsa_keys, bad):
    monkeypatch.setattr(auth, "get_signing_key", lambda t: rsa_keys.public_key())
    with pytest.raises(HTTPException) as e:
        auth.verify_token(make_token(rsa_keys, **bad))
    assert e.value.status_code == 401


def test_token_signed_by_other_key_rejected(monkeypatch, rsa_keys):
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(auth, "get_signing_key", lambda t: rsa_keys.public_key())
    with pytest.raises(HTTPException):
        auth.verify_token(make_token(other))


async def test_first_login_creates_tenant_then_reuses_it():
    pool = await init_pool()
    try:
        first = await repo.get_or_create_user(pool, "test_clerk_user_1")
        again = await repo.get_or_create_user(pool, "test_clerk_user_1")
        other = await repo.get_or_create_user(pool, "test_clerk_user_2")
        assert first == again
        assert other["tenant_id"] != first["tenant_id"]
    finally:
        await pool.execute(
            "delete from tenants where id in (select tenant_id from users where clerk_user_id like 'test_clerk_user_%')"
        )
        await close_pool()
