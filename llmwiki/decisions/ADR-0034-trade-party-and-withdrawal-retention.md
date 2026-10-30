---
schema_version: "llmwiki-1.0"
id: "ADR-0034"
type: "decision"
title: "Trade Party and Withdrawal Retention"
description: "Trade records point at a trade party that issues member numbers, so withdrawal deletes only the member while trade records stay until a per-record legal period ends and a daily purge removes them"
status: "draft"
owners:
  - "TBD"
tags:
  - "member"
  - "credit"
  - "payment"
  - "privacy"
applies_to:
  - "app/models/member/party.py"
  - "app/services/member/delete.py"
  - "app/services/member/retention.py"
  - "app/services/payment/complete.py"
  - "app/services/payment/iap/grant.py"
  - "alembic/versions/160_trade_party.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-10-30-trade-party-withdrawal.md"
  - kind: "test"
    path: "tests/integration/test_member_delete_postgres.py"
  - kind: "test"
    path: "tests/integration/test_retention_purge_postgres.py"
  - kind: "test"
    path: "tests/test_withdrawal_scope_contract.py"
  - kind: "test"
    path: "tests/migrations/test_trade_party_migration.py"
related_docs:
  - "ADR-0001-member-identity-persistence.md"
  - "ADR-0021-portone-payment-integration.md"
  - "ADR-0031-store-in-app-purchase.md"
  - "../domains/credit-commerce.md"
  - "../raw/2026-10-30-trade-party-withdrawal.md"
verification: "corroborated"
created_at: "2026-10-30"
updated_at: "2026-10-30"
---
# Context

탈퇴는 앱 안에서 끝나야 하고(App Store 5.1.1), 처리방침은 탈퇴 때 서비스용 개인정보를 지우되 거래 기록은 정한 기간 보관하고 기간이 지나면 파기한다고 적었다(대금결제·공급 기록 5년, 신고 기록 처리 완료 후 3년, `app/legal/documents_v2.py`). 그래서 회원 한 사람에게 생명 주기가 다른 두 가지가 붙어 있다. 탈퇴하면 바로 지울 서비스 신원과, 기록마다 기간이 정해진 거래 기록이다.

050·159 는 이 둘을 가르지 않고 거래 기록의 회원 끈을 `SET NULL` 로 비웠다. 그 결과 다음 문제가 생겼다.

- 늘 상대가 있는 기록인데 스키마가 그것을 말하지 못했다.
- 탈퇴 뒤에는 그 기록이 누구의 것이었는지 알 수 없었다.
- 결제 코드 곳곳에 `member_id is None` 분기가 흩어졌다.
- 파기하는 곳이 없었다.
- 신고(`content_report`)는 `CASCADE` 라 신고자가 탈퇴하면 3년 보관해야 할 신고가 지워졌다.

# Decision

- **번호는 거래 당사자가 발급한다.**
  - 거래 당사자 표 `party` 가 번호를 발급하고, 회원은 그 번호를 그대로 쓴다(`member.id` → `party.id`).
  - 회원 없는 당사자도 같은 번호 체계에서 번호를 받는다. 탈퇴한 사람, 그리고 지급 전에 환불된 스토어 거래처럼 처음부터 누구인지 모르는 거래가 여기에 해당한다.
- **거래 기록은 당사자를 가리킨다.**
  - 대상: 결제, 지갑, 원장, 구매, 쇼츠 권한, 특별행동 권한, 사진 해금, 신고.
  - 칸은 `party_id NOT NULL`, 대상 FK 는 `party.id`, `ondelete="CASCADE"` 다.
  - lot·원장은 지갑을 `NOT NULL CASCADE` 로 가리킨다.
- **탈퇴는 회원 행 하나를 지운다.** 한 트랜잭션에서 아래를 차례로 한다.
  - 회원 행을 먼저 잠근다.
  - 남은 크레딧을 원장에 「소멸」로 적어 지갑을 0 으로 만든다.
  - 이메일·소셜 계정을 `party_contact` 로 옮긴다. 본인인증 정보(CI)는 남기지 않는다.
  - 사용자 이벤트 로그를 지운다.
  - `DELETE member` 를 실행한다. 회원을 가리키는 서비스 데이터는 `CASCADE` 로 지워진다.
- **탈퇴 뒤에 오는 결제 이벤트도 같은 결제 행에서 처리한다.**
  - 대상: 늦은 확정, PG 취소, 스토어 환불.
  - 결제창을 연 채 탈퇴한 뒤 결제가 확정되면 받을 회원이 없다. 이때는 적립하지 않고 보상 취소를 적는다(`confirm_paid`). 이 확정은 회원 행을 공유 잠금으로 읽으므로 탈퇴와 순서가 정해진다.
  - 취소·환불의 크레딧 회수는 탈퇴로 0 이 된 지갑에서 아무것도 거두지 않는다.
