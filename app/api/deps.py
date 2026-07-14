from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.services.auth import decode_access_token, decode_admin_token

security = HTTPBearer(auto_error=False)


def get_optional_member_id(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
) -> int | None:
    if credentials is None:
        return None
    # optional 인증: 토큰이 만료·손상됐으면 401을 던지지 않고 익명(None)으로 강등한다.
    # (공개 목록 엔드포인트를 stale 토큰 보유 클라이언트도 익명으로 열람 가능)
    try:
        payload = decode_access_token(credentials.credentials)
    except HTTPException:
        return None
    return int(payload["sub"])


def get_required_member_id(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
) -> int:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="로그인이 필요합니다.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload = decode_access_token(credentials.credentials)
    return int(payload["sub"])


def require_admin(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
) -> None:
    """관리자 전용 엔드포인트 게이트. 관리자 토큰(type=admin)만 통과."""
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="관리자 인증이 필요합니다.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    decode_admin_token(credentials.credentials)
