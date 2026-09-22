# 약관·동의·개인정보 처리 전수 점검 (2026-09-22)

> 이 문서는 구현과 운영 준비 상태를 맞추기 위한 점검 기록이다. 최종 게시 전에는 실제 계약서,
> 사업자 신고 내용과 운영 설정을 기준으로 변호사·개인정보 전문가의 검토를 받는다. 동의 항목은
> 많다고 안전한 것이 아니며, 실제 처리 목적별로 구분되고 서비스 동작과 일치해야 한다.

## 이번 변경에서 맞춘 사항

- 일반 서비스 가입 연령을 만 18세 이상으로 통일하고 서버가 생년월일로 다시 검증한다.
  소셜 로그인이 닉네임을 제공하더라도 iOS·Android·웹 모두 생년월일이 없으면 프로필 확인을
  건너뛰지 않으며, 연령 확인을 필수 약관 동의보다 먼저 진행한다.
- 법령상 성인 확인이 필요한 콘텐츠는 휴대폰 본인확인을 통과한 만 19세 이상에게만 제공한다.
- 이용약관에 생성형 AI 고지, AI 생성물 표시, 확률적 결과, 관계·친밀도 수치의 오락적 성격,
  민감정보 입력 금지, 자동 제한에 대한 사람의 재검토, 신고·권리침해 절차를 추가했다.
- 개인정보처리방침에 음성 전사, 대화문, 친밀도·스테이지 결과, 신고, 결제, CI, 푸시,
  Firebase Analytics·Crashlytics, 보안 로그를 실제 처리 항목으로 명시했다.
- OpenAI 음성 전사와 운영 AI 공급자의 국외 이전 목적·항목·시점·보유기간·거부 영향을 명시했다.
- Gemini 무료/유료 API의 데이터 이용 조건을 분리했고, 운영은 유료 모드가 아니면 부팅·약관
  동결을 거절한다.
- 결제 동의를 이용약관, 개인정보 수집·이용, 제3자 제공의 세 체크 항목으로 분리했다.
- 결제·정기결제·본인확인 직전 동의를 회원, 요청 식별자, 플랫폼, 현재 게시 문서별 버전,
  동의시각과 함께 서버의 append-only 감사 기록으로 남긴다. 같은 요청 재시도는 한 건으로 유지한다.
- Android도 필수 약관 버전과 선택 마케팅 동의를 서버에 저장한 뒤에만 앱에 진입한다.
- 마케팅 동의에 야간 광고 제한, 철회 방법, 14일 이내 처리 결과 고지와 2년 주기 확인을 명시했다.
- 웹 랜딩 하단에서 이용약관·개인정보처리방침과 서버의 사업자 정보를 바로 확인할 수 있게 했다.
- iOS 음성 인식 권한 문구를 실제 서버 전사 방식과 일치시켰다.

## 게시 전 반드시 확정할 사실 (차단 항목)

다음 값은 추측해서 게시하면 허위 표시가 되므로 현재 새 약관 시드와 운영 DB에는 게시하지 않았다.

1. 대표 전화번호
2. 통신판매업 신고번호
3. 사업장 주소의 최종 표기
   - 현재 보관된 KCP 문서: `서울특별시 노원구 광운로15길 45, 2층 203호 (월계동, 리치빌)`
   - 과거 랜딩 점검 기록의 다른 주소와 충돌하므로 사업자등록증·신고증 기준으로 확정한다.
4. 개인정보 보호책임자 이름·전용 이메일·전화번호의 실제 운영 여부
5. Firebase Analytics의 실제 데이터 보존 설정과 Crashlytics 수집 설정

확인 완료:

- 운영 Gemini 프로젝트는 유료(Cloud Billing 연결)로 사용한다. 운영 배포 설정에
  `GEMINI_DATA_USE_MODE=paid`를 넣고, 키나 결제 정보는 저장소에 커밋하지 않는다.

확인된 값은 다음 형식으로 운영 비밀 설정에 넣는다. 값을 저장소에 직접 커밋하지 않는다.

