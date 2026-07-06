import base64
import json
import logging
from typing import Any

logger = logging.getLogger("dokilabs.auth")


def token_fingerprint(token: str) -> str:
    if not token:
        return "empty"
    return f"len={len(token)} prefix={token[:16]}...suffix=...{token[-12:]}"


def jwt_payload_preview(token: str) -> dict[str, Any]:
    try:
        parts = token.split(".")
        if len(parts) < 2:
            return {"error": "not_a_jwt"}

        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded))
        return {
            "iss": payload.get("iss"),
            "aud": payload.get("aud"),
            "sub_prefix": str(payload.get("sub", ""))[:12],
            "email": payload.get("email"),
            "email_verified": payload.get("email_verified"),
            "exp": payload.get("exp"),
        }
    except Exception as error:
        return {"error": f"decode_failed:{type(error).__name__}"}


def log_claims(provider: str, claims: dict[str, Any]) -> None:
    logger.info(
        "%s token verified | sub=%s email=%s email_verified=%s aud=%s iss=%s",
        provider,
        str(claims.get("sub", ""))[:20],
        claims.get("email"),
        claims.get("email_verified"),
        claims.get("aud"),
        claims.get("iss"),
    )
