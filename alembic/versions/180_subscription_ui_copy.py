"""구독 화면 문구를 화면 문구표(ui.copy)에 싣는다 — 6개 언어(ko·en·ja·hi·es·yue).

왜: 월 구독 시트·MY 구독 카드·해지 전 확인 창·플랜 변경·통화 중 크레딧 동의 문구를 앱 심사 없이 고치고, 앱에 번역이 없는
광둥어(yue)도 서버에서 채운다(2026-11-04 사용자 지시 "다 DB화, 번역"). 열쇠는 안드로이드 코드의 한국어
원문이다. ko·en·ja·hi·es 값은 앱에 들어 있는 문구와 같아서 그 언어 화면은 바뀌지 않는다.

이미 운영자가 적어 둔 열쇠는 덮지 않는다. downgrade 는 이 파일이 넣은 값과 그대로인 열쇠만 지운다.

Revision ID: 180_subscription_ui_copy
Revises: 179_google_subscriptions
Create Date: 2026-11-04
"""

import json

import sqlalchemy as sa
from alembic import op


revision = "180_subscription_ui_copy"
down_revision = "179_google_subscriptions"
branch_labels = None
depends_on = None

KEY = "ui.copy"

COPY = {
    "매일 더 가까이, PING": {
        "ko": "매일 더 가까이, PING",
        "en": "A little closer, every day",
        "ja": "毎日、もっと近くに PING",
        "hi": "हर दिन और करीब, PING",
        "es": "Cada día más cerca, PING",
        "yue": "每日更貼近，PING"
    },
    "매일 자정에 다시 채워져요 · 월 자동갱신": {
        "ko": "매일 자정에 다시 채워져요 · 월 자동갱신",
        "en": "Refills every midnight · Renews monthly",
        "ja": "毎日0時にリセット · 月額自動更新",
        "hi": "हर आधी रात फिर भरता है · मासिक ऑटो-रिन्यू",
        "es": "Se recarga cada medianoche · Renovación mensual",
        "yue": "每晚12點重新補滿 · 每月自動續期"
    },
    "구독 이용 중 · 오늘 문자 {messages}건 / 통화 {minutes}분 {seconds}초 남음": {
        "ko": "구독 이용 중 · 오늘 문자 {messages}건 / 통화 {minutes}분 {seconds}초 남음",
        "en": "Subscribed · Today: {messages} texts / {minutes}m {seconds}s remaining",
        "ja": "登録中・本日の残り：メッセージ{messages}件／通話{minutes}分{seconds}秒",
        "hi": "सदस्यता चालू · आज शेष: {messages} मैसेज / {minutes} मिनट {seconds} सेकंड कॉल",
        "es": "Suscripción activa · Hoy quedan {messages} mensajes / {minutes} min {seconds} s de llamadas",
        "yue": "訂閱中 · 今日剩餘訊息 {messages} 條 / 通話 {minutes} 分 {seconds} 秒"
    },
    "자동갱신 켜짐": {
        "ko": "자동갱신 켜짐",
        "en": "Auto-renewal on",
        "ja": "自動更新オン",
        "hi": "स्वतः नवीनीकरण चालू",
        "es": "Renovación automática activada",
        "yue": "自動續期已開啟"
    },
    "자동갱신 꺼짐 · 결제한 기간까지 이용 가능": {
        "ko": "자동갱신 꺼짐 · 결제한 기간까지 이용 가능",
        "en": "Auto-renewal off · Available through the paid period",
        "ja": "自動更新オフ・お支払い済みの期間まで利用可能",
        "hi": "स्वतः नवीनीकरण बंद · भुगतान की अवधि तक उपलब्ध",
        "es": "Renovación automática desactivada · Disponible hasta finalizar el período pagado",
        "yue": "自動續期已關閉 · 可用到已付款期間完結"
    },
    "현재 구매 가능한 구독 상품이 없습니다.": {
        "ko": "현재 구매 가능한 구독 상품이 없습니다.",
        "en": "No subscriptions are currently available to purchase.",
        "ja": "現在購入できる月額プランはありません。",
        "hi": "अभी खरीदने के लिए कोई सदस्यता उपलब्ध नहीं है।",
        "es": "No hay suscripciones disponibles para comprar.",
        "yue": "而家冇可以購買嘅訂閱計劃。"
    },
    "크레딧 환산가와 아끼는 비율은 30일 동안 매일 혜택을 다 쓸 때 기준이에요.": {
        "ko": "크레딧 환산가와 아끼는 비율은 30일 동안 매일 혜택을 다 쓸 때 기준이에요.",
        "en": "Credit values and savings assume you use every daily benefit for 30 days.",
        "ja": "クレジット換算額とおトク率は、30日間毎日の特典をすべて使った場合の目安です。",
        "hi": "क्रेडिट मूल्य और बचत 30 दिनों तक हर दिन के सभी लाभ इस्तेमाल करने पर आधारित हैं।",
        "es": "El valor en créditos y el ahorro suponen usar todos los beneficios diarios durante 30 días.",
        "yue": "點數換算價同慳咗嘅比例，係以30日內每日用晒所有優惠計算。"
    },
    "월 자동갱신 및 구독·환불 약관에 동의합니다": {
        "ko": "월 자동갱신 및 구독·환불 약관에 동의합니다",
        "en": "I agree to monthly auto-renewal and subscription/refund terms",
        "ja": "毎月の自動更新およびサブスクリプション・返金規約に同意します",
        "hi": "मैं मासिक स्वतः नवीनीकरण और सदस्यता/रिफ़ंड शर्तों से सहमत हूँ",
        "es": "Acepto la renovación mensual automática y las condiciones de suscripción y reembolso",
        "yue": "我同意每月自動續期及訂閱·退款條款"
    },
    "구독 약관을 확인할 수 없어 신규 구매를 진행할 수 없습니다.": {
        "ko": "구독 약관을 확인할 수 없어 신규 구매를 진행할 수 없습니다.",
        "en": "New purchases are unavailable until subscription terms can be loaded.",
        "ja": "規約を確認できないため、新規購入はできません。",
        "hi": "सदस्यता की शर्तें लोड होने तक नई खरीद उपलब्ध नहीं है।",
        "es": "No se puede comprar hasta que se carguen las condiciones de suscripción.",
        "yue": "暫時載入唔到訂閱條款，未能進行新購買。"
    },
    "이미 구독 중": {
        "ko": "이미 구독 중",
        "en": "Already subscribed",
        "ja": "登録済み",
        "hi": "पहले से सदस्य हैं",
        "es": "Ya tienes una suscripción",
        "yue": "已經訂閱緊"
    },
    "월 {price}로 구독": {
        "ko": "월 {price}로 구독",
        "en": "Subscribe for {price}/month",
        "ja": "月額{price}で登録",
        "hi": "{price}/माह में सदस्य बनें",
        "es": "Suscribirse por {price}/mes",
        "yue": "每月 {price} 訂閱"
    },
    "구독 약관 동의 필요": {
        "ko": "구독 약관 동의 필요",
        "en": "Accept subscription terms",
        "ja": "規約への同意が必要です",
        "hi": "सदस्यता की शर्तें स्वीकार करें",
        "es": "Acepta las condiciones de suscripción",
        "yue": "需要同意訂閱條款"
    },
    "문자·통화 혜택은 한국시간 매일 00시에 초기화되며 이월되지 않습니다. 통화 시간은 크레딧으로 바꿀 수 없습니다. 스테이지 도전·유료 영상은 별도입니다. 무료 통화 시간이 끝나면 동의 후 크레딧으로 계속할 수 있습니다.": {
        "ko": "문자·통화 혜택은 한국시간 매일 00시에 초기화되며 이월되지 않습니다. 통화 시간은 크레딧으로 바꿀 수 없습니다. 스테이지 도전·유료 영상은 별도입니다. 무료 통화 시간이 끝나면 동의 후 크레딧으로 계속할 수 있습니다.",
        "en": "Daily text and call quotas reset at 00:00 Korea time and do not roll over. Minutes cannot be converted into credits. Stage challenges and paid videos are separate. Continuing calls with credits requires your confirmation.",
        "ja": "メッセージ・通話特典は韓国時間の毎日0時にリセットされ、繰り越せません。通話時間はクレジットに交換できません。ステージ挑戦・有料動画は別料金です。無料通話時間が終了したら、同意後にクレジットで継続できます。",
        "hi": "दैनिक मैसेज और कॉल लाभ कोरिया समय 00:00 बजे रीसेट होते हैं और आगे नहीं जुड़ते। मिनट क्रेडिट में नहीं बदल सकते। स्टेज चुनौतियाँ और सशुल्क वीडियो अलग हैं। मुफ़्त समय समाप्त होने पर आपकी सहमति से क्रेडिट द्वारा कॉल जारी रह सकती है।",
        "es": "Los mensajes y minutos diarios se restablecen a las 00:00 de Corea y no se acumulan. Los minutos no se convierten en créditos. Los desafíos de etapa y vídeos de pago son aparte. Al agotar los minutos gratuitos, puedes continuar con créditos tras confirmarlo.",
        "yue": "訊息同通話優惠會喺韓國時間每日00:00重設，唔會累積。通話時間唔可以換成點數。挑戰關卡同付費影片另計。免費通話時間用完之後，同意後可以用點數繼續。"
    },
    "취소하면 다음 자동결제가 중단되고 결제한 기간까지 이용할 수 있습니다. 취소와 환불은 별개이며 환불·서비스 종료 처리는 결제 약관과 적용 법령에 따릅니다.": {
        "ko": "취소하면 다음 자동결제가 중단되고 결제한 기간까지 이용할 수 있습니다. 취소와 환불은 별개이며 환불·서비스 종료 처리는 결제 약관과 적용 법령에 따릅니다.",
        "en": "Cancellation stops future renewals; access continues through the paid period. Cancellation and refunds are different. Refunds and service closure are governed by payment terms and applicable law.",
        "ja": "解約すると次回の自動決済が停止され、お支払い済みの期間まで利用できます。解約と返金は異なります。返金・サービス終了の対応は決済規約と適用法令に従います。",
        "hi": "रद्द करने पर आगे के स्वतः भुगतान रुकते हैं; भुगतान की अवधि तक उपयोग जारी रहता है। रद्द करना और रिफ़ंड अलग हैं। रिफ़ंड और सेवा समाप्ति भुगतान शर्तों और लागू कानून के अनुसार होंगे।",
        "es": "La cancelación detiene futuros cobros; el acceso continúa durante el período pagado. Cancelar y reembolsar son distintos. Los reembolsos y el cierre del servicio se rigen por las condiciones de pago y la legislación aplicable.",
        "yue": "取消之後會停止下次自動扣款，已付款期間內仍然可以使用。取消同退款係兩回事，退款及服務終止按付款條款同適用法律處理。"
    },
    "결제·환불 및 서비스 종료 약관": {
        "ko": "결제·환불 및 서비스 종료 약관",
        "en": "Payment, refund and service closure terms",
        "ja": "お支払い・返金・サービス終了の規約",
        "hi": "भुगतान, रिफ़ंड और सेवा समाप्ति की शर्तें",
        "es": "Condiciones de pago, reembolso y cierre del servicio",
        "yue": "付款、退款及服務終止條款"
    },
    "Google Play에서 구독 관리·해지": {
        "ko": "Google Play에서 구독 관리·해지",
        "en": "Manage or cancel on Google Play",
        "ja": "Google Play で管理・解約",
        "hi": "Google Play पर सदस्यता प्रबंधित या रद्द करें",
        "es": "Gestionar o cancelar en Google Play",
        "yue": "喺 Google Play 管理或取消訂閱"
    },
    "구매 복원": {
        "ko": "구매 복원",
        "en": "Restore purchases",
        "ja": "購入を復元",
        "hi": "खरीदारी बहाल करें",
        "es": "Restaurar compras",
        "yue": "恢復購買"
    },
    "지금은 넘어가기": {
        "ko": "지금은 넘어가기",
        "en": "Not now",
        "ja": "今はスキップ",
        "hi": "अभी नहीं",
        "es": "Ahora no",
        "yue": "而家唔使住"
    },
    "첫 구독 추천": {
        "ko": "첫 구독 추천",
        "en": "Best first plan",
        "ja": "はじめての方におすすめ",
        "hi": "पहली सदस्यता के लिए सुझाव",
        "es": "Recomendado para empezar",
        "yue": "首次訂閱推介"
    },
    "크레딧으로 쓰면 {price}": {
        "ko": "크레딧으로 쓰면 {price}",
        "en": "Worth {price} in credits",
        "ja": "クレジット換算 {price}",
        "hi": "क्रेडिट में {price} के बराबर",
        "es": "Vale {price} en créditos",
        "yue": "用點數計值 {price}"
    },
    "{percent}% 아낌": {
        "ko": "{percent}% 아낌",
        "en": "Save {percent}%",
        "ja": "{percent}%おトク",
        "hi": "{percent}% बचत",
        "es": "Ahorra {percent}%",
        "yue": "慳 {percent}%"
    },
    "월 {price}": {
        "ko": "월 {price}",
        "en": "{price}/month",
        "ja": "月額 {price}",
        "hi": "{price}/माह",
        "es": "{price}/mes",
        "yue": "每月 {price}"
    },
    "매일 문자 {messages}건": {
        "ko": "매일 문자 {messages}건",
        "en": "{messages} text messages daily",
        "ja": "毎日メッセージ{messages}件",
        "hi": "रोज़ {messages} मैसेज",
        "es": "{messages} mensajes al día",
        "yue": "每日訊息 {messages} 條"
    },
    "매일 여자친구 통화 {minutes}분": {
        "ko": "매일 여자친구 통화 {minutes}분",
        "en": "{minutes} girlfriend-call minutes daily",
        "ja": "毎日ガールフレンド通話{minutes}分",
        "hi": "रोज़ गर्लफ़्रेंड कॉल के {minutes} मिनट",
        "es": "{minutes} minutos diarios de llamadas en modo novia",
        "yue": "每日女朋友通話 {minutes} 分鐘"
    },
    "매월 {credits}크레딧": {
        "ko": "매월 {credits}크레딧",
        "en": "{credits} credits every month",
        "ja": "毎月{credits}クレジット",
        "hi": "हर महीने {credits} क्रेडिट",
        "es": "{credits} créditos cada mes",
        "yue": "每月 {credits} 點數"
    },
    "구독 정보를 확인하지 못했어요. 다시 시도해 주세요.": {
        "ko": "구독 정보를 확인하지 못했어요. 다시 시도해 주세요.",
        "en": "Couldn't load subscriptions. Please retry.",
        "ja": "サブスクリプション情報を確認できませんでした。もう一度お試しください。",
        "hi": "सदस्यता की जानकारी नहीं मिली। फिर से कोशिश करें।",
        "es": "No se pudo consultar la suscripción. Inténtalo de nuevo.",
        "yue": "載入唔到訂閱資料，請再試一次。"
    },
    "구독 결제를 확인했어요.": {
        "ko": "구독 결제를 확인했어요.",
        "en": "Subscription purchase verified.",
        "ja": "サブスクリプションのお支払いを確認しました。",
        "hi": "सदस्यता भुगतान की पुष्टि हो गई।",
        "es": "Pago de suscripción confirmado.",
        "yue": "已確認訂閱付款。"
    },
    "결제가 대기 중이에요. 완료 후 혜택이 적용돼요.": {
        "ko": "결제가 대기 중이에요. 완료 후 혜택이 적용돼요.",
        "en": "Payment is pending. Benefits start after confirmation.",
        "ja": "お支払いは保留中です。完了後に特典が適用されます。",
        "hi": "भुगतान लंबित है। पूरा होने पर लाभ मिलेंगे।",
        "es": "El pago está pendiente. Los beneficios se activarán cuando se complete.",
        "yue": "付款處理緊，完成之後就會開始享用優惠。"
    },
    "결제 확인을 마치지 못했어요. 다시 결제하지 말고 구매 복원을 눌러 주세요.": {
        "ko": "결제 확인을 마치지 못했어요. 다시 결제하지 말고 구매 복원을 눌러 주세요.",
        "en": "Verification is incomplete. Use Restore purchases instead of paying again.",
        "ja": "お支払いの確認が完了していません。再購入せず、購入を復元してください。",
        "hi": "भुगतान की पुष्टि पूरी नहीं हुई। दोबारा भुगतान न करें; खरीदारी बहाल करें दबाएँ।",
        "es": "No se pudo verificar el pago. No pagues otra vez; pulsa Restaurar compras.",
        "yue": "未能完成付款確認。請唔好再付款，撳「恢復購買」。"
    },
    "결제창을 열지 못했어요. 다시 시도해 주세요.": {
        "ko": "결제창을 열지 못했어요. 다시 시도해 주세요.",
        "en": "Couldn't open checkout. Please retry.",
        "ja": "決済画面を開けませんでした。もう一度お試しください。",
        "hi": "भुगतान स्क्रीन नहीं खुल सकी। फिर से कोशिश करें।",
        "es": "No se pudo abrir el pago. Inténtalo de nuevo.",
        "yue": "開唔到付款畫面，請再試一次。"
    },
    "결제창을 열지 못했어요. 이미 구독 중이면 구매 복원을 눌러 주세요.": {
        "ko": "결제창을 열지 못했어요. 이미 구독 중이면 구매 복원을 눌러 주세요.",
        "en": "Couldn't open checkout. If already subscribed, restore purchases.",
        "ja": "決済画面を開けませんでした。登録済みの場合は購入を復元してください。",
        "hi": "भुगतान स्क्रीन नहीं खुल सकी। पहले से सदस्य हैं तो खरीदारी बहाल करें।",
        "es": "No se pudo abrir el pago. Si ya tienes una suscripción, restaura las compras.",
        "yue": "開唔到付款畫面。如果已經訂閱咗，請撳「恢復購買」。"
    },
    "구매 가능 여부를 확인하지 못했어요. 새로고침 후 다시 시도해 주세요.": {
        "ko": "구매 가능 여부를 확인하지 못했어요. 새로고침 후 다시 시도해 주세요.",
        "en": "Couldn't confirm purchase eligibility. Refresh and retry.",
        "ja": "購入できるか確認できませんでした。更新して再度お試しください。",
        "hi": "खरीद की पात्रता की पुष्टि नहीं हो सकी। रीफ़्रेश करके फिर कोशिश करें।",
        "es": "No se pudo confirmar si puedes comprar. Actualiza e inténtalo de nuevo.",
        "yue": "確認唔到可唔可以購買，請重新整理再試。"
    },
    "구매 복원에 실패했어요. 다시 시도해 주세요.": {
        "ko": "구매 복원에 실패했어요. 다시 시도해 주세요.",
        "en": "Restore failed. Please retry.",
        "ja": "購入を復元できませんでした。もう一度お試しください。",
        "hi": "खरीदारी बहाल नहीं हो सकी। फिर से कोशिश करें।",
        "es": "No se pudieron restaurar las compras. Inténtalo de nuevo.",
        "yue": "恢復購買失敗，請再試一次。"
    },
    "Google Play 앱에서 결제 및 정기 결제 메뉴를 열어 주세요.": {
        "ko": "Google Play 앱에서 결제 및 정기 결제 메뉴를 열어 주세요.",
        "en": "Open Payments and subscriptions in Google Play.",
        "ja": "Google Play アプリで「お支払いと定期購入」を開いてください。",
        "hi": "Google Play ऐप में भुगतान और सदस्यताएँ खोलें।",
        "es": "Abre Pagos y suscripciones en la aplicación Google Play.",
        "yue": "請喺 Google Play 開啟「付款和訂閱」。"
    },
    "약관을 불러오지 못했어요. 연결 상태를 확인해 주세요.": {
        "ko": "약관을 불러오지 못했어요. 연결 상태를 확인해 주세요.",
        "en": "Couldn't load terms. Check your connection.",
        "ja": "規約を読み込めませんでした。接続を確認してください。",
        "hi": "शर्तें लोड नहीं हुईं। अपना कनेक्शन जाँचें।",
        "es": "No se pudieron cargar las condiciones. Comprueba tu conexión.",
        "yue": "載入唔到條款，請檢查網絡連線。"
    },
    "새로고침": {
        "ko": "새로고침",
        "en": "Refresh",
        "ja": "更新",
        "hi": "रीफ़्रेश करें",
        "es": "Actualizar",
        "yue": "重新整理"
    },
    "닫기": {
        "ko": "닫기",
        "en": "Close",
        "ja": "閉じる",
        "hi": "बंद करें",
        "es": "Cerrar",
        "yue": "關閉"
    },
    "크레딧으로 통화를 계속할까요?": {
        "ko": "크레딧으로 통화를 계속할까요?",
        "en": "Continue with credits?",
        "ja": "クレジットで通話を続けますか？",
        "hi": "क्रेडिट से कॉल जारी रखें?",
        "es": "¿Continuar la llamada con créditos?",
        "yue": "用點數繼續通話？"
    },
    "지금 사용할 수 있는 무료 통화 시간이 없습니다. 동의하면 이 통화를 종료할 때까지 1분마다 {price}크레딧이 사용됩니다. 통화를 끝내면 추가 차감되지 않습니다.": {
        "ko": "지금 사용할 수 있는 무료 통화 시간이 없습니다. 동의하면 이 통화를 종료할 때까지 1분마다 {price}크레딧이 사용됩니다. 통화를 끝내면 추가 차감되지 않습니다.",
        "en": "No free call time is currently available. Continuing uses {price} credits per minute until you end this call. Ending stops further charges.",
        "ja": "現在使える無料通話時間がありません。同意すると、この通話を終了するまで1分ごとに{price}クレジットが使われます。通話を終えると追加で差し引かれることはありません。",
        "hi": "अभी कोई मुफ़्त कॉल समय उपलब्ध नहीं है। सहमति देने पर यह कॉल खत्म होने तक हर मिनट {price} क्रेडिट इस्तेमाल होंगे। कॉल खत्म करने पर आगे कोई कटौती नहीं होगी।",
        "es": "No tienes tiempo de llamada gratis disponible. Si aceptas, se usarán {price} créditos por minuto hasta que termines esta llamada. Al terminar no se cobrará más.",
        "yue": "而家冇可用嘅免費通話時間。同意之後，直到你結束今次通話為止，每分鐘會用 {price} 點數。結束通話之後就唔會再扣。"
    },
    "동의하고 계속": {
        "ko": "동의하고 계속",
        "en": "Agree and continue",
        "ja": "同意して続ける",
        "hi": "सहमत होकर जारी रखें",
        "es": "Aceptar y continuar",
        "yue": "同意並繼續"
    },
    "PING 월 구독": {
        "ko": "PING 월 구독",
        "en": "PING monthly subscription",
        "ja": "PING 月額プラン",
        "hi": "PING मासिक सदस्यता",
        "es": "Suscripción mensual PING",
        "yue": "PING 月費訂閱"
    },
    "매일 무료 문자·여자친구 통화 + 매월 크레딧": {
        "ko": "매일 무료 문자·여자친구 통화 + 매월 크레딧",
        "en": "Free daily texts and calls + monthly credits",
        "ja": "毎日の無料チャット・通話＋毎月のクレジット",
        "hi": "रोज़ मुफ़्त मैसेज और कॉल + हर महीने क्रेडिट",
        "es": "Mensajes y llamadas gratis cada día + créditos mensuales",
        "yue": "每日免費訊息·女朋友通話 + 每月點數"
    },
    "구독 보기": {
        "ko": "구독 보기",
        "en": "See plans",
        "ja": "プランを見る",
        "hi": "प्लान देखें",
        "es": "Ver planes",
        "yue": "睇計劃"
    },
    "오늘의 무료": {
        "ko": "오늘의 무료",
        "en": "Today's free",
        "ja": "今日の無料分",
        "hi": "आज का मुफ़्त",
        "es": "Gratis de hoy",
        "yue": "今日免費"
    },
    "자정에 다시 채워져요": {
        "ko": "자정에 다시 채워져요",
        "en": "Refills at midnight",
        "ja": "深夜0時に回復",
        "hi": "आधी रात को फिर भरता है",
        "es": "Se recarga a medianoche",
        "yue": "半夜12點重新補滿"
    },
    "문자": {
        "ko": "문자",
        "en": "Texts",
        "ja": "メッセージ",
        "hi": "मैसेज",
        "es": "Mensajes",
        "yue": "訊息"
    },
    "/ {n}건": {
        "ko": "/ {n}건",
        "en": "/ {n}",
        "ja": "/ {n}件",
        "hi": "/ {n}",
        "es": "/ {n}",
        "yue": "/ {n} 條"
    },
    "여자친구 통화": {
        "ko": "여자친구 통화",
        "en": "Girlfriend calls",
        "ja": "彼女との通話",
        "hi": "गर्लफ्रेंड कॉल",
        "es": "Llamadas",
        "yue": "女朋友通話"
    },
    "/ {n}분": {
        "ko": "/ {n}분",
        "en": "/ {n} min",
        "ja": "/ {n}分",
        "hi": "/ {n} मिनट",
        "es": "/ {n} min",
        "yue": "/ {n} 分鐘"
    },
    "월 구독": {
        "ko": "월 구독",
        "en": "Monthly plans",
        "ja": "月額プラン",
        "hi": "मासिक प्लान",
        "es": "Planes mensuales",
        "yue": "月費訂閱"
    },
    "해지하기 전에 확인해 주세요": {
        "ko": "해지하기 전에 확인해 주세요",
        "en": "Before you cancel",
        "ja": "解約する前にご確認ください",
        "hi": "रद्द करने से पहले देख लें",
        "es": "Antes de cancelar",
        "yue": "取消之前請確認吓"
    },
    "오늘 남은 무료 문자 {messages}건 · 통화 {minutes}분 {seconds}초": {
        "ko": "오늘 남은 무료 문자 {messages}건 · 통화 {minutes}분 {seconds}초",
        "en": "Left today: {messages} texts · {minutes}m {seconds}s of calls",
        "ja": "今日の残り：メッセージ{messages}件 · 通話{minutes}分{seconds}秒",
        "hi": "आज बाकी: {messages} मैसेज · {minutes} मिनट {seconds} सेकंड कॉल",
        "es": "Te queda hoy: {messages} mensajes · {minutes} min {seconds} s de llamada",
        "yue": "今日仲剩免費訊息 {messages} 條 · 通話 {minutes} 分 {seconds} 秒"
    },
    "해지해도 {date}까지 그대로 쓸 수 있어요.": {
        "ko": "해지해도 {date}까지 그대로 쓸 수 있어요.",
        "en": "Even if you cancel, you keep everything until {date}.",
        "ja": "解約しても{date}まではそのまま使えます。",
        "hi": "रद्द करने पर भी {date} तक सब कुछ इस्तेमाल कर सकते हैं।",
        "es": "Aunque canceles, conservas todo hasta el {date}.",
        "yue": "就算取消，都可以照用到 {date}。"
    },
    "해지해도 결제한 기간까지 그대로 쓸 수 있어요.": {
        "ko": "해지해도 결제한 기간까지 그대로 쓸 수 있어요.",
        "en": "Even if you cancel, you keep everything through the paid period.",
        "ja": "解約しても支払い済みの期間まではそのまま使えます。",
        "hi": "रद्द करने पर भी भुगतान की गई अवधि तक सब कुछ इस्तेमाल कर सकते हैं।",
        "es": "Aunque canceles, conservas todo hasta el final del período pagado.",
        "yue": "就算取消，都可以照用到已付款期間完結。"
    },
    "계속 이용하기": {
        "ko": "계속 이용하기",
        "en": "Keep my plan",
        "ja": "このまま続ける",
        "hi": "प्लान जारी रखें",
        "es": "Mantener mi plan",
        "yue": "繼續使用"
    },
    "해지하러 가기": {
        "ko": "해지하러 가기",
        "en": "Go to cancel",
        "ja": "解約へ進む",
        "hi": "रद्द करने जाएं",
        "es": "Ir a cancelar",
        "yue": "去取消"
    },
    "하위 플랜은 해지 후 이용 기간이 끝나면 다시 구독할 수 있어요.": {
        "ko": "하위 플랜은 해지 후 이용 기간이 끝나면 다시 구독할 수 있어요.",
        "en": "To move to a smaller plan, cancel and subscribe again after your current period ends.",
        "ja": "下位プランへは、解約して利用期間が終わってから再度登録できます。",
        "hi": "छोटे प्लान पर जाने के लिए रद्द करें और मौजूदा अवधि खत्म होने के बाद फिर से सदस्यता लें।",
        "es": "Para pasar a un plan menor, cancela y vuelve a suscribirte cuando termine tu período actual.",
        "yue": "想轉去較細嘅計劃，要先取消，等現有期間完結再重新訂閱。"
    },
    "{plan}로 바꾸기 · 월 {price}": {
        "ko": "{plan}로 바꾸기 · 월 {price}",
        "en": "Switch to {plan} · {price}/month",
        "ja": "{plan}に変更 · 月{price}",
        "hi": "{plan} पर बदलें · {price}/माह",
        "es": "Cambiar a {plan} · {price}/mes",
        "yue": "轉做 {plan} · 每月 {price}"
    },
    "이용 중인 플랜": {
        "ko": "이용 중인 플랜",
        "en": "Your current plan",
        "ja": "ご利用中のプラン",
        "hi": "आपका मौजूदा प्लान",
        "es": "Tu plan actual",
        "yue": "你而家嘅計劃"
    },
    "바꾸는 즉시 새 플랜 한 달 요금이 결제되고, 새 플랜 크레딧과 무료량이 바로 적용돼요. 지금 플랜의 남은 기간은 Google Play가 새 플랜 이용 기간으로 바꿔 더해 줘요.": {
        "ko": "바꾸는 즉시 새 플랜 한 달 요금이 결제되고, 새 플랜 크레딧과 무료량이 바로 적용돼요. 지금 플랜의 남은 기간은 Google Play가 새 플랜 이용 기간으로 바꿔 더해 줘요.",
        "en": "You're charged the new plan's monthly price right away, and its credits and daily allowance apply immediately. Google Play converts the rest of your current plan into extra time on the new plan.",
        "ja": "変更するとすぐに新プランの月額料金が決済され、新プランのクレジットと無料分がすぐ適用されます。現在のプランの残り期間は、Google Playが新プランの利用期間に換算して追加します。",
        "hi": "बदलते ही नए प्लान का मासिक शुल्क लिया जाएगा और उसके क्रेडिट व रोज़ का मुफ़्त हिस्सा तुरंत लागू होगा। मौजूदा प्लान की बची अवधि को Google Play नए प्लान के अतिरिक्त समय में बदल देता है।",
        "es": "Se cobra al momento el precio mensual del nuevo plan y sus créditos y beneficios diarios se aplican de inmediato. Google Play convierte el resto de tu plan actual en tiempo extra del nuevo plan.",
        "yue": "一轉就會即刻收新計劃一個月嘅費用，新計劃嘅點數同免費額度即時生效。現有計劃剩低嘅時間，Google Play 會換算成新計劃嘅使用時間加返俾你。"
    },
    "이용 중": {
        "ko": "이용 중",
        "en": "Current",
        "ja": "利用中",
        "hi": "मौजूदा",
        "es": "Actual",
        "yue": "使用緊"
    }
}


def _load(conn) -> dict:
    row = conn.execute(sa.text("SELECT value FROM app_config WHERE key = :key"), {"key": KEY}).first()
    if row is None:
        raise RuntimeError("ui.copy row is missing; 168_ui_copy must run first")
    try:
        table = json.loads(row[0] or "{}")
    except ValueError as exc:
        raise RuntimeError("ui.copy is not valid JSON; fix it before migrating") from exc
    if not isinstance(table, dict):
        raise RuntimeError("ui.copy must be a JSON object")
    return table


def _save(conn, table: dict) -> None:
    conn.execute(
        sa.text("UPDATE app_config SET value = :value WHERE key = :key"),
        {"key": KEY, "value": json.dumps(table, ensure_ascii=False, sort_keys=True)},
    )


def upgrade() -> None:
    conn = op.get_bind()
    table = _load(conn)
    for source, texts in COPY.items():
        table.setdefault(source, texts)
    _save(conn, table)


def downgrade() -> None:
    conn = op.get_bind()
    table = _load(conn)
    for source, texts in COPY.items():
        if table.get(source) == texts:
            del table[source]
    _save(conn, table)
