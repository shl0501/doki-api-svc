#!/bin/sh
# 캐릭터의 채팅 대화 내역을 지운다 — 채팅 사진을 처음부터 다시 받아 보려고 쓴다.
#
# 사진은 방(chatting_room)마다 한 번씩만 나간다(chatting_media 기록으로 중복 제외).
# 그래서 자산을 다 소진하면 그 방에서는 더 이상 사진이 오지 않는다. 이 스크립트가
# 이력과 발송 기록을 함께 지워 다시 처음 상태로 되돌린다.
#
# 실행:
#   ./scripts/reset-chat.sh 6        # 6번 캐릭터의 모든 방
#   ./scripts/reset-chat.sh 6 18     # 6번 캐릭터의 18번 방만
#
# 환경변수:
#   CONTAINER    Postgres 컨테이너 이름 (기본 dokilabs-postgres)
#   PGUSER       DB 유저 (기본 postgres)
#   PGDATABASE   DB 이름 (기본 dokilabs)
#
# 지우는 것: chatting_media, chatting_history, chatting_room.last_chatting_id
# 남기는 것: 방 자체, 사진 자산(character_photo), 해금 기록(member_photo_unlock)

set -eu

CHARACTER_ID="${1:-}"
ROOM_ID="${2:-}"
CONTAINER="${CONTAINER:-dokilabs-postgres}"
PGUSER="${PGUSER:-postgres}"
PGDATABASE="${PGDATABASE:-dokilabs}"

if [ -z "$CHARACTER_ID" ]; then
  echo "usage: $0 <character_id> [room_id]" >&2
  exit 1
fi

DOCKER="$(command -v docker || echo /usr/local/bin/docker)"
if ! "$DOCKER" ps --format '{{.Names}}' | grep -qx "$CONTAINER"; then
  echo "reset-chat: 컨테이너가 실행 중이 아닙니다: $CONTAINER" >&2
  exit 1
fi

# 방 범위를 한 곳에서 정한다 — 아래 세 문장이 같은 집합을 봐야 한다.
if [ -n "$ROOM_ID" ]; then
  SCOPE="id = $ROOM_ID AND character_id = $CHARACTER_ID"
else
  SCOPE="character_id = $CHARACTER_ID"
fi

"$DOCKER" exec -i "$CONTAINER" psql -U "$PGUSER" -d "$PGDATABASE" -v ON_ERROR_STOP=1 <<SQL
BEGIN;
DELETE FROM chatting_media WHERE chatting_history_id IN (
  SELECT h.id FROM chatting_history h
  WHERE h.chatting_room_id IN (SELECT id FROM chatting_room WHERE $SCOPE)
);
DELETE FROM chatting_history
  WHERE chatting_room_id IN (SELECT id FROM chatting_room WHERE $SCOPE);
UPDATE chatting_room SET last_chatting_id = NULL WHERE $SCOPE;
COMMIT;

SELECT r.id AS room, r.member_id, count(h.id) AS remaining_messages
FROM chatting_room r
LEFT JOIN chatting_history h ON h.chatting_room_id = r.id
WHERE r.$SCOPE
GROUP BY 1, 2 ORDER BY 1;

SELECT count(*) AS photos_ready FROM character_photo
WHERE character_id = $CHARACTER_ID AND status = 'live';
SQL
