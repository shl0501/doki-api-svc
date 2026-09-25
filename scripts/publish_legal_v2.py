"""운영 약관·동의 문서를 authored 시드 파일(data/seed/terms/)로 동결한다. DB 에는 쓰지 않는다.

예시:
  uv run python -m scripts.publish_legal_v2 --effective-date 2026-09-15 --dry-run
  uv run python -m scripts.publish_legal_v2 --effective-date 2026-09-15

본문은 실행 시점의 사업자 정보와 AI 공급자 설정(Settings)으로 렌더링된다. 같은 "v2" 가
환경마다 다른 글이 되면 불변 버전이 아니므로, 렌더 결과를 파일로 고정해 커밋하고 게시는
`python -m scripts.seed load` 가 어느 환경에서든 같은 파일로 한다.

이미 동결된 버전 파일과 내용이 다르면 중단한다 — 파일을 고치지 말고 버전을 올린다.
구형 통합 문서(privacy v1)는 새 문서의 시행일로 노출을 끝낸다(retired_at). 지우지 않는다.
"""

from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import date
from pathlib import Path

from app.config import Settings, get_settings
from app.legal.documents_en import build_english_documents
from app.legal.documents_ja import build_japanese_documents
from app.legal.documents_v2 import build_documents
from scripts.seed import (
    DEFAULT_TERMS_DIR,
    TermsSeed,
    TermsSeedError,
    parse_terms_file,
    render_terms_file,
)

CONSENT_VERSION = 2
LEGACY_PRIVACY_KEY = "privacy"
#: 코드 기본값 그대로면 "이 값이 맞다" 는 확인 없이는 법적 문서에 박지 않는다.
IDENTITY_FIELDS = (
    "legal_company_name",
    "legal_representative_name",
    "legal_support_email",
    "privacy_officer_name",
    "privacy_officer_email",
)
PROVIDER_FIELDS = (
    "chat_llm_provider",
    "planner_llm_provider",
    "planner_enabled",
    "clip_pick_llm_provider",
    "clip_pick_enabled",
    "tts_enabled",
    "gemini_data_use_mode",
)


def placeholder_identity_fields(settings: Settings) -> tuple[str, ...]:
    """Settings 기본값과 같은 사업자 정보 필드(env 이름)."""
    return tuple(
        name.upper()
        for name in IDENTITY_FIELDS
        if getattr(settings, name) == Settings.model_fields[name].default
    )


def _write(path: Path, doc: TermsSeed) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(render_terms_file(doc))


def publish(
    out_dir: Path,
    *,
    settings: Settings,
    effective_at: date,
    dry_run: bool,
    allow_placeholder_identity: bool = False,
) -> tuple[int, int]:
    """반환: (새로 쓴 파일 수, 이미 같은 내용으로 있던 파일 수). dry_run 이면 쓰지 않는다."""
    documents = (
        *build_documents(settings, effective_at),
        *build_english_documents(settings, effective_at),
        *build_japanese_documents(settings, effective_at),
    )
    active_providers = {
        settings.chat_llm_provider,
        settings.planner_llm_provider if settings.planner_enabled else "stub",
        settings.clip_pick_llm_provider if settings.clip_pick_enabled else "stub",
    }
    if "gemini" in active_providers and settings.gemini_data_use_mode != "paid":
        raise RuntimeError(
            "운영 약관은 무료 Gemini 데이터 이용 조건으로 게시할 수 없습니다. "
            "Cloud Billing 연결을 확인하고 GEMINI_DATA_USE_MODE=paid 로 설정하세요."
        )
    placeholders = placeholder_identity_fields(settings)
    if placeholders and not allow_placeholder_identity:
        raise RuntimeError(
            f"{', '.join(placeholders)} 이(가) 코드 기본값 그대로입니다. 실제 사업자 정보를 env 로 "
            "넣거나, 이 값이 맞으면 --allow-placeholder-identity 를 함께 주세요."
        )

    print("사업자 정보(본문에 고정됨):")
    for line in settings.company_info.splitlines():
        print(f"  {line}")
    print("AI 공급자 설정(개인정보처리방침의 국외 처리자 목록을 정함):")
    for name in PROVIDER_FIELDS:
        print(f"  {name.upper()}={getattr(settings, name)}")

    pending: list[tuple[Path, TermsSeed]] = []
    written = unchanged = 0
    for item in documents:
        doc = TermsSeed(
            doc_key=item.doc_key,
            version=item.version,
            consent_version=CONSENT_VERSION,
            title=item.title,
            body=item.body,
            is_required=item.is_required,
            effective_at=effective_at,
            retired_at=None,
            locale=item.locale,
            jurisdiction=item.jurisdiction,
        )
        label = f"{doc.doc_key} v{doc.version} {doc.locale}/{doc.jurisdiction}"
        path = out_dir / doc.filename
        if path.exists():
            existing = parse_terms_file(path)
            # 나중에 다음 버전이 노출을 끝냈을 수 있으므로 retired_at 은 비교하지 않는다.
            if replace(existing, retired_at=None) != doc:
                raise RuntimeError(
                    f"{label} 은 이미 다른 내용으로 동결돼 있습니다({path}). "
                    "파일을 고치지 말고 app/legal/documents_v2.py 의 버전을 올리세요."
                )
            unchanged += 1
            print(f"  {label:<28} unchanged")
            continue
        pending.append((path, doc))
        written += 1
        print(f"  {label:<28} write")

    for path in sorted(out_dir.glob(f"{LEGACY_PRIVACY_KEY}.v*.md")) if out_dir.is_dir() else []:
        legacy = parse_terms_file(path)
        if legacy.retired_at == effective_at:
            continue
        if legacy.retired_at is not None:
            raise RuntimeError(
                f"{path.name} 의 retired_at={legacy.retired_at} 가 요청일 {effective_at} 와 다릅니다. "
                "수동 확인이 필요합니다."
            )
        pending.append((path, replace(legacy, retired_at=effective_at)))
        print(f"  {legacy.doc_key} v{legacy.version:<25} retire→{effective_at}")

    if not dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)
        for path, doc in pending:
            _write(path, doc)
    return written, unchanged


def _args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--effective-date", type=date.fromisoformat, required=True, help="시행일 YYYY-MM-DD")
    parser.add_argument("--out", type=Path, default=DEFAULT_TERMS_DIR, help=f"출력 디렉터리(기본 {DEFAULT_TERMS_DIR})")
    parser.add_argument("--dry-run", action="store_true", help="무엇이 고정되는지 보여 주고 쓰지 않는다")
    parser.add_argument(
        "--allow-placeholder-identity",
        action="store_true",
        help="사업자 정보가 코드 기본값 그대로여도 진행한다(그 값이 실제 값일 때만)",
    )
    return parser.parse_args()


def main() -> None:
    args = _args()
    try:
        written, unchanged = publish(
            args.out,
            settings=get_settings(),
            effective_at=args.effective_date,
            dry_run=args.dry_run,
            allow_placeholder_identity=args.allow_placeholder_identity,
        )
    except (ValueError, RuntimeError, TermsSeedError) as error:
        raise SystemExit(f"동결 중단: {error}") from None
    action = "검증(dry-run)" if args.dry_run else "동결"
    print(f"{action} 완료: 신규 {written}, 기존 동일 {unchanged} → {args.out}")
    if not args.dry_run:
        print("생성된 파일을 커밋하면 `python -m scripts.seed load` 가 어느 환경에서든 같은 문서를 게시합니다.")


if __name__ == "__main__":
    main()
