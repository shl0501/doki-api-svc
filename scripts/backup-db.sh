#!/bin/sh
# Docker Postgres(dokilabs) 논리 백업 — pg_dump custom format + 세대 회전.
#
# 실행:
#   ./scripts/backup-db.sh
#
# 환경변수:
#   BACKUP_DIR   백업 보관 디렉터리 (기본 ~/dokilabs-backups)
#   KEEP         보관할 세대 수 (기본 30)
#   CONTAINER    Postgres 컨테이너 이름 (기본 dokilabs-postgres)
#   PGUSER       DB 유저 (기본 postgres)
#   PGDATABASE   DB 이름 (기본 dokilabs)
#   REPO_DIR     git SHA를 읽을 저장소 경로 (기본: 이 스크립트의 상위 디렉터리)
#
# launchd 로 돌릴 때: ~/Desktop 등 TCC 보호 디렉터리 안의 스크립트는 에이전트가
# 실행할 수 없다(Operation not permitted). 보호되지 않는 경로로 복사해서 걸고,
# 이 파일을 고치면 복사본도 다시 설치해야 한다.
#
# 복구:
#   docker exec -i dokilabs-postgres pg_restore -U postgres -d dokilabs \
#     --clean --if-exists < <백업파일>
#
# 주의: 미디어 실물(영상·사진)은 S3에 있고 DB는 file_store.key만 가진다.
# 이 백업만으로는 미디어가 복구되지 않는다.

set -eu

BACKUP_DIR="${BACKUP_DIR:-$HOME/dokilabs-backups}"
KEEP="${KEEP:-30}"
CONTAINER="${CONTAINER:-dokilabs-postgres}"
PGUSER="${PGUSER:-postgres}"
PGDATABASE="${PGDATABASE:-dokilabs}"

DOCKER="$(command -v docker || echo /usr/local/bin/docker)"
if [ ! -x "$DOCKER" ]; then
  echo "backup-db: docker 실행 파일을 찾을 수 없습니다" >&2
  exit 1
fi

if ! "$DOCKER" ps --format '{{.Names}}' | grep -qx "$CONTAINER"; then
  echo "backup-db: 컨테이너가 실행 중이 아닙니다: $CONTAINER" >&2
  exit 1
fi

mkdir -p "$BACKUP_DIR"

# 덤프를 코드 리비전과 짝지어 둔다. 스키마가 alembic_version에 묶여 있어서
# 나중에 복원할 때 어느 코드에 맞는 덤프인지 알아야 한다.
# launchd 는 레포 밖 사본을 실행하므로 $(dirname $0)/.. 가 레포가 아니다 — 그때 SHA 가
# nogit 으로 떨어져 덤프와 코드를 짝지을 수 없다. plist 에 REPO_DIR 을 넣어야 한다.
RESOLVED_REPO="${REPO_DIR:-$(cd "$(dirname "$0")/.." 2>/dev/null && pwd || echo /nonexistent)}"
SHA="$(git -C "$RESOLVED_REPO" rev-parse --short HEAD 2>/dev/null || echo nogit)"
if [ "$SHA" != "nogit" ] && [ -n "$(git -C "$RESOLVED_REPO" status --porcelain 2>/dev/null)" ]; then
  SHA="${SHA}-dirty"
fi
STAMP="$(date +%Y%m%d-%H%M%S)"
TARGET="$BACKUP_DIR/${PGDATABASE}-${STAMP}-${SHA}.pgc"

# 임시 파일에 받고 나서 옮긴다. 중간에 죽어도 반쪽짜리 파일이
# 정상 백업으로 보이지 않게 한다.
TMP="$TARGET.part"
trap 'rm -f "$TMP"' EXIT INT TERM

if ! "$DOCKER" exec "$CONTAINER" pg_dump -U "$PGUSER" -Fc "$PGDATABASE" > "$TMP"; then
  echo "backup-db: pg_dump 실패" >&2
  exit 1
fi

if [ ! -s "$TMP" ]; then
  echo "backup-db: 덤프가 비어 있습니다" >&2
  exit 1
fi

mv "$TMP" "$TARGET"
trap - EXIT INT TERM

echo "backup-db: $(date '+%Y-%m-%d %H:%M:%S') 저장 $TARGET ($(wc -c < "$TARGET" | tr -d ' ') bytes)"

# 세대 회전 — 최신 KEEP개만 남긴다.
ls -t "$BACKUP_DIR/${PGDATABASE}-"*.pgc 2>/dev/null \
  | tail -n "+$((KEEP + 1))" \
  | while IFS= read -r old; do
      rm -f "$old"
      echo "backup-db: 회전 삭제 $old"
    done

exit 0
