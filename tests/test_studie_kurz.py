"""Die Kurzfrist-Rückschau an erfundenen Kursen: Kauf erst nach dem Signal, Vorteil gegen den Schnitt."""
import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

_s = importlib.util.spec_from_file_location("studie_kurz", Path(__file__).resolve().parents[1] / "scripts/studie_kurz.py")
studie = importlib.util.module_from_spec(_s)
_s.loader.exec_module(studie)


def tabelle(erholung):
    tage = pd.bdate_range("2015-01-01", periods=400)
    ruhig = pd.Series(100 * 1.002 ** np.arange(400), index=tage)
    faellt = ruhig.copy()
    faellt.iloc[300:] *= .85  # ein Sturz an Tag 300, weiter über der steigenden 200-Tage-Linie
    faellt.iloc[302:] *= 1 + erholung  # die Bewegung kommt erst nach dem Kauf zur Eröffnung von Tag 301
    c = pd.DataFrame({"A": faellt, "B": ruhig, "C": ruhig, "D": ruhig, "SPY": ruhig})
    return pd.concat({k: c for k in ("Open", "Close")}, axis=1)


@pytest.mark.parametrize("erholung", [.04, -.04])
def test_sturz_misst_nur_was_nach_dem_kauf_kommt(erholung):
    x = studie.sturz(tabelle(erholung))["grund"]
    assert x["n"] == 1
    normal = 1.002 ** 5
    assert x["plus"] == pytest.approx((normal * (1 + erholung) - 1) * 100, abs=.02)
    assert x["mehr"] == pytest.approx(normal * erholung * 100 * .75, abs=.02)  # Schnitt enthält die Aktie selbst: drei Viertel bleiben


def test_unter_der_linie_zaehlt_nicht():
    d = tabelle(.04)
    d.iloc[300:, [0, 5]] *= .8
    x = studie.sturz(d)
    assert x["grund"]["n"] == 0
    assert x["abwaerts"]["n"] == 1
