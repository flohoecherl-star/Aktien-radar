"""Zählt Token, schätzt die Claude-API-Kosten pro Lauf und hält das Tagesbudget ein.

Die Preise sind Listenpreise in US-Dollar je 1 Mio. Token (Stand Dezember 2026, geprüft 7.12.2026).
Die Rechnung ist eine Schätzung: maßgeblich ist die Abrechnung in der Claude Console.

Budget: Vor jedem KI-Aufruf fragt die Aufgabe `TRACKER.erlaubt(aufgabe, modell)`. Der Aufruf wird nur gemacht,
wenn die bisherigen Kosten plus die geschätzten Kosten dieses Aufrufs plus die Reserven der Aufgaben, die heute
noch kommen, ins Budget passen. Geschätzt wird mit dem teuersten bisherigen Aufruf derselben Aufgabe (vorher mit
einem vorsichtigen Erfahrungswert). So kann ein Lauf das Budget höchstens um die Abweichung eines einzelnen
Aufrufs überschreiten. Was nicht mehr passt, wird nicht verworfen, sondern am nächsten Tag nachgeholt.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

# (Input, Output) in USD je 1 Mio. Token
PRICES_USD_PER_MTOK: dict[str, tuple[float, float]] = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}
FALLBACK_PRICE = (4.00, 20.00)  # unbekanntes Modell: vorsichtig mit dem teuersten rechnen
EUR_PER_USD = 0.90  # Annahme für die Anzeige, kein Live-Kurs
DAILY_BUDGET_EUR = float(os.getenv("KI_BUDGET_EUR") or 1.00)

# Erfahrungswerte je Aufruf in USD (Läufe 3.–7.12.2026, Opus 5.5 effort low), aufgerundet.
# Gelten, bis im Lauf der erste echte Aufruf dieser Aufgabe gezählt ist.
START_SCHAETZUNG_USD: dict[tuple[str, str], float] = {
    ("themen", "claude-opus-5-5"): 0.016,
    ("news", "claude-opus-5-5"): 0.012,
    ("news", "claude-haiku-5-5"): 0.0005,
    ("dossier", "claude-opus-5-5"): 0.09,
}
START_SCHAETZUNG_FALLBACK_USD = 0.10

# Reserve in EUR für Aufgaben, die im Tageslauf später kommen (Themen laufen zuerst und dürfen sie nicht aufbrauchen).
# News: ca. 0,31 € am 7.12. (Haiku-Vorfilter + 32 Opus-Nachbewertungen). Dossiers: ca. 4 Stück.
RESERVEN_EUR = {"news": 0.35, "dossier": 0.35}
VERSCHOBEN = "verschoben:"  # Präfix in api_usage.task für Aufgaben, die das Budget auf den nächsten Lauf schob


def estimate_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    p_in, p_out = PRICES_USD_PER_MTOK.get(model, FALLBACK_PRICE)
    return (input_tokens * p_in + output_tokens * p_out) / 1_000_000


@dataclass
class Bucket:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class UsageTracker:
    buckets: dict[tuple[str, str], Bucket] = field(default_factory=dict)
    budget_eur: float | None = None          # None = kein Budget (Einzelaufrufe außerhalb des Tageslaufs)
    reserven_eur: dict[str, float] = field(default_factory=dict)
    teuerster_usd: dict[tuple[str, str], float] = field(default_factory=dict)
    verschoben: dict[str, int] = field(default_factory=dict)

    # ---------------------------------------------------------- Budget

    def budget_setzen(self, budget_eur: float | None, reserven_eur: dict[str, float] | None = None) -> None:
        self.budget_eur = budget_eur
        self.reserven_eur = dict(reserven_eur or {})

    def reserve_freigeben(self, task: str) -> None:
        """Aufgabe ist für heute fertig: ihre nicht gebrauchte Reserve steht den folgenden zur Verfügung."""
        self.reserven_eur.pop(task, None)

    def schaetzung_usd(self, task: str, model: str) -> float:
        return self.teuerster_usd.get((task, model)) or START_SCHAETZUNG_USD.get((task, model), START_SCHAETZUNG_FALLBACK_USD)

    def rest_eur(self, task: str | None = None) -> float:
        """Was vom Budget noch übrig ist, abzüglich der Reserven anderer Aufgaben."""
        if self.budget_eur is None:
            return float("inf")
        reserve = sum(v for k, v in self.reserven_eur.items() if k != task)
        return self.budget_eur - self.total_usd() * EUR_PER_USD - reserve

    def erlaubt(self, task: str, model: str) -> bool:
        """True, wenn der nächste Aufruf dieser Aufgabe noch ins Budget passt. Sonst wird er als verschoben gezählt."""
        if self.rest_eur(task) >= self.schaetzung_usd(task, model) * EUR_PER_USD:
            return True
        self.verschoben[task] = self.verschoben.get(task, 0) + 1
        if self.verschoben[task] == 1:
            log.warning("KI-Budget: %s wird für heute gestoppt (Budget %.2f €, verbraucht ca. %.2f €, "
                        "Reserve für spätere Aufgaben %.2f €)", task, self.budget_eur or 0, self.total_usd() * EUR_PER_USD,
                        sum(v for k, v in self.reserven_eur.items() if k != task))
        return False

    # ---------------------------------------------------------- Zählen

    def record(self, task: str, model: str, usage) -> None:
        """usage ist response.usage des Anthropic-SDK (oder None)."""
        if usage is None:
            return
        b = self.buckets.setdefault((task, model), Bucket())
        vorher = estimate_usd(model, b.input_tokens, b.output_tokens)
        b.calls += 1
        # Cache-Token zählen als Input; ohne Prompt-Caching sind sie 0
        b.input_tokens += (getattr(usage, "input_tokens", 0) or 0) \
            + (getattr(usage, "cache_creation_input_tokens", 0) or 0) \
            + (getattr(usage, "cache_read_input_tokens", 0) or 0)
        b.output_tokens += getattr(usage, "output_tokens", 0) or 0
        dieser = estimate_usd(model, b.input_tokens, b.output_tokens) - vorher
        self.teuerster_usd[(task, model)] = max(self.teuerster_usd.get((task, model), 0.0), dieser)

    def rows(self) -> list[dict]:
        return [
            {"task": task, "model": model, "calls": b.calls, "input_tokens": b.input_tokens,
             "output_tokens": b.output_tokens, "est_usd": estimate_usd(model, b.input_tokens, b.output_tokens)}
            for (task, model), b in sorted(self.buckets.items())
        ]

    def total_usd(self) -> float:
        return sum(r["est_usd"] for r in self.rows())

    def reset(self) -> None:
        self.buckets.clear()
        self.teuerster_usd.clear()
        self.verschoben.clear()
        self.budget_setzen(None)


TRACKER = UsageTracker()
