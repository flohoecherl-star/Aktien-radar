from types import SimpleNamespace

import pandas as pd

from aktien_radar import db
from aktien_radar.briefing import usage_section
from aktien_radar.usage import UsageTracker, estimate_usd


def test_estimate_prices():
    assert estimate_usd("claude-opus-5-5", 1_000_000, 0) == 4.0
    assert estimate_usd("claude-haiku-5-5", 0, 1_000_000) == 0.5
    assert estimate_usd("unbekannt", 1_000_000, 0) == 4.0  # vorsichtig teuer


def test_tracker_accumulates_per_task_and_model():
    t = UsageTracker()
    u = SimpleNamespace(input_tokens=500, output_tokens=200, cache_creation_input_tokens=None, cache_read_input_tokens=100)
    t.record("news", "claude-opus-5-5", u)
    t.record("news", "claude-opus-5-5", u)
    t.record("themen", "claude-opus-5-5", None)  # fehlende usage wird ignoriert
    rows = t.rows()
    assert len(rows) == 1 and rows[0]["calls"] == 2
    assert rows[0]["input_tokens"] == 1200 and rows[0]["output_tokens"] == 400
    assert abs(t.total_usd() - (1200 * 4 + 400 * 20) / 1e6) < 1e-12


def test_save_usage_and_section(tmp_path):
    with db.connect(tmp_path / "t.db") as conn:
        db.save_usage(conn, "2026-12-01T05:40:00+00:00", [])  # Lauf ohne KI zählt als 0
        db.save_usage(conn, "2026-12-02T05:40:00+00:00", [
            {"task": "news", "model": "claude-opus-5-5", "calls": 40, "input_tokens": 30000,
             "output_tokens": 20000, "est_usd": 0.52},
            {"task": "themen", "model": "claude-opus-5-5", "calls": 700, "input_tokens": 600000,
             "output_tokens": 250000, "est_usd": 7.40},
        ])
        usage = pd.read_sql_query("SELECT * FROM api_usage", conn)
    text = "\n".join(usage_section(usage))
    assert "| themen | claude-opus-5-5 | 700 | 600.000 | 250.000 |" in text
    assert "ÜBER dem Tagesbudget" in text
    assert "Schnitt der letzten 2 Läufe" in text


def test_section_empty():
    assert usage_section(None) == []
    assert usage_section(pd.DataFrame()) == []
