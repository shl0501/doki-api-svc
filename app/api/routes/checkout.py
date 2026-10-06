"""PG·카드사 입점 심사용 웹 결제 페이지.

## 왜 이 페이지가 필요한가

KG이니시스 입점 심사는 **결제창이 실제로 뜨는 것을 사람이 눈으로 확인**해야 진행된다.
도키는 iOS 앱이라 심사관에게 열어 보라고 낼 URL 이 없다. 그래서 결제창 호출부터
서버 확정까지 한 번에 도는 페이지를 하나 둔다.

앱을 대체하려는 화면이 아니다. 심사가 끝나면 `PORTONE_CHECKOUT_DEMO_ENABLED` 를
꺼서 닫는다 — 기본값이 꺼짐인 이유이기도 하다. 이 페이지는 게스트 로그인으로 누구나
주문을 만들 수 있으므로 열어 둔 채로 잊으면 안 된다.

## 여기서 결제가 "되는" 것이 아니다

페이지는 우리 API 만 부른다. 금액은 `/payments/prepare` 가 서버에서 정하고, 성공
여부는 `/payments/{id}/complete` 가 포트원에 물어 판정한다. 이 HTML 을 고쳐도
금액이나 결과가 달라지지 않는다 — 그래야 심사용으로 열어 두어도 안전하다.
"""

from __future__ import annotations

import html

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse

from app.config import Settings, get_settings

router = APIRouter(tags=["checkout"])


