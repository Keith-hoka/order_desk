"""A minimal OpenID Connect provider for trying single sign-on locally.

It signs in whoever the environment names, without asking -- so it is for a
developer's machine only, never a deployment:

    MOCK_OIDC_EMAIL=ann@acme.test uv run python scripts/mock_oidc.py

Then give the web app (web/.env.local):

    AUTH_OIDC_ISSUER=http://localhost:9400
    AUTH_OIDC_ID=order-desk
    AUTH_OIDC_SECRET=mock-secret

MOCK_OIDC_SUB (default: the email) and MOCK_OIDC_EMAIL_VERIFIED=0 let the
refusals be tried too. Keys are made at start and kept in memory.
"""

import base64
import os
import time
import uuid
from urllib.parse import parse_qs, urlencode

import jwt
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse

PORT = int(os.environ.get("MOCK_OIDC_PORT", "9400"))
ISSUER = f"http://localhost:{PORT}"
EMAIL = os.environ.get("MOCK_OIDC_EMAIL", "ann@acme.test")
SUBJECT = os.environ.get("MOCK_OIDC_SUB", EMAIL)
EMAIL_VERIFIED = os.environ.get("MOCK_OIDC_EMAIL_VERIFIED", "1") != "0"
KEY_ID = "mock-key"

key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
app = FastAPI(title="mock OIDC provider")
codes: dict[str, dict] = {}  # authorization code -> what the client sent


def _b64(number: int) -> str:
    raw = number.to_bytes((number.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _claims() -> dict:
    return {"sub": SUBJECT, "email": EMAIL, "email_verified": EMAIL_VERIFIED, "name": EMAIL}


@app.get("/.well-known/openid-configuration")
def discovery() -> dict:
    return {
        "issuer": ISSUER,
        "authorization_endpoint": f"{ISSUER}/authorize",
        "token_endpoint": f"{ISSUER}/token",
        "userinfo_endpoint": f"{ISSUER}/userinfo",
        "jwks_uri": f"{ISSUER}/jwks",
        "response_types_supported": ["code"],
        "subject_types_supported": ["public"],
        "id_token_signing_alg_values_supported": ["RS256"],
        "code_challenge_methods_supported": ["S256"],
    }


@app.get("/jwks")
def jwks() -> dict:
    public = key.public_key().public_numbers()
    return {
        "keys": [
            {
                "kty": "RSA",
                "kid": KEY_ID,
                "use": "sig",
                "alg": "RS256",
                "n": _b64(public.n),
                "e": _b64(public.e),
            }
        ]
    }


@app.get("/authorize")
def authorize(redirect_uri: str, client_id: str, state: str = "", nonce: str = ""):
    """Approve at once and send the browser back with a code."""
    code = uuid.uuid4().hex
    codes[code] = {"client_id": client_id, "nonce": nonce}
    return RedirectResponse(f"{redirect_uri}?{urlencode({'code': code, 'state': state})}")


@app.post("/token")
async def token(request: Request) -> dict:
    form = parse_qs((await request.body()).decode())
    sent = codes.pop(form["code"][0])
    now = int(time.time())
    claims = {**_claims(), "iss": ISSUER, "aud": sent["client_id"], "iat": now, "exp": now + 300}
    if sent["nonce"]:  # a client that sent none rejects a token that carries one
        claims["nonce"] = sent["nonce"]
    id_token = jwt.encode(
        claims,
        key,
        algorithm="RS256",
        headers={"kid": KEY_ID},
    )
    return {"access_token": "mock", "token_type": "Bearer", "expires_in": 300, "id_token": id_token}


@app.get("/userinfo")
def userinfo() -> dict:
    return _claims()


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=PORT)
