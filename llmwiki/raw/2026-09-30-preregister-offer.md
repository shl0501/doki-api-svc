---
schema_version: "llmwiki-1.0"
id: "RAW-PREREGISTER-OFFER-20260930-001"
type: "raw"
title: "App pre-registration window with a one-time credit offer"
description: "User request on 2026-09-30 for a web pre-registration window that sells discounted credit packages only inside that window, with prices editable in the database"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "credit"
  - "commerce"
  - "promotion"
  - "preregistration"
related_docs:
  - "../domains/credit-commerce.md"
verification: "corroborated"
created_at: "2026-09-30"
updated_at: "2026-09-30"
ingested_into:
  - "../domains/credit-commerce.md"
---
# App pre-registration window with a one-time credit offer

이 문서는 2026-09-30 사용자가 요청한 앱 사전신청 창과 그 창 전용 특가 상품의 원문 근거다.

## Raw Input

사용자 요청은 다음과 같았다.

- 웹 상단 배너에 "앱 다운로드 받기"를 두고, 누르면 사전신청을 받는다.
- 입력란은 글자로 받는다. 이메일이든 전화번호든 무엇이든 적을 수 있게 한다.
- 창에는 "이 창에서만 결제할 수 있는 할인 특가"로 크레딧 상품을 네 개쯤 놓는다.
- 창이 꺼지면 다시 볼 수 없다고 알린다.
- 창이 언제 뜨는지와 디자인은 구현하는 쪽에 맡긴다.
- 크레딧과 가격은 DB 에 두어 운영자가 직접 고칠 수 있게 한다.

## Decisions Made While Implementing

사용자가 맡긴 범위 안에서 다음을 정했다.

- 특가는 사전신청을 **마친 직후** 그 창에서 한 번 보여 준다. 신청하지 않은 사람에게는 보이지 않는다.
- "닫으면 다시 볼 수 없다"와 "이 창에서만 결제할 수 있다"는 화면에 적는 말이므로 실제로 그렇게
  동작해야 한다. 특가 상품은 상시 가격표에 나오지 않고, 창은 띄운 순간 본 것으로 기록한다.
- 상품을 고른 사람은 로그인과 본인인증을 다녀와야 하므로 고른 상품을 24시간 동안 결제할 수 있다.
- 할인율은 상시 상품의 크레딧당 값과 견줘 계산하고, 싸지 않으면 할인이라고 적지 않는다.
- 연락처는 개인정보이므로 수집·이용 동의를 받아야 신청할 수 있다. 광고성 정보 수신은 선택 동의다.
- 창과 결제는 운영 스위치 `promo.preregister.enabled` 로 함께 열고 닫는다. 마이그레이션은 스위치를
  꺼진 채로 넣는다. 처음 넣는 가격은 출발점일 뿐이고 운영자가 확인한 뒤 켠다.

## Follow-up Request

같은 날 사용자가 누가 사전신청하면 알림을 받을 방법을 물었다. 새 신청이 저장될 때 Discord 또는
Slack 수신 웹훅으로 알리도록 했다. 알림의 연락처는 가려서 보내고 전체 값은 DB 에서 본다.

사용자는 이어서 "사전신청하면 크레딧을 준다고 적으라"고 했다. 수량은 정하지 않았다. 적은 만큼
실제로 지급하도록 했고 수량은 운영 설정 `promo.preregister.bonus_credits` 에 두었다. 처음 넣는
값 30 은 구현하는 쪽이 고른 출발값이다.

이어서 사용자는 "사전신청에서 전화번호를 적고 신청을 마치면, 다음 창 위에 나중에 그 번호로
본인인증하면 크레딧을 준다고 띄우라"고 했다. 지급 조건을 로그인에서 **신청한 번호로 본인인증**으로
바꿨다. 적은 대로 지급해야 하므로 문구만 바꾸지 않고 서버의 지급 경로도 옮겼다.

## Open Points

- 보너스 수량 30 은 운영자가 확인하지 않은 값이다.

- 개인정보처리방침에는 사전신청 연락처 수집이 아직 적혀 있지 않다. 스위치를 켜기 전에 개정해야 한다.
- 같은 사람이 브라우저 저장소를 지우면 특가를 다시 볼 수 있다. 회원 단위의 1회 구매 제한은 넣지 않았다.
