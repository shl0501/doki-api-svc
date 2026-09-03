"""운영 약관 4종을 불변 버전으로 게시한다.

예시:
  uv run python -m scripts.publish_legal_v2 --effective-date 2026-09-15 --dry-run
  uv run python -m scripts.publish_legal_v2 --effective-date 2026-09-15 --confirm

`--confirm` 없이는 DB를 변경하지 않는다. 실제 사업자 정보가 하나라도 비어 있으면
게시 전에 중단하며, 같은 버전의 본문을 UPDATE/DELETE하지 않는다.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.session import AsyncSessionLocal
from app.legal.documents_v2 import build_documents
from app.models.terms.terms_document import TermsDocument

CONSENT_VERSION = 2
LEGACY_PRIVACY_KEY = "privacy"


async def publish(db: AsyncSession, *, effective_at: date, confirm: bool) -> tuple[int, int]:
    documents = build_documents(get_settings(), effective_at)
    inserted = 0
    unchanged = 0

    for item in documents:
        existing = await db.scalar(
            select(TermsDocument).where(
                TermsDocument.doc_key == item.doc_key,
                TermsDocument.version == item.version,
            )
        )
        if existing is not None:
            expected = (
                item.title,
                item.body,
                item.is_required,
                effective_at,
                CONSENT_VERSION,
            )
            actual = (
                existing.title,
                existing.body,
                existing.is_required,
                existing.effective_at,
                existing.consent_version,
            )
            if actual != expected:
                raise RuntimeError(
                    f"{item.doc_key} v{item.version}가 이미 다른 내용으로 게시돼 있습니다; "
                    "기존 행을 수정하지 말고 버전을 올리세요."
                )
            unchanged += 1
            continue

        db.add(
            TermsDocument(
                doc_key=item.doc_key,
                version=item.version,
                consent_version=CONSENT_VERSION,
                title=item.title,
                body=item.body,
                is_required=item.is_required,
                effective_at=effective_at,
            )
        )
        inserted += 1

    legacy_rows = (
        await db.scalars(
            select(TermsDocument).where(TermsDocument.doc_key == LEGACY_PRIVACY_KEY)
        )
    ).all()
    for legacy in legacy_rows:
        if legacy.retired_at not in (None, effective_at):
            raise RuntimeError(
                f"legacy privacy v{legacy.version}의 retired_at={legacy.retired_at}가 "
                f"요청일 {effective_at}와 다릅니다. 수동 확인이 필요합니다."
            )
        legacy.retired_at = effective_at

    if confirm:
        await db.commit()
    else:
        await db.rollback()
    return inserted, unchanged


def _args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--effective-date", type=date.fromisoformat, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--confirm", action="store_true")
    return parser.parse_args()


async def main() -> None:
    args = _args()
    try:
        async with AsyncSessionLocal() as db:
            inserted, unchanged = await publish(
                db, effective_at=args.effective_date, confirm=args.confirm
            )
    except (ValueError, RuntimeError) as error:
        raise SystemExit(f"게시 중단: {error}") from None
    action = "게시" if args.confirm else "검증(dry-run)"
    print(f"{action} 완료: 신규 {inserted}, 기존 동일 {unchanged}")


if __name__ == "__main__":
    asyncio.run(main())
