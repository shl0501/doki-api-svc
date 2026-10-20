"""앱 안(WebView)에서 여는 휴대폰 본인인증(KCP) 페이지.

## 왜 서버가 HTML 을 내리는가

포트원 본인인증창은 브라우저 SDK(`PortOne.requestIdentityVerification`)로만 뜬다.
iOS·Android 앱에는 그 SDK 가 없어서, 지금까지는 "본인인증하기"를 누르면 외부
브라우저로 웹의 `/identity-verification` 을 열었다. 앱 토큰이 브라우저에 없으니
웹에서 다시 로그인해야 했고, 사용자 눈에는 "본인인증이 왜 웹으로 열려"였다.

그래서 앱이 자기 WebView 에 띄울 작은 페이지를 서버가 내린다. 두 앱이 같은 페이지를
쓰므로 화면·문구·포트원 호출이 한 곳에 있다.

## 이 페이지는 토큰을 받지 않는다

페이지는 인증창을 띄우고 결과 id 를 **약속된 주소로 넘기는 일**만 한다.

    /api/v1/identity/app-verify/consent?identityVerificationId=…   동의 체크 후 "인증" 누름
    /api/v1/identity/app-verify/done?identityVerificationId=…&code=…   인증창이 끝남

앱은 이 두 주소로 가는 탐색을 가로채, 자기 토큰으로
`POST /members/me/consent/actions`(동의 기록)와 `POST /identity/verify`(결과 확정)를
부른다. 토큰이 페이지 주소·쿠키·JS 로 흘러가지 않으니, 페이지가 어딘가에 남거나
공유돼도 잃을 것이 없다. 성인 여부는 여전히 `/identity/verify` 가 포트원에 직접
물어 정한다 — 이 HTML 을 고쳐도 결과가 바뀌지 않는다.

## 동의는 인증이 아니다

개인정보 수집·이용 동의(`identity_privacy_consent`)는 인증창을 띄우기 전에 받아야
하는 **필수 체크 하나**다. 체크했다고 인증된 것이 아니고, 실제 인증은 KCP 창이 끝나고
서버가 포트원에 확인한 뒤에야 성립한다.
"""

from __future__ import annotations

import html
import json

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db.session import get_db
from app.services import terms

router = APIRouter(prefix="/api/v1/identity", tags=["identity"])

APP_VERIFY_PATH = "/api/v1/identity/app-verify"
CONSENT_PATH = f"{APP_VERIFY_PATH}/consent"
DONE_PATH = f"{APP_VERIFY_PATH}/done"
CONSENT_DOC_KEY = "identity_privacy_consent"

_STYLE = """
  :root {
    color-scheme: light dark;
    --bg: #ffffff; --fg: #15171a; --muted: #6b7280; --card: #f5f6f8;
    --line: #e5e7eb; --accent: #2563eb; --accent-fg: #ffffff; --error: #dc2626;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg: #000000; --fg: #f3f4f6; --muted: #9ca3af; --card: #15171a;
      --line: #2a2d33; --accent: #3b82f6; --error: #f87171;
    }
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 28px 20px 40px; background: var(--bg); color: var(--fg);
    font: 15px/1.6 -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo",
          "Noto Sans KR", "Malgun Gothic", sans-serif;
    -webkit-text-size-adjust: 100%;
  }
  main { max-width: 480px; margin: 0 auto; }
  h1 { font-size: 22px; line-height: 1.35; margin: 0 0 8px; }
  p { margin: 0 0 12px; }
  .muted { color: var(--muted); font-size: 13px; }
  .card { background: var(--card); border-radius: 14px; padding: 16px; margin: 20px 0 16px; }
  .card h2 { font-size: 14px; margin: 0 0 8px; }
  .card ul { margin: 0 0 8px; padding-left: 18px; }
  .card li { margin: 2px 0; }
  label.consent {
    display: flex; gap: 10px; align-items: flex-start; padding: 14px 0;
    border-top: 1px solid var(--line); cursor: pointer;
  }
  label.consent input { width: 20px; height: 20px; margin: 2px 0 0; flex: none; accent-color: var(--accent); }
  details { margin: 0 0 20px; }
  details summary { color: var(--muted); font-size: 13px; text-decoration: underline; cursor: pointer; }
  details pre {
    white-space: pre-wrap; word-break: keep-all; font-size: 12px; line-height: 1.6; font-family: inherit;
    background: var(--card); border-radius: 10px; padding: 12px; max-height: 280px; overflow: auto;
  }
  button.primary {
    width: 100%; height: 52px; border: 0; border-radius: 14px; font-size: 16px; font-weight: 700;
    background: var(--accent); color: var(--accent-fg); cursor: pointer;
  }
  button.primary:disabled { opacity: 0.4; cursor: default; }
  button.ghost {
    width: 100%; height: 48px; margin-top: 10px; border: 1px solid var(--line); border-radius: 14px;
    background: transparent; color: var(--fg); font-size: 15px; cursor: pointer;
  }
  .error { color: var(--error); font-size: 14px; min-height: 1em; }
  .center { text-align: center; padding-top: 48px; }
  .spinner {
    width: 28px; height: 28px; margin: 0 auto 16px; border-radius: 50%;
    border: 3px solid var(--line); border-top-color: var(--accent); animation: spin 0.8s linear infinite;
  }
  @keyframes spin { to { transform: rotate(360deg); } }
"""


