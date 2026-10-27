# What a Meta error code means to the person reading the report. Only codes
# with something actionable to say — anything else shows Meta's own text.
ERROR_LABELS = {
    10: "Meta denied sending for this WhatsApp Business Account — check the token's WABA access and sending-number registration",
    130429: "Meta's throughput limit was hit — send again shortly",
    131026: "Not deliverable — the number may not be on WhatsApp",
    131047: "More than 24 hours since this person last messaged you",
    131053: "WhatsApp could not download the attachment — upload the file instead of using this URL",
    131048: "Too many of your recent messages were reported as spam",
    131049: "Meta capped marketing messages to this person — retry after 24 hours",
    131050: "This person stopped marketing messages from you",
    131056: "Too many messages to this number in a short time",
    132000: "The number of variables does not match the template",
    132001: "The template does not exist in this language, or is not approved",
    132015: "Meta paused this template for low quality",
    132016: "Meta disabled this template for low quality",
}
