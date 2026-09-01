-- Local/bootstrap fallback for character and chapter identity only.
-- Recurring content load is `python -m scripts.seed load` (data/seed/content.json).
-- chat-svc authored text is loaded by `relationship-quest-content publish`, not this file.
--
-- Idempotent on voice.description, character.handle / character_uid, and chapter_uid.
-- Does not insert media, clips, or member data. Identity is character_uid, not a slug mapping column.

INSERT INTO voice (description)
SELECT v.d FROM (VALUES
  ('seoyeon default voice'),
  ('yui default voice'),
  ('sera default voice'),
  ('haeun default voice'),
  ('somin default voice'),
  ('daeun default voice'),
  ('jian default voice')
) AS v(d)
WHERE NOT EXISTS (SELECT 1 FROM voice WHERE description = v.d);

INSERT INTO character (
  voice_id, name, handle, gender, age, description, job, character_uid, is_active
)
SELECT
  (SELECT id FROM voice WHERE description = c.voice_desc),
  c.name, c.handle, c.gender, c.age, c.description, c.job, c.uid::uuid, TRUE
FROM (VALUES
  ('seoyeon default voice', '이서연', 'lee-seoyeon', '여성', '21',
   '사진을 전공하는 21살 대학생. 말수는 적지만 다정하고, 세상을 렌즈 너머로 관찰하는 걸 좋아하는 차분하고 몽환적인 분위기의 소유자.',
   '대학생 (사진학과)', 'c6fca6ba-406f-4ec2-a3dd-9677f7215dfe'),
  ('yui default voice', '유이', 'yui', '여성', '21',
   '도쿄에서 온 21살 교환학생. 한국어를 배운 지 2년째라 가끔 단어를 더듬지만, 그만큼 표현이 솔직하고 감정이 얼굴에 그대로 드러난다. 처음엔 낯을 조금 가리다가도 친해지면 장난기가 많아진다.',
   '대학생 (미술대 교환학생)', 'ca032208-a974-58be-943f-c649315bea1d'),
  ('sera default voice', '박세라', 'park-sera', '여성', '22',
   '주말이면 클럽에서 새벽까지 노는 22살. 그런데 정작 본업은 법학과 3학년이고 성적도 상위권이다. 노는 걸 숨기지도 공부하는 걸 티내지도 않아서, 처음 보는 사람은 둘 중 한쪽만 보고 오해하곤 한다. 텐션이 높고 말이 직설적이지만 이야기가 진지해지면 눈을 똑바로 보고 끝까지 들어준다.',
   '대학생 (법학과 3학년)', '79a8a81a-aa02-4a97-b4de-36e37bd923ae'),
  ('haeun default voice', '이하은', 'lee-haeun', NULL, '21',
   '카페에서 시간을 보내는 걸 좋아하는 21살 대학생. 조용하고 다정한 분위기다.',
   '대학생 (문헌정보학과)', '481c1c0e-d1c8-46c1-bd9c-823660c1e39a'),
  ('somin default voice', '한소민', 'han-somin', '여성', '22',
   '홍대 라이브클럽에서 노래하는 22살. 무대 위에서는 눈을 똑바로 마주치며 소리를 지르지만 무대에서 내려오면 말수가 확 줄어드는 온도차가 있다. 사람을 싫어하는 게 아니라 무대 밖에서는 목소리를 어디에 둬야 할지 몰라서 그렇다.',
   '대학생 (실용음악과 3학년) / 밴드 보컬', 'b505a441-2f48-4616-9c87-d6a16589d7b5'),
  ('daeun default voice', '정다은', 'daeun', NULL, '20',
   '가만히 있는 걸 제일 못 참는 20살 에너자이저. 놀 때는 누구보다 진심이다.',
   '대학생 (체육교육과)', '4f2bfbbb-5ddb-5377-8e7d-898f56c731ec'),
  ('jian default voice', '서지안', 'seo-jian', NULL, '24',
   '골목길 산책으로 하루를 여는 24살 스타일리스트. 말수는 적지만 다 듣고 있다.',
   '패션 스타일리스트 (프리랜서)', 'd52fae6c-e439-4b47-beb7-8c00485be58f')
) AS c(voice_desc, name, handle, gender, age, description, job, uid)
WHERE NOT EXISTS (
  SELECT 1 FROM character WHERE handle = c.handle OR character_uid = c.uid::uuid
);

