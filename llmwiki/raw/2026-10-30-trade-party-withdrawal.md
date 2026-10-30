---
schema_version: "llmwiki-1.0"
id: "RAW-TRADE-PARTY-WITHDRAWAL-20261030-001"
type: "raw"
title: "Trade Party for Withdrawal Retention"
description: "User decisions that trade records point at a trade party instead of the member, so withdrawal deletes only the member and retained records are purged per record after their legal period"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "llmwiki"
  - "raw"
  - "member"
  - "credit"
  - "payment"
related_docs:
  - "../decisions/ADR-0034-trade-party-and-withdrawal-retention.md"
  - "../domains/credit-commerce.md"
verification: "corroborated"
created_at: "2026-10-30"
updated_at: "2026-10-30"
ingested_into:
  - "../decisions/ADR-0034-trade-party-and-withdrawal-retention.md"
  - "../domains/credit-commerce.md"
---
# Trade Party for Withdrawal Retention

이 문서는 2026-10-29~30 사용자 결정의 원문 근거다(api-svc 구조 점검 F11 ① 후속).

## Raw Input

배경: 159 는 탈퇴해도 거래 기록을 남기려고 원장·구매·권한·사진 해금의 회원 끈을 `SET NULL` 로 비웠다(050 의 결제와 같은 방식). `content_report` 는 `CASCADE` 라 신고자가 탈퇴하면 신고가 지워졌다. 처리방침은 신고 기록을 처리 완료 후 3년 보관한다고 적었다.

사용자 결정:
- 「nullable 이면 이상하다」 — 늘 상대가 있는 기록을 스키마가 말하지 못한다. 근본 해결로 간다.
- 검토 끝에 거래 당사자(`party`) 표를 둔다. 회원 번호는 당사자 번호이고, 거래 기록은 당사자를 가리킨다. 탈퇴는 회원 행만 지운다.
- 거래 표의 칸 이름은 `party_id` 로 바꾼다.
- 남길 연락처는 이메일·소셜 계정. 본인인증 정보(CI)는 남기지 않는다.
- 쇼츠 권한도 공급 기록이라 보존한다. 통화·채팅은 원장에 금액·참조가 남으므로 지운다.
- 처리되지 않은 신고는 기한이 시작되지 않았으므로 파기하지 않는다(신고 처리 경로가 없는 것은 따로 다룬다).
- 이미 회원 끈이 끊긴 기록은 「미상」 당사자 하나로 모은다. 지급 전에 환불된 스토어 거래(묘비)는 누가 샀는지 모르는 거래이므로 회원 없는 당사자를 받는다 — 회원이 필요한 것은 지급 요청 때뿐이고, 그때는 요청한 회원을 안다.
- 구조와 파기는 한 PR, DB 롤 분리(실질 접근 제한)는 별도 PR.

검토에서 버린 안: 탈퇴 때 보존 대상 행을 별도 보존 저장소로 옮기는 안. 결제 행은 탈퇴 뒤에도 늦은 확정(EXPIRED → PAID 포함)·취소·스토어 환불을 받는 운영 행이라, 옮기면 결제 조회 입구가 둘이 되고 진행 중 결제를 막아야 했다.

## Agent Notes

- 결정과 근거는 ADR-0034 에 합성했다. 크레딧 도메인 문서의 유일 제약 칸 이름을 `party_id` 로 고쳤다.
- 탈퇴 뒤 늦게 확정된 결제는 받을 회원이 없으므로 적립하지 않고 보상 취소를 적는다(전에는 로그만 남기고 사람이 환불했다).

## Required Follow-up

- DB 롤 분리(당사자 연락처의 실질 접근 제한)
- backoffice 대시보드·읽기 권한 GRANT 의 칸 이름(`member_id`·`user_id` → `party_id`)
- 같은 종류로 남긴 것: `app_preregistration` SET NULL, `payment_webhook` 원문 보존, 신고 처리 경로 없음
