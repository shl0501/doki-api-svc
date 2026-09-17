"""웹 전용 프로세스가 외부에 내놓는 작은 API 표면.

라우트 구현은 앱 API와 공유하지만 라우터 조합과 프로세스 수명 주기는 분리한다.
따라서 웹 로그인 설정이나 결제 트래픽 때문에 앱 API를 재시작할 필요가 없다.
"""

from fastapi import APIRouter

from app.api.routes import auth, health, identity, payments


web_api_router = APIRouter()
web_api_router.include_router(health.router)
web_api_router.include_router(auth.router)
web_api_router.include_router(identity.router)
web_api_router.include_router(payments.router)