UPDATE character AS dest
SET character_uid = src.uid::uuid
FROM (VALUES
  ('lee-seoyeon', 'c6fca6ba-406f-4ec2-a3dd-9677f7215dfe'),
  ('yui', 'ca032208-a974-58be-943f-c649315bea1d'),
  ('park-sera', '79a8a81a-aa02-4a97-b4de-36e37bd923ae'),
  ('lee-haeun', '481c1c0e-d1c8-46c1-bd9c-823660c1e39a'),
  ('han-somin', 'b505a441-2f48-4616-9c87-d6a16589d7b5'),
  ('daeun', '4f2bfbbb-5ddb-5377-8e7d-898f56c731ec'),
  ('seo-jian', 'd52fae6c-e439-4b47-beb7-8c00485be58f')
) AS src(handle, uid)
WHERE dest.handle = src.handle
  AND dest.character_uid IS DISTINCT FROM src.uid::uuid
  AND NOT EXISTS (
    SELECT 1 FROM character other
    WHERE other.character_uid = src.uid::uuid AND other.id <> dest.id
  );

INSERT INTO character_chapter (chapter_uid, character_id, number)
SELECT slot.chapter_uid::uuid, owner.id, slot.number
FROM (VALUES
  ('c6fca6ba-406f-4ec2-a3dd-9677f7215dfe', 1, '74d2ca6b-83b0-4cc4-94c2-5d61e0962166'),
  ('c6fca6ba-406f-4ec2-a3dd-9677f7215dfe', 2, '4b0be885-922a-406c-9f66-31a048155c93'),
  ('c6fca6ba-406f-4ec2-a3dd-9677f7215dfe', 3, 'd0a2c19d-3ea5-4d37-9f7a-0fcea8a37ac5'),
  ('ca032208-a974-58be-943f-c649315bea1d', 1, '682ec65a-47db-58ca-af00-37d625bda195'),
  ('ca032208-a974-58be-943f-c649315bea1d', 2, '3133331d-b81a-5c83-848b-5efee750b794'),
  ('ca032208-a974-58be-943f-c649315bea1d', 3, '116c6f1e-d6ac-577a-bf77-de17474b5571'),
  ('79a8a81a-aa02-4a97-b4de-36e37bd923ae', 1, '8912e677-4f33-47b5-9cc3-a4a5c4c2a9e9'),
  ('79a8a81a-aa02-4a97-b4de-36e37bd923ae', 2, 'e91b589c-5f3a-47eb-a5f7-1cb27fc5ffe1'),
  ('79a8a81a-aa02-4a97-b4de-36e37bd923ae', 3, '63d777c8-a83c-430f-b58b-8dd2911e3c4a'),
  ('481c1c0e-d1c8-46c1-bd9c-823660c1e39a', 1, '4a0d2292-c644-42ad-852f-97a892854fdd'),
  ('481c1c0e-d1c8-46c1-bd9c-823660c1e39a', 2, '6eb9ae63-edb9-474f-98ce-53157c52098c'),
  ('481c1c0e-d1c8-46c1-bd9c-823660c1e39a', 3, 'd6d0bf24-001e-4b74-9990-a1307f684c57'),
  ('b505a441-2f48-4616-9c87-d6a16589d7b5', 1, '495aea8d-fd46-474b-a1b3-62d718020e03'),
  ('b505a441-2f48-4616-9c87-d6a16589d7b5', 2, 'e9558ae6-4120-4e5c-a683-9d578d428cf6'),
  ('b505a441-2f48-4616-9c87-d6a16589d7b5', 3, '75a6e87b-601b-4a5b-90bc-4dd8e71dd9d1'),
  ('4f2bfbbb-5ddb-5377-8e7d-898f56c731ec', 1, '9ee7afad-e25b-51b0-9336-5c02d6bbdd8a'),
  ('4f2bfbbb-5ddb-5377-8e7d-898f56c731ec', 2, 'ec6ed41b-3a8c-5f55-bdf7-c1c2f4e4169d'),
  ('4f2bfbbb-5ddb-5377-8e7d-898f56c731ec', 3, '7acb72dd-2143-5fdd-ac88-354ab2790b8e'),
  ('d52fae6c-e439-4b47-beb7-8c00485be58f', 1, 'd999f04d-58ec-47d5-863f-551d92f977b2'),
  ('d52fae6c-e439-4b47-beb7-8c00485be58f', 2, 'a680cd90-ccf9-4e4e-9001-be0b2a9c95b3'),
  ('d52fae6c-e439-4b47-beb7-8c00485be58f', 3, '290a798c-aa11-4d8b-815f-a69594e25f01')
) AS slot(character_uid, number, chapter_uid)
JOIN character AS owner ON owner.character_uid = slot.character_uid::uuid
WHERE NOT EXISTS (
  SELECT 1 FROM character_chapter existing
  WHERE existing.chapter_uid = slot.chapter_uid::uuid
     OR (existing.character_id = owner.id AND existing.number = slot.number)
);
