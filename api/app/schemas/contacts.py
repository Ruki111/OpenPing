from typing import Optional

from sqlmodel import SQLModel

from app.models.users import PhoneNumber


class ContactCreate(SQLModel):
    name: str
    phone: PhoneNumber
    instagram_username: Optional[str] = None
    facebook_user_id: Optional[str] = None
