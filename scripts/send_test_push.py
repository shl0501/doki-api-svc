"""푸시 배선이 실기기까지 이어졌는지 확인하는 발송 스크립트.

실행:
    uv run python -m scripts.send_test_push --member-id 1
    uv run python -m scripts.send_test_push --token <FCM 토큰> --title 안녕 --body 테스트

사전 조건:
  - .env 의 FCM_CREDENTIALS_FILE 에 Firebase 서비스 계정 JSON 경로가 있을 것
  - Firebase 콘솔에 APNs 인증키가 올라가 있을 것 (없으면 200 을 받아도 배달되지 않는다)
  - 실기기일 것 — 시뮬레이터는 원격 푸시를 받지 못한다

--token 을 주면 DB 를 거치지 않는다. 앱 로그의 "[push] 토큰 등록 완료" 직전에
찍히는 토큰을 그대로 붙여 넣으면 서버 저장이 안 된 상태에서도 확인할 수 있다.
"""

import argparse
import asyncio
import logging

from app.db.session import AsyncSessionLocal
from app.services.member import push_send, push_token


async def main() -> None:
    parser = argparse.ArgumentParser(description="테스트 푸시 발송")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--member-id", type=int, help="이 회원의 등록된 기기 전부에 보낸다")
    target.add_argument("--token", help="FCM 토큰으로 직접 보낸다(DB 미사용)")
    parser.add_argument("--title", default="도키랩스", help="알림 제목")
    parser.add_argument("--body", default="푸시 배선 테스트입니다.", help="알림 본문")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    if args.token:
        sent = await push_send.send_to_tokens(
            None, [args.token], title=args.title, body=args.body
        )
        print(f"발송 접수: {sent}/1")
        return

    async with AsyncSessionLocal() as db:
        tokens = await push_token.tokens_for(db, args.member_id)
        if not tokens:
            print(f"회원 {args.member_id} 에게 등록된 기기가 없습니다. 앱에서 로그인 후 다시 시도하세요.")
            return
        sent = await push_send.send_to_member(
            db, args.member_id, title=args.title, body=args.body
        )
        print(f"발송 접수: {sent}/{len(tokens)}")


if __name__ == "__main__":
    asyncio.run(main())
