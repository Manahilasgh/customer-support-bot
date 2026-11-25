"""
Verifies Clerk session tokens (JWTs) using Clerk's public keys (JWKS).
No Clerk secret key is needed on the backend, only the issuer URL.
"""
import os
import jwt
from jwt import PyJWKClient
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from dotenv import load_dotenv

from . import repo

load_dotenv()

bearer = HTTPBearer(auto_error=False)
_jwks_client: PyJWKClient | None = None


def _issuer() -> str:
    return os.environ["CLERK_ISSUER"].rstrip("/")


def get_signing_key(token: str):
    """Fetch (and cache) Clerk's public key that matches this token."""
    global _jwks_client
    if _jwks_client is None:
        _jwks_client = PyJWKClient(f"{_issuer()}/.well-known/jwks.json")
    return _jwks_client.get_signing_key_from_jwt(token).key


def verify_token(token: str) -> dict:
    try:
        key = get_signing_key(token)
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            issuer=_issuer(),
            options={"require": ["exp", "iat", "sub", "iss"]},
            leeway=10,
        )
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    # Clerk puts the page origin that requested the token in "azp".
    allowed = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]
    azp = claims.get("azp")
    if allowed and azp and azp not in allowed:
        raise HTTPException(status_code=401, detail="Invalid token origin")
    return claims


async def current_user(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> dict:
    """Use as a dependency. The tenant comes from the verified token, never from the request body."""
    if creds is None:
        raise HTTPException(status_code=401, detail="Missing token")
    claims = verify_token(creds.credentials)
    return await repo.get_or_create_user(request.app.state.pool, claims["sub"])
