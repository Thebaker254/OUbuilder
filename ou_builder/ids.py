import re


def to_id(s) -> str:
    """Showdown-style ID: lowercase alphanumerics only."""
    return re.sub(r"[^a-z0-9]", "", str(s).lower())
