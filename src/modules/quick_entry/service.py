import uuid
import json
from typing import Any
from openai import OpenAI, BadRequestError
from sqlmodel import Session
from fastapi import HTTPException, status, UploadFile
from datetime import date, datetime
from . import models, schemas, messages
from ..auth.models import Auth_Session
from ..entry.models import Entry, EntryType
from ..entry.service import set_entry_status
from ..user.models import User_Account
from ...config import settings

PROCESSING_TITLE = "Processing..."


def post_quick_text_entry(
    auth_session: Auth_Session,
    quick_text_entry: schemas.PostQuickTextEntry,
    session: Session,
):
    # create entry
    entry_id = uuid.uuid4()
    entry = Entry(
        id=entry_id, user_id=auth_session.user_account.id, title=PROCESSING_TITLE
    )

    # create ai_extraction
    quick_entry = models.Ai_Extraction(
        id=uuid.uuid4(),
        entry_id=entry_id,
        type=models.AiExtractionType("text"),
        transcript=quick_text_entry.text_entry,
    )
    extract_json = extract_with_ai(quick_entry, auth_session.user_account)
    quick_entry.extract = extract_json
    fill_the_entry(entry, quick_entry.extract, session)
    set_entry_status(entry)
    session.add(entry)
    session.add(quick_entry)
    session.commit()
    session.refresh(entry)

    return entry


async def post_quick_audio_entry(
    auth_session: Auth_Session,
    audio_file: UploadFile,
    session: Session,
):
    # create entry
    entry_id = uuid.uuid4()
    entry = Entry(
        id=entry_id, user_id=auth_session.user_account.id, title=PROCESSING_TITLE
    )

    # save audio file
    if not audio_file.filename:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Audio recording issue (filename is missing)")
    audio_file_name = str(uuid.uuid4()) + '.' + audio_file.filename.split('.')[-1]
    try:
        print()
        with open(settings.AUDIO_FOLDER_DIR / audio_file_name, "wb") as f:
            content = await audio_file.read()
            f.write(content)
    except Exception as e:
        HTTPException(500, f"audio saving error: {e}")

    transcript = transcribe_with_ai(audio_file_name)

    # create ai_extraction
    quick_entry = models.Ai_Extraction(
        id=uuid.uuid4(),
        entry_id=entry_id,
        type=models.AiExtractionType("text"),
        audio_file=audio_file_name,
        transcript=transcript,
    )
    extract_json = extract_with_ai(quick_entry, auth_session.user_account)
    quick_entry.extract = extract_json
    fill_the_entry(entry, quick_entry.extract, session)
    set_entry_status(entry)
    session.add(entry)
    session.add(quick_entry)
    session.commit()
    session.refresh(entry)

    return entry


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

    user_categories = user_account.categories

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


def fill_the_entry(entry: Entry, extract: dict[str, Any] | None, session: Session):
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
