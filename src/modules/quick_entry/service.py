import uuid
import json
from datetime import datetime
from typing import Any
from openai import AsyncOpenAI, BadRequestError, AuthenticationError, APIConnectionError
from sqlmodel import Session, select
from fastapi import HTTPException, status, UploadFile, BackgroundTasks
from datetime import date, datetime
from . import models, schemas, messages
from ..auth.models import Auth_Session
from ..entry.models import Entry, EntryType, EntryStatus
from ..entry.service import set_entry_status
from ..user.models import User_Account
from ..category.models import Category
from ...config import settings
from ...db.session import engine

PROCESSING_TITLE = "Processing..."
ENTRY_STATUS_FAILED = EntryStatus("failed")
ENTRY_STATUS_TRANSCRIBING = EntryStatus("transcribing")
ENTRY_STATUS_PROCESSING = EntryStatus("processing")
ENTRY_STATUS_EXTRACTING = EntryStatus("extracting")
ENTRY_STATUS_COMPLETED = EntryStatus("completed")
ENTRY_STATUS_NEEDS_REVIEW = EntryStatus("needs_review")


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
    audio_file_name = await save_audio(audio_file)

    entry = create_entry(auth_session, session)
    user_id = auth_session.user_account.id

    bg_tasks.add_task(
        post_quick_audio_entry_bg,
        user_id,
        entry,
        audio_file_name,
    )
    return entry


async def post_quick_audio_entry_bg(
    user_id: uuid.UUID,
    entry: Entry,
    audio_file_name: str,
):
    transcript = ""
    try:
        entry = update_entry_status(entry, ENTRY_STATUS_TRANSCRIBING)
        transcript = await transcribe_with_ai(audio_file_name)
    except HTTPException as e:
        update_entry_status(entry, ENTRY_STATUS_FAILED, e.detail)
        return

    await create_ai_extraction(
        user_id,
        entry,
        transcript,
        audio_file_name,
    )


def create_entry(auth_session, session):
    entry_id = uuid.uuid4()
    entry = Entry(
        id=entry_id,
        user_id=auth_session.user_account.id,
        title=PROCESSING_TITLE,
        status=ENTRY_STATUS_PROCESSING,
    )
    session.add(entry)
    session.commit()
    session.refresh(entry)

    return entry


def update_entry_status(
    entry: Entry, entry_status: EntryStatus, note: str | None = None
):
    entry.status = entry_status
    if note:
        if entry.note:
            entry.note += "\n\n"
        else:
            entry.note = ""
        entry.note += note
    with Session(engine) as session:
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
        return audio_file_name
    except FileNotFoundError:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, messages.AUDIO_DIRECTORY_MISSING
        )
    except Exception:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, messages.FILE_OPERATION_ERROR
        )


async def create_ai_extraction(
    user_id: uuid.UUID,
    entry: Entry,
    transcript: str,
    audio_file_name: str | None = None,
):
    def fill_the_entry(entry: Entry, extract: dict[str, Any] | None):
        if not extract:
            update_entry_status(entry, ENTRY_STATUS_FAILED, messages.EXTRACTION_FAILED)
            return
        # ai_extract = models.AiExtractionExtract.model_validate(extract)

        try:

            if "category_id" in extract.keys() and extract["category_id"]:
                try:
                    category_id = uuid.UUID(extract["category_id"])
                    with Session(engine) as session:
                        category = session.get(Category, category_id)
                        if category:
                            entry.category_id = uuid.UUID(extract["category_id"])
                        else:
                            entry.category_id = None
                except Exception:
                    entry.category_id = None
            if "title" in extract.keys() and extract["title"]:
                entry.title = extract["title"]
            if "amount" in extract.keys() and extract["amount"]:
                try:
                    entry.amount = float(extract["amount"])
                except:
                    entry.amount = None
            if "type" in extract.keys() and extract["type"]:
                try:
                    entry.type = EntryType(extract["type"])
                except Exception:
                    entry.type = None
            if "entry_date" in extract.keys() and extract["entry_date"]:
                try:
                    entry.entry_date = date.fromisoformat(extract["entry_date"])
                except Exception:
                    entry.entry_date = None
            if "entry_time" in extract.keys() and extract["entry_time"]:
                try:
                    entry.entry_time = datetime.strptime(
                        extract["entry_time"], "%H:%M"
                    ).time()
                except Exception:
                    entry.entry_time = None
            if "note" in extract.keys() and extract["note"]:
                entry.note = extract["note"]
        except Exception as e:
            pass

    async def extract_with_ai(
        quick_entry: models.Ai_Extraction, user_account: User_Account
    ):
        if not settings.OPENAI_API_KEY or not settings.OPENAI_MODEL:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, messages.OPENAI_VARS_MISSING
            )

        transcript = quick_entry.transcript
        if transcript == "":
            update_entry_status(
                entry, ENTRY_STATUS_NEEDS_REVIEW, messages.QUICK_ENTRY_TRANSCRIPT_SILENT
            )
            return
        if not transcript:
            raise HTTPException(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                messages.QUICK_ENTRY_TRANSCRIPT_MISSING,
            )

        client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY)

        with Session(engine) as session:
            user_categories = [
                x
                for x in session.exec(
                    select(Category).where(Category.user_id == user_account.id)
                ).all()
            ]

        try:
            extraction = await client.responses.create(
                model=settings.OPENAI_MODEL,
                input=messages.AI_EXTRACTION_PROMPT(transcript, user_categories),
            )
            extract = json.loads(extraction.output_text)
            if type(extract) == type([]):
                raise HTTPException(
                    status.HTTP_500_INTERNAL_SERVER_ERROR, messages.EXTRACTION_FAILED
                )
            return extract
        except AuthenticationError:
            raise HTTPException(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                messages.OPENAI_AUTHENTICATION_ERROR,
            )

        except Exception:
            raise HTTPException(
                status.HTTP_500_INTERNAL_SERVER_ERROR, messages.EXTRACTION_FAILED
            )

    with Session(engine) as session:
        user_account = session.get(User_Account, user_id)

    if not user_account:
        entry = update_entry_status(
            entry, ENTRY_STATUS_FAILED, messages.USER_ACCOUNT_MISSING
        )
        return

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

    extract_json = {}
    try:
        entry = update_entry_status(entry, ENTRY_STATUS_EXTRACTING)
        extract_json = await extract_with_ai(quick_entry, user_account)
    except HTTPException as e:
        update_entry_status(entry, ENTRY_STATUS_FAILED, e.detail)
        return
    if extract_json:
        quick_entry.extract = extract_json
        fill_the_entry(entry, quick_entry.extract)
    set_entry_status(entry)

    with Session(engine) as session:
        session.add(entry)
        session.add(quick_entry)
        session.commit()
        session.refresh(entry)


async def transcribe_with_ai(audio_file_name: str):
    client = AsyncOpenAI()
    try:
        audio_file = open(settings.AUDIO_FOLDER_DIR / audio_file_name, "rb")
    except FileNotFoundError as e:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    try:
        transcription = await client.audio.transcriptions.create(
            model="gpt-transcribe", file=audio_file
        )
    except BadRequestError as e:  # for invalid file formats or broken files
        raise HTTPException(status.HTTP_400_BAD_REQUEST, e.message)
    except AuthenticationError as e:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, e.message)
    except APIConnectionError as e:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, e.message)
    except Exception as e:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, messages.TRANSCRIPTION_FAILED
        )
    return transcription.text
