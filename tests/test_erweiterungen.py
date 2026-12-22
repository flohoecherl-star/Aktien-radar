"""Datenprüfung, Zusatzkennzahlen, Vergleichs-Score, Messlabor, Nebenlinien, Insider und Nebenwerte."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from aktien_radar import datencheck, depot, factors, messlabor, strategien_lauf, universe, zusatzkennzahlen


def test_datencheck_streicht_nur_unmoegliches():
    roh = pd.DataFrame({"revenue_growth": [0.2, 3.6, np.nan], "gross_margin": [0.0, 0.4, 0.4],
                        "fcf_yield": [0.05, -7.44, 0.1]})
    out = datencheck.pruefen(roh)
    assert out["revenue_growth"].tolist()[0] == 0.2 and pd.isna(out["revenue_growth"].iloc[1])
    assert pd.isna(out["gross_margin"].iloc[0]) and pd.isna(out["fcf_yield"].iloc[1])
    assert "Bruttomarge 0 %" in out["datenfehler"].iloc[0]
    assert "Umsatzwachstum 360 %" in out["datenfehler"].iloc[1] and "-744 %" in out["datenfehler"].iloc[1]
    assert out["datenfehler"].iloc[2] == ""
    assert roh["revenue_growth"].iloc[1] == 3.6  # Eingabe bleibt unverändert


def test_abschluss_kennzahlen_bruttogewinn_und_aktienzahl():
    idx = pd.to_datetime(["2024-12-31", "2025-12-31"])
    out = zusatzkennzahlen.aus_abschluessen(
        pd.DataFrame({"gross": [30.0, 40.0], "assets": [100.0, 100.0], "shares": [100.0, 95.0]}, index=idx))
    assert out["gp_assets"] == pytest.approx(0.4) and out["aktien_aenderung"] == pytest.approx(-0.05)
    split = zusatzkennzahlen.aus_abschluessen(pd.DataFrame({"shares": [100.0, 400.0]}, index=idx))
    assert np.isnan(split["aktien_aenderung"])  # Aktiensplit ist keine Ausgabe
    assert np.isnan(zusatzkennzahlen.aus_abschluessen(pd.DataFrame())["gp_assets"])


def test_revisionen_aus_yahoo_tabellen():
    trend = pd.DataFrame({"current": [1.1, 2.0, -0.5], "90daysAgo": [1.0, 2.0, -1.0]}, index=["0y", "+1y", "0q"])
    rev = pd.DataFrame({"upLast30days": [3, 1], "downLast30days": [1, 0]}, index=["0y", "+1y"])
    out = zusatzkennzahlen.revision_aus_tabellen(trend, rev)
    assert out["rev_90t"] == pytest.approx(0.05) and out["rev_breite"] == pytest.approx(0.6)
    verlust = pd.DataFrame({"current": [1.0], "90daysAgo": [-0.1]}, index=["0y"])
    assert np.isnan(zusatzkennzahlen.revision_aus_tabellen(verlust, None)["rev_90t"])


def test_vergleichs_score_laesst_alten_score_unveraendert():
    n = 40
    rng = np.random.default_rng(1)
    basis = pd.DataFrame({"ticker": [f"T{i}" for i in range(n)], "market": "DE", "sector": "Tech",
                          **{c: rng.random(n) for c in factors.NEU_EINGABEN},
                          **{c: rng.random(n) for c in ("ebitda_ev", "fcf_yield", "earnings_yield", "book_yield",
                                                        "gross_margin", "roa", "debt_to_equity", "roe",
                                                        "revenue_growth", "earnings_growth", "mom_12_1",
                                                        "volatility")}})
    mit = factors.score(basis)
    ohne = factors.score(basis.drop(columns=["gp_assets", "aktien_aenderung", "rev_90t", "rev_breite"]))
    alt = mit.set_index("ticker")["score"]
    assert alt.equals(ohne.set_index("ticker")["score"].reindex(alt.index))
    assert mit["neu_score_ausgewogen"].notna().all() and mit["neu_rang_ausgewogen"].min() == 1


def _rankings(tage, n=40):
    rows = []
    for d in tage:
        for i in range(n):
            rows.append({"datum": d, "ticker": f"T{i}", "market": "DE", "score": float(i),
                         "aktien_aenderung": i / 1000})
    return pd.DataFrame(rows)


def test_messlabor_rang_ic_und_offene_zeitraeume():
    idx = pd.bdate_range("2026-01-01", periods=120)
    steigung = np.arange(40) / 2000
    kurse = pd.DataFrame(100 * np.exp(np.outer(np.arange(120), steigung)), index=idx,
                         columns=[f"DE:T{i}" for i in range(40)])
    out = messlabor.auswerten(_rankings(["2026-01-05"]), kurse, date(2026, 3, 2))
    eins = out["ergebnisse"]["1"]
    assert eins["laeufe"] == 1 and eins["signale"]["score"]["ic"] == pytest.approx(1.0)
    assert eins["signale"]["score"]["spread"] > 0 and "t" not in eins["signale"]["score"]
    assert eins["signale"]["aktien_aenderung"]["ic"] == pytest.approx(-1.0)  # weniger neue Aktien gilt als gut
    drei = out["ergebnisse"]["3"]
    assert drei["laeufe"] == 0 and drei["erste_messung"] > "2026-04-05"


def test_messlabor_t_nur_aus_getrennten_zeitraeumen():
    tage = [str(d.date()) for d in pd.date_range("2025-01-06", periods=30, freq="7D")]
    assert len(messlabor._getrennt(tage, 1)) <= 8


def test_nebenlinien_bremse_und_breit():
    n = 80
    heute = pd.DataFrame({"ticker": [f"T{i}" for i in range(n)], "market": "DE", "daten_luecken": 0,
                          "sector": [f"S{i % 4}" for i in range(n)], "name": [f"N{i}" for i in range(n)],
                          "rang_ausgewogen": range(1, n + 1)})
    heute.loc[0, "daten_luecken"] = 9
    bremse, breit = depot.neben_listen(heute, "DE", "ausgewogen")
    assert bremse[0] == "T1" and len(bremse) == depot.BREMSE_RANG  # Datenlücken-Wert fehlt
    assert len(breit) == 4 * depot.BREIT_JE_SEKTOR  # 4 Sektoren, je höchstens 5


def test_simulieren_mit_25_werten_und_bremse_haelt_laenger():
    idx = pd.bdate_range("2026-12-22", periods=3)
    namen = [f"T{i}" for i in range(31)]
    kurse = pd.DataFrame(100.0, index=idx, columns=namen)
    sig = [{"datum": "2026-12-22", "tickers": namen[:25], "liste": namen[:25]},
           {"datum": "2026-12-23", "tickers": namen[1:26], "liste": namen[1:31] + ["T0"]}]
    res = depot.simulieren(sig, kurse, puffer=50, spread_bps=0, gebuehr=0, n_werte=25)
    assert len(res.bestand) == 25 and res.wechsel[-1]["verkauf"] == []


def test_insider_yahoo_nur_kaeufe_von_personen():
    t = pd.DataFrame({"Text": ["Purchase at price 3.00 per share", "Sale at price 3.00", "Buy at price 2", None],
                      "Insider": ["A", "B", "C", "D"], "Position": ["Director", "Director", "Issuer", "Director"],
                      "Shares": [1000, 1000, 1000, 5], "Start Date": pd.to_datetime(["2026-12-01"] * 4)})
    out = strategien_lauf.yahoo_kaeufe(t, 2.0)
    assert [x["name"] for x in out] == ["A"] and out[0]["transactionPrice"] == 2.0
    assert strategien_lauf.yahoo_kaeufe(t, float("nan")) == []


def test_nebenwerte_ohne_doppelte_und_ohne_fonds():
    liste = universe.merge({"FTSE 250": [{"ticker": "AAA.L", "name": "A plc", "market": "NEB"},
                                         {"ticker": "BBB.L", "name": "B plc", "market": "NEB"}],
                            "STOXX 600": [{"ticker": "AAA.L", "name": "A plc", "market": "EU"}]})
    assert [(e["market"], e["ticker"]) for e in liste] == [("EU", "AAA.L"), ("NEB", "BBB.L")]
    assert universe.FONDS_NAME.search("Scottish Mortgage Investment Trust")
    assert not universe.FONDS_NAME.search("Greggs")


def test_zwei_gattungen_nimmt_die_zweite():
    html = ("<table><tr><th>Ticker</th><th>Company</th></tr>"
            + "".join(f"<tr><td>AA{i}</td><td>Firma {i}</td></tr>" for i in range(29))
            + "<tr><td>SCHN / SCHP</td><td>Schindler</td></tr></table>")
    src = universe.IndexSource("SMI Mid", "x", "NEB", (24, 36), suffix="SW")
    assert universe.extract_constituents(html, src)[-1]["ticker"] == "SCHP.SW"


def test_insider_ausfall_wird_gemeldet():
    kerzen = {(f"T{i}.PA", "EU"): pd.DataFrame({"Close": [10.0]}) for i in range(12)}
    status = {}
    rows = strategien_lauf.treffer_insider_yahoo(list(kerzen), kerzen, date(2026, 12, 21),
                                                 holen=lambda s: pd.DataFrame(), pause=0, status=status)
    assert rows == [] and status["insider_ausfall"]