```dotenv
LEGAL_COMPANY_NAME=도키랩스
LEGAL_REPRESENTATIVE_NAME=이상현
LEGAL_BUSINESS_REGISTRATION_NUMBER=459-10-03154
LEGAL_MAIL_ORDER_REGISTRATION_NUMBER=...
LEGAL_ADDRESS=...
LEGAL_PHONE=...
LEGAL_SUPPORT_EMAIL=owner@example.com
PRIVACY_OFFICER_NAME=...
PRIVACY_OFFICER_EMAIL=...
GEMINI_DATA_USE_MODE=paid
```

값을 확인한 뒤 새 문서를 동결하고 검토한다.

```sh
uv run python -m scripts.publish_legal_v2 --effective-date YYYY-MM-DD --dry-run
uv run python -m scripts.publish_legal_v2 --effective-date YYYY-MM-DD
git diff -- data/seed/terms
```

동결 파일을 커밋한 뒤에만 배포의 `seed load`로 DB에 게시한다. 기존 약관 파일은 삭제하거나
덮어쓰지 않고 `retired_at`으로 노출을 종료해야 과거 동의 증빙이 유지된다.

## 운영 기능으로 추가 구현해야 할 사항

### 출시 전에 필요한 것

- 마케팅 동의·철회 결과를 즉시 화면에 명확히 표시하고, 2년 주기 확인 알림 작업을 운영한다.
- 회원 탈퇴 시 Firebase 설치 식별자 삭제와 외부 수탁자 삭제 요청이 실제로 수행되는지 검증한다.
- 서버 로그·신고 기록·백업의 보유기간을 삭제 작업으로 강제하고 정기적으로 증빙한다.
- 모든 AI 대화·음성·이미지·영상 화면에 이용자가 알아볼 수 있는 AI 생성 표시를 유지한다.
  사실적인 이미지·음성·영상에는 사람에게 보이는 표시와 가능한 경우 기계 판독 표지를 함께 둔다.
- 결제 전 상품명, 총액, 제공시기, 크레딧 유효기간, 청약철회 제한, 사업자 정보를 한 화면에서
  확인하고 동의할 수 있게 최종 UI를 확인한다.

### 해외 공개 전에 필요한 것

- 회원가입에서 국적을 의무 수집하는 방식으로 법 적용을 단정하지 않는다. 실제 제공 국가,
  거주지, 결제·광고 대상 지역에 따라 GDPR/UK GDPR, 미국 주별 소비자 개인정보법 등 적용 범위를
  검토한다.
- 영어 UI를 제공하더라도 현재 서버의 법적 문서는 한국어 원문 한 종류다. 해외 마케팅 전에는
  관할별 약관·개인정보 고지, 현지 연락처·권리행사 절차, 쿠키 동의, 국제 이전 근거를 확정하고
  서버가 locale과 문서 버전별로 동의 증빙을 남기도록 확장한다.

## 확인에 사용한 공식 자료

- 개인정보보호위원회, 2026 개인정보 처리방침 작성지침:
  https://pipc.go.kr/np/cop/bbs/selectBoardArticle.do?bbsId=BS074&nttId=12021
- 개인정보 보호법 제37조의2(자동화된 결정):
  https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1029334889
- 개인정보 보호법 국외 이전 고지 항목:
  https://law.go.kr/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1029331979
- 인공지능기본법 제31조(AI 이용 및 생성물 표시):
  https://law.go.kr/LSW/lsLinkCommonInfo.do?lsJoLnkSeq=1031810723
- 전자상거래법 시행령 거래기록 보존기간:
  https://www.law.go.kr/LSW/lsSideInfoP.do?docCls=jo&joBrNo=00&joNo=0006&lsiSeq=269055&urlMode=lsScJoRltInfoR
- KISA 광고성 정보 전송 안내:
  https://spam.kisa.or.kr/spam/cm/cntnts/cntntsView.do?cntntsId=1086&mi=1061
- Firebase 개인정보·보존 안내: https://firebase.google.com/support/privacy
- OpenAI API 데이터 사용·보존: https://platform.openai.com/docs/models/default-usage-policies-by-endpoint
- Gemini API 추가 약관: https://ai.google.dev/gemini-api/terms
