import re
from collections import Counter
from typing import Annotated, Literal, Optional, Union

from pydantic import field_validator, model_validator
from sqlmodel import Field, SQLModel

TemplateCategory = Literal["MARKETING", "UTILITY", "AUTHENTICATION"]
HeaderFormat = Literal["TEXT", "IMAGE", "VIDEO", "DOCUMENT", "LOCATION"]

# Mirrors Meta's message template review states. PENDING is what every
# freshly submitted template starts as; the rest arrive by webhook or sync.
TemplateStatus = Literal[
    # DRAFT is ours, not Meta's: saved locally but never submitted, which is
    # what happens when the Cloud API credentials are missing.
    "DRAFT",
    "PENDING",
    "APPROVED",
    "REJECTED",
    "PAUSED",
    "DISABLED",
    "IN_APPEAL",
    "PENDING_DELETION",
    "DELETED",
    "LIMIT_EXCEEDED",
]

# WhatsApp component limits (Meta message template spec).
_NAME_PATTERN = r"^[a-z0-9_]{1,512}$"
_HEADER_TEXT_MAX = 60
_BODY_MAX = 1024
_FOOTER_MAX = 60
_BUTTON_TEXT_MAX = 25
_URL_MAX = 2000
_PHONE_MAX = 20
_COPY_CODE_MAX = 20
_MAX_BUTTONS = 10
_MAX_URL_BUTTONS = 2
_MAX_PHONE_BUTTONS = 1
_MAX_COPY_CODE_BUTTONS = 1
_MAX_HEADER_VARIABLES = 1

VARIABLE_PATTERN = re.compile(r"\{\{\s*(\d+)\s*\}\}")
# Meta counts a variable followed only by punctuation as trailing, so strip
# trailing punctuation before deciding whether the text ends on a variable.
_TRAILING_PUNCTUATION = re.compile(r"[\s\.,!?;:\-–—'\"’”)\]]+$")
_ADJACENT_VARIABLES = re.compile(r"\}\}\s*\{\{")


def variable_indexes(text: str) -> list[int]:
    return [int(index) for index in VARIABLE_PATTERN.findall(text or "")]


def validate_placeholders(text: str, label: str, max_variables: int | None = None) -> None:
    """Reject placeholder layouts Meta will bounce at submission time.

    Catching these here turns an opaque Graph API rejection into a 422 the
    template builder can point at the offending field.
    """
    indexes = variable_indexes(text)
    if not indexes:
        return

    if max_variables is not None and len(indexes) > max_variables:
        raise ValueError(
            f"The {label} may contain at most {max_variables} "
            f"variable{'s' if max_variables != 1 else ''}"
        )

    if indexes != list(range(1, len(indexes) + 1)):
        raise ValueError(
            f"The {label} variables must be numbered sequentially from "
            f"{{{{1}}}} with no gaps or repeats"
        )

    stripped = text.strip()
    if VARIABLE_PATTERN.match(stripped):
        raise ValueError(f"The {label} cannot start with a variable")

    if _TRAILING_PUNCTUATION.sub("", stripped).endswith("}}"):
        raise ValueError(
            f"The {label} cannot end with a variable — Meta counts trailing "
            "punctuation as the end of the text"
        )

    if _ADJACENT_VARIABLES.search(stripped):
        raise ValueError(f"The {label} cannot place two variables side by side")


class HeaderComponent(SQLModel):
    format: HeaderFormat
    text: Optional[str] = Field(default=None, max_length=_HEADER_TEXT_MAX)
    example: Optional[str] = None

    @model_validator(mode="after")
    def _validate_header(self) -> "HeaderComponent":
        if self.format == "TEXT":
            if not self.text:
                raise ValueError("A TEXT header requires text")
            validate_placeholders(self.text, "header", _MAX_HEADER_VARIABLES)
            if variable_indexes(self.text) and not self.example:
                raise ValueError("A header variable requires an example value")
        elif self.format in {"IMAGE", "VIDEO", "DOCUMENT"} and not self.example:
            # Meta wants an uploaded media handle for the sample asset.
            raise ValueError(f"A {self.format} header requires an example media handle")
        return self


class BodyComponent(SQLModel):
    text: str = Field(max_length=_BODY_MAX)
    examples: list[str] = []

    @model_validator(mode="after")
    def _validate_body(self) -> "BodyComponent":
        validate_placeholders(self.text, "body")
        expected = len(variable_indexes(self.text))
        if len(self.examples) != expected:
            raise ValueError(
                f"The body has {expected} variable(s) but "
                f"{len(self.examples)} example(s) were supplied"
            )
        return self


class FooterComponent(SQLModel):
    text: str = Field(max_length=_FOOTER_MAX)

    @field_validator("text")
    @classmethod
    def _validate_footer(cls, value: str) -> str:
        if variable_indexes(value):
            raise ValueError("Footers cannot contain variables")
        return value


class QuickReplyButton(SQLModel):
    type: Literal["QUICK_REPLY"] = "QUICK_REPLY"
    text: str = Field(max_length=_BUTTON_TEXT_MAX)


class UrlButton(SQLModel):
    type: Literal["URL"] = "URL"
    text: str = Field(max_length=_BUTTON_TEXT_MAX)
    url: str = Field(max_length=_URL_MAX)
    example: Optional[str] = None

    @model_validator(mode="after")
    def _validate_url(self) -> "UrlButton":
        indexes = variable_indexes(self.url)
        if not indexes:
            return self
        # URL buttons are the one place a trailing variable is required.
        if len(indexes) > 1 or indexes != [1]:
            raise ValueError("A URL button supports a single {{1}} variable")
        if not self.url.rstrip().endswith("}}"):
            raise ValueError("A URL button variable must sit at the end of the URL")
        if not self.example:
            raise ValueError("A URL button variable requires a full example URL")
        return self


class PhoneNumberButton(SQLModel):
    type: Literal["PHONE_NUMBER"] = "PHONE_NUMBER"
    text: str = Field(max_length=_BUTTON_TEXT_MAX)
    phone_number: str = Field(max_length=_PHONE_MAX)


class CopyCodeButton(SQLModel):
    type: Literal["COPY_CODE"] = "COPY_CODE"
    example: str = Field(max_length=_COPY_CODE_MAX)


TemplateButton = Annotated[
    Union[QuickReplyButton, UrlButton, PhoneNumberButton, CopyCodeButton],
    Field(discriminator="type"),
]


class TemplateCreate(SQLModel):
    name: str
    category: TemplateCategory
    language: str = "en_US"
    header: Optional[HeaderComponent] = None
    body: BodyComponent
    footer: Optional[FooterComponent] = None
    buttons: list[TemplateButton] = []

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        if not re.fullmatch(_NAME_PATTERN, value):
            raise ValueError(
                "Template name must use lowercase letters, numbers, and underscores only"
            )
        return value

    @field_validator("buttons")
    @classmethod
    def _validate_buttons(cls, buttons: list) -> list:
        if len(buttons) > _MAX_BUTTONS:
            raise ValueError(f"A template may have at most {_MAX_BUTTONS} buttons")
        counts = Counter(button.type for button in buttons)
        if counts.get("URL", 0) > _MAX_URL_BUTTONS:
            raise ValueError(f"A template may have at most {_MAX_URL_BUTTONS} URL buttons")
        if counts.get("PHONE_NUMBER", 0) > _MAX_PHONE_BUTTONS:
            raise ValueError("A template may have at most 1 phone number button")
        if counts.get("COPY_CODE", 0) > _MAX_COPY_CODE_BUTTONS:
            raise ValueError("A template may have at most 1 copy code button")
        return buttons
