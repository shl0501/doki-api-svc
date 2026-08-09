#!/bin/sh
# Docker Postgres(dokilabs) 완전 복원 번들 — 덤프 + 평문 SQL + 테이블 CSV + 미디어 매니페스트.
#
# backup-db.sh 와 역할이 다르다. 그쪽은 매일 도는 빠른 논리 백업(.pgc 한 개)이고,
# 이쪽은 "DB 서버도 pg_restore 도 없는 상황에서 사람이 손으로라도 되살릴 수 있는" 번들이다.
# 미디어 실물은 S3 에 있고 DB 는 file_store.key 만 가진다 — 그 키가 무엇을 가리키는지는
# 오직 DB 에만 있으므로, 키→의미 매핑을 별도 CSV 로 떠 두는 게 이 스크립트의 핵심이다.
#
# 실행:
#   ./scripts/db-archive.sh
#
# 환경변수:
#   ARCHIVE_DIR  번들 보관 디렉터리 (기본 ~/dokilabs-archives)
#   KEEP         보관할 세대 수 (기본 12)
#   CONTAINER    Postgres 컨테이너 이름 (기본 dokilabs-postgres)
#   PGUSER       DB 유저 (기본 postgres)
#   PGDATABASE   DB 이름 (기본 dokilabs)
#   REPO_DIR     git SHA 를 읽을 저장소 경로 (기본: 이 스크립트의 상위 디렉터리)
#   VERIFY       1 이면 임시 DB 에 실제로 복원해 행 수를 대조한다 (기본 1)
#   S3_DEST      비어 있지 않으면 tar.gz 를 이 s3:// 경로로 올린다 (오프사이트 사본)
#
# 산출물:
#   dokilabs-<stamp>-<sha>/
#     RESTORE.md          복원 절차
#     meta.json           alembic 리비전·git SHA·행 수
#     dokilabs.pgc        정본 덤프 (pg_restore 용)
#     dokilabs.sql        평문 SQL (pg_restore 없이도 psql 로 복원)
#     tables/*.csv        테이블별 CSV (DB 없이도 읽힘)
#     media-manifest.csv  S3 key → 캐릭터·용도·단계·clip_key 매핑
#     checksums.sha256

set -eu

ARCHIVE_DIR="${ARCHIVE_DIR:-$HOME/dokilabs-archives}"
KEEP="${KEEP:-12}"
CONTAINER="${CONTAINER:-dokilabs-postgres}"
PGUSER="${PGUSER:-postgres}"
PGDATABASE="${PGDATABASE:-dokilabs}"
VERIFY="${VERIFY:-1}"
S3_DEST="${S3_DEST:-}"

DOCKER="$(command -v docker || echo /usr/local/bin/docker)"
if [ ! -x "$DOCKER" ]; then
  echo "db-archive: docker 실행 파일을 찾을 수 없습니다" >&2
  exit 1
fi

if ! "$DOCKER" ps --format '{{.Names}}' | grep -qx "$CONTAINER"; then
  echo "db-archive: 컨테이너가 실행 중이 아닙니다: $CONTAINER" >&2
  exit 1
fi

# launchd 가 레포 밖 사본을 실행하면 $(dirname $0)/.. 가 레포가 아니다.
# 그때는 REPO_DIR 을 명시해야 SHA 가 붙는다 (안 붙으면 nogit).
RESOLVED_REPO="${REPO_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
SHA="$(git -C "$RESOLVED_REPO" rev-parse --short HEAD 2>/dev/null || echo nogit)"
if [ "$SHA" != "nogit" ] && [ -n "$(git -C "$RESOLVED_REPO" status --porcelain 2>/dev/null)" ]; then
  # 작업트리가 더러우면 덤프가 어느 코드에 맞는지 SHA 만으로 특정되지 않는다.
  SHA="${SHA}-dirty"
fi

STAMP="$(date +%Y%m%d-%H%M%S)"
NAME="${PGDATABASE}-${STAMP}-${SHA}"
BUNDLE="$ARCHIVE_DIR/$NAME"

