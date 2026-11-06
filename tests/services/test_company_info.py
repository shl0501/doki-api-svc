from app.services.company_info import localized_company_info


def test_only_labels_change_and_old_names_are_understood():
    text = "상호명: 도키랩스\n대표자: 이상현\n사업장 주소: 서울특별시 노원구\n메모 없음"
    out = localized_company_info(text)
    assert out["ko"] == text
    assert out["en"] == "Business name: 도키랩스\nRepresentative: 이상현\nBusiness address: 서울특별시 노원구\n메모 없음"
    assert out["yue"].splitlines()[0] == "公司名稱: 도키랩스"
