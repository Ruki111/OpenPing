import re
from collections import Counter
from typing import Annotated, Literal, Optional, Union

from pydantic import field_validator, model_validator
from sqlmodel import Field, SQLModel

TemplateCategory = Literal["MARKETING", "UTILITY", "AUTHENTICATION"]
HeaderFormat = Literal["TEXT", "IMAGE", "VIDEO", "DOCUMENT", "LOCATION", "PRODUCT"]
ParameterFormat = Literal["POSITIONAL", "NAMED"]
OtpType = Literal["COPY_CODE", "ONE_TAP", "ZERO_TAP"]

# Meta has no `type` field on a template — the shape is implied by which
# components are present. We name it anyway because the builder has to know
# which form to render, and because "carousel + limited-time offer" is a
# combination Meta rejects that no per-component rule would catch.
TemplateType = Literal[
    "STANDARD",
    "AUTHENTICATION",
    "CAROUSEL",
    "LIMITED_TIME_OFFER",
    "CATALOG",
    "MPM",
    "SPM",
    "CALL_PERMISSION_REQUEST",
]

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

# Only these can be edited; Meta refuses the rest.
EDITABLE_STATUSES = {"APPROVED", "REJECTED", "PAUSED", "DRAFT"}

# WhatsApp component limits (Meta message template spec).
_NAME_PATTERN = r"^[a-z0-9_]{1,512}$"
_HEADER_TEXT_MAX = 60
_BODY_MAX = 1024
_FOOTER_MAX = 60
_BUTTON_TEXT_MAX = 25
_URL_MAX = 2000
_PHONE_MAX = 20
_COPY_CODE_MAX = 15
_MAX_BUTTONS = 10
_MAX_URL_BUTTONS = 2
_MAX_PHONE_BUTTONS = 1
_MAX_COPY_CODE_BUTTONS = 1
_MAX_FLOW_BUTTONS = 1
_MAX_VOICE_CALL_BUTTONS = 1
_MAX_HEADER_VARIABLES = 1

# Carousel (media / product card).
_MIN_CAROUSEL_CARDS = 2
_MAX_CAROUSEL_CARDS = 10
_CARD_BODY_MAX = 160
_MAX_CARD_BUTTONS = 2

# Limited-time offer.
_LTO_BODY_MAX = 600
_LTO_TEXT_MAX = 16

# Single-product message.
_SPM_BODY_MAX = 160

# One-tap / zero-tap app registration.
_MAX_SUPPORTED_APPS = 5
_SIGNATURE_HASH_LENGTH = 11
_PACKAGE_NAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$")
_SIGNATURE_HASH_PATTERN = re.compile(r"^[A-Za-z0-9+/=]+$")

# Matches both parameter formats: {{1}} and {{first_name}}.
VARIABLE_PATTERN = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")
_NAMED_TOKEN_PATTERN = re.compile(r"^[a-z0-9_]+$")
# Meta counts a variable followed only by punctuation as trailing, so strip
# trailing punctuation before deciding whether the text ends on a variable.
_TRAILING_PUNCTUATION = re.compile(r"[\s\.,!?;:\-–—'\"’”)\]]+$")
_ADJACENT_VARIABLES = re.compile(r"\}\}\s*\{\{")


def variable_tokens(text: str) -> list[str]:
    """Placeholder names in order of first appearance, de-duplicated.

    De-duplicated because a named parameter may legitimately be reused
    ({{first_name}} twice is one value), and Meta wants one example per
    distinct parameter, not one per occurrence.
    """
    seen: set[str] = set()
    tokens: list[str] = []
    for token in VARIABLE_PATTERN.findall(text or ""):
        if token not in seen:
            seen.add(token)
            tokens.append(token)
    return tokens


