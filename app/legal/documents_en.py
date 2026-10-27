"""English global legal-document drafts for the service operated from Korea.

These documents describe the same operated service as ``documents_v2``. They are a
global English baseline, not a claim that one document satisfies every local law.
Market-specific addenda can be published under the same doc_key with a more specific
jurisdiction (for example US or EEA) without overwriting this immutable version.
"""

from __future__ import annotations

from datetime import date

from app.config import Settings
from app.legal.documents_v2 import LegalDocument


def _company(settings: Settings) -> str:
    return (
        f"{settings.legal_company_name}, represented by "
        f"{settings.legal_representative_name} (the \"Company\")"
    )

def _seller(settings: Settings) -> str:
    values = (
        ("Business name", settings.legal_company_name),
        ("Representative", settings.legal_representative_name),
        ("Business registration number", settings.legal_business_registration_number),
        ("Mail-order business registration", settings.legal_mail_order_registration_number),
        ("Address", settings.public_business_address),
        ("Telephone", settings.legal_phone),
        ("Customer support", settings.legal_support_email),
    )
    rows = [f"- {label}: {value}" for label, value in values if value.strip()]
    if settings.commerce_missing_fields:
        rows.append(
            "- Paid products are not currently offered. The legally required seller "
            "disclosures will be added before paid web sales begin."
        )
    return "\n".join(rows)


def _ai_processors(settings: Settings) -> str:
    # The list comes from LEGAL_AI_PROVIDERS, not from this service's own call settings.
    providers = set(settings.legal_ai_provider_names)

    rows: list[str] = []
    if "gemini" in providers:
        rows.append(
            "- Google LLC (United States and global processing facilities): conversation "
            "input, necessary context, AI output and safety signals; response generation "
            "and safety review, conversation assessment and suggested replies, content "
            "selection, and emotion classification for speech synthesis; transferred as "
            "the service is used over encrypted channels; "
            "abuse-monitoring data may be retained for up to 55 days in paid API mode and "
            "is not used to improve Google models unless the Company separately opts in."
        )
    if "grok" in providers:
        rows.append(
            "- SpaceXAI LLC (United States): conversation input, necessary context and AI "
            "output; response planning and safety review; transferred as the service is used; "
            "retained for up to 30 days by default and not used for model training without "
            "express permission."
        )
    if "openai" in providers:
        rows.append(
            "- OpenAI, L.L.C. (United States): microphone audio, necessary conversation "
            "context and response text; transcription, response or speech generation and "
            "content selection; transferred as the service is used over encrypted channels; "
            "microphone audio is not retained by the Company after transcription, while API "
            "abuse-monitoring logs may be retained by the provider for up to 30 days by "
            "default; API data is not used for model training unless separately opted in."
        )
    if "fish" in providers:
        if settings.fish_data_use_mode == "paid":
            rows.append(
                "- Hanabi AI Inc. (Fish Audio API, paid plan, United States): AI response "
                "text; character speech synthesis; transferred as the service is used over "
                "encrypted channels; synthesis requests are not retained under the paid plan "
                "(contact: support@fish.audio)."
            )
        else:
            rows.append(
                "- Hanabi AI Inc. (Fish Audio API, free model, United States): AI response "
                "text; character speech synthesis; transferred as the service is used over "
                "encrypted channels; retained for the period set by Fish Audio's policies, "
                "and may be used to improve Fish Audio's services and AI models; this mode "
                "is not used in the production service (contact: support@fish.audio)."
            )
    if "langfuse" in providers:
        rows.append(
            "- ClickHouse, Inc. (Langfuse Cloud, Amazon Web Services facilities in the Tokyo, "
            "Japan region): conversation input, necessary context and AI output; processing "
            "records used to review AI response quality and diagnose failures; transferred "
            "as the service is used over encrypted channels; retained until the Company "
            "deletes it or the contract ends, and deleted within one month after the contract "
            "ends (contact: privacy@clickhouse.com)."
        )
    if "solar" in providers:
        rows.append(
            "- Upstage Co., Ltd. (Republic of Korea): conversation input, necessary context "
            "and AI output; response generation and safety review; processed as the service "
            "is used."
        )
    return "\n".join(rows) or "- No external AI API currently receives conversation data."