def _page(title: str, body: str, *, head_extra: str = "") -> str:
    return (
        "<!doctype html>\n<html lang=\"ko\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1, viewport-fit=cover\">\n"
        f"<title>{html.escape(title)}</title>\n{head_extra}<style>{_STYLE}</style>\n</head>\n"
        f"<body>\n<main>\n{body}\n</main>\n</body>\n</html>\n"
    )


def _unavailable_page() -> str:
    # 닫기 버튼도 done 주소로 보낸다 — 앱은 그 주소 하나만 보고 시트를 닫으면 된다.
    close = f"{DONE_PATH}?code=IDENTITY_UNAVAILABLE"
    return _page(
        "본인인증",
        f"""<div class="center">
  <h1>지금은 본인인증을 할 수 없어요</h1>
  <p class="muted">본인인증 서비스를 준비하고 있어요. 잠시 후 다시 시도해 주세요.</p>
  <button type="button" class="ghost" onclick="location.href={html.escape(json.dumps(close))}">닫기</button>
</div>""",
    )


_START_SCRIPT = """<script>
(function () {
  var CONFIG = __CONFIG__;
  // KCP 제약: 영문·숫자만, 40자 이하. 웹(createIdentityVerificationId)과 같은 모양이다.
  var ID_PATTERN = /^[A-Za-z0-9]{8,40}$/;
  var params = new URLSearchParams(location.search);
  var start = params.get("start");

  function go(path, query) {
    var url = new URL(path, location.origin);
    Object.keys(query).forEach(function (key) {
      if (query[key] != null && query[key] !== "") url.searchParams.set(key, String(query[key]));
    });
    location.href = url.toString();
  }

  function newId() {
    var hex = "";
    if (window.crypto && crypto.getRandomValues) {
      var bytes = new Uint8Array(16);
      crypto.getRandomValues(bytes);
      bytes.forEach(function (b) { hex += ("0" + b.toString(16)).slice(-2); });
    } else {
      hex = (Date.now().toString(16) + Math.random().toString(16).slice(2)).slice(0, 32);
    }
    // KCP 는 영문·숫자 40자까지만 받는다.
    return "identity" + hex;
  }

  var ready = document.getElementById("ready");
  var working = document.getElementById("working");

  if (start && ID_PATTERN.test(start)) {
    // 앱이 동의를 기록한 뒤 이 주소(?start=…)로 다시 연다. 이제 KCP 창을 띄운다.
    ready.hidden = true;
    working.hidden = false;
    var done = new URL(CONFIG.donePath, location.origin).toString();
    var finish = function (response) {
      if (!response) return; // 모바일은 redirectUrl 로 떠난다 — 앱이 그 주소를 가로챈다.
      go(CONFIG.donePath, {
        identityVerificationId: start,
        code: response.code,
        message: response.message,
      });
    };
    try {
      PortOne.requestIdentityVerification({
        storeId: CONFIG.storeId,
        channelKey: CONFIG.channelKey,
        identityVerificationId: start,
        redirectUrl: done,
      }).then(finish, function (error) {
        go(CONFIG.donePath, {
          identityVerificationId: start,
          code: "SDK_ERROR",
          message: String((error && error.message) || error),
        });
      });
    } catch (error) {
      go(CONFIG.donePath, {
        identityVerificationId: start,
        code: "SDK_ERROR",
        message: String((error && error.message) || error),
      });
    }
    return;
  }

  var agree = document.getElementById("agree");
  var button = document.getElementById("start");
  agree.addEventListener("change", function () { button.disabled = !agree.checked; });
  button.addEventListener("click", function () {
    if (!agree.checked) return;
    button.disabled = true;
    // 동의 기록은 앱이 자기 토큰으로 한다. 이 페이지는 토큰을 모른다.
    go(CONFIG.consentPath, { identityVerificationId: newId() });
  });
  document.getElementById("cancel").addEventListener("click", function () {
    go(CONFIG.donePath, { code: "USER_CANCEL" });
  });
})();
</script>"""


