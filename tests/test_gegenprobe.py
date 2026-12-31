from aktien_radar.gegenprobe import pruefen

SEC = {"2022-12-31": {"u": 100.0, "g": 10.0, "f": 5.0}, "2023-12-31": {"u": 110.0, "g": 11.0, "f": 6.0},
       "2024-12-31": {"u": 121.0, "g": 12.0, "f": -1.0}, "2025-12-31": {"u": 133.1, "g": 13.31, "f": 7.0}}
YAHOO = {e: j["u"] for e, j in SEC.items()}
KZ = {"gj": "2025-12-31", "mg": 10.0, "ug": 10.0, "ni3": 1, "ccs": 1}


def test_alles_gleich():
    assert pruefen(KZ, SEC, YAHOO) == {"e": "2025-12-31", "mg": 10.0, "ug": 10.0, "ni3": 1, "ccs": 1}


def test_anderes_monatsende_zaehlt_als_dasselbe_jahr():
    sec = {"2022-12-31": SEC["2022-12-31"], "2023-12-30": SEC["2023-12-31"], "2024-12-28": SEC["2024-12-31"], "2025-12-27": SEC["2025-12-31"]}
    assert "ab" not in pruefen(KZ, sec, YAHOO)


def test_ohne_vergleichbares_jahr_keine_aussage():
    assert pruefen({**KZ, "gj": "2026-06-30"}, SEC) is None
    assert pruefen(KZ, None) is None
    assert pruefen({**KZ, "gj": ""}, SEC) is None
    assert pruefen({**KZ, "fin": 1}, SEC) is None  # Bank


def test_abweichung_wird_genannt():
    x = pruefen({**KZ, "mg": 14.0, "ni3": 0}, SEC, YAHOO)
    assert x["ab"] == ["mg", "ni3"] and x["mg"] == 10.0 and x["ni3"] == 1


def test_umgerechnete_vorjahre():
    # Yahoo hat 2022 nach einem Teilverkauf auf 80 umgerechnet, 2025 ist gleich
    x = pruefen({**KZ, "ug": 18.5}, SEC, {**YAHOO, "2022-12-31": 80.0})
    assert x["ab"] == ["ug"] and x["um"] == 1 and x["ug"] == 10.0
    # Weicht schon das neueste Jahr ab, ist das keine Erklärung
    assert "um" not in pruefen({**KZ, "ug": 18.5}, SEC, {**YAHOO, "2022-12-31": 80.0, "2025-12-31": 150.0})


def test_zweite_umsatzdefinition_reicht():
    sec = {e: {**j, "u": j["u"] * 2, "v": j["u"]} for e, j in SEC.items()}
    assert "ab" not in pruefen(KZ, sec, YAHOO)
    assert "ab" not in pruefen({**KZ, "ug": 25.0, "ug2": 10.2}, SEC, YAHOO)


def test_unsinnige_marge_faellt_weg():
    sec = {**SEC, "2025-12-31": {"u": 0.5, "g": 13.31, "f": 7.0}}
    assert "mg" not in pruefen(KZ, sec, YAHOO)


def test_marge_aus_dem_vorjahr_wird_nicht_verglichen():
    assert "mg" not in pruefen({**KZ, "mgj": "2024-12-31"}, SEC, YAHOO)
