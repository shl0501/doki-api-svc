# 2026-09-21 — 결제·본인확인 약관 4종을 DB 게시 체계로 옮겼다

## 무엇을 바꿨나

- `app/legal/documents_v2.py` 에 시점 동의 문서 4종 신설:
  `payment_terms`(결제 서비스 이용약관), `payment_privacy_consent`,
  `payment_third_party`(포트원·KG이니시스), `identity_privacy_consent`(NHN KCP 본인확인).
- 전부 **is_required=False** — 가입 재동의 묶음(consent_version)에 안 들어간다.
  동의 자체는 결제·본인인증 화면의 체크박스가 그 시점에 받는다.
- `data/seed/terms/` 에 이 4종만 동결(v1, 시행 2026-09-21). 회사명 도키랩스·대표
  이상현으로 렌더링. **v2 전체 묶음(terms_of_service v2 등)은 동결하지 않았다** —
  그건 privacy v1 은퇴 + 전 회원 재동의 트리거라 별도 결정이 필요하다.
- `scripts/seed.py` TERMS_DOC_KEYS 허용 목록에 4종 추가.
- web(frontend-web-payment): TermsDocumentId 4종 추가, 충전 시트 약관 3줄과
  본인인증 페이지 링크를 새 문서로 연결. 문서 본문은 서버(/api/v1/terms)에서 온다.

## 왜

충전 시트의 "제3자 제공 동의" 줄이 개인정보처리방침(privacyPolicy)을 열고 있었고,
본인인증 동의 체크에는 근거 문서 자체가 없었다. 결제(전상법 보존기간 5/5/3년)와
본인확인(CI·생년월일 수집, 이름·전화 미수집) 사실관계에 맞는 문서를 만들어
DB 게시 체계(terms_document, 불변 버전)로 태웠다.

## 다음 세션이 알아야 할 것

- 배포하면 `seed` 잡이 `scripts.seed load` 로 4종을 자동 게시한다. 마이그레이션 없음.
- 시드 파일은 불변이다 — 본문 고치려면 documents_v2 에서 버전을 올려 새로 동결한다.
- v2 전체 묶음 동결·게시는 미결: LEGAL_* 실값 확정(사업자등록 후) + AI 공급자
  env 를 운영 기준으로 맞춘 뒤 `publish_legal_v2` 실행 + 재동의 공지 계획이 필요.
- 법률 검토를 받은 문서가 아니다. 정식 오픈 전에 변호사 검토를 권장.