def _verify_page(*, store_id: str, channel_key: str, consent_title: str, consent_body: str | None) -> str:
    config = json.dumps(
        {
            "storeId": store_id,
            "channelKey": channel_key,
            "consentPath": CONSENT_PATH,
            "donePath": DONE_PATH,
        },
        ensure_ascii=False,
    ).replace("</", "<\\/")
    document = (
        f"""<details>
  <summary>{html.escape(consent_title)} 보기</summary>
  <pre>{html.escape(consent_body)}</pre>
</details>"""
        if consent_body
        else ""
    )
    body = f"""<section id="ready">
  <h1>휴대폰 본인인증</h1>
  <p class="muted">휴대폰 명의로 본인 여부와 이용 연령을 확인해요. 인증은 NHN KCP 본인확인 창에서 진행돼요.</p>
  <div class="card">
    <h2>확인하는 정보</h2>
    <ul>
      <li>이름, 생년월일, 성별</li>
      <li>휴대전화번호, 통신사, 내·외국인 여부</li>
      <li>중복가입 확인정보(CI·DI)</li>
    </ul>
    <p class="muted">통신사 PASS 앱 또는 문자로 인증할 수 있어요.</p>
  </div>
  <label class="consent">
    <input type="checkbox" id="agree">
    <span><b>(필수)</b> 본인확인을 위한 개인정보 수집·이용에 동의합니다.</span>
  </label>
  {document}
  <button type="button" class="primary" id="start" disabled>휴대폰 본인인증</button>
  <button type="button" class="ghost" id="cancel">취소</button>
</section>
<section id="working" class="center" hidden>
  <div class="spinner"></div>
  <p>본인인증 창을 여는 중이에요…</p>
</section>
{_START_SCRIPT.replace("__CONFIG__", config)}"""
    return _page(
        "휴대폰 본인인증",
        body,
        head_extra='<script src="https://cdn.portone.io/v2/browser-sdk.js"></script>\n',
    )


async def _consent_document(db: AsyncSession) -> tuple[str, str | None]:
    """화면에 펼쳐 볼 동의 문서. 못 읽어도 체크 문구로 동의는 받는다."""
    try:
        documents = await terms.latest_documents(db, locale="ko-KR", jurisdiction="KR")
    except Exception:  # noqa: BLE001 — 문서 조회 실패가 인증 화면을 막으면 안 된다.
        return "본인확인 개인정보 수집·이용 동의", None
    for document in documents:
        if document.doc_key == CONSENT_DOC_KEY:
            return document.title, get_settings().redact_business_address(document.body)
    return "본인확인 개인정보 수집·이용 동의", None


@router.get("/app-verify", response_class=HTMLResponse, include_in_schema=False)
async def app_verify_page(
    settings: Settings = Depends(get_settings),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """앱 WebView 가 여는 본인인증 페이지. 인증 토큰을 받지 않는다.

    `?start=<id>` 가 있으면 동의 화면을 건너뛰고 KCP 창을 바로 띄운다(앱이 동의를 기록한
    뒤). 그 값은 페이지 JS 가 주소창에서 읽고 KCP 모양(영문·숫자 40자 이하)이 아니면 무시한다.
    본인인증 채널이 비어 있으면 503 과 함께 사람이 읽을 안내를 내린다.
    """
    headers = {"Cache-Control": "no-store"}
    if not settings.portone_identity_enabled:
        return HTMLResponse(_unavailable_page(), status_code=503, headers=headers)
    title, body = await _consent_document(db)
    return HTMLResponse(
        _verify_page(
            store_id=settings.portone_store_id.strip(),
            channel_key=settings.portone_identity_channel_key.strip(),
            consent_title=title,
            consent_body=body,
        ),
        headers=headers,
    )


def _handoff_page() -> str:
    return _page(
        "본인인증",
        """<div class="center">
  <div class="spinner"></div>
  <p>앱으로 돌아가는 중이에요…</p>
  <p class="muted">이 화면이 계속 보이면 앱을 최신 버전으로 업데이트해 주세요.</p>
</div>""",
    )


@router.get("/app-verify/consent", response_class=HTMLResponse, include_in_schema=False)
async def app_verify_consent_handoff() -> HTMLResponse:
    """앱이 가로채는 주소. 앱 밖에서 열렸을 때만 이 안내가 보인다."""
    return HTMLResponse(_handoff_page(), headers={"Cache-Control": "no-store"})


@router.get("/app-verify/done", response_class=HTMLResponse, include_in_schema=False)
async def app_verify_done_handoff() -> HTMLResponse:
    """인증창의 redirectUrl. 앱이 가로채 `/identity/verify` 를 부른다."""
    return HTMLResponse(_handoff_page(), headers={"Cache-Control": "no-store"})
