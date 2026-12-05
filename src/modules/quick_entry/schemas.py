from pydantic import BaseModel

class PostQuickTextEntry(BaseModel):
    text_entry: str