# 중간에 죽으면 반쪽짜리 번들이 정상으로 보이지 않게 .part 로 짓고 마지막에 옮긴다.
WORK="$BUNDLE.part"
rm -rf "$WORK"
mkdir -p "$WORK/tables"
trap 'rm -rf "$WORK"' EXIT INT TERM

psql_do() {
  "$DOCKER" exec "$CONTAINER" psql -U "$PGUSER" -d "$PGDATABASE" -v ON_ERROR_STOP=1 "$@"
}

echo "db-archive: 번들 생성 $NAME"

# --- 1. 정본 덤프 (스키마 + 데이터 + alembic_version) -------------------------
"$DOCKER" exec "$CONTAINER" pg_dump -U "$PGUSER" -Fc "$PGDATABASE" > "$WORK/dokilabs.pgc"
[ -s "$WORK/dokilabs.pgc" ] || { echo "db-archive: pg_dump 가 비었습니다" >&2; exit 1; }

# --- 2. 평문 SQL — pg_restore 가 없는 환경에서도 psql 하나로 복원된다 ---------
"$DOCKER" exec "$CONTAINER" pg_dump -U "$PGUSER" --format=plain "$PGDATABASE" > "$WORK/dokilabs.sql"

# --- 3. 테이블별 CSV — DB 엔진 없이도 내용을 읽을 수 있는 마지막 보루 --------
TABLES="$(psql_do -tAc "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1")"
TABLE_COUNT=0
for t in $TABLES; do
  psql_do -tAc "COPY (SELECT * FROM public.\"$t\") TO STDOUT CSV HEADER" > "$WORK/tables/$t.csv"
  TABLE_COUNT=$((TABLE_COUNT + 1))
done
echo "db-archive: 테이블 $TABLE_COUNT 개 CSV 저장"

# --- 4. 미디어 매니페스트 — 이 번들의 존재 이유 -------------------------------
# S3 에 남는 건 characters/6/profile/<uuid>/original.mp4 같은 불투명한 경로뿐이라,
# 그게 몇 단계 미리보기인지·어느 clip_key 인지는 여기 없으면 영영 알 수 없다.
# media 하나가 여러 슬롯에 걸려 있으면(예: explore_video 이면서 stage_preview)
# 그만큼 행이 늘어난다 — 결합 하나가 한 행이다.
psql_do -tAc "COPY (
  SELECT
    f.key,
    f.variant_type,
    f.size_byte,
    m.id           AS media_id,
    m.media_type,
    m.status       AS media_status,
    cm.character_id  AS profile_character_id,
    cm.usage_type    AS profile_usage_type,
    cm.stage         AS profile_stage,
    cm.content_order AS profile_order,
    cc.character_id  AS clip_character_id,
    cc.clip_key,
    cc.stage         AS clip_stage,
    cc.mood          AS clip_mood,
    cc.status        AS clip_status,
    cc.title         AS clip_title,
    ca.character_id  AS action_character_id,
    ca.label         AS action_label,
    cp.character_id  AS photo_character_id,
    cp.photo_key,
    cp.scenario      AS photo_scenario,
    cp.sort_order    AS photo_order,
    gm.gallery_id,
    gm.content_order AS gallery_order,
    chm.chatting_history_id
  FROM file_store f
  JOIN media m ON m.id = f.media_id
  LEFT JOIN character_media  cm  ON cm.media_id  = m.id
  LEFT JOIN character_clip   cc  ON cc.media_id  = m.id
  LEFT JOIN character_action ca  ON ca.media_id  = m.id
  LEFT JOIN character_photo  cp  ON cp.media_id  = m.id
  LEFT JOIN gallery_media    gm  ON gm.media_id  = m.id
  LEFT JOIN chatting_media   chm ON chm.media_id = m.id
  ORDER BY f.key
) TO STDOUT CSV HEADER" > "$WORK/media-manifest.csv"

MEDIA_ROWS=$(( $(wc -l < "$WORK/media-manifest.csv") - 1 ))
echo "db-archive: 미디어 매니페스트 $MEDIA_ROWS 행"

