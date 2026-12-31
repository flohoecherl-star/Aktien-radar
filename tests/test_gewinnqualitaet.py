from aktien_radar.gewinnqualitaet import messen


def jahr(u=1000.0, g=100.0, cf=120.0, ff=80.0, **mehr):
    return {"TotalRevenue": u, "NetIncome": g, "OperatingCashFlow": cf, "FreeCashFlow": ff, "TotalAssets": 2000.0, "CostOfRevenue": 500.0,
            "OperatingIncome": 150.0, **mehr}


def test_alle_pruefungen():
    d = {"2023-12-31": jahr(g=50.0, cf=20.0), "2024-12-31": jahr(AccountsReceivable=100.0, Inventory=50.0),
         "2025-12-31": jahr(cf=60.0, AccountsReceivable=200.0, Inventory=100.0, StockBasedCompensation=20.0, Goodwill=900.0, InterestExpense=-50.0)}
    assert messen(d) == {"e": "2025-12-31", "gg": 80, "sb": 2.0, "sf": 25, "to": 73, "tv": 36, "lo": 73, "lv": 36, "gw": 45, "zd": 3.0}


def test_neues_jahr_nur_mit_umsatz_zaehlt_noch_nicht():
    """Diploma lieferte im Dezember 2026 für das neue Geschäftsjahr erst den Umsatz."""
    d = {"2024-09-30": jahr(AccountsReceivable=100.0), "2025-09-30": jahr(AccountsReceivable=100.0, Goodwill=100.0), "2026-09-30": {"TotalRevenue": 1200.0}}
    assert messen(d)["e"] == "2025-09-30"


def test_luecken_bleiben_luecken():
    assert messen(None) is None and messen({}) is None
    assert messen({"2025-12-31": jahr()}, finanzfirma=True) is None
    assert messen({"2025-12-31": jahr(Goodwill=100.0)}) is None  # nur eine Prüfung
    d = messen({"2025-12-31": jahr(ff=-10.0, StockBasedCompensation=50.0, Goodwill=100.0, InterestExpense=30.0)})
    assert "sf" not in d and d["sb"] == 5.0 and "gg" not in d and "to" not in d  # kein freies Geld, ein Jahr, kein Vorjahr
    verlust = {f"{y}-12-31": jahr(g=-100.0, Goodwill=1.0, InterestExpense=1.0) for y in (2023, 2024, 2025)}
    assert "gg" not in messen(verlust)


def test_vorjahr_muss_ein_jahr_zurueckliegen():
    d = {"2023-12-31": jahr(AccountsReceivable=100.0), "2025-12-31": jahr(AccountsReceivable=200.0, Goodwill=1.0, InterestExpense=1.0)}
    assert "to" not in messen(d)
