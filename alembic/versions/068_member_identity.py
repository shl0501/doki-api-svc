"""휴대폰 본인인증(KG이니시스 통합인증) 결과 표 신설.

`member.birth_date`·`member.gender` 는 사용자가 프로필에 직접 적은 값이라 성인 여부의
근거가 되지 못한다. 통신사가 확인해 준 값을 따로 담기 위해 표를 나눈다 — 한 곳에
섞으면 어느 쪽이 근거인지 알 수 없게 된다.

`ci` 에는 **유일 제약을 걸지 않는다.** 같은 사람의 계정을 하나로 제한할지는 제품
정책이고 아직 정해지지 않았다. 지금 제약을 걸면 재가입한 사람이 인증에서 막히고 그
실패를 설명하기 어렵다. 조회용 인덱스만 둬서, 정책이 정해지면 그때 중복을 세어 보고
제약을 걸 수 있게 한다.

## payment.result_code 를 여기서 넓히는 이유

포트원 오류 타입은 긴 대문자 문자열이다(`CANCELLABLE_AMOUNT_CONSISTENCY_BROKEN` 이
37자). 052 의 컬럼 정의는 50자로 고쳤지만 **052 를 이미 적용한 DB 에서는 그 수정이
아무 일도 하지 않는다** — alembic 은 적용된 리비전을 다시 돌리지 않는다. 실제로
로컬 DB 가 053 까지 올라간 상태에서 `result_code` 가 varchar(10) 으로 남아 있었다.

10자에 17자를 넣으면 Postgres 는 자르지 않고 **에러를 낸다**. 결제 실패를 기록하려다
기록 자체가 실패하는 자리라, 새로 설치하는 DB(052 가 50자로 만든다)와 이미 올라간
DB 를 여기서 같은 모양으로 맞춘다.

되돌리기: `alembic downgrade 067_consent_source_android` 로 표가 통째로 사라지고
`result_code` 는 10자로 돌아간다. 인증 결과는 다시 인증받으면 복구되므로 덤프가
필수는 아니지만, 성인 인증을 이미 통과한 사용자가 전부 다시 인증해야 한다.
"""

import sqlalchemy as sa
from alembic import op

revision = "068_member_identity"
down_revision = "067_consent_source_android"
branch_labels = None
depends_on = None


def _widen_result_code(inspector) -> None:
    """`payment.result_code` 를 50자로. 이미 50자 이상이면 건드리지 않는다."""
    for column in inspector.get_columns("payment"):
        if column["name"] != "result_code":
            continue
        length = getattr(column["type"], "length", None)
        if length is not None and length < 50:
            op.alter_column(
                "payment",
                "result_code",
                type_=sa.String(50),
                existing_type=sa.String(length),
                existing_nullable=True,
            )
        return


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    _widen_result_code(inspector)

    if "member_identity" in set(inspector.get_table_names()):
        return

    op.create_table(
        "member_identity",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("identity_verification_id", sa.String(255), nullable=False),
        sa.Column("operator", sa.String(20)),
        sa.Column("ci", sa.String(255)),
        sa.Column("birth_date", sa.Date()),
        sa.Column("gender", sa.String(10)),
        sa.Column("is_foreigner", sa.Boolean()),
        sa.Column("verified_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    # 회원당 한 행. 재인증하면 덮어쓴다.
    op.create_index(
        "uq_member_identity_member_id", "member_identity", ["member_id"], unique=True
    )
    # 같은 인증 건이 두 회원에게 붙는 것을 DB 에서 막는다.
    op.create_index(
        "uq_member_identity_verification_id",
        "member_identity",
        ["identity_verification_id"],
        unique=True,
    )
    op.create_index("ix_member_identity_ci", "member_identity", ["ci"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "member_identity" in set(inspector.get_table_names()):
        op.drop_table("member_identity")

    # 052 의 정의(50자)로 되돌리지 않는다 — 이 리비전이 넓힌 것이므로 여기서 되돌린다.
    # 50자짜리 값이 이미 들어 있으면 이 축소는 실패하고, 그게 맞는 동작이다.
    op.alter_column(
        "payment",
        "result_code",
        type_=sa.String(10),
        existing_type=sa.String(50),
        existing_nullable=True,
    )