# --- 5. 메타 — 이 덤프가 어느 코드·어느 스키마에 맞는지 ----------------------
ALEMBIC="$(psql_do -tAc "SELECT version_num FROM alembic_version" | tr -d '[:space:]')"
ROWCOUNTS="$(psql_do -tAc "
  SELECT string_agg(format('    \"%s\": %s', tablename, cnt), ',' || chr(10) ORDER BY tablename)
  FROM (
    SELECT tablename,
           (xpath('/row/c/text()',
                  query_to_xml(format('SELECT count(*) AS c FROM public.%I', tablename),
                               false, true, '')))[1]::text::bigint AS cnt
    FROM pg_tables WHERE schemaname='public'
  ) s")"

cat > "$WORK/meta.json" <<EOF
{
  "database": "$PGDATABASE",
  "created_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "alembic_version": "$ALEMBIC",
  "git_revision": "$SHA",
  "repo_dir": "$RESOLVED_REPO",
  "postgres_image": "$("$DOCKER" inspect "$CONTAINER" --format '{{.Config.Image}}')",
  "media_manifest_rows": $MEDIA_ROWS,
  "table_count": $TABLE_COUNT,
  "row_counts": {
$ROWCOUNTS
  }
}
EOF

# --- 6. 복원 문서 — 번들만 들고 있어도 절차를 알 수 있게 --------------------
CDN_HINT="$(grep -E '^CDN_BASE_URL=' "$RESOLVED_REPO/.env" 2>/dev/null | head -1 || echo 'CDN_BASE_URL=(원본 .env 참조)')"
cat > "$WORK/RESTORE.md" <<EOF
# dokilabs DB 복원 — $NAME

