"""A test identity provider: an RSA key, its JWKS served from memory (no network), and tokens signed with it.

Only for tests. The verifier under test is the real one (`iakare_api.auth.OidcVerifier`) with PyJWT's real
`PyJWKClient`; only the HTTP fetch of the key set is replaced.
"""

from __future__ import annotations

import json
import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from iakare_api.auth import OidcVerifier

ISSUER = "https://issuer.test/realms/iakare"
AUDIENCE = "iakare-api"


class MemoryJWKClient(jwt.PyJWKClient):
    def __init__(self, jwks: dict[str, Any]) -> None:
        super().__init__(f"{ISSUER}/certs", cache_jwk_set=True, lifespan=300)
        self.jwks = jwks
        self.fetches = 0

    def fetch_data(self) -> Any:
        self.fetches += 1
        return self.jwks


class TestIssuer:
    __test__ = False  # not a test class

    def __init__(self, kid: str = "k1") -> None:
        self.kid = kid
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = json.loads(RSAAlgorithm.to_jwk(self.key.public_key()))
        self.jwks = {"keys": [public | {"kid": kid, "use": "sig", "alg": "RS256"}]}
        self.client = MemoryJWKClient(self.jwks)

    def verifier(self) -> OidcVerifier:
        return OidcVerifier(issuer=ISSUER, audience=AUDIENCE, algorithms=["RS256"], jwks=self.client)

    def claims(self, sub: str, **extra: Any) -> dict[str, Any]:
        now = int(time.time())
        return {"iss": ISSUER, "aud": AUDIENCE, "sub": sub, "iat": now, "exp": now + 300} | extra

    def token(self, sub: str, *, key: Any = None, kid: str | None = None, alg: str = "RS256", **extra: Any) -> str:
        return jwt.encode(self.claims(sub, **extra), key or self.key, algorithm=alg, headers={"kid": kid or self.kid})

    def bearer(self, sub: str, **extra: Any) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token(sub, **extra)}"}