PAGE = """<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__SERVICE_NAME__ 크레딧 충전</title>
<script src="https://cdn.portone.io/v2/browser-sdk.js"></script>
<style>
  :root { color-scheme: light dark; }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 24px 16px 64px;
    font: 15px/1.6 -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo",
          "Malgun Gothic", sans-serif;
    background: #f6f7f9; color: #1a1c1f;
  }
  main { max-width: 480px; margin: 0 auto; }
  h1 { font-size: 20px; margin: 0 0 4px; }
  .sub { color: #6b7280; font-size: 13px; margin: 0 0 24px; }
  section {
    background: #fff; border: 1px solid #e5e7eb; border-radius: 12px;
    padding: 16px; margin-bottom: 16px;
  }
  h2 { font-size: 14px; margin: 0 0 12px; color: #374151; }
  .pkg {
    display: flex; justify-content: space-between; align-items: center;
    width: 100%; padding: 14px 16px; margin-bottom: 8px; cursor: pointer;
    background: #fff; border: 1px solid #d1d5db; border-radius: 10px;
    font-size: 15px; text-align: left;
  }
  .pkg:hover { border-color: #2563eb; }
  .pkg[aria-pressed="true"] { border-color: #2563eb; background: #eff6ff; }
  .pkg .price { font-weight: 600; }
  .field { display: block; margin-bottom: 12px; }
  .field span { display: block; font-size: 13px; color: #6b7280; margin-bottom: 6px; }
  .field input {
    width: 100%; padding: 12px; font-size: 15px;
    border: 1px solid #d1d5db; border-radius: 10px; background: #fff; color: inherit;
  }
  button.action {
    width: 100%; padding: 14px; border: 0; border-radius: 10px;
    background: #2563eb; color: #fff; font-size: 15px; font-weight: 600;
    cursor: pointer;
  }
  button.action:disabled { background: #9ca3af; cursor: not-allowed; }
  button.ghost {
    width: 100%; padding: 12px; margin-top: 8px; border: 1px solid #d1d5db;
    border-radius: 10px; background: #fff; font-size: 14px; cursor: pointer;
  }
  #log {
    white-space: pre-wrap; word-break: break-all; font-size: 12px;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    background: #0f172a; color: #e2e8f0; border-radius: 10px;
    padding: 12px; min-height: 80px; margin: 0;
  }
  .ok { color: #16a34a; font-weight: 600; }
  .err { color: #dc2626; font-weight: 600; }
  @media (prefers-color-scheme: dark) {
    body { background: #0b0d10; color: #e5e7eb; }
    section { background: #15181d; border-color: #262b33; }
    h2 { color: #9ca3af; }
    .pkg { background: #15181d; border-color: #333a44; color: #e5e7eb; }
    .pkg[aria-pressed="true"] { background: #1e293b; }
    button.ghost { background: #15181d; border-color: #333a44; color: #e5e7eb; }
    .field input { background: #15181d; border-color: #333a44; color: #e5e7eb; }
  }
</style>
</head>
<body>
<main>
  <h1>__SERVICE_NAME__ 크레딧 충전</h1>
  <p class="sub">캐릭터 대화에 쓰는 크레딧을 충전합니다.</p>

  <section>
    <h2>충전할 크레딧</h2>
    <div id="packages">불러오는 중…</div>
  </section>

  <section>
    <h2>결제</h2>
    <!-- KG이니시스 V2 일반결제는 구매자 이메일이 필수다. 회원이면 서버가 채워 주고,
         게스트처럼 서버가 모르는 경우에만 여기서 받는다. -->
    <label class="field" id="email-field" hidden>
      <span>이메일 (영수증을 받을 주소)</span>
      <input type="email" id="email" placeholder="you@example.com" autocomplete="email">
    </label>
    <label class="field" id="phone-field" hidden>
      <span>휴대폰 번호</span>
      <input type="tel" id="phone" placeholder="01012345678" autocomplete="tel">
    </label>
    <label class="field" id="name-field" hidden>
      <span>이름</span>
      <input type="text" id="name" placeholder="홍길동" autocomplete="name">
    </label>
    <button class="action" id="pay" disabled>결제하기</button>
    <button class="ghost" id="billing">카드 등록(정기결제)</button>
    <button class="ghost" id="identity">휴대폰 본인인증</button>
  </section>

  <section>
    <h2>진행 상황</h2>
    <pre id="log">준비 중…</pre>
  </section>
</main>

<script>
const logEl = document.getElementById("log");
let token = null;
let selected = null;

function log(message, cls) {
  const line = cls ? `<span class="${cls}">${message}</span>` : message;
  logEl.innerHTML += (logEl.innerHTML ? "\\n" : "") + line;
}
function reset(message) { logEl.innerHTML = message || ""; }

// KG이니시스 V2 일반결제는 **이메일·휴대폰번호·이름을 모두** 요구한다. 하나라도
// 빠지면 결제창이 뜨기 전에 SDK 가 거절한다("구매자 …는 필수 입력입니다").
const fields = ["email", "phone", "name"].map((id) => ({
  wrap: document.getElementById(id + "-field"),
  input: document.getElementById(id),
}));
const [emailInput, phoneInput, nameInput] = fields.map((f) => f.input);

function showBuyerFields() {
  fields.forEach((f) => { f.wrap.hidden = false; });
  const empty = fields.find((f) => !f.input.value.trim());
  if (empty) empty.input.focus();
}

/** 이니시스가 요구하는 구매자 정보. 빠진 게 있으면 칸을 열고 null 을 낸다. */
function buyer(order) {
  const email = (order.customer_email || emailInput.value || "").trim();
  const name = (order.customer_name || nameInput.value || "").trim();
  const phone = phoneInput.value.replace(/[^0-9]/g, "");
  if (!email || !phone || !name) {
    showBuyerFields();
    log("이메일·휴대폰 번호·이름을 채우고 다시 눌러 주세요. 이니시스가 요구합니다.", "err");
    return null;
  }
  return { email: email, phoneNumber: phone, fullName: name };
}

async function api(path, options = {}) {
  const headers = Object.assign({ "Content-Type": "application/json" }, options.headers);
  if (token) headers["Authorization"] = "Bearer " + token;
  const response = await fetch(path, Object.assign({}, options, { headers }));
  const text = await response.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch (e) { body = text; }
  if (!response.ok) {
    const detail = (body && body.detail) || text || response.status;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return body;
}

// 게스트로 로그인한다. 심사용 페이지라 가입 절차 없이 바로 결제까지 볼 수 있어야 한다.
async function signIn() {
  const key = "doki_demo_device_id";
  let deviceId = localStorage.getItem(key);
  if (!deviceId) {
    deviceId = "demo-" + (crypto.randomUUID ? crypto.randomUUID() : Date.now());
    localStorage.setItem(key, deviceId);
  }
  const auth = await api("/api/v1/auth/guest", {
    method: "POST",
    body: JSON.stringify({ device_id: deviceId }),
  });
  token = auth.access_token;
  return auth;
}

async function loadPackages() {
  const data = await api("/api/v1/credits/packages");
  const box = document.getElementById("packages");
  box.innerHTML = "";
  if (!data.packages.length) {
    box.textContent = "판매 중인 상품이 없습니다.";
    return;
  }
  data.packages.forEach((pkg, index) => {
    const button = document.createElement("button");
    button.className = "pkg";
    button.type = "button";
    button.setAttribute("aria-pressed", String(index === 0));
    button.innerHTML =
      `<span>크레딧 ${pkg.credits.toLocaleString()}개</span>` +
      `<span class="price">${(pkg.price || 0).toLocaleString()}원</span>`;
    button.onclick = () => {
      selected = pkg.id;
      [...box.children].forEach((el) => el.setAttribute("aria-pressed", "false"));
      button.setAttribute("aria-pressed", "true");
    };
    box.appendChild(button);
    if (index === 0) selected = pkg.id;
  });
  document.getElementById("pay").disabled = false;
}

// 결제가 끝난 뒤 서버에 확정을 요청한다. 성공 여부는 서버가 포트원에 물어 판정한다 —
// 이 함수가 돌려받는 값은 그 판정 결과이지, 결제창이 한 말이 아니다.
async function complete(paymentId) {
  log("서버에서 결제를 확인하는 중…");
  const result = await api(`/api/v1/payments/${paymentId}/complete`, { method: "POST" });
  if (result.status === "PAID") {
    log(`결제 완료 · 크레딧 ${result.granted_credit}개가 충전되었습니다.`, "ok");
    if (result.receipt_url) log(`영수증: ${result.receipt_url}`);
  } else {
    log(`결제 실패 (${result.status}) ${result.result_msg || ""}`, "err");
  }
}

document.getElementById("pay").onclick = async () => {
  const payButton = document.getElementById("pay");
  payButton.disabled = true;
  reset("주문을 준비하는 중…");
  try {
    const order = await api("/api/v1/payments/prepare", {
      method: "POST",
      body: JSON.stringify({ credit_package_id: selected }),
    });
    log(`주문번호 ${order.payment_id} · ${order.total_amount.toLocaleString()}원`);
    log("결제창을 엽니다…");

    const customer = buyer(order);
    if (!customer) return;

    const response = await PortOne.requestPayment({
      storeId: order.store_id,
      channelKey: order.channel_key,
      paymentId: order.payment_id,
      orderName: order.order_name,
      totalAmount: order.portone_total_amount,
      // PortOne V2 expects the ISO 4217 code itself (for example "KRW").
      // Prefixing it with "CURRENCY_" makes the KG Inicis HTML5 channel
      // reject the request before opening the payment window.
      currency: order.currency,
      payMethod: "CARD",
      customer: customer,
      // 모바일 결제창은 새 창으로 갔다가 이 주소로 돌아온다.
      redirectUrl: order.redirect_url,
    });

    if (response && response.code != null) {
      log(`결제창에서 중단되었습니다: ${response.message || response.code}`, "err");
      return;
    }
    await complete(order.payment_id);
  } catch (error) {
    log(String(error.message || error), "err");
  } finally {
    payButton.disabled = false;
  }
};

document.getElementById("billing").onclick = async () => {
  reset("카드 등록을 시작합니다…");
  try {
    const order = await api("/api/v1/payments/prepare", {
      method: "POST",
      body: JSON.stringify({ credit_package_id: selected }),
    });
    // 정기결제 계약이 아직이면 단건 채널로 대신 열지 않는다. 열어 봐야 포트원이
    // 거절하고, 사용자에게는 원인 없는 "중단되었습니다" 로만 보인다.
    if (!order.billing_channel_key) {
      log("정기결제가 아직 준비되지 않았습니다. 단건 결제를 이용해 주세요.", "err");
      return;
    }
    const customer = buyer(order);
    if (!customer) return;
    const issued = await PortOne.requestIssueBillingKey({
      storeId: order.store_id,
      channelKey: order.billing_channel_key,
      billingKeyMethod: "CARD",
      customer: customer,
    });
    if (issued && issued.code != null) {
      log(`카드 등록이 중단되었습니다: ${issued.message || issued.code}`, "err");
      return;
    }
    // 카드번호는 이 페이지를 지나가지 않는다. 포트원이 발급한 빌링키만 서버로 간다.
    const saved = await api("/api/v1/payments/billing/keys", {
      method: "POST",
      body: JSON.stringify({ billing_key: issued.billingKey }),
    });
    log(`카드 등록 완료 · ${saved.card_name || ""} ${saved.masked_card_no || ""}`, "ok");
  } catch (error) {
    log(String(error.message || error), "err");
  }
};

document.getElementById("identity").onclick = async () => {
  reset("본인인증을 시작합니다…");
  try {
    const config = await api("/api/v1/identity/config");
    const verificationId =
      "iv_" + (crypto.randomUUID ? crypto.randomUUID().replace(/-/g, "") : Date.now());
    const response = await PortOne.requestIdentityVerification({
      storeId: config.store_id,
      channelKey: config.channel_key,
      identityVerificationId: verificationId,
    });
    if (response && response.code != null) {
      log(`본인인증이 중단되었습니다: ${response.message || response.code}`, "err");
      return;
    }
    const result = await api("/api/v1/identity/verify", {
      method: "POST",
      body: JSON.stringify({ identity_verification_id: verificationId }),
    });
    log(`본인인증 완료 · ${result.is_adult ? "성인" : "미성년"}`, "ok");
  } catch (error) {
    log(String(error.message || error), "err");
  }
};

// 모바일 결제창은 리다이렉트로 돌아온다. 그때는 버튼을 누른 적이 없으므로
// 주소창의 paymentId 를 보고 이어서 확정한다.
async function resumeFromRedirect() {
  const params = new URLSearchParams(location.search);
  const paymentId = params.get("paymentId");
  if (!paymentId) return false;
  reset(`결제창에서 돌아왔습니다 (${paymentId})`);
  const code = params.get("code");
  if (code) {
    log(`결제창에서 중단되었습니다: ${params.get("message") || code}`, "err");
    return true;
  }
  await complete(paymentId);
  return true;
}

(async () => {
  try {
    const auth = await signIn();
    await loadPackages();
    const resumed = await resumeFromRedirect();
    if (!resumed) reset("충전할 크레딧을 고르고 결제하기를 눌러 주세요.");
    // 게스트는 서버가 이메일을 모른다. 눌러 보고 실패하는 것보다 미리 보여 준다.
    // 휴대폰 번호는 회원이어도 서버가 모른다. 눌러 보고 실패하는 것보다 미리 연다.
    showBuyerFields();
  } catch (error) {
    reset("");
    log(String(error.message || error), "err");
  }
})();
</script>
</body>
</html>
"""


@router.get("/checkout", response_class=HTMLResponse)
async def checkout_page(settings: Settings = Depends(get_settings)) -> HTMLResponse:
    """심사용 결제 페이지. 꺼져 있으면 **404** 다.

    503 이 아니라 404 인 이유는, 꺼진 상태에서 "여기 뭔가 있다"고 알려 줄 이유가
    없기 때문이다.
    """
    if not settings.portone_checkout_demo_enabled:
        raise HTTPException(status_code=404, detail="Not Found")
    # 페이지에 CSS·JS 의 중괄호가 많아 format 대신 자리표시자를 바꾼다.
    return HTMLResponse(
        PAGE.replace("__SERVICE_NAME__", html.escape(settings.service_display_name))
    )
