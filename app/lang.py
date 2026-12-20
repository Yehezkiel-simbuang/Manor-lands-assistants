"""The language in use. Applies to all text the player sees, and is chosen on the web page."""

_current = "id"


def use(language: str) -> None:
    global _current
    _current = language


def tr(indonesian: str, english: str) -> str:
    return english if _current == "en" else indonesian
