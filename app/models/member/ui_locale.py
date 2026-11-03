"""화면 언어(UI locale)와 약관의 기본 법역.

계정 선택은 `preferred_locale` 하나이며 화면과 새 콘텐츠·통화가 함께 따른다.
콘텐츠 wire 코드는 account_locale의 명시적 매핑으로 계산한다. 약관 법역 규칙은 유지한다.

언어를 더할 때는 여기와 `member.preferred_locale` 의 CHECK 제약(마이그레이션)을 함께 고친다.
"""

SUPPORTED_UI_LOCALES: tuple[str, ...] = ("ko-KR", "en-US", "ja-JP", "hi-IN", "es-ES", "zh-HK")
DEFAULT_UI_LOCALE = "ko-KR"
#: 약관을 찾을 때 요청한 언어·법역의 문서가 없으면 돌아가는 법역.
DEFAULT_JURISDICTION = "KR"
#: 한국어가 아닌 언어의 약관이 아직 없을 때 먼저 보여 줄 문서. 한국어 KR 문서보다 앞선다.
FOREIGN_FALLBACK_UI_LOCALE = "en-US"

#: 요청 검증에 쓰는 정규식. 지원 목록에서 만든다.
UI_LOCALE_PATTERN = "^(" + "|".join(SUPPORTED_UI_LOCALES) + ")$"
