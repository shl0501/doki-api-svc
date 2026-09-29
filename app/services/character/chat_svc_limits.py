"""chat-svc 의 내부 API 가 받는 크기와 건수.

chat-svc 와의 계약이다. 이쪽만 늘리면 저쪽이 거절하므로 설정이 아니고, 바꿀 때는
chat-svc 와 함께 바꾼다. 이력 일괄 조회(`chat_svc_batch`)는 한도가 달라 자기 값을 갖는다.
"""

#: claim·ACK·resolve·recover 가 한 번에 다루는 건수.
MAX_BATCH_ITEMS = 20
#: 요청 본문과 개별 이벤트·결과 하나의 크기.
MAX_ITEM_BYTES = 16 * 1024
#: 여러 건을 담은 응답의 크기.
MAX_RESPONSE_BYTES = 384 * 1024
