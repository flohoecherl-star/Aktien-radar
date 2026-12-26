import sqlite3

from aktien_radar import web


def test_frueherer_stand_nimmt_den_letzten_vollen_lauf_vor_fuenf_tagen():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE rankings (datum, ticker, market, bewertung, qualitaet)")
    for tag, n in (("2026-12-07", 1000), ("2026-12-14", 1000), ("2026-12-15", 10), ("2026-12-21", 1000)):
        c.executemany("INSERT INTO rankings VALUES (?,?,?,?,?)", [(tag, f"A{i}", "US", 10.04 if tag == "2026-12-14" else 50, None if i == 1 else 20) for i in range(n)])
    tag, werte = web.frueherer_stand(c, "2026-12-23")
    assert tag == "2026-12-14" and werte["A0", "US"] == [10.0, 20] and ("A1", "US") not in werte
    assert web.frueherer_stand(c, "2026-12-08") == (None, {})
    assert web.frueherer_stand(sqlite3.connect(":memory:"), "2026-12-08") == (None, {})
