from fastapi import APIRouter, UploadFile
from pathlib import Path
from . import service, schemas
from ...dependencies import AuthDep
from ...config import settings

router = APIRouter(
    prefix="/quick-entry",
    tags=["quick-entry"],
)


@router.post("/text")
async def post_quick_text_entry(text_entry: schemas.PostQuickTextEntry, auth: AuthDep):
    auth_session, session = auth
    return service.post_quick_text_entry(auth_session, text_entry, session)

@router.post("/audio")
async def post_quick_audio_entry(audio_file: UploadFile, auth: AuthDep):
    auth_session, session = auth
    return await service.post_quick_audio_entry(auth_session, audio_file, session)