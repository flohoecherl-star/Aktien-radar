"""Datenstrukturen für Nachrichten und KI-Bewertungen."""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field


class NewsItem(BaseModel):
    """Eine Nachricht aus irgendeiner Quelle, einer Aktie zugeordnet."""

    uid: str  # eindeutige ID (Quelle + Original-ID oder URL)
    ticker: str
    source: str
    market: str = ""  # DE oder US; leer nur bei Altbeständen
    headline: str
    summary: str = ""
    url: str = ""
    published_at: datetime


class Direction(str, Enum):
    positiv = "positiv"
    negativ = "negativ"
    neutral = "neutral"


class NewsScore(BaseModel):
    """Feste Bewertung einer Nachricht durch die KI. Skalen 0 bis 10."""

    relevanz: int = Field(ge=0, le=10, description="Wie stark betrifft die Meldung den Unternehmenswert?")
    richtung: Direction = Field(description="Voraussichtliche Wirkung auf den Kurs")
    ueberraschung: int = Field(ge=0, le=10, description="Wie unerwartet ist die Meldung gegenüber dem bekannten Stand?")
    quellenqualitaet: int = Field(ge=0, le=10, description="Pflichtmitteilung/Primärquelle = hoch, Gerücht/Meinung = niedrig")
    kategorie: str = Field(description="z. B. Zahlen, Prognose, Übernahme, Management, Recht, Produkt, Analyst, Makro, Sonstiges")
    begruendung: str = Field(description="Ein bis zwei Sätze auf Deutsch")

    @property
    def signal(self) -> float:
        """Zusammengefasster Wert von -10 bis +10. Gewichtung ist ein Startwert und wird in Schritt 2 gemessen."""
        sign = {"positiv": 1, "negativ": -1, "neutral": 0}[self.richtung.value]
        strength = 0.5 * self.relevanz + 0.3 * self.ueberraschung + 0.2 * self.quellenqualitaet
        return round(sign * strength, 2)
