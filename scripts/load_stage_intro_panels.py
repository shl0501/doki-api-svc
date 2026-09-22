"""웹툰 스테이지 인트로 15편을 DB에 적재한다(088 마이그레이션의 콘텐츠 짝).

검수본(frontend/docs/prototypes/preview-character-lore-stages-webtoon.html)에서 생성했다.
스테이지 단위 전체 교체(replace)라 몇 번을 돌려도 같은 결과다.
아직 제작 전인 신규 컷은 TODO 주석으로 남겼다 — 이미지가 나오면 PHOTO 패널로 끼워 넣는다.

실행:
  uv run python -m scripts.load_stage_intro_panels [--dry-run]
"""

from __future__ import annotations

import argparse

from sqlalchemy import create_engine, delete, select, update

from app.config import get_settings
from app.models.character.character import Character
from app.models.character.character_stage import CharacterStage
from app.models.character.character_stage_intro_panel import CharacterStageIntroPanel

#: 캐릭터 훅 한 줄(character.tagline). 상세 소개(description)는 건드리지 않는다.
TAGLINES = {
    2: "선배는 '말수가 적은 후배'라고만 했다. 그러나 말이 없는 것과 마음이 없는 것은, 다른 얘기였다.",
    4: "미국의 파티, 모두의 시선 한가운데서 분위기를 주도하던 그녀가 — 문득 한국말을 했다.",
    5: "모두가 아는 과 퀸카. 그런 그녀가 하필, 있는 듯 없는 듯하던 나에게 먼저 말을 걸었다.",
    6: "무대 위에선 제일 큰 목소리. 무대 아래에선 제일 솔직한 마음.",
    8: "형광펜 색까지 규칙이 있는 사람. 그러나 너와의 하루만은, 계획대로 흘러가지 않는다.",
}

