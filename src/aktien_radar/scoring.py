"""KI-Bewertung einzelner Nachrichten mit Claude (strukturierte Ausgabe nach festem Schema)."""

from __future__ import annotations

import logging

import anthropic

from .models import NewsScore
from .usage import TRACKER

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """Du bist ein nüchterner Aktienanalyst. Du bewertest eine einzelne Nachricht zu einer Aktie.

Regeln:
- Bewerte nur, was in der Meldung steht. Erfinde keine Zahlen oder Hintergründe.
- Relevanz: Wie stark betrifft die Meldung Gewinn, Cashflow oder Risiko des Unternehmens? Routinemeldungen (Stimmrechte, Termine, Werbung) liegen bei 0 bis 2.
- Überraschung: Hoch nur, wenn die Meldung erkennbar vom bisher Erwarteten abweicht (z. B. Prognoseänderung, unerwartete Übernahme). Ohne Hinweis auf Erwartungen eher mittel.
- Quellenqualität: Pflichtmitteilung oder Unternehmensmeldung hoch, etablierte Nachrichtenagentur mittel bis hoch, Meinungsartikel, Kursziel-Spekulation oder Gerücht niedrig.
- Richtung "neutral", wenn die Wirkung unklar ist. Lieber neutral als geraten.
- Begründung: ein bis zwei sachliche Sätze auf Deutsch."""


def build_user_message(ticker: str, name: str, headline: str, summary: str, source: str) -> str:
    return (
        f"Aktie: {name} ({ticker})\nQuelle: {source}\n"
        f"Überschrift: {headline}\nText: {summary or '(kein Text, nur Überschrift)'}"
    )


class NewsScorer:
    def __init__(self, model: str, effort: str = "low", client: anthropic.Anthropic | None = None, api_key: str | None = None):
        self.model = model
        self.effort = effort
        self.client = client or anthropic.Anthropic(api_key=api_key)

    def score(self, ticker: str, name: str, headline: str, summary: str, source: str) -> NewsScore | None:
        if not TRACKER.erlaubt("news", self.model):
            return None  # Tagesbudget erschöpft: bleibt unbewertet und wird im nächsten Lauf nachgeholt
        try:
            response = self.client.messages.parse(
                model=self.model,
                max_tokens=2000,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": build_user_message(ticker, name, headline, summary, source)}],
                output_config={"effort": self.effort},
                output_format=NewsScore,
            )
        except anthropic.RateLimitError:
            log.warning("Claude-Limit erreicht, Bewertung wird später nachgeholt")
            return None
        except anthropic.APIStatusError as e:
            log.error("Claude-Fehler %s: %s", e.status_code, e.message)
            return None
        except anthropic.APIConnectionError:
            log.warning("Keine Verbindung zu Claude, Bewertung wird später nachgeholt")
            return None
        TRACKER.record("news", self.model, getattr(response, "usage", None))
        if response.stop_reason == "refusal" or response.parsed_output is None:
            log.warning("Keine Bewertung erhalten (stop_reason=%s)", response.stop_reason)
            return None
        return response.parsed_output
