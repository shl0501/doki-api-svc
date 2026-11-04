# 관리자 API 쓰는 법

관리자 API(`/api/v1/admin/*`)는 헤더 `X-Admin-Token` 하나로 연다. 토큰은 SSM `/influencer/<env>/env/api-svc/ADMIN_API_TOKEN`(SecureString)에서 읽어 헤더에 바로 넘기고, 화면·파일에 남기지 않는다.

```bash
T=$(MSYS_NO_PATHCONV=1 aws ssm get-parameter --with-decryption --name /influencer/dev/env/api-svc/ADMIN_API_TOKEN --query Parameter.Value --output text)
curl -s -o /dev/null -w '%{http_code}\n' -H "X-Admin-Token: $T" https://dev.dokilabs.com/api/v1/admin/content/config
```

- 값은 provisioning 레포 `provision-admin-token --env <env>` 가 만들고 교체한다(`--rotate`). 만들거나 바꾼 뒤에는 api-svc 를 다시 배포해야 새 태스크가 값을 받는다. `.env` 레포에는 이 키를 적지 않는다.
- 값이 비어 있으면 `require_admin_token`(`app/api/routes/admin_payments.py`)이 모든 관리자 경로를 401 로 닫는다.
- 엔드포인트별 예는 [작업 기록 2026-10-05](../worklog/2026-10-05-remote-config-and-content-admin.md) 「운영 방법」.
- 등록된 환경: dev(2026-11-04). prod 는 아직 없다.
