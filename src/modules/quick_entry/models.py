import uuid
from enum import Enum
from pydantic import BaseModel
from typing import TYPE_CHECKING, Any
from datetime import datetime, UTC
from sqlmodel import SQLModel, Field, Relationship, Column, JSON

if TYPE_CHECKING:
    from ..entry.models import Entry


class AiExtractionType(str, Enum):
    audio = "audio"
    text = "text"

class AiExtractionExtract(BaseModel):
    category_id: str | None = None
    title: str | None = None
    amount: float | None = None
    type: str | None = None
    entry_date: str | None = None
    entry_time: str | None = None
    note: str | None = None

class Ai_Extraction(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    entry_id: uuid.UUID = Field(foreign_key="entry.id")
    type: AiExtractionType = Field()
    audio_file: str | None = Field(default=None)
    transcript: str | None = Field(default=None)
    extract: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    created_at: datetime = Field(default=datetime.now(UTC))
    extracted_at: datetime | None = Field(default=None)

    entry: "Entry" = Relationship(back_populates="ai_extractions")
