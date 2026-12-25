"""Rückschau: Was brachten Themen-ETFs nach ihrem Start gegen den S&P 500 und den Weltmarkt?

Aufruf: python scripts/studie_themen.py   (rund eine Minute, Kurse von Yahoo, Dividenden eingerechnet)
Schreibt das Feld „themen“ in src/aktien_radar/rueckschau.json. Danach scripts/rueckschau_kurz.py starten.

Grenzen: Geschlossene ETFs hat Yahoo meist nicht mehr. Wer schließt, lief oft schlecht, das Ergebnis ist also eher zu gut.
Die Liste nennt breite Trends und Moden der Jahre 2000 bis 2021, ohne Rücksicht darauf, wie sie liefen. Laufzeiten überschneiden sich,
und viele ETFs haben ähnlichen Inhalt: Die Spanne ist deshalb aus Startjahren gezogen, nicht aus einzelnen ETFs.
"""
from __future__ import annotations

import json
import random
import statistics as st
from pathlib import Path

import yfinance as yf

ZIEL = Path(__file__).resolve().parents[1] / "src/aktien_radar/rueckschau.json"
ETFS = {  # Kürzel: Thema
    "PBW": "Neue Energie", "ICLN": "Neue Energie", "QCLN": "Neue Energie", "TAN": "Solar", "FAN": "Wind", "ACES": "Neue Energie", "CNRG": "Neue Energie",
    "PBD": "Neue Energie", "SMOG": "Neue Energie", "HDRO": "Wasserstoff", "HYDR": "Wasserstoff", "NLR": "Kernkraft", "URA": "Uran", "URNM": "Uran",
    "GRID": "Stromnetze", "PHO": "Wasser", "CGW": "Wasser", "FIW": "Wasser", "PIO": "Wasser", "EVX": "Abfall", "LIT": "Batterien", "BATT": "Batterien",
    "DRIV": "E-Autos", "IDRV": "E-Autos", "KARS": "E-Autos", "COPX": "Kupfer", "REMX": "Seltene Erden", "PAVE": "Infrastruktur", "IFRA": "Infrastruktur",
    "MOO": "Landwirtschaft", "IBB": "Biotech", "XBI": "Biotech", "FBT": "Biotech", "PBE": "Biotech", "ARKG": "Genetik", "GNOM": "Genetik", "IDNA": "Genetik",
    "PPH": "Pharma", "IHI": "Medizintechnik", "HTEC": "Digitale Medizin", "EDOC": "Digitale Medizin", "AGNG": "Alternde Gesellschaft", "MJ": "Cannabis",
    "YOLO": "Cannabis", "HACK": "Cybersicherheit", "CIBR": "Cybersicherheit", "BUG": "Cybersicherheit", "SKYY": "Cloud", "CLOU": "Cloud", "WCLD": "Cloud",
    "FDN": "Internet", "SOCL": "Soziale Medien", "ONLN": "Onlinehandel", "IBUY": "Onlinehandel", "FINX": "Bezahltechnik", "IPAY": "Bezahltechnik",
    "ARKF": "Bezahltechnik", "BLOK": "Blockchain", "BLCN": "Blockchain", "ROBO": "Roboter", "BOTZ": "Roboter", "IRBO": "Künstliche Intelligenz",
    "AIQ": "Künstliche Intelligenz", "SMH": "Chips", "SOXX": "Chips", "QTUM": "Quantencomputer", "SNSR": "Vernetzte Geräte", "FIVG": "5G", "ARKK": "Innovation",
    "ARKQ": "Innovation", "ARKX": "Raumfahrt", "UFO": "Raumfahrt", "ITA": "Rüstung", "PPA": "Rüstung", "HERO": "Videospiele", "ESPO": "Videospiele",
    "GAMR": "Videospiele", "JETS": "Fluglinien", "MILN": "Generationen", "KRBN": "CO2-Handel", "SRVR": "Rechenzentren", "PSCH": "Kleine Gesundheitsfirmen",
}


