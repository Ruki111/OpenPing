# What a Meta error code means to the person reading the report. Only codes
# with something actionable to say — anything else shows Meta's own text.
ERROR_LABELS = {
    4: "Meta's request limit for this app was hit — send again shortly",
    10: "Meta denied sending for this WhatsApp Business Account — check the token's WABA access and sending-number registration",
    80007: "Meta's rate limit for this WhatsApp Business Account was hit — send again shortly",
    130429: "Meta's throughput limit was hit — send again shortly",
    131026: "Not deliverable — the number may not be on WhatsApp",
    131047: "More than 24 hours since this person last messaged you",
    131053: "WhatsApp could not download the attachment — upload the file instead of using this URL",
    131048: "Too many of your recent messages were reported as spam — check the number's quality rating in WhatsApp Manager",
    131049: "Meta capped marketing messages to this person — retry after 24 hours",
    131050: "This person stopped marketing messages from you",
    131064: "This account hit Meta's messaging limit for wrongly categorized templates — review your template categories",
    131056: "Too many messages to this number in a short time — send again shortly",
    132000: "The number of variables does not match the template",
    132001: "The template does not exist in this language, or is not approved",
    132005: "The template's translated text is too long — check its translation in WhatsApp Manager",
    132007: "The template's content breaks a WhatsApp policy — edit the template or send a different one",
    132015: "Meta paused this template for low quality",
    132016: "Meta disabled this template for low quality",
    133010: "The sending number is not registered on the WhatsApp Business Platform — register it in WhatsApp Manager",
}