def validate_placeholders(
    text: str,
    label: str,
    parameter_format: ParameterFormat = "POSITIONAL",
    max_variables: int | None = None,
) -> None:
    """Reject placeholder layouts Meta will bounce at submission time.

    Catching these here turns an opaque Graph API rejection into a 422 the
    template builder can point at the offending field.
    """
    tokens = variable_tokens(text)
    if not tokens:
        return

    if max_variables is not None and len(tokens) > max_variables:
        raise ValueError(
            f"The {label} may contain at most {max_variables} "
            f"variable{'s' if max_variables != 1 else ''}"
        )

    numbered = [token for token in tokens if token.isdigit()]
    if numbered and len(numbered) != len(tokens):
        raise ValueError(
            f"The {label} cannot mix numbered ({{{{1}}}}) and named "
            "({{name}}) variables"
        )

    if parameter_format == "POSITIONAL":
        if not numbered:
            raise ValueError(
                f"The {label} uses named variables, but the template's "
                "parameter format is positional"
            )
        if tokens != [str(index) for index in range(1, len(tokens) + 1)]:
            raise ValueError(
                f"The {label} variables must be numbered sequentially from "
                f"{{{{1}}}} with no gaps. A number may be reused; each "
                "distinct one takes exactly one example."
            )
    else:
        if numbered:
            raise ValueError(
                f"The {label} uses numbered variables, but the template's "
                "parameter format is named"
            )
        for token in tokens:
            if not _NAMED_TOKEN_PATTERN.fullmatch(token):
                raise ValueError(
                    f"The {label} variable {{{{{token}}}}} must use lowercase "
                    "letters, numbers, and underscores only"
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


def validate_url_placeholder(
    url: str, label: str, parameter_format: ParameterFormat
) -> None:
    """A URL button's variable, which plays by its own rules.

    It is the one place a trailing variable is required, so the general
    placeholder check cannot be reused — but the numbered/named choice still
    has to match the rest of the template.
    """
    tokens = variable_tokens(url)
    if not tokens:
        return

    token = tokens[0]
    if parameter_format == "POSITIONAL":
        if not token.isdigit():
            raise ValueError(
                f"The {label} uses a named variable, but the template's "
                "parameter format is positional"
            )
        if token != "1":
            raise ValueError(
                f"The {label} variable must be {{{{1}}}} — a URL button has "
                "only one, and it is numbered from the button, not the body"
            )
    else:
        if token.isdigit():
            raise ValueError(
                f"The {label} uses a numbered variable, but the template's "
                "parameter format is named"
            )
        if not _NAMED_TOKEN_PATTERN.fullmatch(token):
            raise ValueError(
                f"The {label} variable {{{{{token}}}}} must use lowercase "
                "letters, numbers, and underscores only"
            )


class HeaderComponent(SQLModel):
    format: HeaderFormat
    text: Optional[str] = Field(default=None, max_length=_HEADER_TEXT_MAX)
    example: Optional[str] = None

    @model_validator(mode="after")
    def _validate_header(self) -> "HeaderComponent":
        # Placeholder rules live on TemplateCreate — they depend on the
        # template's parameter_format, which a component cannot see.
        if self.format == "TEXT":
            if not self.text:
                raise ValueError("A TEXT header requires text")
            if len(variable_tokens(self.text)) > _MAX_HEADER_VARIABLES:
                raise ValueError("The header may contain at most 1 variable")
            if variable_tokens(self.text) and not self.example:
                raise ValueError("A header variable requires an example value")
        elif self.format in {"IMAGE", "VIDEO", "DOCUMENT"} and not self.example:
            # Meta wants an uploaded media handle for the sample asset.
            raise ValueError(f"A {self.format} header requires an example media handle")
        return self


class BodyComponent(SQLModel):
    text: str = Field(min_length=1, max_length=_BODY_MAX)
    examples: list[str] = []

    @model_validator(mode="after")
    def _validate_body(self) -> "BodyComponent":
        expected = len(variable_tokens(self.text))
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
        if variable_tokens(value):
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
        tokens = variable_tokens(self.url)
        if not tokens:
            return self
        # URL buttons are the one place a trailing variable is required, and
        # Meta only ever allows one of them regardless of parameter format.
        if len(tokens) > 1:
            raise ValueError("A URL button supports a single variable")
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


class FlowButton(SQLModel):
    """Opens a published WhatsApp Flow from the template."""

    type: Literal["FLOW"] = "FLOW"
    text: str = Field(max_length=_BUTTON_TEXT_MAX)
    flow_id: str = Field(min_length=1, max_length=64)
    flow_action: Literal["NAVIGATE", "DATA_EXCHANGE"] = "NAVIGATE"
    navigate_screen: Optional[str] = None

    @model_validator(mode="after")
    def _validate_flow(self) -> "FlowButton":
        if self.flow_action == "NAVIGATE" and not self.navigate_screen:
            raise ValueError(
                "A Flow button with the navigate action requires the first screen id"
            )
        if self.flow_action == "DATA_EXCHANGE":
            self.navigate_screen = None
        return self


class VoiceCallButton(SQLModel):
    """Starts a WhatsApp call to the business. Needs the Calling API enabled."""

    type: Literal["VOICE_CALL"] = "VOICE_CALL"
    text: str = Field(max_length=_BUTTON_TEXT_MAX)


TemplateButton = Annotated[
    Union[
        QuickReplyButton,
        UrlButton,
        PhoneNumberButton,
        CopyCodeButton,
        FlowButton,
        VoiceCallButton,
    ],
    Field(discriminator="type"),
]


class SupportedApp(SQLModel):
    """One Android build allowed to receive a one-tap / zero-tap code."""

    package_name: str
    signature_hash: str

    @field_validator("package_name")
    @classmethod
    def _validate_package_name(cls, value: str) -> str:
        if not _PACKAGE_NAME_PATTERN.fullmatch(value):
            raise ValueError(
                "package_name must be dot-separated segments starting with a "
                "letter, e.g. com.example.myapp"
            )
        return value

    @field_validator("signature_hash")
    @classmethod
    def _validate_signature_hash(cls, value: str) -> str:
        if len(value) != _SIGNATURE_HASH_LENGTH or not _SIGNATURE_HASH_PATTERN.fullmatch(
            value
        ):
            raise ValueError(
                f"signature_hash must be exactly {_SIGNATURE_HASH_LENGTH} "
                "characters of [A-Za-z0-9+/=]"
            )
        return value


class AuthenticationComponent(SQLModel):
    """Authentication templates have no author-written body.

    Meta generates the copy; all the business supplies is the OTP delivery
    mechanism and two optional flags that add fixed lines to the message.
    """

    otp_type: OtpType = "COPY_CODE"
    button_text: Optional[str] = Field(default=None, max_length=_BUTTON_TEXT_MAX)
    autofill_text: Optional[str] = Field(default=None, max_length=_BUTTON_TEXT_MAX)
    add_security_recommendation: bool = False
    code_expiration_minutes: Optional[int] = Field(default=None, ge=1, le=90)
    supported_apps: list[SupportedApp] = []
    zero_tap_terms_accepted: bool = False

    @model_validator(mode="after")
    def _validate_authentication(self) -> "AuthenticationComponent":
        if self.otp_type == "COPY_CODE":
            if self.supported_apps:
                raise ValueError(
                    "Copy-code OTP buttons do not use supported_apps — that is "
                    "for one-tap and zero-tap autofill only"
                )
            if self.zero_tap_terms_accepted:
                raise ValueError("zero_tap_terms_accepted only applies to zero-tap")
            return self

        # ONE_TAP / ZERO_TAP: Android autofill, which needs the app identified.
        if not self.supported_apps:
            raise ValueError(
                f"{self.otp_type} requires at least one supported app "
                "(package_name + signature_hash)"
            )
        if len(self.supported_apps) > _MAX_SUPPORTED_APPS:
            raise ValueError(
                f"At most {_MAX_SUPPORTED_APPS} supported apps may be registered"
            )
        if self.otp_type == "ZERO_TAP" and not self.zero_tap_terms_accepted:
            raise ValueError(
                "Zero-tap requires zero_tap_terms_accepted — it acknowledges "
                "that the WhatsApp Business Terms apply to silent delivery"
            )
        return self


def _require_grouped_quick_replies(buttons: list, label: str) -> None:
    """Meta rejects quick replies interleaved with other button types."""
    kinds = [button.type == "QUICK_REPLY" for button in buttons]
    if True not in kinds:
        return
    first = kinds.index(True)
    last = len(kinds) - 1 - kinds[::-1].index(True)
    if not all(kinds[first : last + 1]):
        raise ValueError(
            f"Quick-reply buttons must sit together in a {label}, not between "
            "other buttons"
        )


class CarouselCard(SQLModel):
    header: HeaderComponent
    body: Optional[BodyComponent] = None
    buttons: list[TemplateButton] = []

    @model_validator(mode="after")
    def _validate_card(self) -> "CarouselCard":
        if self.header.format not in {"IMAGE", "VIDEO", "PRODUCT"}:
            raise ValueError("A carousel card header must be an image, video, or product")
        if any(
            button.type not in {"QUICK_REPLY", "URL", "PHONE_NUMBER"}
            for button in self.buttons
        ):
            raise ValueError(
                "Carousel card buttons must be quick-reply, URL, or phone buttons"
            )
        _require_grouped_quick_replies(self.buttons, "card")
        if self.body and len(self.body.text) > _CARD_BODY_MAX:
            raise ValueError(
                f"A carousel card body is limited to {_CARD_BODY_MAX} characters"
            )
        if len(self.buttons) > _MAX_CARD_BUTTONS:
            raise ValueError(
                f"A carousel card may have at most {_MAX_CARD_BUTTONS} buttons"
            )
        if self.header.format == "PRODUCT":
            # Product cards pull their own title/price and take a single button.
            if self.body:
                raise ValueError("Product carousel cards have no card-level body text")
            if len(self.buttons) > 1:
                raise ValueError("A product carousel card takes exactly one button")
        return self


class LimitedTimeOffer(SQLModel):
    text: str = Field(max_length=_LTO_TEXT_MAX)
    has_expiration: bool = True


# PRODUCT is never author-supplied — to_meta_components synthesises it for a
# single-product template — so no type accepts it as input.
_ALLOWED_HEADERS: dict[str, set[str]] = {
    "STANDARD": {"TEXT", "IMAGE", "VIDEO", "DOCUMENT", "LOCATION"},
    "AUTHENTICATION": set(),
    "CAROUSEL": set(),
    "LIMITED_TIME_OFFER": {"IMAGE", "VIDEO"},
    "CATALOG": set(),
    "MPM": {"TEXT"},
    "SPM": set(),
    "CALL_PERMISSION_REQUEST": {"TEXT", "IMAGE", "VIDEO", "DOCUMENT"},
}


def _reject(condition: bool, message: str) -> None:
    if condition:
        raise ValueError(message)


class TemplateCreate(SQLModel):
    name: str
    category: TemplateCategory
    language: str = "en_US"
    template_type: TemplateType = "STANDARD"
    parameter_format: ParameterFormat = "POSITIONAL"
    # Utility only; Meta's one real machine-enforced sub-category.
    sub_category: Optional[Literal["ORDER_DETAILS", "ORDER_STATUS"]] = None
    # Deliberately wide. Meta's accepted range differs per category (and has
    # changed more than once), so a tighter bound here would reject templates
    # Meta accepts. The Graph error is surfaced verbatim instead.
    message_send_ttl_seconds: Optional[int] = Field(default=None, gt=0)

    header: Optional[HeaderComponent] = None
    body: Optional[BodyComponent] = None
    footer: Optional[FooterComponent] = None
    buttons: list[TemplateButton] = []

    authentication: Optional[AuthenticationComponent] = None
    carousel: list[CarouselCard] = []
    limited_time_offer: Optional[LimitedTimeOffer] = None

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
        if counts.get("FLOW", 0) > _MAX_FLOW_BUTTONS:
            raise ValueError("A template may have at most 1 Flow button")
        if counts.get("VOICE_CALL", 0) > _MAX_VOICE_CALL_BUTTONS:
            raise ValueError("A template may have at most 1 voice call button")
        _require_grouped_quick_replies(buttons, "template")
        return buttons

    @model_validator(mode="after")
    def _validate_shape(self) -> "TemplateCreate":
        # Category <-> type. AUTHENTICATION is the pairing that used to slip
        # through: the category was offered while the payload built was an
        # ordinary body template, which Meta rejects every time.
        _reject(
            (self.category == "AUTHENTICATION") != (self.template_type == "AUTHENTICATION"),
            "Authentication templates must use the AUTHENTICATION category, and "
            "that category only accepts authentication templates",
        )
        _reject(
            self.sub_category is not None and self.category != "UTILITY",
            "sub_category applies to utility templates only",
        )
        _reject(
            self.template_type
            in {"CAROUSEL", "LIMITED_TIME_OFFER", "CATALOG", "MPM", "SPM"}
            and self.category != "MARKETING",
            f"{self.template_type} templates are marketing-only",
        )

        allowed = _ALLOWED_HEADERS[self.template_type]
        if self.header is not None and self.header.format not in allowed:
            label = self.template_type.replace("_", " ").lower()
            raise ValueError(
                f"A {label} template does not take a header"
                if not allowed
                else f"A {label} template does not take a "
                f"{self.header.format.lower()} header"
            )

        validator = getattr(self, f"_check_{self.template_type.lower()}")
        validator()
        self._check_placeholders()
        return self

    # --- per-type rules -----------------------------------------------------
    #
    # Each one states what the type forbids; anything not forbidden is allowed.

    def _forbid(self, *, header=False, body=False, footer=False, buttons=False,
                carousel=True, lto=True, auth=True) -> None:
        label = self.template_type.replace("_", " ").lower()
        _reject(header and self.header is not None, f"A {label} template has no header")
        _reject(body and self.body is not None, f"A {label} template has no body of its own")
        _reject(footer and self.footer is not None, f"A {label} template has no footer")
        _reject(buttons and bool(self.buttons), f"A {label} template has no buttons of its own")
        _reject(carousel and bool(self.carousel), f"A {label} template has no carousel cards")
        _reject(lto and self.limited_time_offer is not None,
                f"A {label} template has no limited-time offer")
        _reject(auth and self.authentication is not None,
                f"A {label} template has no authentication options")

    def _require_body(self, maximum: int = _BODY_MAX) -> None:
        _reject(self.body is None or not self.body.text.strip(), "A body is required")
        _reject(
            len(self.body.text) > maximum,
            f"A {self.template_type.replace('_', ' ').lower()} body is limited to "
            f"{maximum} characters",
        )

    def _check_standard(self) -> None:
        self._require_body()
        self._forbid()

    def _check_authentication(self) -> None:
        _reject(
            self.authentication is None,
            "An authentication template requires OTP options",
        )
        self._forbid(header=True, body=True, footer=True, buttons=True, auth=False)

    def _check_carousel(self) -> None:
        self._require_body()
        self._forbid(header=True, footer=True, buttons=True, carousel=False)
        _reject(
            not (_MIN_CAROUSEL_CARDS <= len(self.carousel) <= _MAX_CAROUSEL_CARDS),
            f"A carousel needs between {_MIN_CAROUSEL_CARDS} and "
            f"{_MAX_CAROUSEL_CARDS} cards",
        )
        # "All cards defined on a template must have the same components."
        shapes = {
            (
                card.header.format,
                card.body is not None,
                tuple(button.type for button in card.buttons),
            )
            for card in self.carousel
        }
        _reject(
            len(shapes) > 1,
            "Every carousel card must have the same components: same media "
            "format, all or none with body text, and the same button types "
            "in the same order",
        )

    def _check_limited_time_offer(self) -> None:
        self._require_body(_LTO_BODY_MAX)
        self._forbid(footer=True, lto=False)
        _reject(
            self.limited_time_offer is None,
            "A limited-time offer template requires the offer text",
        )
        _reject(
            any(button.type not in {"COPY_CODE", "URL"} for button in self.buttons),
            "A limited-time offer takes a copy-code or URL button only",
        )

    def _check_catalog(self) -> None:
        self._require_body()
        self._forbid(header=True, buttons=True)

    def _check_mpm(self) -> None:
        self._require_body()
        self._forbid(buttons=True)
        _reject(
            self.header is None,
            "A multi-product template requires a text header",
        )

    def _check_spm(self) -> None:
        self._require_body(_SPM_BODY_MAX)
        self._forbid(header=True, buttons=True)

    def _check_call_permission_request(self) -> None:
        self._require_body()
        # "Cannot be combined with other interactive components."
        self._forbid(buttons=True)

    def _check_placeholders(self) -> None:
        fmt = self.parameter_format
        if self.header and self.header.format == "TEXT":
            validate_placeholders(self.header.text, "header", fmt, _MAX_HEADER_VARIABLES)
        if self.body:
            validate_placeholders(self.body.text, "body", fmt)
        for index, button in enumerate(self.buttons, start=1):
            if button.type == "URL":
                validate_url_placeholder(button.url, f"URL button {index}", fmt)

        for index, card in enumerate(self.carousel, start=1):
            if card.body:
                validate_placeholders(card.body.text, f"card {index} body", fmt)
            for position, button in enumerate(card.buttons, start=1):
                if button.type == "URL":
                    validate_url_placeholder(
                        button.url, f"card {index} URL button {position}", fmt
                    )