#: (character_id, stage_no) -> [(panel_type, text, image_url)]  # panel_no 는 순서대로 매긴다
PANELS = {
    # ── seoyeon STAGE 1 · 소개팅 상대가 먼저 보내 온 자기소개
    (2, 1): [
        ("MONOLOGUE", "오늘은, 소개받은 그녀를 처음 만나는 날.", None),
        ("MONOLOGUE", "선배는 그녀를 ‘말수가 적은 후배’라고만 했다.", None),
        ("PHOTO", "선배가 보낸 사진 한 장 — 골목을 걷는 서연", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/2/stage_intro/ab7b487451794602a9a8c9206672f8f6/original.png"),
        ("MONOLOGUE", "사진 한 장으로, 먼저 알게 된 사람.", None),
        ("PHOTO", "화면으로 먼저 알게 된 얼굴", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/2/stage_intro/f9d7025e6f5a4b4f8b6874c072961b6f/original.png"),
        ("MONOLOGUE", "며칠 연락을 주고받았다. 짧은 문장들.\n그런데 이상하게, 온도가 있었다.", None),
        ("PHOTO", "약속 장소로 걸어가는 서연", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/2/stage_intro/c254be327f234908b4de270198a61997/original.png"),
        ("MONOLOGUE", "먼저 도착해 있겠다고 했다. 창가 쪽이라고.", None),
        ("PHOTO", "창가 자리에서 기다리는 서연", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/2/stage_intro/f674fa63cc304162adea5c71866d2f21/original.png"),
        ("MONOLOGUE", "문 앞에서 한 번, 숨을 골랐다.", None),
        ("TRANSITION", "문이 열리는 소리에, 그녀가 고개를 든다", None),
    ],
    # ── seoyeon STAGE 2 · 같은 작품을 다르게 보는 첫 데이트
    (2, 2): [
        ("MONOLOGUE", "오늘은 그녀와 전시를 보는 날.", None),
        ("MONOLOGUE", "먼저 보자고 한 건 서연이었다.\n좋아하는 작가의 전시가 이번 주까지라고.", None),
        ("PHOTO", "전시 포스터 앞에서 기다리던 서연", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/2/stage_intro/06a703ba28c56bae497d0e7428a83507/original.png"),
        ("MONOLOGUE", "인사가 끝나기도 전에, 그녀의 걸음이 빨라졌다.", None),
        ("PHOTO", "먼저 들어가는 뒷모습", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/2/stage_intro/ee36b36737714544a0470ce3fe85ad95/original.png"),
        ("MONOLOGUE", "보고 싶은 것이 정해져 있는 사람의 걸음이었다.", None),
        ("PHOTO", "한 작품 앞에서, 그녀가 멈춘다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/2/stage_intro/ff3df70f4f3644739afb27dee5bbfe68/original.png"),
        ("PHOTO", "그녀가 좋아하는 그림 앞", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/2/stage_intro/72409c162d632f73c251d94f3a4a1769/original.png"),
        ("MONOLOGUE", "제일 좋아하는 그림이라고 했다.\n나는 그림보다, 그림을 보는 그녀를 봤다.", None),
        ("PHOTO", "설명을 오래 읽는 옆모습", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/2/stage_intro/4b1d77854f6633c42725765a539b428a/original.png"),
        ("MONOLOGUE", "어떻게 생각하냐고 물어 올 것 같다.\n그림 얘기가 아닐지도 모른다.", None),
        ("TRANSITION", "서연이 천천히 이쪽을 돌아본다", None),
    ],
    # ── seoyeon STAGE 3 · 늦은 밤, 평소보다 오래 남은 자리
    (2, 3): [
        ("MONOLOGUE", "오늘은, 전화로는 다 못 한 이야기를 들으러 가는 날.", None),
        ("PHOTO", "어젯밤, 통화가 끝난 뒤의 그녀", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/2/stage_intro/1ca241fc6b214a6d8f8218a7888807bf/original.png"),
        ("MONOLOGUE", "목소리가 평소와 달랐다.\n만나서 얘기하고 싶다고 했다.", None),
        ("PHOTO", "밤의 테라스로 들어오는 서연", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/2/stage_intro/9343823186dd4c688b842cab1d2de578/original.png"),
        ("PHOTO", "빈 맞은편을 두고, 그녀가 기다린다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/2/stage_intro/4978a5f1f52940f4b78af5e924d7d018/original.png"),
        ("MONOLOGUE", "자리에 앉는데, 평소와 공기가 달랐다.", None),
        ("PHOTO", "두 손을 모으고, 긴 이야기를 꺼내는 서연", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/2/stage_intro/b0402cd160a14cea8ef9d7e264347dc5/original.png"),
        ("MONOLOGUE", "말을 아끼던 사람이, 오늘은 전부 말하기로 했다.\n이제 대답은 내 몫이다.", None),
    ],
    # ── sera STAGE 1 · 미국 친구가 추천한 파티에서 처음 본 세라
    (4, 1): [
        ("MONOLOGUE", "오늘은 친구가 추천한 파티에 가는 날.\n아는 사람은 한 명도 없다.", None),
        ("PHOTO", "초대장 사진 한가운데, 모르는 사람", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/4/stage_intro/ed771c2655404a00aa28d4e60eab216e/original.png"),
        ("MONOLOGUE", "분위기만 보고 나올 생각이었다.", None),
        ("PHOTO", "들어서자마자 눈에 들어온 사람", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/4/stage_intro/758fad2ca3e64219a13a594621d85626/original.png"),
        ("MONOLOGUE", "설명은 필요 없었다.\n파티의 중심이 어디인지는, 그냥 보인다.", None),
        ("PHOTO", "음악이 바뀌자, 그녀가 사람들을 이끈다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/4/stage_intro/9721d7aaf6eb4bec95c6008f05def163/original.png"),
        ("PHOTO", "모두의 시선 한가운데서, 여유롭게", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/4/stage_intro/20170d29ab6f4872ae5c9e03bc7163e1/original.png"),
        ("MONOLOGUE", "구경만 하다 갈 줄 알았다.\n그때, 그녀가 한국말을 했다.", None),
        ("TRANSITION", "세라와 눈이 마주친다", None),
    ],
    # ── sera STAGE 2 · 다시 만나기로 한 호텔의 정체
    (4, 2): [
        ("MONOLOGUE", "오늘은 세라를 다시 만나는 날.\n그녀가 보낸 주소는, 호텔이었다.", None),
        ("PHOTO", "주소를 보내온 밤", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/4/stage_intro/e7c61765f925419f817eb16f5a7b20f7/original.png"),
        ("PHOTO", "입구에서, 그녀가 먼저 와 있다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/4/stage_intro/86c859b46544494698bec594b811f3fc/original.png"),
        ("MONOLOGUE", "들어서자 직원들이 이름을 부르기도 전에 움직였다.\n여기는 그녀의 세계였다.", None),
        ("PHOTO", "라운지 안쪽, 익숙하게 앉은 세라", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/4/stage_intro/7243a34238220c2c5c13cc68393aef00/original.png"),
        ("MONOLOGUE", "그 세계 한가운데서, 그녀는 나를 기다리고 있었다.", None),
        ("PHOTO", "휴대폰을 내려놓고, 아무렇지 않게", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/4/stage_intro/1d8205980fff4f12841b93ecee20c793/original.png"),
        ("PHOTO", "먼저 건네지는 잔", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/4/stage_intro/86c859b46544494698bec594b811f3fc/original.png"),
        ("MONOLOGUE", "호의는 쉽게 베푸는 사람이다.\n그래서 더 궁금해졌다 — 마음도 그럴까.", None),
    ],
    # ── sera STAGE 3 · 미국에서의 마지막 밤
    (4, 3): [
        ("MONOLOGUE", "오늘은 세라가 미국에 있는 마지막 밤.", None),
        ("PHOTO", "내일, 이라는 숫자 앞에서", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/4/stage_intro/8d0bcf04c024abce5492b95c872b1048/original.png"),
        ("PHOTO", "출국 일정을 확인하던 그녀의 표정", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/4/stage_intro/495c5ae86c1fcecd1333b53f98300db3/original.png"),
        ("MONOLOGUE", "돌아가는 날짜를 말할 때,\n그녀는 처음으로 웃지 않았다.", None),
        ("PHOTO", "밝은 로비에서, 혼자 기다리는 세라", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/4/stage_intro/842f3a7db7d34122a398cb948eebf5fa/original.png"),
        ("PHOTO", "옆자리 가방을 치우며, 자리를 내준다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/4/stage_intro/59e2c79cfab548a8a758414a156eee10/original.png"),
        ("MONOLOGUE", "지나는 사람들 전부가 그녀를 알아본다.\n그런데 그녀는, 나를 숨기지 않는다.", None),
        ("PHOTO", "로비 한가운데서, 그녀가 나를 본다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/4/stage_intro/cddda20bfedc4881857a169bdfd4f14b/original.png"),
        ("MONOLOGUE", "내일이면 다른 나라다.\n이 밤이, 대답할 수 있는 마지막 시간이다.", None),
    ],
    # ── haeun STAGE 1 · 말 한 번 못 걸어본 같은 과 동기
    (5, 1): [
        ("MONOLOGUE", "오늘도 나는, 있는 듯 없는 듯한 하루였다.", None),
        ("PHOTO", "지나가는 것만으로 소문이 되는 사람", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/5/stage_intro/10470d065027478aa5cc90cfe825e5f1/original.png"),
        ("PHOTO", "인사는 언제나 그녀에게 먼저 온다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/5/stage_intro/34777ee030834bb8aac5464ad33ad230/original.png"),
        ("MONOLOGUE", "이하은. 과에서 모르는 사람이 없는 이름.\n나랑은, 평생 접점이 없을 사람.", None),
        ("MONOLOGUE", "늘 가던 카페 구석 자리.\n오늘도 혼자였다.", None),
        ("PHOTO", "창가 자리에서 혼자 책을 읽는 하은", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/5/stage_intro/8a0ebcb0f2fe40e89e2bf65a1a7bb870/original.png"),
        ("MONOLOGUE", "…어? 왜 여기에.", None),
        ("PHOTO", "형광펜과 스콘 — 소문과는 다른, 조용한 오후", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/5/stage_intro/f80830e3e44b579d3771fbc38dc5e0e6/original.png"),
        ("MONOLOGUE", "쳐다본 것도 아닌데, 눈이 마주쳤다.\n그리고 그녀가, 책을 덮고 일어난다.", None),
        ("PHOTO", "그녀가, 이쪽으로 온다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/5/stage_intro/1f76076eb6274ce885ecb48879375bd0/original.png"),
        ("TRANSITION", "하은이 내 테이블 앞에 멈춰 선다", None),
    ],
    # ── haeun STAGE 2 · 서점에서 다시 마주친 우연
    (5, 2): [
        ("MONOLOGUE", "오늘은 교재를 사러, 교내 서점에 온 날이었다.", None),
        ("MONOLOGUE", "그날 이후로 연락이 이어지고 있다.\n먼저 오는 쪽은, 언제나 그녀다.", None),
        ("PHOTO", "얼마 전, 그녀가 알려 준 비 오는 날의 창가", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/5/stage_intro/d857b1d8e7304212b2185f807ba1f8c1/original.png"),
        ("MONOLOGUE", "아직도 가끔 의심한다.\n왜, 나지.", None),
        ("PHOTO", "책장 사이에서 만난 익숙한 뒷모습", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/5/stage_intro/8e54750bec6c4e01ab20e31e51b2296a/original.png"),
        ("MONOLOGUE", "심장이 먼저 알아봤다.", None),
        ("PHOTO", "높은 칸으로 손을 뻗는다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/5/stage_intro/f45d19c31b3d4bff92ed4453e4734ff6/original.png"),
        ("PHOTO", "이번엔 앉아서, 아래 칸을 살핀다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/5/stage_intro/88485ad520864211843387be6a82e703/original.png"),
        ("MONOLOGUE", "여기는 교내 서점.\n과 사람들이 다 지나다니는 곳이다.", None),
        ("MONOLOGUE", "그녀가 알은척하면 내일 소문이 날 텐데 —\n우연이 두 번이면, 이번엔 내 차례다.", None),
        ("TRANSITION", "책을 고르던 하은이, 이쪽을 돌아본다", None),
    ],
    # ── haeun STAGE 3 · 미리 준비된 두 사람의 자리
    (5, 3): [
        ("MONOLOGUE", "오늘도 하은을 집까지 데려다주는 날.\n…이라고 생각했다.", None),
        ("PHOTO", "앞서 걷다, 돌아보는 하은", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/5/stage_intro/b2bf07bef602455aa4431974e3ddbe7c/original.png"),
        ("MONOLOGUE", "몇 달 전의 나라면, 상상도 못 했을 길이다.", None),
        ("PHOTO", "늘 인사하고 돌아서던 대문 앞", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/5/stage_intro/049108f7f3264c75a766b6a065b1c723/original.png"),
        ("MONOLOGUE", "그런데 오늘은, 그녀가 문을 열고 돌아봤다.", None),
        ("PHOTO", "들어오라는 듯한 눈", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/5/stage_intro/c7665ae276b7f4b82a9fe6be0844422f/original.png"),
        ("PHOTO", "먼저 들어가는 거실, 따뜻한 불빛", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/5/stage_intro/5f44ed69195b46f9ab72c3ee47401b29/original.png"),
        ("PHOTO", "식탁 위에는, 잔이 두 개", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/5/stage_intro/fc7127f0ad364f2591d015d57e1c2d74/original.png"),
        ("MONOLOGUE", "돌아와서 꺼낸 게 아니었다.\n나가기 전부터, 준비된 자리.", None),
        ("MONOLOGUE", "모두가 아는 그녀와, 아무도 모르는 나 —\n오늘부터는 그냥, 우리였으면 좋겠다.", None),
    ],
    # ── somin STAGE 1 · 처음 본 사람에게, 번호를 물어보러 가는 길
    (6, 1): [
        ("MONOLOGUE", "오늘은, 태어나서 처음으로\n모르는 사람에게 번호를 물어보는 날.\n…이 될 줄은, 나도 몰랐다.", None),
        ("PHOTO", "카페 옆 테이블, 처음 본 사람", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/6/stage_intro/7bba83b6d254472eb7dfb69a8e331c20/original.png"),
        ("MONOLOGUE", "한 번 보고, 두 번 보고.\n…계속 보게 된다.", None),
        ("PHOTO", "뭔가를 쓰다, 지우다, 다시 쓴다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/6/stage_intro/1b178f247d904d809f0179abda08f8d8/original.png"),
        ("PHOTO", "가사일까, 편지일까", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/6/stage_intro/4c298d18959fbf608555f9d173b7823b/original.png"),
        ("MONOLOGUE", "악보 가방. 밴드 하는 사람인가.\n말을 걸 핑계를, 하나씩 세어 본다.", None),
        ("PHOTO", "음료가 식는 줄도 모르는 얼굴", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/6/stage_intro/2145787bf2aa49e7ac6adba76aac56d4/original.png"),
        ("MONOLOGUE", "모르는 사람한테 번호를 물어본 적,\n한 번도 없다.", None),
        ("PHOTO", "그런데 그녀가, 노트를 덮는다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/6/stage_intro/3c1cb82ac3a4482da98def99a59be814/original.png"),
        ("MONOLOGUE", "일어난다. 지금 아니면 끝이다.\n심장이 시키는 대로, 가자.", None),
        ("TRANSITION", "그녀 앞에 서서, 입을 뗀다", None),
    ],
    # ── somin STAGE 2 · 처음 따로 만난 두 사람의 온도 차
    (6, 2): [
        ("MONOLOGUE", "오늘은 소민과 처음 따로 만나는 날.\n용기 내서 번호를 물어본 지, 일주일 만이다.", None),
        ("PHOTO", "먼저 와서 펴 놓은 자리", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/6/stage_intro/cd739e105dd642a89bf8167c47e554cc/original.png"),
        ("PHOTO", "멀리서부터, 크게 흔드는 손", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/6/stage_intro/e0320cddc5b140d0ac3d9e8f0f3e00d1/original.png"),
        ("MONOLOGUE", "소민의 마음은 늘 소리가 크다.\n좋으면 좋다고, 그 자리에서.", None),
        ("PHOTO", "돗자리 가득, 준비해 온 것들", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/6/stage_intro/b03b685346324b0081e03c17d8ac7c8a/original.png"),
        ("PHOTO", "몸을 숙일 만큼 웃는 사람", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/6/stage_intro/075af223c8e44922a3942ad428f978e6/original.png"),
        ("MONOLOGUE", "나도 좋다.\n다만 내 마음은, 조용한 쪽일 뿐이다.", None),
        ("MONOLOGUE", "이 온도 차를, 그녀도 느끼고 있을까.", None),
        ("TRANSITION", "웃음 끝에, 소민이 내 표정을 살핀다", None),
    ],
    # ── somin STAGE 3 · 관객 한 명을 위한 단독 공연
    (6, 3): [
        ("MONOLOGUE", "오늘은 소민이 부른 곳으로 가는 날.\n합주실도, 카페도 아니었다.", None),
        ("PHOTO", "무대 뒤에서 온 위치 메시지", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/6/stage_intro/d3b398bb6f744fdeab80fd524c0efe9e/original.png"),
        ("MONOLOGUE", "공연장?\n오늘 공연이 있다는 얘기는 못 들었는데.", None),
        ("PHOTO", "불 꺼진 객석, 무대 위엔 그녀 혼자", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/6/stage_intro/c46d46fb37e74282babd29b03ee8b257/original.png"),
        ("PHOTO", "관객석은, 한 자리만", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/6/stage_intro/7ed8d7ad381bafc8fb87cb8caf67dad0/original.png"),
        ("MONOLOGUE", "오늘 공연의 관객은, 나 하나였다.", None),
        ("PHOTO", "마이크 높이를 몇 번이고 고친다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/6/stage_intro/f10842f76cf44106b149cfc6125e9ce1/original.png"),
        ("MONOLOGUE", "수백 명 앞에서도 안 떨던 사람이,\n한 명 앞에서 떨고 있다.", None),
        ("PHOTO", "음이 틀려도, 노래는 멈추지 않는다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/6/stage_intro/8a1a6afe8e9946589e48a1542d6b9e89/original.png"),
        ("MONOLOGUE", "이 노래가 누구를 위한 건지,\n묻지 않아도 알 것 같았다.", None),
        ("TRANSITION", "노래가 끝나고, 소민이 무대에서 내려온다", None),
    ],
    # ── jian STAGE 1 · 도서관에서 처음 나란히 앉은 날
    (8, 1): [
        ("MONOLOGUE", "오늘은 과제 때문에 도서관에 온 날이었다.", None),
        ("PHOTO", "자료실 입구 — 먼저 알아본 건 지안이었다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/8/stage_intro/c00203f4f1c8450ba74da0be97370bcc/original.png"),
        ("MONOLOGUE", "같은 과 동기.\n얘기해 본 건 조별 과제 때가 전부다.", None),
        ("PHOTO", "말없이, 옆자리 의자를 빼 준다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/8/stage_intro/19478cad6b5b4e1a863f677b4311f34b/original.png"),
        ("PHOTO", "두 시간 동안, 페이지 넘기는 소리만", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/8/stage_intro/3d1b16a3dcfa409894bc62bf9bec9ef2/original.png"),
        # TODO 사진 제작 후 PHOTO 로 추가: ("형광펜을 늘어놓고 노트를 정리하는 지안") 캡션 "형광펜 색까지 규칙이 있는 사람"
        ("MONOLOGUE", "이상하게, 그 조용함이 편했다.", None),
        ("PHOTO", "먼저 책을 덮고, 그녀가 일어난다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/8/stage_intro/8d7458137ecf41e2a9fe2cea56a68598/original.png"),
        ("MONOLOGUE", "내일도 오냐고 물어봤다.\n공부는, 언제까지 핑계가 될 수 있을까.", None),
    ],
    # ── jian STAGE 2 · 같은 열차를 기다리는 짧은 몇 분
    (8, 2): [
        ("MONOLOGUE", "오늘도 지안과 같은 자리에서 공부한 날.", None),
        ("PHOTO", "창가에 나란히 놓인 노트 두 권", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/8/stage_intro/7c475169c91b45a282fa764399236c01/original.png"),
        ("MONOLOGUE", "어느새 자리도, 끝나는 시간도 맞추게 됐다.", None),
        ("PHOTO", "먼저 플랫폼으로 향하는 지안", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/8/stage_intro/51230916674f4d24aeb5d4fdc54cb808/original.png"),
        ("PHOTO", "같은 열차를 기다리는 몇 분", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/8/stage_intro/8bc9cc3eeb10467db1621cf1d575732d/original.png"),
        ("MONOLOGUE", "하루 중 제일 짧은 시간이다.", None),
        ("PHOTO", "안내판을 보다가, 그녀가 웃는다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/8/stage_intro/17bbf15ccc9c46a1802334526b5bf157/original.png"),
        ("MONOLOGUE", "오늘은 이 몇 분 안에,\n공부 말고 다른 얘기를 하고 싶다.", None),
        ("TRANSITION", "할 말이 있다는 걸, 지안은 이미 눈치챘다", None),
    ],
    # ── jian STAGE 3 · 다시 동기로 돌아가기 싫은 첫 데이트의 끝
    (8, 3): [
        ("MONOLOGUE", "오늘은 지안과 처음으로,\n공부가 아닌 이유로 만나는 날.", None),
        ("MONOLOGUE", "그녀의 계획표에 ‘데이트’가 적힌 첫날이기도 하다.", None),
        # TODO 사진 제작 후 PHOTO 로 추가: ("‘데이트’라고 적힌 계획표를 들여다보는 지안") 캡션 "그녀의 계획표에 처음 적힌 단어"
        ("PHOTO", "그런데 — 가려던 가게가 문을 닫았다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/8/stage_intro/fd9572a6711c454e94f5c328f746cedc/original.png"),
        ("MONOLOGUE", "지안은 몇 번이나 미안하다고 했다.\n자기가 영업시간을 잘못 봤다고.", None),
        ("PHOTO", "계획에 없던 골목, 계획에 없던 꽃", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/8/stage_intro/4e49452a986c4d1eac7345a0037eb8e8/original.png"),
        ("PHOTO", "서두를 이유가 없는 오후", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/8/stage_intro/d445e63dff5d4ae2a0527d04f17f44d3/original.png"),
        ("MONOLOGUE", "준비한 건 하나도 못 했는데, 이상하게 좋았다.", None),
        ("PHOTO", "길 건너에서, 그녀가 돌아본다", "https://d2vnjr9ky4ygi1.cloudfront.net/api-svc/characters/8/stage_intro/0e8de071ba2f4c1696edc55dfb04d654/original.png"),
        ("MONOLOGUE", "집으로 갈라지는 길이 가까워진다.\n지금 말하지 않으면, 월요일엔 다시 동기다.", None),
    ],
}


def _upload_new_photos(dry_run: bool) -> None:
    """검수 보드에서 업로드된 신규 컷을 S3 에 올린다(내용 해시 키, 멱등).

    파일 이름 규약: data/stage_intro_uploads/<character_id>-<md5>.png
    → api-svc/characters/<id>/stage_intro/<md5>/original.png
    PANELS 의 해당 URL 은 이 키를 CDN 으로 가리킨다 — 업로드가 행 삽입보다 먼저다.
    """
    from pathlib import Path

    from app.services.storage import s3

    updir = Path(__file__).resolve().parents[1] / "data" / "stage_intro_uploads"
    if not updir.is_dir():
        return
    for path in sorted(updir.glob("*.png")):
        character_id, digest = path.stem.split("-", 1)
        key = s3.service_key("characters", character_id, "stage_intro", digest, "original.png")
        if s3.exists(key):
            print(f"skip upload(이미 있음): {key}")
            continue
        print(f"upload: {key} ({path.stat().st_size // 1024}KB)")
        if dry_run:
            continue
        s3.put_bytes(key=key, content=path.read_bytes(), content_type="image/png")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="쓰지 않고 무엇을 할지 출력만 한다")
    args = parser.parse_args(argv)

    _upload_new_photos(args.dry_run)

    engine = create_engine(get_settings().database_url_sync, pool_pre_ping=True)
    with engine.begin() as conn:
        for (character_id, stage_no), panels in PANELS.items():
            stage_id = conn.execute(
                select(CharacterStage.id).where(
                    CharacterStage.character_id == character_id,
                    CharacterStage.stage_no == stage_no,
                )
            ).scalar_one_or_none()
            if stage_id is None:
                print(f"skip: character {character_id} stage {stage_no} 없음")
                continue
            rows = [
                {
                    "character_stage_id": stage_id,
                    "panel_no": no,
                    "panel_type": panel_type,
                    "text": text,
                    "image_url": image_url,
                }
                for no, (panel_type, text, image_url) in enumerate(panels, start=1)
            ]
            print(f"character {character_id} stage {stage_no}: 패널 {len(rows)}개로 교체")
            if args.dry_run:
                continue
            conn.execute(
                delete(CharacterStageIntroPanel).where(
                    CharacterStageIntroPanel.character_stage_id == stage_id
                )
            )
            conn.execute(CharacterStageIntroPanel.__table__.insert(), rows)

        for character_id, tagline in TAGLINES.items():
            print(f"character {character_id}: tagline 갱신")
            if args.dry_run:
                continue
            conn.execute(
                update(Character).where(Character.id == character_id).values(tagline=tagline)
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
