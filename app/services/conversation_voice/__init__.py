"""커밋된 스트림 턴의 저장된 캐릭터 음성을 다시 듣는 경로(replay).

통화 중의 소리는 WebRTC(chat-svc → voice-svc → streaming-gateway)로 지나가고 남지 않는다.
채팅 화면에서 그 턴을 다시 듣게 하려면 voice-svc 배달 원장에 남은 WAV 를 꺼내야 한다.
"""