- 생성: $(date '+%Y-%m-%d %H:%M:%S')
- alembic: \`$ALEMBIC\`
- 코드 리비전: \`$SHA\`

## 1. 정상 경로 (Postgres 있음)

\`\`\`bash
docker compose up -d postgres
docker exec -i dokilabs-postgres pg_restore -U postgres -d dokilabs \\
  --clean --if-exists < dokilabs.pgc
\`\`\`

\`alembic upgrade head\` 는 돌리지 않는다 — 덤프에 스키마와 \`alembic_version\` 이 들어 있다.
코드가 이 덤프보다 최신일 때만 복원 후 한 번 돌린다.

## 2. pg_restore 가 없을 때

\`\`\`bash
psql -U postgres -d dokilabs -f dokilabs.sql
\`\`\`

## 3. Postgres 자체가 없을 때

\`tables/*.csv\` 를 직접 읽는다. 각 파일이 테이블 하나이고 첫 줄이 헤더다.

## 4. 미디어

파일 실물은 S3(\`dokilabs-media-prod\`)에 있고 이 번들에는 없다.
DB 를 잃어도 \`media-manifest.csv\` 가 있으면 각 S3 키가 무엇인지 복원할 수 있다:

- \`key\` → S3 오브젝트 경로
- \`profile_usage_type\` / \`profile_stage\` → 프로필·탐색·단계별 미리보기 구분
- \`clip_key\` / \`clip_stage\` / \`clip_mood\` → 통화 클립의 정체
- \`photo_key\` / \`gallery_id\` / \`chatting_history_id\` → 사진·갤러리·채팅 첨부

읽기용 URL 은 CDN 베이스 + key 로 조립된다. **이 값이 비면 코드가 S3 직접 URL 로
폴백하는데 버킷이 비공개라 403 이 나고, API 는 200 을 주므로 조용히 깨진다.**

    $CDN_HINT

## 5. 같이 있어야 복원되는 것

- \`.env\` (레포에 없음): JWT_SECRET, ADMIN_PASSWORD, AWS_*, CDN_BASE_URL, LLM 키
- 코드 리비전 \`$SHA\`
EOF

# --- 7. 체크섬 ----------------------------------------------------------------
( cd "$WORK" && find . -type f ! -name checksums.sha256 -exec shasum -a 256 {} + \
    | sort -k2 > checksums.sha256 )

# --- 8. 복원 검증 — "백업이 있다"와 "복원된다"는 다르다 ----------------------
if [ "$VERIFY" = "1" ]; then
  # DB 이름에 하이픈이 들어가면 식별자로 못 쓴다 — 숫자만 남긴다.
  VDB="verify_$(echo "$STAMP" | tr -d '-')_$$"
  echo "db-archive: 임시 DB($VDB)에 실제 복원 검증 중..."
  "$DOCKER" exec "$CONTAINER" createdb -U "$PGUSER" "$VDB"
  # 검증이 실패하든 성공하든 임시 DB 는 반드시 지운다.
  trap '"$DOCKER" exec "$CONTAINER" dropdb -U "$PGUSER" --if-exists "$VDB" >/dev/null 2>&1 || true; rm -rf "$WORK"' EXIT INT TERM

  "$DOCKER" exec -i "$CONTAINER" pg_restore -U "$PGUSER" -d "$VDB" --no-owner < "$WORK/dokilabs.pgc" >/dev/null 2>&1 || true

  SRC_ROWS="$(psql_do -tAc "SELECT count(*) FROM file_store")"
  DST_ROWS="$("$DOCKER" exec "$CONTAINER" psql -U "$PGUSER" -d "$VDB" -tAc "SELECT count(*) FROM file_store" | tr -d '[:space:]')"
  SRC_TBL="$(psql_do -tAc "SELECT count(*) FROM pg_tables WHERE schemaname='public'")"
  DST_TBL="$("$DOCKER" exec "$CONTAINER" psql -U "$PGUSER" -d "$VDB" -tAc "SELECT count(*) FROM pg_tables WHERE schemaname='public'" | tr -d '[:space:]')"

  "$DOCKER" exec "$CONTAINER" dropdb -U "$PGUSER" --if-exists "$VDB" >/dev/null 2>&1 || true
  trap 'rm -rf "$WORK"' EXIT INT TERM

  # 한글·기호가 변수 바로 뒤에 붙으면 셸이 변수명으로 삼킨다 — 전부 중괄호로 끊는다.
  if [ "$SRC_ROWS" != "$DST_ROWS" ] || [ "$SRC_TBL" != "$DST_TBL" ]; then
    echo "db-archive: 복원 검증 실패 (테이블 ${SRC_TBL} -> ${DST_TBL}, file_store ${SRC_ROWS} -> ${DST_ROWS})" >&2
    exit 1
  fi
  echo "db-archive: 복원 검증 통과 (테이블 ${DST_TBL}개, file_store ${DST_ROWS}행)"
fi

# --- 9. 확정 + 압축 -----------------------------------------------------------
mv "$WORK" "$BUNDLE"
trap - EXIT INT TERM

TARBALL="$ARCHIVE_DIR/$NAME.tar.gz"
tar -czf "$TARBALL" -C "$ARCHIVE_DIR" "$NAME"
echo "db-archive: $BUNDLE ($(du -sh "$BUNDLE" | cut -f1))"
echo "db-archive: $TARBALL ($(du -sh "$TARBALL" | cut -f1))"

# --- 10. 오프사이트 사본 ------------------------------------------------------
# 로컬 디스크 한 곳에만 두면 맥이 죽을 때 원본과 백업이 같이 사라진다.
if [ -n "$S3_DEST" ]; then
  if command -v aws >/dev/null 2>&1; then
    aws s3 cp "$TARBALL" "${S3_DEST%/}/$NAME.tar.gz"
    echo "db-archive: 오프사이트 업로드 ${S3_DEST%/}/$NAME.tar.gz"
  else
    echo "db-archive: aws CLI 가 없어 오프사이트 업로드를 건너뜁니다" >&2
  fi
fi

# --- 11. 세대 회전 ------------------------------------------------------------
ls -dt "$ARCHIVE_DIR/${PGDATABASE}-"*/ 2>/dev/null \
  | tail -n "+$((KEEP + 1))" \
  | while IFS= read -r old; do rm -rf "$old"; echo "db-archive: 회전 삭제 $old"; done
ls -t "$ARCHIVE_DIR/${PGDATABASE}-"*.tar.gz 2>/dev/null \
  | tail -n "+$((KEEP + 1))" \
  | while IFS= read -r old; do rm -f "$old"; echo "db-archive: 회전 삭제 $old"; done

exit 0