- **스토어 지급 판정은 결제 표 하나를 본다.**
  - 거래 키가 다른 당사자(탈퇴 계정 포함)의 결제로 있으면 409 `PURCHASE_ALREADY_USED` 다.
  - 묘비가 있으면 409 `PURCHASE_REVOKED` 다.
- **파기는 하루 한 번 돈다.**
  - `retention.purge_expired` 가 회원 없는 당사자의 기록만, 기록마다 기한이 지난 것부터 지운다.
  - 처리되지 않은 신고는 기한이 시작되지 않았으므로 두지 않는다.
  - 남길 기록이 없는 당사자는 연락처·지갑과 함께 지운다.
  - 제어 역할 프로세스가 돌리고, PostgreSQL 권고 잠금으로 한 번만 돈다.
- **탈퇴가 지우는 표와 남기는 표는 FK 가 정하고, 목록은 `retention.py` 에 있다.**
  - 회원을 가리키는 표는 `DELETED_WITH_MEMBER` 에, 당사자를 가리키는 표는 `PURGE_RULES` 에 적는다.
  - 계약 시험이 모델 FK 와 대조하므로, 새 표가 회원이나 당사자를 가리키면 분류하기 전까지 시험이 깨진다.

# Consequences

- 거래 기록에 nullable 회원 칸이 없다. 결제 경로의 `member_id is None` 분기는 「당사자에 회원이 없음」 한 곳(늦은 확정)으로 줄었다.
- 결제창을 연 채 탈퇴한 뒤의 확정은 사람이 환불하지 않고 보상 취소 outbox 로 자동 환불된다.
- 쇼츠 권한과 신고는 전에는 탈퇴 때 지워졌지만 이제 보존된다.
- 160 이전에 회원 끈이 끊긴 기록은 「미상」 당사자 하나에 모였다. 누구 것인지는 되살릴 수 없고, 주문번호로만 찾는다.
- 처리방침 :261 의 「접근을 제한해 별도 분리」 중 분리는 연락처를 회원 행에서 `party_contact` 로 떼는 것으로 한다. 실질 접근 제한(서빙 롤과 소유 롤 분리)은 아직 없다. api-svc 는 `api_owner` 한 롤로 서빙한다.
- backoffice 는 같은 DB 를 읽으므로 대시보드 SQL 과 `dashboard_reader` 권한의 칸 이름을 `party_id` 로 맞춰야 한다. api-svc 마이그레이션 뒤, backoffice 배포 전까지는 그 집계가 실패한다.

# Reconsider When

- 서빙 롤을 소유 롤과 나눌 때. `party_contact` 를 정해진 함수로만 읽고 쓰게 한다.
- 신고 처리 경로가 생길 때. `resolved_at` 을 채워야 신고 파기 기한이 시작된다.
- 같은 사람이 다시 가입했을 때 옛 당사자와 잇는 기능이 필요할 때. 지금은 잇지 않는다.

# Verification

- `tests/integration/test_member_delete_postgres.py`: 크레딧으로 산 기록이 있는 회원이 탈퇴하면 다음이 확인된다.
  - 당사자와 거래 기록이 같은 번호로 남는다.
  - 서비스 데이터는 지워진다.
  - 남은 크레딧이 소멸 한 줄로 적히고 지갑·lot 이 0 이 된다.
  - 연락처가 남는다.
- `tests/integration/test_retention_purge_postgres.py`: 회원 없는 당사자의 기한 지난 기록만 지운다. 미처리 신고와 회원 있는 당사자는 그대로 두고, 남길 것이 없는 당사자를 지운다.
- `tests/routes/test_payments_api.py`: 탈퇴 뒤 웹훅으로 확정된 결제는 적립 없이 보상 취소되고, worker 가 PG 취소를 건다.
- `tests/routes/test_payments_iap_api.py`: 다음 세 경우를 확인한다.
  - 탈퇴 계정의 거래는 새 계정에 지급되지 않는다.
  - 탈퇴 뒤 환불은 기록된다.
  - 지급 전 환불은 회원 없는 당사자 몫으로 남는다.
- `tests/test_withdrawal_scope_contract.py`: 회원·당사자를 가리키는 표가 두 목록과 같다.
- `tests/migrations/test_trade_party_migration.py`: 다음을 확인한다.
  - 160 이 FK 를 바꾼다.
  - 끈 끊긴 기록은 「미상」 당사자로, 묘비는 따로 옮긴다.
  - 새 번호가 겹치지 않는다.
  - downgrade 는 159 모양으로 되돌리고, 회원 없는 당사자의 신고가 있으면 거부한다.
