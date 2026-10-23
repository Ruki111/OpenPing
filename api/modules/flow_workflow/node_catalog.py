"""Every node type a flow can use. Lives in code, not the DB: a node in a
saved flow stores only its type and property values, and this catalog says
which properties that type takes and which output ports it has.

Properties default to empty so a draft can be saved half-built; `problems()`
says what still has to be filled in before the flow can go live."""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

NodeKind = Literal["trigger", "action"]
MatchMode = Literal["exact", "contains", "starts", "regex"]
Source = Literal["text", "button_reply", "list_reply", "media_caption"]


class KeywordTriggerProperties(BaseModel):
    keywords: list[str] = []
    match_mode: MatchMode = "contains"
    whole_words: bool = True
    ignore_case_accents: bool = True
    ignore_spaces_emoji: bool = True
    look_in: list[Source] = ["text", "button_reply", "list_reply", "media_caption"]

    def problems(self) -> list[str]:
        out = []
        if not any(k.strip() for k in self.keywords):
            out.append("add at least one keyword")
        if not self.look_in:
            out.append("pick at least one place to look for keywords")
        return out


class SendTemplateMessageProperties(BaseModel):
    template_name: str = ""
    language_code: str = ""
    components: list[dict] = []

    def problems(self) -> list[str]:
        if not (self.template_name and self.language_code):
            return ["choose a template"]
        values = [p.get("text", "") for c in self.components for p in c.get("parameters", [])]
        return ["fill in every template variable"] if any(not str(v).strip() for v in values) else []


@dataclass(frozen=True)
class CatalogNode:
    kind: NodeKind
    label: str
    properties: type[BaseModel]
    outputs: tuple[str, ...] = ("out",)


NODE_CATALOG: dict[str, CatalogNode] = {
    "keyword_trigger": CatalogNode("trigger", "Keyword", KeywordTriggerProperties),
    "send_template_message": CatalogNode("action", "Template message", SendTemplateMessageProperties),
}
