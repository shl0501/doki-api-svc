from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.services.auth import decode_access_token

security = HTTPBearer(auto_error=False)


def get_optional_member_id(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
) -> int | None:
    if credentials is None:
        return None
    payload = decode_access_token(credentials.credentials)
    return int(payload["sub"])
