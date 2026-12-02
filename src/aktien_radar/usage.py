"""Zählt Token und schätzt die Claude-API-Kosten pro Lauf.

Die Preise sind Listenpreise in US-Dollar je 1 Mio. Token (Stand Dezember 2026).
Die Rechnung ist eine Schätzung: maßgeblich ist die Abrechnung in der Claude Console.
"""

from __future__ import annotations

import logging
import threading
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
DAILY_BUDGET_EUR = 1.00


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
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def record(self, task: str, model: str, usage) -> None:
        """usage ist response.usage des Anthropic-SDK (oder None)."""
        if usage is None:
            return
        with self._lock:
            self._add(task, model, usage)

    def _add(self, task: str, model: str, usage) -> None:
        b = self.buckets.setdefault((task, model), Bucket())
        b.calls += 1
        # Cache-Token zählen als Input; ohne Prompt-Caching sind sie 0
        b.input_tokens += (getattr(usage, "input_tokens", 0) or 0) \
            + (getattr(usage, "cache_creation_input_tokens", 0) or 0) \
            + (getattr(usage, "cache_read_input_tokens", 0) or 0)
        b.output_tokens += getattr(usage, "output_tokens", 0) or 0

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


TRACKER = UsageTracker()
