import html
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas.terms import TermsDocumentResponse, TermsResponse
from app.config import get_settings
from app.db.session import get_db
from app.errors import NotFound
from app.models.member.ui_locale import DEFAULT_UI_LOCALE
from app.services import terms

router = APIRouter(prefix="/api/v1", tags=["terms"])


@router.get("/terms", response_model=TermsResponse)
async def read_terms(
    locale: Annotated[str, Query(pattern=r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")] = DEFAULT_UI_LOCALE,
    jurisdiction: Annotated[str, Query(pattern=r"^[A-Z]{2,8}$")] = "KR",
    db: AsyncSession = Depends(get_db),
) -> TermsResponse:
    """문서 종류별 현재 약관. 가입 전에도 보여야 하므로 인증은 요구하지 않는다."""
    documents = await terms.latest_documents(
        db, locale=locale, jurisdiction=jurisdiction
    )
    actual_locale = documents[0].locale if documents else locale
    actual_jurisdiction = documents[0].jurisdiction if documents else jurisdiction
    return TermsResponse(
        consent_version=terms.consent_version(documents),
        locale=actual_locale,
        jurisdiction=actual_jurisdiction,
        documents=[
            TermsDocumentResponse(
                id=document.id,
                doc_key=document.doc_key,
                version=document.version,
                locale=document.locale,
                jurisdiction=document.jurisdiction,
                title=document.title,
                body=get_settings().redact_business_address(document.body),
                is_required=document.is_required,
                effective_at=document.effective_at,
            )
            for document in documents
        ],
    )


#: 공개 약관 페이지 주소의 이름 → 문서 키. 스토어(Google Play)의 서비스 약관·개인정보처리방침 URL 용.
PUBLIC_DOCUMENTS = {"terms": "terms_of_service", "privacy": "privacy_policy", "subscription": "subscription_terms"}


@router.get("/legal/{name}", response_class=HTMLResponse)
async def legal_page(
    name: str,
    locale: Annotated[str, Query(pattern=r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")] = DEFAULT_UI_LOCALE,
    jurisdiction: Annotated[str, Query(pattern=r"^[A-Z]{2,8}$")] = "KR",
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    """약관 한 편을 서버가 그린 HTML 로. 로그인 없이, 스크립트 없이 열린다.

    웹 앱의 `/terms` 는 단일 페이지 앱이라 브라우저 밖(스토어 검사기·검색 로봇)에서는 정적 호스팅이 403 을
    돌려준다. Play 가 URL 을 직접 확인하므로 API 가 HTML 을 내준다. 본문은 `/terms` 와 같은 최신 게시 문서다.
    """
    doc_key = PUBLIC_DOCUMENTS.get(name)
    if doc_key is None:
        raise NotFound()
    documents = await terms.latest_documents(db, locale=locale, jurisdiction=jurisdiction)
    document = next((d for d in documents if d.doc_key == doc_key), None)
    if document is None:
        raise NotFound()
    body = get_settings().redact_business_address(document.body)
    blocks = []
    for block in body.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        if block.startswith("## "):
            blocks.append(f"<h2>{html.escape(block[3:])}</h2>")
        else:
            blocks.append("<p>" + html.escape(block).replace("\n", "<br>") + "</p>")
    title = html.escape(document.title)
    page = (
        f'<!doctype html><html lang="{html.escape(document.locale)}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{title} · 핑 PING</title>"
        "<style>body{margin:0;font:16px/1.75 -apple-system,BlinkMacSystemFont,'Apple SD Gothic Neo',sans-serif;"
        "color:#16181d;background:#fff}main{max-width:760px;margin:0 auto;padding:40px 18px 80px}"
        "h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:28px 0 8px}.meta{color:#5f6570;font-size:14px;"
        "margin:0 0 24px}p{margin:0 0 14px;word-break:keep-all;overflow-wrap:anywhere}"
        "@media (prefers-color-scheme:dark){body{background:#0b0c0e;color:#e8eaee}.meta{color:#9aa0a8}}</style>"
        f'</head><body><main><p class="meta">핑 PING · 도키랩스</p><h1>{title}</h1>'
        f'<p class="meta">v{document.version} · {html.escape(str(document.effective_at or ""))}</p>'
        + "".join(blocks)
        + "</main></body></html>"
    )
    return HTMLResponse(page)
