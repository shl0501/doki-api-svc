"""배포 잡의 앱 숨김 동기화 — 목록에 있으면 켜고, 빠지면 다시 끈다."""

from sqlalchemy import create_engine, select

import app.models  # noqa: F401
from app.db.base import Base
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from scripts import set_audience_flags as job


def _seed(conn):
    for mid, folder in ((1, "a" * 32), (2, "b" * 32), (3, "c" * 32)):
        conn.execute(Media.__table__.insert().values(id=mid, media_type="image", app_hidden=mid == 3))
        conn.execute(
            FileStore.__table__.insert().values(
                media_id=mid, variant_type="original", key=f"api-svc/protected/characters/1/{folder}/original.png", size_byte=1
            )
        )


def _hidden(conn):
    return sorted(conn.execute(select(Media.id).where(Media.app_hidden.is_(True))).scalars())


def test_sync_turns_listed_files_on_and_unlisted_off(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[Media.__table__, FileStore.__table__])
    with engine.begin() as conn:
        _seed(conn)
        monkeypatch.setattr(job, "APP_HIDDEN_MEDIA", [("a" * 32, "test"), ("d" * 32, "없는 파일")])

        job.sync_app_hidden_media(conn, dry_run=True)
        assert _hidden(conn) == [3]

        job.sync_app_hidden_media(conn, dry_run=False)
        # 목록의 a 는 켜지고, 목록에서 빠진 c 는 꺼진다. 없는 파일은 건너뛴다.
        assert _hidden(conn) == [1]


def test_listed_folders_are_unique_hashes():
    folders = [folder for folder, _ in job.APP_HIDDEN_MEDIA]
    assert len(folders) == len(set(folders))
    assert all(len(f) == 32 and all(ch in "0123456789abcdef" for ch in f) for f in folders)

