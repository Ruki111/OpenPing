import re

# Order matters: Edge, Opera and Chrome on iOS all also say "Chrome" or "Safari".
_BROWSERS = (
    (r"Edg(?:e|A|iOS)?/", "Edge"),
    (r"OPR/|Opera", "Opera"),
    (r"SamsungBrowser/", "Samsung Internet"),
    (r"Firefox/|FxiOS/", "Firefox"),
    (r"Chrome/|CriOS/", "Chrome"),
    (r"Safari/", "Safari"),
)
_SYSTEMS = (
    (r"iPhone", "iPhone", "phone"),
    (r"iPad", "iPad", "tablet"),
    (r"Android.*Mobile", "Android phone", "phone"),
    (r"Android", "Android tablet", "tablet"),
    (r"Windows", "Windows", "computer"),
    (r"Mac OS X|Macintosh", "Mac", "computer"),
    (r"CrOS", "Chromebook", "computer"),
    (r"Linux|X11", "Linux", "computer"),
)


def describe_device(user_agent: str | None) -> tuple[str, str]:
    """A name a person recognises ("Mac · Chrome") and whether it's a phone, tablet or computer."""
    agent = user_agent or ""
    browser = next((name for pattern, name in _BROWSERS if re.search(pattern, agent)), None)
    system, kind = next(((name, kind) for pattern, name, kind in _SYSTEMS if re.search(pattern, agent)), (None, "computer"))
    parts = [part for part in (system, browser) if part]
    return " · ".join(parts) or "Unknown device", kind
