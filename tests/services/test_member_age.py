"""가입 연령 기준일.

기준일을 `today.replace(year=...)` 로만 구하면 2월 29일에 예외가 난다. 가입 화면과 동의
화면이 같은 계산을 따로 갖고 있었고 한쪽에만 보정이 있었다.
"""

from datetime import date

import pytest

from app.services.member.age import (
    ADULT_YEAR_AGE,
    MIN_SIGNUP_AGE,
    age_cutoff,
    is_old_enough_to_sign_up,
    signup_cutoff,
)


def test_constants_match_the_published_terms():
    assert MIN_SIGNUP_AGE == 16
    assert ADULT_YEAR_AGE == 19


def test_cutoff_is_the_same_day_sixteen_years_earlier():
    assert signup_cutoff(date(2026, 9, 29)) == date(2010, 9, 29)


def test_cutoff_on_leap_day_when_the_target_year_has_no_leap_day():
    assert age_cutoff(date(2028, 2, 29), 18) == date(2010, 2, 28)


def test_cutoff_on_leap_day_when_the_target_year_is_also_a_leap_year():
    assert signup_cutoff(date(2028, 2, 29)) == date(2012, 2, 29)


@pytest.mark.parametrize(
    ("birth_date", "today", "allowed"),
    [
        (date(2010, 9, 29), date(2026, 9, 29), True),  # 오늘 만 16세가 됐다
        (date(2010, 9, 30), date(2026, 9, 29), False),  # 내일 된다
        (date(2012, 2, 29), date(2028, 2, 29), True),
        (date(2012, 3, 1), date(2028, 2, 29), False),
        (date(1990, 1, 1), date(2026, 9, 29), True),
    ],
)
def test_signup_age(birth_date, today, allowed):
    assert is_old_enough_to_sign_up(birth_date, today) is allowed
