"""Themen-Zuordnung per KI: Welche Zukunftsthemen prägen das Geschäft einer Firma?

Läuft einmalig für das ganze Universum und danach etwa vierteljährlich.
Aufruf: python -m aktien_radar.themes        (nur Firmen ohne Zuordnung)
        python -m aktien_radar.themes --alle (alles neu)
"""

from __future__ import annotations

import logging
import os
import sys

import anthropic
from pydantic import BaseModel, Field

from . import db
from .config import load_settings
from .universe import load_universe
from .usage import TRACKER

log = logging.getLogger(__name__)

THEMES = [
    "Künstliche Intelligenz", "Halbleiter", "Cloud & Software", "Cybersecurity", "Raumfahrt",
    "Verteidigung", "Robotik & Automatisierung", "Gesundheit & Medizintechnik", "Biotechnologie & Pharma",
    "Erneuerbare Energien", "Stromnetze & Infrastruktur", "E-Mobilität & Batterien", "Fintech & Zahlungsverkehr",
    "E-Commerce & Plattformen", "Konsum & Marken", "Rohstoffe & Bergbau", "Öl & Gas", "Immobilien",
    "Banken & Versicherungen", "Industrie & Maschinenbau", "Logistik & Transport", "Telekommunikation",
    "Medien & Unterhaltung", "Landwirtschaft & Ernährung", "Wasser", "Wasserstoff", "Quantencomputing",
]


class ThemeExposure(BaseModel):
    thema: str = Field(description="Genau ein Thema aus der vorgegebenen Liste")
    staerke: int = Field(ge=1, le=10, description="10 = Kerngeschäft, 5 = wichtiger Teilbereich, 1-2 = Randbereich")
    begruendung: str = Field(description="Ein kurzer Satz auf Deutsch")


class CompanyThemes(BaseModel):
    beschreibung: str = Field(description="Ein Satz auf Deutsch: womit die Firma ihr Geld verdient")
    themen: list[ThemeExposure] = Field(description="Höchstens 5 Themen, nur mit echtem Umsatzbezug")


SYSTEM_PROMPT = f"""Du ordnest börsennotierte Unternehmen Investmentthemen zu.

Erlaubte Themen (exakt so schreiben): {", ".join(THEMES)}.

Regeln:
- Maßgeblich ist der Anteil an Umsatz oder Gewinn, nicht Marketing. Eine Firma, die KI nur intern nutzt oder in Präsentationen erwähnt, bekommt beim Thema KI höchstens 2 oder gar keinen Eintrag.
- Stärke 8 bis 10 nur, wenn das Thema das Kerngeschäft ist (z. B. Nvidia bei Halbleiter und KI).
- Lieber weniger Themen als zu viele. Bei Unsicherheit niedrige Stärke.
- Stütze dich auf dein Wissen über das Unternehmen. Wenn du die Firma nicht sicher kennst, gib eine leere Themenliste zurück und schreibe das in die Beschreibung."""


class ThemeTagger:
    def __init__(self, model: str, client: anthropic.Anthropic | None = None, effort: str = "low", api_key: str | None = None):
        self.model = model
        self.effort = effort
        self.client = client or anthropic.Anthropic(api_key=api_key)

    def tag(self, ticker: str, name: str, market: str) -> CompanyThemes | None:
        try:
            response = self.client.messages.parse(
                model=self.model,
                max_tokens=2000,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": f"Unternehmen: {name} (Ticker {ticker}, Börse {market})"}],
                output_config={"effort": self.effort},
                output_format=CompanyThemes,
            )
        except (anthropic.RateLimitError, anthropic.APIConnectionError):
            log.warning("%s: Claude gerade nicht erreichbar, später erneut", ticker)
            return None
        except anthropic.APIStatusError as e:
            log.error("%s: Claude-Fehler %s", ticker, e.status_code)
            return None
        TRACKER.record("themen", self.model, getattr(response, "usage", None))
        if response.stop_reason == "refusal" or response.parsed_output is None:
            return None
        result = response.parsed_output
        result.themen = [t for t in result.themen if t.thema in THEMES][:5]
        return result


MAX_NEW_PER_RUN = 200  # neue Firmen je Lauf: beim Zuwachs um 532 Europäer verteilt sich das auf drei Tage


def run(all_companies: bool = False, max_new: int | None = MAX_NEW_PER_RUN) -> int:
    settings = load_settings()
    if not settings.anthropic_api_key:
        log.error("Kein Claude-Key gesetzt (AKTIENRADAR_CLAUDE_KEY)")
        return 1
    universe = load_universe()
    if not universe:
        log.error("Universum leer. Zuerst 'python -m aktien_radar.universe' ausführen")
        return 1
    model = os.getenv("THEMEN_MODEL") or settings.scoring_model  # z. B. claude-sonnet-5-5: halber Preis
    tagger = ThemeTagger(model, api_key=settings.anthropic_api_key)
    with db.connect() as conn:
        done = db.tagged_tickers(conn) if not all_companies else set()
        todo = [u for u in universe if (u["market"], u["ticker"]) not in done]
        if max_new and not all_companies and len(todo) > max_new:
            log.info("%d Firmen ohne Themen, heute die ersten %d, der Rest an den nächsten Tagen", len(todo), max_new)
            todo = todo[:max_new]
        log.info("%d Firmen werden eingeordnet", len(todo))
        for i, u in enumerate(todo, 1):
            if not TRACKER.erlaubt("themen", model):
                log.info("KI-Budget: Themen nach %d von %d Firmen gestoppt, der Rest folgt an den nächsten Tagen",
                         i - 1, len(todo))
                TRACKER.verschoben["themen"] = len(todo) - i + 1
                break
            result = tagger.tag(u["ticker"], u["name"], u["market"])
            if result:
                db.save_themes(conn, u["ticker"], u["market"], model, result)
                conn.commit()
            if i % 50 == 0:
                log.info("%d/%d erledigt", i, len(todo))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    sys.exit(run(all_companies="--alle" in sys.argv))
