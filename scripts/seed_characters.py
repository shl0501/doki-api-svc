"""dev 시드: Voice + Character(handle=vivian) get-or-create (멱등).

실행: uv run python -m scripts.seed_characters
사전 조건: Docker Postgres 기동 + alembic upgrade head.
"""

import asyncio

from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.models.character.character import Character
from app.models.media.voice import Voice

SEED_CHARACTERS = [
    {"handle": "vivian", "name": "비비안 로웬", "description": "Aditum의 Audacia 소속 학생"},
]


async def main() -> None:
    async with AsyncSessionLocal() as session:
        for entry in SEED_CHARACTERS:
            existing = await session.scalar(
                select(Character).where(Character.handle == entry["handle"])
            )
            if existing is not None:
                print(f"skip: character '{entry['handle']}' already exists (id={existing.id})")
                continue
            voice = Voice(description=f"{entry['handle']} default voice")
            session.add(voice)
            await session.flush()
            character = Character(
                voice_id=voice.id,
                name=entry["name"],
                handle=entry["handle"],
                description=entry["description"],
            )
            session.add(character)
            await session.flush()
            print(f"created: character '{entry['handle']}' (id={character.id})")
        await session.commit()


if __name__ == "__main__":
    asyncio.run(main())
