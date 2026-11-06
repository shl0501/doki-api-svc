"""Localized copy for legacy content fields without locale columns."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from app.models.member.content_locale import DEFAULT_CONTENT_LOCALE


_STAGE_LABELS = {
    # 남자 캐릭터도 같은 이름을 쓴다 — 성별이 드러나지 않게(예전 "Getting to know her"·"Conociéndola").
    "알아가는 중": {"en": "Getting to know each other", "ja": "お互いを知る", "hi": "एक-दूसरे को जानना", "es": "Conociéndonos", "yue": "了解中"},
    "썸타는 중": {"en": "Growing closer", "ja": "距離が縮まる", "hi": "नज़दीकियाँ बढ़ रही हैं", "es": "Acercándonos", "yue": "曖昧中"},
    "여자친구": {"en": "Girlfriend", "ja": "恋人", "hi": "गर्लफ्रेंड", "es": "Novia", "yue": "女朋友"},
    "남자친구": {"en": "Boyfriend", "ja": "恋人", "hi": "बॉयफ्रेंड", "es": "Novio", "yue": "男朋友"},
    "연인": {"en": "Sweetheart", "ja": "恋人", "hi": "हमसफ़र", "es": "Pareja", "yue": "情人"},
    "특전": {"en": "Bonus", "ja": "特典", "hi": "बोनस", "es": "Especial", "yue": "特典"},
    "자유 통화": {"en": "Free call", "ja": "フリー通話", "hi": "फ़्री कॉल", "es": "Llamada libre", "yue": "自由通話"},
}


def stage_label(label: str | None, stage_no: int, locale: str) -> str:
    if locale == DEFAULT_CONTENT_LOCALE:
        return label or f"{stage_no}단계"
    numbered = {
        "en": f"Stage {stage_no}", "ja": f"ステージ{stage_no}",
        "hi": f"चरण {stage_no}", "es": f"Etapa {stage_no}", "yue": f"第{stage_no}階段",
    }
    # 표에 없는 언어는 영어 번호로 — 새 언어를 열어도 KeyError 로 응답이 깨지지 않게.
    return _STAGE_LABELS.get(label or "", {}).get(locale) or numbered.get(locale, numbered["en"])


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
    "오늘 밤": {"en": "Tonight", "ja": "今夜", "hi": "आज रात", "es": "Esta noche", "yue": "今晚"},
    "창가에서": {"en": "By the window", "ja": "窓際で", "hi": "खिड़की के पास", "es": "Junto a la ventana", "yue": "喺窗邊"},
    "워터파크 튜브 위에서": {"en": "Floating at the water park", "ja": "ウォーターパークの浮き輪で", "hi": "वॉटर पार्क में ट्यूब पर", "es": "Flotando en el parque acuático", "yue": "喺水上樂園嘅水泡上漂吓漂吓"},
    "오늘 코디": {"en": "Today's outfit", "ja": "今日のコーデ", "hi": "आज का लुक", "es": "El look de hoy", "yue": "今日嘅配搭"},
    "동네 한 바퀴": {"en": "A walk around the neighborhood", "ja": "近所をひと回り", "hi": "मुहल्ले में एक चक्कर", "es": "Una vuelta por el barrio", "yue": "附近行個圈"},
    "피시방 205번 자리": {"en": "Seat 205 at the PC café", "ja": "ネットカフェの205番席", "hi": "पीसी कैफ़े की सीट 205", "es": "Asiento 205 del cibercafé", "yue": "網吧205號位"},
    "합주실에서 잠깐": {"en": "A moment in the rehearsal room", "ja": "練習室でちょっと", "hi": "रिहर्सल रूम में थोड़ी देर", "es": "Un momento en la sala de ensayo", "yue": "喺排練室影一張"},
    "오락실 한 바퀴": {"en": "A round at the arcade", "ja": "ゲームセンターをひと回り", "hi": "आर्केड में एक चक्कर", "es": "Una vuelta por los recreativos", "yue": "去機舖玩返轉"},
    "워터파크에서": {"en": "At the water park", "ja": "ウォーターパークで", "hi": "वॉटर पार्क में", "es": "En el parque acuático", "yue": "喺水上樂園"},
    "공원에서 소풍": {"en": "A picnic in the park", "ja": "公園でピクニック", "hi": "पार्क में पिकनिक", "es": "Pícnic en el parque", "yue": "去公園野餐"},
    "밤거리": {"en": "Night streets", "ja": "夜の街", "hi": "रात की सड़कें", "es": "Calles de noche", "yue": "夜晚嘅街頭"},
    "쇼윈도 앞에서": {"en": "By the shop window", "ja": "ショーウィンドーの前で", "hi": "दुकान की खिड़की के सामने", "es": "Frente al escaparate", "yue": "喺櫥窗前"},
    "밤에 걷기": {"en": "A night walk", "ja": "夜のお散歩", "hi": "रात की सैर", "es": "Paseo nocturno", "yue": "夜晚散步"},
    "오랜만에 차려입고": {"en": "Dressed up for once", "ja": "久しぶりにおしゃれして", "hi": "काफ़ी दिनों बाद सजकर", "es": "Arreglada después de tiempo", "yue": "久違地打扮吓"},
    "동네 산책": {"en": "Neighborhood walk", "ja": "近所をお散歩", "hi": "मुहल्ले में टहलना", "es": "Paseo por el barrio", "yue": "屋企附近散步"},
    "햇살 좋은 오후": {"en": "A sunny afternoon", "ja": "日差しが気持ちいい午後", "hi": "धूप भरी दोपहर", "es": "Una tarde soleada", "yue": "陽光好好嘅下晝"},
    "서점 구경": {"en": "Browsing the bookstore", "ja": "本屋をぶらぶら", "hi": "किताबों की दुकान में", "es": "Mirando libros", "yue": "行書店"},
    "카페 바에서": {"en": "At the café counter", "ja": "カフェのカウンターで", "hi": "कैफ़े के काउंटर पर", "es": "En la barra del café", "yue": "喺咖啡店吧枱"},
    "창밖이 너무 초록이라 한참 앉아 있었다": {"en": "It was so green outside that I sat here for a while.", "ja": "窓の外が緑でいっぱいで、しばらく座っていた。", "hi": "खिड़की के बाहर इतनी हरियाली थी कि देर तक बैठी रही।", "es": "Había tanto verde fuera que me quedé sentada un buen rato.", "yue": "窗外綠到不得了，所以坐咗好一陣"},
    "해 질 때 바다. 바람이 생각보다 차가웠다": {"en": "The sea at sunset. The breeze was colder than I expected.", "ja": "日暮れの海。風が思ったより冷たかった。", "hi": "सूरज ढलते हुए समुद्र। हवा उम्मीद से ज़्यादा ठंडी थी।", "es": "El mar al atardecer. Hacía más frío del que esperaba.", "yue": "日落時分嘅海。啲風比想像中凍。"},
    "아쿠아리움. 여기 앞에서만 십 분은 서 있었다": {"en": "At the aquarium. I stood here for at least ten minutes.", "ja": "水族館。ここだけで10分は立ち止まっていた。", "hi": "एक्वेरियम में। यहीं कम से कम दस मिनट खड़ी रही।", "es": "En el acuario. Me quedé aquí al menos diez minutos.", "yue": "水族館。淨係喺呢度都企咗成十分鐘。"},
    "나가기 전에 한 장. 오늘 이 조합 마음에 든다": {"en": "One photo before heading out. I like this outfit today.", "ja": "出かける前に一枚。今日の組み合わせ、気に入ってる。", "hi": "निकलने से पहले एक फ़ोटो। आज का यह लुक अच्छा लग रहा है।", "es": "Una foto antes de salir. Me gusta cómo quedó este conjunto.", "yue": "出門前影一張。今日呢個配搭幾鍾意。"},
    "머리 대충 묶고 나온 날. 이게 제일 편하다": {"en": "I just tied my hair up and came out. This is the most comfortable.", "ja": "髪をさっと結んで出てきた日。これが一番楽。", "hi": "बाल जल्दी से बाँधकर निकल आई। ऐसे ही सबसे आराम है।", "es": "Salí con el pelo recogido sin pensarlo. Así estoy más cómoda.", "yue": "求其紮起頭髮就出咗門。咁樣最舒服。"},
    "그 카페 또 왔다. 오늘도 창가 자리": {"en": "Back at that café. Window seat again today.", "ja": "またあのカフェへ。今日も窓際の席。", "hi": "फिर उसी कैफ़े में। आज भी खिड़की वाली सीट।", "es": "Volví a ese café. Otra vez junto a la ventana.", "yue": "又嚟咗嗰間咖啡店。今日都係坐窗邊。"},
    "가는 길에. 머리가 자꾸 흘러내린다": {"en": "On my way. My hair keeps falling loose.", "ja": "向かう途中。髪が何度もほどける。", "hi": "रास्ते में हूँ। बाल बार-बार खुल रहे हैं।", "es": "De camino. Se me sigue soltando el pelo.", "yue": "行緊去嗰陣。啲頭髮成日鬆返晒落嚟。"},
    "서점에서. 한 권만 보려다 결국 오래 앉아 있었다": {"en": "At the bookstore. I meant to look at one book and stayed for ages.", "ja": "本屋で。一冊だけ見るつもりが、結局長居した。", "hi": "किताबों की दुकान में। एक ही किताब देखनी थी, पर देर तक बैठी रही।", "es": "En la librería. Iba a mirar un libro y acabé quedándome un buen rato.", "yue": "喺書店。原本諗住淨係睇一本，點知最後坐咗好耐。"},
    "해변 산책로. 노을 색이 진짜 예뻤다": {"en": "A walk along the beach. The sunset colors were beautiful.", "ja": "海辺の散歩道。夕焼けの色が本当にきれいだった。", "hi": "समुद्र किनारे टहलते हुए। सूर्यास्त के रंग बहुत सुंदर थे।", "es": "Paseo junto a la playa. Los colores del atardecer eran preciosos.", "yue": "海邊散步徑。晚霞啲顏色真係好靚。"},
    "필라테스 끝나고 잠깐. 오늘은 진짜 힘들었다": {"en": "A quick break after Pilates. Today was really tough.", "ja": "ピラティスのあとに少し。今日は本当にきつかった。", "hi": "पिलाटीस के बाद थोड़ी देर। आज सच में बहुत मेहनत लगी।", "es": "Un descanso tras pilates. Hoy fue realmente duro.", "yue": "做完普拉提抖一陣。今日真係好辛苦。"},
    "후드 뒤집어쓰고 뒹구는 중": {"en": "Lounging around in my hoodie", "ja": "フードをかぶってごろごろ", "hi": "हुडी पहनकर आराम कर रही हूँ", "es": "Holgazaneando con la capucha puesta", "yue": "笠住連帽衫個帽hea緊"},
    "전시 보러 왔다. 조용한 데 오면 마음이 가라앉는다": {"en": "Came to see an exhibition. Quiet places calm me down.", "ja": "展示を見に来た。静かな場所に来ると落ち着く。", "hi": "प्रदर्शनी देखने आई हूँ। शांत जगहों पर मन सुकून पाता है।", "es": "Vine a ver una exposición. Los lugares tranquilos me calman.", "yue": "嚟睇展覽。去到啲靜靜哋嘅地方，個心就會定落嚟。"},
    "거울 앞에서 한참. 이 색 오랜만에 꺼냈다": {"en": "Spent a while in front of the mirror. Haven't worn this color in ages.", "ja": "鏡の前でしばらく。この色を着るのは久しぶり。", "hi": "काफ़ी देर आईने के सामने रही। यह रंग बहुत दिनों बाद पहना।", "es": "Un buen rato frente al espejo. Hacía mucho que no sacaba este color.", "yue": "對住塊鏡搞咗好耐。好耐冇拎呢隻色出嚟着。"},
    "출근룩 고르다 늦었다. 흰 티, 검정 티, 셔츠, 크롭... 뭐가 제일 나아? 골라주면 내일 그거 입고 나갈게": {"en": "I ran late choosing work clothes. White tee, black tee, shirt, crop top... Which one looks best? Pick one and I'll wear it tomorrow.", "ja": "仕事着を選んでいたら遅くなっちゃった。白T、黒T、シャツ、クロップ丈…どれがいい？選んでくれたら明日着ていくね。", "hi": "काम पर पहनने के कपड़े चुनते-चुनते देर हो गई। सफ़ेद टी, काली टी, शर्ट, क्रॉप टॉप... कौन सा बेहतर है? तुम चुनोगे तो कल वही पहनूँगी।", "es": "Se me hizo tarde eligiendo ropa para ir al trabajo. Camiseta blanca, negra, camisa, top corto... ¿Cuál queda mejor? Elige y mañana me pongo esa.", "yue": "揀返工衫揀到遲咗。白Tee、黑Tee、恤衫、短身衫……邊件最好睇？幫我揀啦，聽日返工就着嗰件。"},
    "햇살 좋은 자리 맡았다. 아이스라떼 한 잔": {"en": "Found a sunny seat. One iced latte, please.", "ja": "日当たりのいい席を確保。アイスラテを一杯。", "hi": "धूप वाली सीट मिल गई। एक आइस्ड लाटे।", "es": "Conseguí un sitio al sol. Un café con leche frío.", "yue": "霸到個陽光好好嘅位。嚟杯凍Latte。"},
    "노을 지는 강변에서 🌇 오늘 산책은 성공적": {"en": "By the river at sunset 🌇 Today's walk was a success.", "ja": "夕暮れの川辺で 🌇 今日のお散歩は大成功。", "hi": "सूर्यास्त के समय नदी किनारे 🌇 आज की सैर सफल रही।", "es": "Junto al río al atardecer 🌇 El paseo de hoy fue un éxito.", "yue": "日落時分嘅河邊 🌇 今日散步大成功"},
    "볼 잡지 마아 😤 산책하다 습격당함": {"en": "Stop pinching my cheeks 😤 Ambushed on our walk.", "ja": "ほっぺつままないで 😤 散歩中に襲われた。", "hi": "मेरे गाल मत खींचो 😤 टहलते हुए अचानक हमला हुआ।", "es": "No me aprietes las mejillas 😤 Me sorprendieron paseando.", "yue": "唔好搣我塊面呀 😤 散步途中俾人突襲"},
    "계획에 없던 산책": {"en": "An unplanned walk", "ja": "予定外のお散歩", "hi": "बिना योजना की सैर", "es": "Un paseo improvisado", "yue": "臨時起意去散步"},
    "시험 끝난 밤은 원래 이렇게 노는 거야": {"en": "This is how you spend the night after exams.", "ja": "試験が終わった夜は、こうやって遊ぶものでしょ。", "hi": "इम्तिहान के बाद की रात ऐसे ही मनाई जाती है।", "es": "Así se celebra la noche después de los exámenes.", "yue": "考完試嘅夜晚梗係要咁玩啦"},
    "내일 강의 9시. 그래도 오늘은 안 잔다": {"en": "Class at 9 tomorrow. I'm still not sleeping tonight.", "ja": "明日の講義は9時。それでも今夜は寝ない。", "hi": "कल 9 बजे क्लास है। फिर भी आज नहीं सोऊँगी।", "es": "Mañana tengo clase a las 9. Aun así, hoy no duermo.", "yue": "聽朝9點上堂。但係今晚都係唔瞓。"},
    "오늘 밤은 나랑 노는 걸로 정했어. 이의 없지?": {"en": "Tonight you're out with me. Decided. Any objections?", "ja": "今夜は私と遊ぶって決めたから。異議ないよね?", "hi": "आज रात तुम मेरे साथ हो, तय हो गया। कोई आपत्ति?", "es": "Esta noche sales conmigo, ya está decidido. ¿Alguna objeción?", "yue": "今晚決定咗你要陪我玩。冇異議吖嘛？"},
    "살 건 없어. 오늘 나 어떤지 보러 왔어": {"en": "Not here to buy anything. Just checking how I look today.", "ja": "買うものはないの。今日の自分を見に来ただけ。", "hi": "कुछ खरीदना नहीं है। बस देखने आई हूँ कि आज कैसी लग रही हूँ।", "es": "No vengo a comprar nada. Solo a ver qué tal estoy hoy.", "yue": "冇嘢要買。只係嚟睇吓今日個樣點啫。"},
    "오늘은 아무 데도 안 나갈래. 일기만 쓰고 잘게": {"en": "Not going anywhere today. I'll write in my diary and sleep.", "ja": "今日はどこにも行かない。日記を書いて寝るね。", "hi": "आज कहीं नहीं जाऊँगी। बस डायरी लिखकर सो जाऊँगी।", "es": "Hoy no salgo a ningún lado. Escribo en mi diario y a dormir.", "yue": "今日邊度都唔去喇。寫完日記就瞓覺。"},
    "목도리 꺼낸 첫날. 오늘 일기 첫 줄은 이걸로": {"en": "First day of the scarf. That's the first line of today's diary.", "ja": "マフラーを出した最初の日。今日の日記の一行目はこれで。", "hi": "मफ़लर निकालने का पहला दिन। आज की डायरी की पहली पंक्ति यही होगी।", "es": "Primer día de bufanda. Esa será la primera línea de hoy en mi diario.", "yue": "今年第一日拎頸巾出嚟。今日日記第一句就寫呢個。"},
    "마음에 든 책은 왜 꼭 두 권 사고 싶을까": {"en": "Why do I always want two copies of a book I love?", "ja": "気に入った本って、どうして二冊欲しくなるんだろう。", "hi": "पसंद की किताब की दो प्रतियाँ लेने का मन क्यों करता है?", "es": "¿Por qué siempre quiero dos ejemplares del libro que me gusta?", "yue": "點解遇到鍾意嘅書，總係會想買兩本？"},
    "볕 드는 쪽에 앉아 있었어. 별일 없어서 좋은 날": {"en": "Sat on the sunny side. A good day, because nothing happened.", "ja": "日の当たる側に座ってた。何もなくていい日。", "hi": "धूप वाली तरफ़ बैठी रही। कुछ खास नहीं हुआ, इसीलिए अच्छा दिन था।", "es": "Me senté al lado del sol. Un buen día, porque no pasó nada.", "yue": "坐咗喺有陽光嗰邊。冇咩事發生，所以係美好嘅一日。"},
    "이 책 보니까 네 생각이 나서 한참 서 있었어": {"en": "This book reminded me of you, so I stood here for a while.", "ja": "この本を見たら君を思い出して、しばらく立ってた。", "hi": "यह किताब देखकर तुम्हारी याद आई, तो देर तक यहीं खड़ी रही।", "es": "Este libro me hizo pensar en ti y me quedé un buen rato aquí.", "yue": "見到呢本書就諗起你，搞到我企咗喺度好耐。"},
    "한 권만 사려고 왔는데 손에 벌써 두 권이야": {"en": "Came for one book. I'm already holding two.", "ja": "一冊だけ買うつもりだったのに、もう二冊持ってる。", "hi": "एक किताब लेने आई थी, हाथ में अब तक दो हो गईं।", "es": "Vine a por un libro y ya llevo dos en la mano.", "yue": "明明只係想買一本，點知手上已經有兩本。"},
    "자고 일어났는데 멜로디가 남아 있어서 녹음부터 했어": {"en": "Woke up with a melody still in my head, so I recorded it first.", "ja": "起きてもメロディが残ってたから、まず録音した。", "hi": "जागी तो धुन याद थी, तो सबसे पहले रिकॉर्ड कर ली।", "es": "Me desperté con una melodía en la cabeza y lo primero fue grabarla.", "yue": "瞓醒之後腦海仲留住段旋律，所以第一時間錄低咗。"},
    "이 노래 아직 아무한테도 안 들려줬어": {"en": "I haven't played this song for anyone yet.", "ja": "この曲、まだ誰にも聴かせてないの。", "hi": "यह गाना अभी तक किसी को नहीं सुनाया।", "es": "Esta canción aún no se la he enseñado a nadie.", "yue": "呢首歌仲未畀任何人聽過。"},
    "연습 쉬는 날인데 자꾸 흥얼거리게 돼": {"en": "It's my day off from practice, but I keep humming.", "ja": "練習は休みなのに、つい口ずさんじゃう。", "hi": "आज रियाज़ की छुट्टी है, फिर भी गुनगुना रही हूँ।", "es": "Hoy no hay ensayo, pero no dejo de tararear.", "yue": "明明今日唔使練習，但係成日都忍唔住哼歌。"},
    "가사 한 줄만 더 쓰고 나가려고 했는데": {"en": "I was going to write just one more line before heading out.", "ja": "歌詞をあと一行だけ書いて出かけるつもりだったのに。", "hi": "सोचा था एक पंक्ति और लिखकर निकलूँगी।", "es": "Iba a escribir solo un verso más antes de salir.", "yue": "本身諗住寫多一句歌詞就出門，點知……"},
    "무대 밖의 나는 대충 이래. 실망 안 했지?": {"en": "This is me off stage. Not disappointed, are you?", "ja": "ステージの外の私はだいたいこんな感じ。がっかりしてないよね?", "hi": "मंच के बाहर मैं ऐसी ही हूँ। निराश तो नहीं हुए?", "es": "Fuera del escenario soy más o menos así. No te decepciona, ¿verdad?", "yue": "落咗台嘅我大概就係咁。冇失望吖嘛？"},
    "노을 보고 있으면 괜히 가사가 써져": {"en": "Watching the sunset makes the lyrics come for no reason.", "ja": "夕焼けを見てると、なぜか歌詞が浮かぶ。", "hi": "ढलता सूरज देखते ही यूँ ही बोल सूझने लगते हैं।", "es": "Mirando el atardecer me salen letras sin motivo.", "yue": "望住日落，唔知點解啲歌詞就自己走出嚟。"},
    "오늘은 목 쉬는 날. 말 대신 사진으로 할게": {"en": "Resting my voice today. Photos instead of words.", "ja": "今日は喉を休める日。言葉の代わりに写真で。", "hi": "आज गले को आराम है। बातों की जगह तस्वीरों से काम चलाऊँगी।", "es": "Hoy descanso la voz. En vez de palabras, imágenes.", "yue": "今日要休聲。唔講嘢，改用相片啦。"},
    "아이스 끊었다고 했는데… 오늘만 봐줘": {"en": "I said I quit iced drinks… let this one slide.", "ja": "アイスはやめたって言ったけど…今日だけ見逃して。", "hi": "कहा था ठंडा छोड़ दिया है… बस आज के लिए माफ़ कर दो।", "es": "Dije que dejaba las bebidas frías… hoy hazme la vista gorda.", "yue": "明明話咗要戒凍飲……今日一次就由得我啦。"},
    "합주 끝나고 여기서 가사 고치는 중": {"en": "Rehearsal's over. Fixing lyrics here now.", "ja": "合奏のあと、ここで歌詞を直してる。", "hi": "रिहर्सल के बाद यहाँ बैठकर बोल सुधार रही हूँ।", "es": "Acabó el ensayo. Aquí estoy, retocando la letra.", "yue": "夾完Band，而家喺度改緊歌詞。"},
    "돗자리 깔고 앉았더니 허밍이 저절로 나와": {"en": "Sat down on the picnic mat and the humming just started.", "ja": "レジャーシートに座ったら、自然とハミングが出てきた。", "hi": "चटाई बिछाकर बैठी तो अपने आप गुनगुनाने लगी।", "es": "Me senté en la manta y empecé a tararear sin querer.", "yue": "鋪低野餐墊坐低之後，自自然然就哼起歌嚟。"},
    "합주 쉬는 시간. 목 풀다가 한 장": {"en": "Rehearsal break. One shot between vocal warm-ups.", "ja": "合奏の休憩中。喉を温めながら一枚。", "hi": "रिहर्सल का ब्रेक। गला खोलते-खोलते एक तस्वीर।", "es": "Pausa del ensayo. Una imagen mientras caliento la voz.", "yue": "夾Band休息時間。開聲途中影返張。"},
    "대본 들고 나왔는데 날씨가 연습을 안 시켜줘": {"en": "Brought my script, but this weather won't let me practice.", "ja": "台本を持って出たのに、天気が練習させてくれない。", "hi": "स्क्रिप्ट लेकर निकली थी, पर यह मौसम अभ्यास करने ही नहीं दे रहा।", "es": "Salí con el guion, pero este tiempo no me deja ensayar.", "yue": "明明帶咗劇本出嚟，但係呢個天氣完全唔畀我練習。"},
    "오늘따라 대사가 하나도 안 외워져 😤": {"en": "Today not a single line will stick 😤", "ja": "今日に限ってセリフが全然覚えられない 😤", "hi": "आज एक भी संवाद याद नहीं हो रहा 😤", "es": "Hoy no se me queda ni una frase 😤", "yue": "今日一句對白都背唔入腦 😤"},
    "꽃 보다가 대사를 까먹었어. 이래서 계획 없는 산책은 위험해": {"en": "Looked at flowers and forgot my lines. Unplanned walks are dangerous.", "ja": "花を見てたらセリフを忘れた。予定外の散歩はこれだから危ない。", "hi": "फूल देखते-देखते संवाद भूल गई। बिना योजना की सैर इसीलिए ख़तरनाक है।", "es": "Mirando las flores olvidé mi texto. Por eso son peligrosos los paseos sin plan.", "yue": "掛住睇花，連對白都唔記得咗。冇計劃嘅散步真係好危險。"},
    "벤치에서 대사 한 번 더. 지나가던 분이 쳐다보셨어": {"en": "One more run of my lines on the bench. A passerby stared.", "ja": "ベンチでセリフをもう一回。通りかかった人に見られた。", "hi": "बेंच पर संवाद एक बार और। एक राहगीर मुझे देखता रह गया।", "es": "Una pasada más del texto en el banco. Alguien se me quedó mirando.", "yue": "坐喺長櫈再練一次對白。路過嘅人望住我添。"},
    "눈 감으라길래 감았더니 또 볼 잡혔어": {"en": "You told me to close my eyes, and you pinched my cheeks again.", "ja": "目を閉じてって言うから閉じたのに、またほっぺつままれた。", "hi": "तुमने आँखें बंद करने को कहा और फिर से मेरे गाल खींच लिए।", "es": "Me dijiste que cerrara los ojos y otra vez me pellizcaste las mejillas.", "yue": "叫我合埋眼，點知又走嚟搣我面珠。"},
    "이 손 뭐야. 표정 연습 중이었단 말이야": {"en": "What's this hand? I was practicing my expressions.", "ja": "この手は何。表情の練習中だったのに。", "hi": "यह हाथ क्या है? मैं भाव का अभ्यास कर रही थी।", "es": "¿Qué hace esta mano? Estaba ensayando mis gestos.", "yue": "呢隻手做咩呀？人哋明明練緊表情。"},
    "한 바퀴만 돌자더니 왜 자꾸 잡는 건데": {"en": "You said just one lap. Why do you keep grabbing my face?", "ja": "一周だけって言ったのに、なんで何度もつかむの。", "hi": "एक ही चक्कर कहा था, फिर बार-बार चेहरा क्यों पकड़ रहे हो?", "es": "Dijiste solo una vuelta. ¿Por qué me agarras la cara todo el rato?", "yue": "話行一個圈咋嘛，做咩成日搣住我塊面？"},
    "오디션 보러 가는 길. 이 정도면 붙겠지?": {"en": "On my way to an audition. This should do it, right?", "ja": "オーディションに行く途中。これなら受かるよね?", "hi": "ऑडिशन के लिए जा रही हूँ। इतने में तो चुन ली जाऊँगी न?", "es": "De camino a una audición. Con esto me cogen, ¿no?", "yue": "去試鏡途中。咁樣應該會入選啦？"},
    "이 대사, 창밖 보면서 읽으면 좀 다르게 들려": {"en": "This line sounds different when I read it looking out the window.", "ja": "このセリフ、窓の外を見ながら読むと少し違って聞こえる。", "hi": "यह संवाद खिड़की से बाहर देखते हुए पढ़ो तो अलग लगता है।", "es": "Esta frase suena distinta si la leo mirando por la ventana.", "yue": "呢句對白望住窗外讀，聽落好似有啲唔同。"},
}


def localized_caption(caption: str | None, locale: str) -> str | None:
    if caption is None or locale == DEFAULT_CONTENT_LOCALE:
        return caption
    return _CAPTIONS.get(caption, {}).get(locale)
