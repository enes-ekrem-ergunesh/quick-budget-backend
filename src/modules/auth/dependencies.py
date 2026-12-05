from fastapi import HTTPException, status
from sqlmodel import Session

from ..user.models import User_Account
from ..user.repository import insert_user as user_insert_user, select_user_by_email as user_select_user_by_email

def insert_user(user_account: User_Account, session: Session):
  user_insert_user(user_account, session)

def select_user_by_email(email: str, session: Session):
  try:
    user_account = user_select_user_by_email(email, session)
  except Exception as e:
    raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, e)
  return user_account