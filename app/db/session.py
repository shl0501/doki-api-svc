from collections.abc import AsyncGenerator

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import Settings, get_settings


def create_application_engine(settings: Settings, *, url: str | None = None):
    url = url or settings.database_url
    parsed = make_url(url)
    options = dict(echo=settings.debug, hide_parameters=True, pool_pre_ping=True)
    if parsed.drivername == "postgresql+asyncpg":
        options["pool_size"] = settings.db_pool_size
        options["max_overflow"] = settings.db_max_overflow
        options["pool_timeout"] = settings.db_pool_timeout_seconds
        options["connect_args"] = {
            "timeout": settings.db_connect_timeout_seconds,
            "command_timeout": settings.db_command_timeout_seconds,
            "server_settings": {
                "statement_timeout": str(int(settings.db_statement_timeout_seconds * 1000)),
                "lock_timeout": str(int(settings.db_lock_timeout_seconds * 1000)),
            },
        }
    elif parsed.drivername == "sqlite+aiosqlite":
        # SQLite tests use their native lock wait; in-memory SQLite has no queue
        # pool and cannot accept pool_timeout or asyncpg connection parameters.
        options["connect_args"] = {"timeout": settings.db_statement_timeout_seconds}
        if parsed.database not in (None, "", ":memory:"):
            options["pool_timeout"] = settings.db_pool_timeout_seconds
    else:
        raise ValueError("unsupported async database driver for finite DB deadlines")

    return create_async_engine(url, **options)


settings = get_settings()
engine = create_application_engine(settings)

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    from app.services.common.db_work_budget import db_work_session

    # Every request-scoped session is foreground work.
    async with db_work_session("foreground", AsyncSessionLocal) as session:
        yield session
