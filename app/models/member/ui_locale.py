"""화면 언어(UI locale)와 약관의 기본 법역.

콘텐츠 언어(`content_locale`)와는 다른 축이다. 콘텐츠 언어는 캐릭터가 말하는 언어이고
`ko`·`en`·`ja`·`hi` 로 적는다. 화면 언어는 앱의 글과 약관의 언어이고 지역까지 적는다.

언어를 더할 때는 여기와 `member.preferred_locale` 의 CHECK 제약(마이그레이션)을 함께 고친다.
"""

SUPPORTED_UI_LOCALES: tuple[str, ...] = ("ko-KR", "en-US", "ja-JP", "hi-IN")
DEFAULT_UI_LOCALE = "ko-KR"
#: 약관을 찾을 때 요청한 언어·법역의 문서가 없으면 돌아가는 법역.
DEFAULT_JURISDICTION = "KR"

#: 요청 검증에 쓰는 정규식. 지원 목록에서 만든다.
UI_LOCALE_PATTERN = "^(" + "|".join(SUPPORTED_UI_LOCALES) + ")$"
