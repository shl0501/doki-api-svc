"""Localized copy for legacy content fields without locale columns."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from app.models.member.content_locale import DEFAULT_CONTENT_LOCALE


_STAGE_LABELS = {
    "알아가는 중": {"en": "Getting to know her", "ja": "お互いを知る", "hi": "एक-दूसरे को जानना", "es": "Conociéndola"},
    "썸타는 중": {"en": "Growing closer", "ja": "距離が縮まる", "hi": "नज़दीकियाँ बढ़ रही हैं", "es": "Acercándonos"},
    "여자친구": {"en": "Girlfriend", "ja": "恋人", "hi": "गर्लफ्रेंड", "es": "Novia"},
    "특전": {"en": "Bonus", "ja": "特典", "hi": "बोनस", "es": "Especial"},
    "자유 통화": {"en": "Free call", "ja": "フリー通話", "hi": "फ़्री कॉल", "es": "Llamada libre"},
}


def stage_label(label: str | None, stage_no: int, locale: str) -> str:
    if locale == DEFAULT_CONTENT_LOCALE:
        return label or f"{stage_no}단계"
    return _STAGE_LABELS.get(label or "", {}).get(locale) or {
        "en": f"Stage {stage_no}", "ja": f"ステージ{stage_no}",
        "hi": f"चरण {stage_no}", "es": f"Etapa {stage_no}",
    }[locale]


@lru_cache(maxsize=1)
def _authored_stage_stories() -> dict[tuple[str, int, str], str]:
    path = Path(__file__).resolve().parents[2] / "data" / "approved_stage_stories.json"
    entries = json.loads(path.read_text(encoding="utf-8"))["stages"]
    return {
        (entry["character_handle"], entry["stage_no"], entry.get("locale", DEFAULT_CONTENT_LOCALE)): entry["intro_story"]
        for entry in entries
    }


def stage_story(handle: str | None, stage_no: int, locale: str, korean_story: str | None) -> str | None:
    if locale == DEFAULT_CONTENT_LOCALE:
        return korean_story
    return _authored_stage_stories().get((handle or "", stage_no, locale))


# These captions are shared by the shorts and gallery copies of the same media.
# Unknown Korean-only captions are omitted for other locales until authored copy exists.
_CAPTIONS: dict[str, dict[str, str]] = {
    "오늘 밤": {"en": "Tonight", "ja": "今夜", "hi": "आज रात", "es": "Esta noche"},
    "창가에서": {"en": "By the window", "ja": "窓際で", "hi": "खिड़की के पास", "es": "Junto a la ventana"},
    "워터파크 튜브 위에서": {"en": "Floating at the water park", "ja": "ウォーターパークの浮き輪で", "hi": "वॉटर पार्क में ट्यूब पर", "es": "Flotando en el parque acuático"},
    "오늘 코디": {"en": "Today's outfit", "ja": "今日のコーデ", "hi": "आज का लुक", "es": "El look de hoy"},
    "동네 한 바퀴": {"en": "A walk around the neighborhood", "ja": "近所をひと回り", "hi": "मुहल्ले में एक चक्कर", "es": "Una vuelta por el barrio"},
    "피시방 205번 자리": {"en": "Seat 205 at the PC café", "ja": "ネットカフェの205番席", "hi": "पीसी कैफ़े की सीट 205", "es": "Asiento 205 del cibercafé"},
    "합주실에서 잠깐": {"en": "A moment in the rehearsal room", "ja": "練習室でちょっと", "hi": "रिहर्सल रूम में थोड़ी देर", "es": "Un momento en la sala de ensayo"},
    "오락실 한 바퀴": {"en": "A round at the arcade", "ja": "ゲームセンターをひと回り", "hi": "आर्केड में एक चक्कर", "es": "Una vuelta por los recreativos"},
    "워터파크에서": {"en": "At the water park", "ja": "ウォーターパークで", "hi": "वॉटर पार्क में", "es": "En el parque acuático"},
    "공원에서 소풍": {"en": "A picnic in the park", "ja": "公園でピクニック", "hi": "पार्क में पिकनिक", "es": "Pícnic en el parque"},
    "밤거리": {"en": "Night streets", "ja": "夜の街", "hi": "रात की सड़कें", "es": "Calles de noche"},
    "쇼윈도 앞에서": {"en": "By the shop window", "ja": "ショーウィンドーの前で", "hi": "दुकान की खिड़की के सामने", "es": "Frente al escaparate"},
    "밤에 걷기": {"en": "A night walk", "ja": "夜のお散歩", "hi": "रात की सैर", "es": "Paseo nocturno"},
    "오랜만에 차려입고": {"en": "Dressed up for once", "ja": "久しぶりにおしゃれして", "hi": "काफ़ी दिनों बाद सजकर", "es": "Arreglada después de tiempo"},
    "동네 산책": {"en": "Neighborhood walk", "ja": "近所をお散歩", "hi": "मुहल्ले में टहलना", "es": "Paseo por el barrio"},
    "햇살 좋은 오후": {"en": "A sunny afternoon", "ja": "日差しが気持ちいい午後", "hi": "धूप भरी दोपहर", "es": "Una tarde soleada"},
    "서점 구경": {"en": "Browsing the bookstore", "ja": "本屋をぶらぶら", "hi": "किताबों की दुकान में", "es": "Mirando libros"},
    "카페 바에서": {"en": "At the café counter", "ja": "カフェのカウンターで", "hi": "कैफ़े के काउंटर पर", "es": "En la barra del café"},
    "창밖이 너무 초록이라 한참 앉아 있었다": {"en": "It was so green outside that I sat here for a while.", "ja": "窓の外が緑でいっぱいで、しばらく座っていた。", "hi": "खिड़की के बाहर इतनी हरियाली थी कि देर तक बैठी रही।", "es": "Había tanto verde fuera que me quedé sentada un buen rato."},
    "해 질 때 바다. 바람이 생각보다 차가웠다": {"en": "The sea at sunset. The breeze was colder than I expected.", "ja": "日暮れの海。風が思ったより冷たかった。", "hi": "सूरज ढलते हुए समुद्र। हवा उम्मीद से ज़्यादा ठंडी थी।", "es": "El mar al atardecer. Hacía más frío del que esperaba."},
    "아쿠아리움. 여기 앞에서만 십 분은 서 있었다": {"en": "At the aquarium. I stood here for at least ten minutes.", "ja": "水族館。ここだけで10分は立ち止まっていた。", "hi": "एक्वेरियम में। यहीं कम से कम दस मिनट खड़ी रही।", "es": "En el acuario. Me quedé aquí al menos diez minutos."},
    "나가기 전에 한 장. 오늘 이 조합 마음에 든다": {"en": "One photo before heading out. I like this outfit today.", "ja": "出かける前に一枚。今日の組み合わせ、気に入ってる。", "hi": "निकलने से पहले एक फ़ोटो। आज का यह लुक अच्छा लग रहा है।", "es": "Una foto antes de salir. Me gusta cómo quedó este conjunto."},
    "머리 대충 묶고 나온 날. 이게 제일 편하다": {"en": "I just tied my hair up and came out. This is the most comfortable.", "ja": "髪をさっと結んで出てきた日。これが一番楽。", "hi": "बाल जल्दी से बाँधकर निकल आई। ऐसे ही सबसे आराम है।", "es": "Salí con el pelo recogido sin pensarlo. Así estoy más cómoda."},
    "그 카페 또 왔다. 오늘도 창가 자리": {"en": "Back at that café. Window seat again today.", "ja": "またあのカフェへ。今日も窓際の席。", "hi": "फिर उसी कैफ़े में। आज भी खिड़की वाली सीट।", "es": "Volví a ese café. Otra vez junto a la ventana."},
    "가는 길에. 머리가 자꾸 흘러내린다": {"en": "On my way. My hair keeps falling loose.", "ja": "向かう途中。髪が何度もほどける。", "hi": "रास्ते में हूँ। बाल बार-बार खुल रहे हैं।", "es": "De camino. Se me sigue soltando el pelo."},
    "서점에서. 한 권만 보려다 결국 오래 앉아 있었다": {"en": "At the bookstore. I meant to look at one book and stayed for ages.", "ja": "本屋で。一冊だけ見るつもりが、結局長居した。", "hi": "किताबों की दुकान में। एक ही किताब देखनी थी, पर देर तक बैठी रही।", "es": "En la librería. Iba a mirar un libro y acabé quedándome un buen rato."},
    "해변 산책로. 노을 색이 진짜 예뻤다": {"en": "A walk along the beach. The sunset colors were beautiful.", "ja": "海辺の散歩道。夕焼けの色が本当にきれいだった。", "hi": "समुद्र किनारे टहलते हुए। सूर्यास्त के रंग बहुत सुंदर थे।", "es": "Paseo junto a la playa. Los colores del atardecer eran preciosos."},
    "필라테스 끝나고 잠깐. 오늘은 진짜 힘들었다": {"en": "A quick break after Pilates. Today was really tough.", "ja": "ピラティスのあとに少し。今日は本当にきつかった。", "hi": "पिलाटीस के बाद थोड़ी देर। आज सच में बहुत मेहनत लगी।", "es": "Un descanso tras pilates. Hoy fue realmente duro."},
    "후드 뒤집어쓰고 뒹구는 중": {"en": "Lounging around in my hoodie", "ja": "フードをかぶってごろごろ", "hi": "हुडी पहनकर आराम कर रही हूँ", "es": "Holgazaneando con la capucha puesta"},
    "전시 보러 왔다. 조용한 데 오면 마음이 가라앉는다": {"en": "Came to see an exhibition. Quiet places calm me down.", "ja": "展示を見に来た。静かな場所に来ると落ち着く。", "hi": "प्रदर्शनी देखने आई हूँ। शांत जगहों पर मन सुकून पाता है।", "es": "Vine a ver una exposición. Los lugares tranquilos me calman."},
    "거울 앞에서 한참. 이 색 오랜만에 꺼냈다": {"en": "Spent a while in front of the mirror. Haven't worn this color in ages.", "ja": "鏡の前でしばらく。この色を着るのは久しぶり。", "hi": "काफ़ी देर आईने के सामने रही। यह रंग बहुत दिनों बाद पहना।", "es": "Un buen rato frente al espejo. Hacía mucho que no sacaba este color."},
    "출근룩 고르다 늦었다. 흰 티, 검정 티, 셔츠, 크롭... 뭐가 제일 나아? 골라주면 내일 그거 입고 나갈게": {"en": "I ran late choosing work clothes. White tee, black tee, shirt, crop top... Which one looks best? Pick one and I'll wear it tomorrow.", "ja": "仕事着を選んでいたら遅くなっちゃった。白T、黒T、シャツ、クロップ丈…どれがいい？選んでくれたら明日着ていくね。", "hi": "काम पर पहनने के कपड़े चुनते-चुनते देर हो गई। सफ़ेद टी, काली टी, शर्ट, क्रॉप टॉप... कौन सा बेहतर है? तुम चुनोगे तो कल वही पहनूँगी।", "es": "Se me hizo tarde eligiendo ropa para ir al trabajo. Camiseta blanca, negra, camisa, top corto... ¿Cuál queda mejor? Elige y mañana me pongo esa."},
    "햇살 좋은 자리 맡았다. 아이스라떼 한 잔": {"en": "Found a sunny seat. One iced latte, please.", "ja": "日当たりのいい席を確保。アイスラテを一杯。", "hi": "धूप वाली सीट मिल गई। एक आइस्ड लाटे।", "es": "Conseguí un sitio al sol. Un café con leche frío."},
    "노을 지는 강변에서 🌇 오늘 산책은 성공적": {"en": "By the river at sunset 🌇 Today's walk was a success.", "ja": "夕暮れの川辺で 🌇 今日のお散歩は大成功。", "hi": "सूर्यास्त के समय नदी किनारे 🌇 आज की सैर सफल रही।", "es": "Junto al río al atardecer 🌇 El paseo de hoy fue un éxito."},
    "볼 잡지 마아 😤 산책하다 습격당함": {"en": "Stop pinching my cheeks 😤 Ambushed on our walk.", "ja": "ほっぺつままないで 😤 散歩中に襲われた。", "hi": "मेरे गाल मत खींचो 😤 टहलते हुए अचानक हमला हुआ।", "es": "No me aprietes las mejillas 😤 Me sorprendieron paseando."},
    "계획에 없던 산책": {"en": "An unplanned walk", "ja": "予定外のお散歩", "hi": "बिना योजना की सैर", "es": "Un paseo improvisado"},
}


def localized_caption(caption: str | None, locale: str) -> str | None:
    if caption is None or locale == DEFAULT_CONTENT_LOCALE:
        return caption
    return _CAPTIONS.get(caption, {}).get(locale)
