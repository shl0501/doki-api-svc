# 앱 안 피드백: 닫으면 며칠 뒤·최대 세 번만 다시 묻기

## 무엇을 바꿨나
api-svc 3a5babf (마이그레이션 152, `POST /members/me/feedback/dismiss`, GET 에 `ask`) ·
frontend f67560e (Android·웹·iOS 가 닫으면 dismiss 를 부르고 `ask` 를 따른다).

## 왜
1.0.43 은 창을 닫아도 앱을 다시 켜면 또 묻는다. 지시: 닫으면 며칠 뒤, 최대 세 번, 응답하면 그만.
기기·웹을 오가도 이어지도록 횟수는 서버(`member_feedback_prompt`)에 둔다.
같은 날 보상은 30 → 100 으로 올렸다(운영 app_config 값, CloudShell q87 — 코드 기본값 30 은 그대로).

## 규칙
ask = enabled && 안 냈음 && dismissed < `promo.feedback.max_asks`(3)
      && (닫은 적 없음 || 마지막으로 닫은 지 `promo.feedback.retry_days`(3)일 지남).
간격·횟수는 app_config 로 배포 없이 바꾼다. 설정 행을 못 읽으면 묻지 않는다.

## 지금 진행 중인 것
서버 배포 → Android 1.0.44(45) 출시가 필요하다. 1.0.43 은 ask 를 몰라 예전 동작(실행마다 한 번) 그대로.

## 다음 세션이 알아야 할 것
- 되돌리기: downgrade 152 는 표와 설정 두 행을 지운다. 앱은 ask 가 없으면 예전 규칙으로 돌아간다.
- dismiss 는 지갑 행을 잠가 같은 회원의 제출과 줄 세운다(`_locked_user_credit`).