def build_english_documents(
    settings: Settings, effective_at: date
) -> tuple[LegalDocument, ...]:
    missing = settings.legal_missing_fields
    if missing:
        raise ValueError("Missing legal identity fields: " + ", ".join(missing))
    company = _company(settings)
    service = settings.service_display_name
    seller = _seller(settings)
    processors = _ai_processors(settings)
    effective = effective_at.strftime("%B %d, %Y")

    terms = f"""{service} Terms of Service

1. Purpose and operator
These Terms govern use of the {service} AI character conversation service and related features operated by {company}.

2. Generative-AI notice
The Service uses generative AI for conversations, audio, images, video, recommendations and relationship-stage features. AI characters are fictional and AI output may be inaccurate, inappropriate or similar to output provided to others. The Service is entertainment and does not replace medical, legal, psychological, financial or emergency advice. Affinity scores, relationship stages and confession results are in-service game states and do not create a real relationship, promise or legal right.

3. Eligibility and accounts
You must be at least 16 years old to create an account. Content that legally requires adult verification is available only after the Company confirms that the user is at least 19 through an approved identity-verification method. You must provide accurate information, protect your login credentials and not transfer or lend your account.

4. Service operation
The Company may provide AI chat, voice or video-style calls, character media, relationship progression, special actions and credit-based features. Maintenance, outages, third-party failures, safety requirements or operational changes may interrupt or change the Service. Material changes and termination will be announced in advance where reasonably possible. Probabilistic AI output means that a particular response, score, stage or unlock is not guaranteed.

5. Acceptable use
You must not steal accounts or payment methods, automate or reverse engineer the Service without permission, bypass security or access controls, exploit bugs, obtain or trade credits fraudulently, create or distribute illegal or harmful material, sexual material involving minors, or content that infringes privacy, publicity, intellectual-property or other rights. Do not submit unnecessary identification, financial, health, sexual, political or third-party personal information. Contact emergency services rather than an AI character where there is an immediate risk of harm.

6. Content and intellectual property
Characters, software, images, video, audio and other materials supplied by the Company or its licensors remain theirs. You retain rights you lawfully hold in your input. You grant the Company a non-exclusive permission, for the period and scope necessary to operate the requested feature, to store, transmit, transform and display input and output. The Company does not use them for advertising or model training without separate permission. The Company may review, block or remove content where necessary for safety, rights complaints or legal compliance.

7. Paid services and credits
The product, price, currency, credits, conditions, any expiry and withdrawal restrictions are shown before purchase. Payment is processed by the applicable app store or payment provider; the Company does not store full card numbers or card passwords. Paid credits expire one year after the payment date, and unused paid credits are forfeited after that period; this expiry is shown before purchase and does not apply to paid credits purchased before the expiry was shown on the purchase screen. The Company does not offer recurring (auto-renewing) payments; every payment is a one-time payment approved by the user. Promotional credits may expire as disclosed, have no cash value and cannot be transferred, lent or sold.

8. Cancellation and refunds
Applicable mandatory consumer law and the payment provider's process apply. Under the Korean service policy, a user may generally withdraw within seven days from the later of receiving the contract information or supply beginning, except where immediate digital supply lawfully limits withdrawal after prior notice and confirmation. Unused paid credits are refundable in full. For partially used credits, the used portion may be deducted as permitted by law. A refund reverses credits supplied by that purchase, including attached bonus credits. App Store purchases follow Apple's refund process; other requests may be sent to {settings.legal_support_email}.

9. Suspension, objection and account deletion
The Company may restrict use for legal, contractual or safety violations. Except in urgent cases, it will provide the reason, duration and objection channel. Users may request human review at {settings.legal_support_email}. Account deletion is available in Settings. Service data is deleted after withdrawal except records that must be retained by law.

10. Changes to these Terms
General changes are announced at least seven days in advance and materially adverse changes at least 30 days in advance where Korean law applies. Changes requiring consent will be presented for affirmative consent; continued use alone will not be treated as consent where law requires an express choice.

11. Liability and disputes
The Company is liable as required by applicable law for damage caused by its intent or negligence. Liability may be limited for events outside its reasonable control to the extent permitted by law. These Terms are governed by the laws of the Republic of Korea, without depriving a consumer of mandatory protections in the country where the consumer resides. Disputes are handled by a court with jurisdiction under applicable law.

12. Language
This English version is provided for accessibility. If it conflicts with the Korean version, the Korean version controls to the extent permitted by mandatory local law.

13. Business information
{seller}

Effective date: {effective}"""

    privacy = f"""{service} Privacy Policy

{company} operates the {service} service and processes personal information as described below.

1. Information, purposes and retention
- Account and authentication: social-login provider and identifier, provider-supplied email, nickname, date of birth, optional gender, preferred language, registration and login times, and account status; used for account access, age checks and localization; retained until account deletion.
- AI conversation and content: text or image input, microphone audio, transcript, AI output, character, call and turn timestamps, interactions, special actions, affinity, stage goals and results; used for transcription, response and content selection, conversation continuity and progression; raw microphone audio is not stored by the Company after transcription, while transcripts and conversation/progression history are retained until account deletion.
- Community and safety: follows, likes, blocks, reports, supporting evidence and access records; used to provide features and address abuse or rights complaints; normally retained until deletion, with report and dispute records retained for three years after resolution.
- Payments and credits: product, amount, currency, order number, provider transaction identifier, masked payment-method description, approval, cancellation and refund status and credit ledger; used to perform the contract, issue receipts, process refunds and resolve disputes; contract, payment and supply records are retained for five years and complaint records for three years where Korean law applies.
- Identity and adult verification: connecting information (CI), birth date, gender, nationality status, carrier, verification time and result; used for identity, age, duplicate-account and fraud checks; retained until account deletion unless law requires longer retention. The Company does not store a resident-registration number, full card number or social-account password.
- Notifications, analytics and security: push token, device, OS and app version, Firebase installation or analytics identifiers, feature-use events, internal member identifier, crash and performance data, IP address, access time, response status and security events; used for notifications, product analytics, reliability and abuse prevention; analytics are retained for up to 14 months, security logs up to one year, Crashlytics data normally 90 days, and FCM installation identifiers up to 180 days after deletion is requested.
- Advertising measurement: on Android, the advertising ID (Google Advertising ID), app install, open, sign-up and in-app purchase events with amount and currency, device, OS and app version, and IP address; on the web, visited pages, completed credit purchases and browser information; used to measure installs and conversions from the Company's ads and to optimize ad delivery; not retained separately by the Company, and retained by Meta according to its data policy.

2. Legal bases and sources
Information is processed to form and perform the service contract, comply with legal obligations, protect the Service and users, and where required on the basis of consent. Marketing is processed only after optional consent. Information is obtained from the user, social-login provider, payment or identity-verification provider, and use of the apps, website and servers.

3. Service providers and international processing
The Company uses cloud hosting, authentication, analytics, payment, identity-verification and AI providers only as needed to operate the Service. Current AI processing may include:
{processors}
Details such as recipient, country, purpose, item and retention period are disclosed before any separate consent required by Korean law. Provider and cross-border arrangements may change; material changes will be reflected in this Policy before taking effect.

4. Sharing
The Company does not sell personal information. It shares information with another controller only with consent, where necessary for a transaction the user requests, or where law permits or requires it. Payment and identity screens may present additional recipient-specific notices and consent.

5. Rights and choices
Users may request access, correction, deletion, suspension of processing, withdrawal of optional consent and account deletion through Settings or {settings.privacy_officer_email}. The Company verifies the requester and responds within the period required by applicable law. Refusal or restriction will be explained together with an objection route. Users may request human review of a material decision based solely on automated processing.

6. Deletion and security
When retention ends, electronic information is securely deleted so that it cannot reasonably be restored, and paper records are shredded or incinerated. Legally retained records are separated from active service data. The Company applies access control, encryption in transit, credential protection, logging and least-privilege measures appropriate to the risk.

7. Cookies and analytics
The website and apps may use strictly necessary storage and Firebase services for login, preferences, analytics, crash reporting and messaging. Non-essential analytics or advertising technologies will be presented with region-appropriate controls where required. The Android app uses the Meta SDK and the website uses the Meta Pixel to measure installs and conversions from the Company's ads. When the app is opened or the website is visited, the advertising ID, app install, open, sign-up and purchase events, page visits and completed credit purchases, and device and browser information are sent automatically to Meta Platforms, Inc. (United States and global facilities), which may use them for ad measurement and ad-delivery optimization (Meta privacy policy: https://www.facebook.com/privacy/policy/). Conversation content, audio and images are never sent to Meta. You can opt out or limit this by deleting or resetting your advertising ID in your phone's Settings > Google > Ads, and by blocking cookies or enabling tracking protection in your browser. The iOS app does not use the Meta SDK. The Company does not sell personal information for money.

8. Children
The Service is not directed to anyone under 16. If the Company learns that an ineligible minor created an account, it will restrict and delete the account subject to legal retention duties.

9. Contact and complaints
- Privacy officer: {settings.privacy_officer_name}
- Email: {settings.privacy_officer_email}
- Customer support: {settings.legal_support_email}
Users may also contact the competent privacy or consumer authority in their place of residence.

10. Changes and language
Material changes are announced before they take effect. This English version is provided for accessibility; if it conflicts with the Korean version, the Korean version controls to the extent permitted by mandatory local law.

Effective date: {effective}"""

    privacy_consent = f"""Consent to Collection and Use of Personal Information (Required)

Controller: {settings.legal_company_name}

Items: social-login provider and identifier, provider-supplied email, nickname, date of birth, optional profile information, text and image input, microphone audio, transcript, AI output, character and conversation/call records, interaction and progression data, device and security logs.

Purposes: account creation and authentication, age eligibility, AI conversation, transcription, content selection, continuity and progression, customer support, security and abuse prevention.

Retention: until account deletion, except raw microphone audio is discarded by the Company after transcription and records subject to a statutory preservation period are isolated and retained for that period.

You may refuse this consent, but the Company cannot create or operate your account without the information necessary for the core Service. Optional gender and marketing choices do not affect use of the core Service.

Contact: {settings.privacy_officer_email}"""

    marketing = f"""Consent to Receive Promotional Push Notifications (Optional)

Sender: {settings.legal_company_name}
Channel: app push notifications
Purpose and content: benefits, promotions, new characters, events and paid-service offers
Retention: until withdrawal or account deletion

You may refuse or later withdraw this optional consent in Settings without losing the core Service. Transactional, security and legally required notices may still be sent regardless of this marketing choice. Promotional notices sent between 9:00 p.m. and 8:00 a.m. local time require any separate consent mandated by applicable law.

Contact: {settings.legal_support_email}"""

    payment_terms = f"""Payment Service Terms

1. The product, price, currency, paid and bonus credits, cancellation terms and expiry are displayed before confirmation. Paid credits expire one year after the payment date.
2. Card and other payment credentials are entered directly in the app-store or payment-provider interface and are not stored by the Company. The Company verifies payment status, amount and currency with the provider before granting credits.
3. Unused paid credits may be refunded in full. Partial-use refunds deduct the used portion where permitted. Refunds are made only to the original payment method, not in cash or by bank transfer. Refunds reverse attached bonus credits. App-store purchases also follow the store's refund process.
4. Exchange rates shown for reference are not the charged amount. The checkout currency and amount displayed immediately before confirmation control.
5. Payment questions and refund requests may be sent to {settings.legal_support_email}.

Business information
{seller}

Effective date: {effective}"""

    payment_privacy = f"""Consent to Collection and Use of Payment Information (Required)

Controller: {settings.legal_company_name}
Items: member identifier, product, amount, currency, order number, provider transaction identifier, masked payment-method description, approval, cancellation and refund status and timestamps, and credit ledger. Country of access is used only to choose the payment method (Korean card or PayPal outside Korea) and currency, and is not stored.
Purposes: payment, receipt, credit grant, cancellation, refund, accounting, fraud prevention and dispute handling.
Retention: transaction, payment and supply records for five years and consumer complaint/dispute records for three years where Korean law applies; longer only where another applicable law requires it.

You may refuse, but paid services cannot be provided without information necessary to process and prove the transaction. Free features remain available.

Contact: {settings.privacy_officer_email}"""

    payment_third_party = f"""Consent to Payment-Information Sharing (Required)

Recipients: PortOne Co., Ltd. as payment gateway; KG Inicis for card payments when accessing from Korea; and PayPal for payments when accessing from outside Korea.

Transfer outside Korea: when you pay with PayPal from outside Korea, the items below are transmitted over the network through PortOne to PayPal's processing facilities outside Korea (including the United States) at the time of payment, for the purposes and retention below. If you do not want this transfer, do not use overseas checkout; paid purchases are then unavailable from outside Korea.

Items: order number, product, amount, currency, payer name, email, phone number and transaction information required by the selected provider.

Purposes: authorization, cancellation, settlement, receipt, fraud prevention and dispute handling.

Retention: for the period required of each recipient under financial and consumer law and its disclosed privacy policy.

You may refuse, but the selected paid transaction cannot be processed. The checkout screen identifies the actual provider before information is submitted."""

    identity = f"""Consent to Collection and Use for Identity Verification (Required for Restricted Features)

Identity verification is performed in the provider's secure interface through PortOne and NHN KCP for the current Korean mobile-phone channel. The provider and carrier obtain any name and phone details directly; the Company receives only the verification result and the items below.

Items received by the Company: connecting information (CI), date of birth, gender, nationality status, carrier, verification time and result. The Company does not receive or store a resident-registration number, name or phone number through this result.

Purposes: identity and adult-age verification, duplicate-account checks, fraud prevention and legal compliance.

Retention: until account deletion, unless a statutory preservation duty applies. A later verification replaces the active result.

You may refuse. Core features not requiring identity verification remain available, but age-restricted content and other features that legally require verification cannot be provided.

Contact: {settings.privacy_officer_email}"""

    common = {"locale": "en-US", "jurisdiction": "GLOBAL"}
    return (
        LegalDocument(
            "terms_of_service", 5, "Terms of Service", terms, True, consent_version=5, **common
        ),
        LegalDocument(
            "privacy_policy", 5, "Privacy Policy", privacy, False, consent_version=5, **common
        ),
        LegalDocument(
            "privacy_consent",
            2,
            "Consent to Collection and Use of Personal Information",
            privacy_consent,
            True,
            consent_version=5,
            **common,
        ),
        LegalDocument(
            "marketing",
            2,
            "Consent to Promotional Push Notifications",
            marketing,
            False,
            **common,
        ),
        LegalDocument("payment_terms", 6, "Payment Service Terms", payment_terms, False, consent_version=3, **common),
        LegalDocument(
            "payment_privacy_consent",
            4,
            "Consent to Collection and Use of Payment Information",
            payment_privacy,
            False,
            **common,
        ),
        LegalDocument(
            "payment_third_party",
            3,
            "Consent to Payment-Information Sharing",
            payment_third_party,
            False,
            **common,
        ),
        LegalDocument(
            "identity_privacy_consent",
            2,
            "Consent to Collection and Use for Identity Verification",
            identity,
            False,
            **common,
        ),
    )
