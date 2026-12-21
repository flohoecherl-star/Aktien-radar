"""Fremde Texte (Schlagzeilen, Kurztexte) entschärfen, bevor eine KI sie liest."""

from __future__ import annotations

import re

_LINK = re.compile(r"(https?://|www\.)\S+", re.IGNORECASE)


def sauber(text, laenge: int) -> str:
    """Ohne Links, Steuer- und unsichtbare Zeichen, auf eine Zeile gebracht und gekürzt."""
    t = _LINK.sub("", str(text or ""))
    t = "".join(c if c.isprintable() else " " for c in t)
    return " ".join(t.split())[:laenge]
