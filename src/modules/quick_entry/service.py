import uuid
import json
import asyncio
from typing import Any
from openai import OpenAI, BadRequestError
from sqlmodel import Session, select
from fastapi import HTTPException, status, UploadFile, BackgroundTasks
from datetime import date, datetime
from . import models, schemas, messages
from ..auth.models import Auth_Session
from ..entry.models import Entry, EntryType
from ..entry.service import set_entry_status
from ..user.models import User_Account
from ..category.models import Category
from ...config import settings
from ...db.session import engine

PROCESSING_TITLE = "Processing..."


def post_quick_text_entry(
    auth_session: Auth_Session,
    quick_text_entry: schemas.PostQuickTextEntry,
    bg_tasks: BackgroundTasks,
    session: Session,
):

    entry = create_entry(auth_session, session)

    bg_tasks.add_task(
        create_ai_extraction,
        auth_session.user_account.id,
        entry,
        quick_text_entry.text_entry,
    )

    return entry


async def post_quick_audio_entry(
    auth_session: Auth_Session,
    audio_file: UploadFile,
    bg_tasks: BackgroundTasks,
    session: Session,
):
    entry = create_entry(auth_session, session)

    audio_file_name = await save_audio(audio_file)

    bg_tasks.add_task(
        post_quick_audio_entry_bg,
        auth_session.user_account.id,
        entry,
        audio_file_name,
    )

    return entry


async def post_quick_audio_entry_bg(
    user_id: uuid.UUID,
    entry: Entry,
    audio_file_name: str,
):
    await asyncio.sleep(5)
    transcript = transcribe_with_ai(audio_file_name)

    await create_ai_extraction(
        user_id,
        entry,
        transcript,
        audio_file_name,
    )


def create_entry(auth_session, session):
    entry_id = uuid.uuid4()
    entry = Entry(
        id=entry_id, user_id=auth_session.user_account.id, title=PROCESSING_TITLE
    )
    session.add(entry)
    session.commit()
    session.refresh(entry)

    return entry


async def save_audio(audio_file):
    if not audio_file.filename:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Audio recording issue (filename is missing)",
        )
    audio_file_name = f"{str(uuid.uuid4())}.{audio_file.filename.split(".")[-1]}"
    try:
        with open(settings.AUDIO_FOLDER_DIR / audio_file_name, "wb") as f:
            content = await audio_file.read()
            f.write(content)
    except Exception as e:
        HTTPException(500, f"audio saving error: {e}")
    finally:
        return audio_file_name


async def create_ai_extraction(
    user_id: uuid.UUID,
    entry: Entry,
    transcript: str,
    audio_file_name: str | None = None,
):
    await asyncio.sleep(5)

    def fill_the_entry(entry: Entry, extract: dict[str, Any] | None):
        if not extract:
            raise HTTPException(500, "Unexpected")
        ai_extract = models.AiExtractionExtract(**extract)

        if ai_extract.category_id:
            entry.category_id = uuid.UUID(ai_extract.category_id)
        if ai_extract.title:
            entry.title = ai_extract.title
        if ai_extract.amount:
            entry.amount = ai_extract.amount
        if ai_extract.type:
            entry.type = EntryType(ai_extract.type)
        if ai_extract.entry_date:
            entry.entry_date = date.fromisoformat(ai_extract.entry_date)
        if ai_extract.entry_time:
            entry.entry_time = datetime.strptime(ai_extract.entry_time, "%H:%M").time()
        if ai_extract.note:
            entry.note = ai_extract.note
        if ai_extract.amount:
            entry.amount = ai_extract.amount

    def extract_with_ai(quick_entry: models.Ai_Extraction, user_account: User_Account):
        if not settings.OPENAI_API_KEY or not settings.OPENAI_MODEL:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, messages.OPENAI_VARS_MISSING
            )

        transcript = quick_entry.transcript
        if not transcript:
            raise HTTPException(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                messages.QUICK_ENTRY_TRANSCRIPT_MISSING,
            )

        client = OpenAI(api_key=settings.OPENAI_API_KEY)

        with Session(engine) as session:
            user_categories = [
                x
                for x in session.exec(
                    select(Category).where(Category.user_id == user_account.id)
                ).all()
            ]

        try:
            extraction = client.responses.create(
                model=settings.OPENAI_MODEL,
                input=messages.AI_EXTRACTION_PROMPT(transcript, user_categories),
            )

            return json.loads(extraction.output_text)
        except Exception:
            raise HTTPException(
                status.HTTP_500_INTERNAL_SERVER_ERROR, messages.EXTRACTION_FAILED
            )

    with Session(engine) as session:
        user_account = session.get(User_Account, user_id)

    if not user_account:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, "User account not found"
        )

    # create ai_extraction
    quick_entry = models.Ai_Extraction(
        id=uuid.uuid4(),
        entry_id=entry.id,
        type=models.AiExtractionType("text"),
        transcript=transcript,
    )

    if audio_file_name:
        quick_entry.audio_file = audio_file_name
        quick_entry.type = models.AiExtractionType("audio")

    extract_json = extract_with_ai(quick_entry, user_account)
    quick_entry.extract = extract_json
    fill_the_entry(entry, quick_entry.extract)
    set_entry_status(entry)

    with Session(engine) as session:
        session.add(entry)
        session.add(quick_entry)
        session.commit()
        session.refresh(entry)


def transcribe_with_ai(audio_file_name: str):
    client = OpenAI()
    audio_file = open(settings.AUDIO_FOLDER_DIR / audio_file_name, "rb")

    try:
        transcription = client.audio.transcriptions.create(
            model="gpt-transcribe", file=audio_file
        )
    except BadRequestError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, e.message)

    return transcription.text
