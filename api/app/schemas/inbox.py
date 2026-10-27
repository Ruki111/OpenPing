import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field as PydanticField, model_validator

from app.utils.message_payload import TemplateVariables


class ReadBody(BaseModel):
    through_seq: int = PydanticField(ge=0)


class StartBody(BaseModel):
    contact_id: int


class SendBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["text", "template", "image", "audio", "video", "document", "sticker", "reaction"] = "text"
    text: str = PydanticField(default="", max_length=4096)
    template_id: int | None = None
    variables: dict = PydanticField(default_factory=dict)
    asset_id: str | None = PydanticField(default=None, max_length=36)
    reply_to: str | None = PydanticField(default=None, max_length=36)
    emoji: str = PydanticField(default="", max_length=16)
    resend_of: str | None = PydanticField(default=None, max_length=36)
    confirm_duplicate_risk: bool = False

    @model_validator(mode="after")
    def valid_content(self):
        if self.type == "text" and not self.text.strip():
            raise ValueError("Text cannot be empty")
        if self.type == "template" and not self.template_id:
            raise ValueError("An approved template is required")
        if self.type in {"image", "audio", "video", "document", "sticker"} and not self.asset_id:
            raise ValueError("An uploaded attachment is required")
        if self.type == "reaction" and not self.reply_to:
            raise ValueError("A reaction target is required")
        media_types = {"image", "audio", "video", "document", "sticker"}
        if self.asset_id and self.type not in media_types:
            raise ValueError("Only attachment messages may reference a media asset")
        if self.type != "template" and (self.template_id is not None or self.variables):
            raise ValueError("Template fields require a template message")
        if self.type in {"audio", "sticker", "reaction", "template"} and self.text:
            raise ValueError("This message type does not accept a caption or text body")
        if self.type in {"image", "video", "document"} and len(self.text) > 1024:
            raise ValueError("Attachment captions must be at most 1024 characters")
        if self.type != "reaction" and self.emoji:
            raise ValueError("Emoji fields require a reaction message")
        TemplateVariables(variables=self.variables)
        if len(json.dumps(self.variables, allow_nan=False)) > 16384:
            raise ValueError("Template variables exceed the size limit")
        return self
