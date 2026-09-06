import uuid

from pydantic import BaseModel, ConfigDict, Field


class ChapterItem(BaseModel):
    number: int
    chapter_uid: uuid.UUID = Field(serialization_alias="chapterUid")
    chapter_slug: str | None = Field(serialization_alias="chapterSlug")
    title: str
    goal: str
    turn_limit: int | None = Field(serialization_alias="turnLimit")
    mode: str
    entry_stage: str = Field(serialization_alias="entryStage")
    model_config = ConfigDict(from_attributes=True)


class CharacterChaptersResponse(BaseModel):
    character_id: int = Field(serialization_alias="characterId")
    chapters: list[ChapterItem]