def rendite(k, i, jahre):
    j = i + 12 * jahre
    return None if j >= len(k) else (k.iloc[j] / k.iloc[i]) ** (1 / jahre) - 1


def main() -> None:
    k = yf.download([*ETFS, "SPY", "ACWI"], period="max", interval="1mo", auto_adjust=True, progress=False)["Close"]
    faelle, fehlt = [], []
    for t, thema in ETFS.items():
        s = k[t].dropna() if t in k else []
        if len(s) < 13:
            fehlt.append(t)
            continue
        s, z = s.iloc[1:], {"t": t, "thema": thema, "start": s.index[1].year}  # erster voller Monat
        for j in (1, 3, 5, 10):
            for m in ("SPY", "ACWI"):
                b = k[m].reindex(s.index).ffill()
                a, v = rendite(s, 0, j), rendite(b, 0, j)
                z[f"{m}{j}"] = None if a is None or v is None or v != v else (a - v) * 100
        # Schwung vor dem Kauf: Wer nach einem starken Jahr kaufte
        faelle.append(z)
    print("ohne Daten:", fehlt)
    zufall, aus = random.Random(7), {}
    for m, name in (("SPY", "us"), ("ACWI", "welt")):
        for j in (1, 3, 5, 10):
            w = [(z["start"], z[f"{m}{j}"]) for z in faelle if z[f"{m}{j}"] is not None]
            if len(w) < 15:
                continue
            jahre: dict[int, list[float]] = {}
            for a, x in w:
                jahre.setdefault(a, []).append(x)
            ziehung = sorted(st.median([x for a in zufall.choices(list(jahre), k=len(jahre)) for x in jahre[a]]) for _ in range(2000))
            aus.setdefault(name, {})[str(j)] = {"n": len(w), "mitte": round(st.median(x for _, x in w), 1), "besser": round(100 * sum(x > 0 for _, x in w) / len(w)),
                                                "von": round(ziehung[50], 1), "bis": round(ziehung[1949], 1)}
    # Heißgelaufen: nach einem Jahr mit großem Vorsprung gekauft, gegen nach einem Jahr mit Rückstand
    heiss: dict[str, list[tuple[int, float]]] = {"heiss": [], "kalt": []}
    for z in faelle:
        s = k[z["t"]].dropna()
        for jahr in range(z["start"] + 1, 2026):
            for wann in s.index[(s.index.year == jahr) & (s.index.month == 1)]:
                i = s.index.get_loc(wann)
                b = k["SPY"].reindex(s.index).ffill()
                if i < 12 or i + 36 >= len(s):
                    continue
                vor = s.iloc[i] / s.iloc[i - 12] - b.iloc[i] / b.iloc[i - 12]
                nach = (rendite(s, i, 3) - rendite(b, i, 3)) * 100
                if vor > .15:
                    heiss["heiss"].append((jahr, nach))
                elif vor < -.15:
                    heiss["kalt"].append((jahr, nach))
    for name, w in heiss.items():
        aus[name] = {"n": len(w), "jahre": len({a for a, _ in w}), "mitte": round(st.median(x for _, x in w), 1), "besser": round(100 * sum(x > 0 for _, x in w) / len(w))}
    aus["etfs"], aus["themen"] = len(faelle), len({z["thema"] for z in faelle})
    fuenf = sorted((z for z in faelle if z["SPY5"] is not None), key=lambda z: z["SPY5"])
    aus["schlecht"], aus["gut"] = ([[z["thema"], z["start"], round(z["SPY5"], 1)] for z in w] for w in (fuenf[:5], fuenf[::-1][:5]))
    print(json.dumps(aus, ensure_ascii=False, indent=1))
    j = json.loads(ZIEL.read_text(encoding="utf-8"))
    j["themen"] = aus
    ZIEL.write_text(json.dumps(j, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    main()
