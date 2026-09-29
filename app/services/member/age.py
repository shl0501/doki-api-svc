"""연령 기준.

두 기준은 세는 방법이 다르다.

- 가입은 **만 나이**다. 생일이 지나야 한 살이 는다.
- 성인 콘텐츠는 **연 나이**다(청소년보호법 제2조 제1호). 그 해 1월 1일에 한 살이 는다.

법이 정한 값이라 설정으로 빼지 않는다. 약관 본문도 같은 숫자를 적고 있다.
"""

from __future__ import annotations

from datetime import date

#: 가입할 수 있는 최소 만 나이.
MIN_SIGNUP_AGE = 18
#: 성인으로 보는 연 나이.
ADULT_YEAR_AGE = 19


def signup_cutoff(today: date) -> date:
    """이 날짜까지 태어난 사람이 오늘 만 `MIN_SIGNUP_AGE` 세 이상이다.

    오늘이 2월 29일이고 기준 해가 윤년이 아니면 그 해에는 같은 날이 없다. 2월 28일로
    잡는다 — 2월 29일생은 평년에 3월 1일이 돼야 나이가 차므로, 28일까지 태어난 사람만
    통과한다.
    """
    year = today.year - MIN_SIGNUP_AGE
    try:
        return today.replace(year=year)
    except ValueError:
        return today.replace(year=year, day=28)


def is_old_enough_to_sign_up(birth_date: date, today: date) -> bool:
    return birth_date <= signup_cutoff(today)
