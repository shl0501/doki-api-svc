-- 멱등: handle 이 이미 있으면 건너뛴다. id 는 박지 않는다(시퀀스에 맡긴다).
-- voice 는 캐릭터당 한 행(placeholder). 실제 성우 배정은 voice-service 원장 몫이다.
INSERT INTO voice (description)
SELECT v.d FROM (VALUES
  ('han-seoyun default voice'),
  ('wang-dagyeong default voice'),
  ('moon-haewon default voice')
) AS v(d)
WHERE NOT EXISTS (SELECT 1 FROM voice WHERE description = v.d);

INSERT INTO character (voice_id, name, handle, gender, age, description, job, chat_character_id)
SELECT (SELECT id FROM voice WHERE description = c.voice_desc),
       c.name, c.handle, 'female', c.age, c.description, c.job, c.slug
FROM (VALUES
  ('han-seoyun default voice',  '한서윤', 'han-seoyun',  '28',
   '뮤지컬을 좋아하는 북 디자이너', '출판 브랜드 편집 디자이너', 'han-seoyun'),
  ('wang-dagyeong default voice','왕다경', 'wang-dagyeong','26',
   '겁 없고 직설적인 감사팀 회계사', '감사팀 회계사', 'wang-dagyeong'),
  ('moon-haewon default voice', '문해원', 'moon-haewon', '22',
   '중고 만화책 낙서를 모으는 동물병원 야간 접수보조', '동물병원 야간 접수보조', 'moon-haewon')
) AS c(voice_desc, name, handle, age, description, job, slug)
WHERE NOT EXISTS (SELECT 1 FROM character WHERE handle = c.handle);

-- 이미 있던 handle 행에는 INSERT 가 건너뛰므로 매핑만 뒤채운다.
UPDATE character c
SET chat_character_id = m.slug
FROM (VALUES
  ('han-seoyun', 'han-seoyun'),
  ('wang-dagyeong', 'wang-dagyeong'),
  ('moon-haewon', 'moon-haewon')
) AS m(handle, slug)
WHERE c.handle = m.handle AND c.chat_character_id IS NULL;
