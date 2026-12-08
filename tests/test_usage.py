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


def _u(i, o):
    return SimpleNamespace(input_tokens=i, output_tokens=o, cache_creation_input_tokens=0, cache_read_input_tokens=0)


def test_budget_haelt_reserven_fuer_spaetere_aufgaben():
    from aktien_radar.usage import EUR_PER_USD, START_SCHAETZUNG_USD

    t = UsageTracker()
    t.budget_setzen(1.0, {"news": 0.35, "dossier": 0.35})
    # Themen dürfen nur 0,30 € nutzen: mit 0,016 $ je Aufruf (Startschätzung) sind das ca. 20 Aufrufe
    n = 0
    while t.erlaubt("themen", "claude-opus-5-5") and n < 1000:
        t.record("themen", "claude-opus-5-5", _u(1300, 520))  # ca. 0,0156 $ je Aufruf
        n += 1
    assert 15 <= n <= 25
    assert t.total_usd() * EUR_PER_USD <= 0.30 + START_SCHAETZUNG_USD[("themen", "claude-opus-5-5")]
    assert t.verschoben["themen"] == 1
    # News haben ihre Reserve noch
    assert t.erlaubt("news", "claude-opus-5-5")
    t.reserve_freigeben("news")
    t.reserve_freigeben("dossier")
    assert t.rest_eur() > 0.6


def test_budget_schaetzt_mit_teuerstem_aufruf():
    t = UsageTracker()
    t.budget_setzen(0.10, {})
    t.record("dossier", "claude-opus-5-5", _u(6000, 2000))   # 0,064 $ = 0,0576 €
    assert not t.erlaubt("dossier", "claude-opus-5-5")       # zweiter Aufruf würde 0,10 € reißen
    assert t.total_usd() * 0.9 <= 0.10


def test_ohne_budget_immer_erlaubt():
    t = UsageTracker()
    assert t.erlaubt("themen", "claude-opus-5-5")


def test_section_nennt_verschobene_aufgaben(tmp_path):
    with db.connect(tmp_path / "t.db") as conn:
        db.save_usage(conn, "2026-12-08T05:40:00+00:00", [
            {"task": "themen", "model": "claude-opus-5-5", "calls": 20, "input_tokens": 26000,
             "output_tokens": 10000, "est_usd": 0.30}])
        db.save_usage(conn, "2026-12-08T05:40:00+00:00", [
            {"task": "verschoben:themen", "model": "-", "calls": 180, "input_tokens": 0, "output_tokens": 0, "est_usd": 0.0},
            {"task": "verschoben:dossier", "model": "-", "calls": 3, "input_tokens": 0, "output_tokens": 0, "est_usd": 0.0}])
        usage = pd.read_sql_query("SELECT * FROM api_usage", conn)
    text = "\n".join(usage_section(usage))
    assert "verschoben:" not in text.split("Budgetgrenze")[0]
    assert "Budgetgrenze erreicht" in text and "Themen-Zuordnungen 180" in text and "Dossiers 3" in text
    assert "im Rahmen" in text
