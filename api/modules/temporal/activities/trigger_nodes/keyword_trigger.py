import re
import unicodedata
from dataclasses import dataclass, field

from temporalio import activity

from modules.flow_workflow.node_catalog_schema import MatchMode, Source


@dataclass
class KeywordTriggerInput:
    message_from_potential_contact_or_contact: str
    source: Source
    keywords: list[str]
    match_mode: MatchMode = "contains"
    whole_words: bool = True
    ignore_case_accents: bool = True
    ignore_spaces_emoji: bool = True
    look_in: list[Source] = field(
        default_factory=lambda: ["text", "button_reply", "list_reply", "media_caption"]
    )


def _normalize(s: str, data: KeywordTriggerInput) -> str:
    if data.ignore_case_accents:
        # Strip only Latin diacritics so scripts like Devanagari keep their vowel signs.
        s = unicodedata.normalize("NFKD", s.casefold())
        s = unicodedata.normalize("NFC", re.sub(r"[̀-ͯ]", "", s))
    if data.ignore_spaces_emoji:
        s = "".join(
            c for c in s
            if unicodedata.category(c) not in ("So", "Sk", "Cf") and not "︀" <= c <= "️"
        )
        s = " ".join(s.split())
    return s


def _is_word_char(c: str) -> bool:
    return c.isalnum() or c == "_" or unicodedata.category(c).startswith("M")


def _matches(text: str, kw: str, data: KeywordTriggerInput) -> bool:
    if data.match_mode == "exact":
        return text == kw
    if data.match_mode == "starts":
        positions = [0] if text.startswith(kw) else []
    else:
        positions = [m.start() for m in re.finditer(f"(?={re.escape(kw)})", text)]
    if not data.whole_words:
        return bool(positions)
    for i in positions:
        end = i + len(kw)
        if (i == 0 or not _is_word_char(text[i - 1])) and (
            end == len(text) or not _is_word_char(text[end])
        ):
            return True
    return False


@activity.defn
async def keyword_trigger(data: KeywordTriggerInput) -> str | None:
    """Returns the first keyword that matches the message, or None."""
    if data.source not in data.look_in:
        return None

    if data.match_mode == "regex":
        flags = re.IGNORECASE if data.ignore_case_accents else 0
        return next((kw for kw in data.keywords if re.search(kw, data.message_from_potential_contact_or_contact, flags)), None)

    text = _normalize(data.message_from_potential_contact_or_contact, data)
    for kw in data.keywords:
        norm_kw = _normalize(kw, data)
        if norm_kw and _matches(text, norm_kw, data):
            return kw
    return None
