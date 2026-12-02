"""Dashboard im Browser. Start: streamlit run src/aktien_radar/dashboard.py"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aktien_radar import db  # noqa: E402

st.set_page_config(page_title="Aktien-Radar", layout="wide")
st.title("Aktien-Radar")
st.caption("Persönliches Analysewerkzeug. Keine Anlageberatung. KI-Bewertungen sind ungeprüft, bis Schritt 2 ihre Trefferquote misst.")

with db.connect() as conn:
    df = pd.read_sql_query(
        """SELECT n.published_at, n.ticker, n.headline, n.source, n.url,
                  s.signal, s.relevanz, s.richtung, s.ueberraschung, s.quellenqualitaet, s.kategorie, s.begruendung
           FROM news n LEFT JOIN news_scores s ON s.uid = n.uid
           ORDER BY n.published_at DESC LIMIT 1000""",
        conn,
    )

if df.empty:
    st.info("Noch keine Nachrichten. Starte zuerst 'Nachrichten holen'.")
    st.stop()

df["published_at"] = pd.to_datetime(df["published_at"], utc=True)

col1, col2 = st.columns([1, 3])
with col1:
    tickers = st.multiselect("Aktien", sorted(df["ticker"].unique()))
    min_rel = st.slider("Mindest-Relevanz", 0, 10, 4)
with col2:
    ranking = (
        df.dropna(subset=["signal"])
        .groupby("ticker")
        .agg(news=("signal", "size"), signal_summe=("signal", "sum"), max_relevanz=("relevanz", "max"))
        .sort_values("signal_summe", ascending=False)
    )
    st.subheader("Rangliste nach News-Signal")
    st.dataframe(ranking, use_container_width=True)

view = df.copy()
if tickers:
    view = view[view["ticker"].isin(tickers)]
view = view[(view["relevanz"].fillna(0) >= min_rel) | view["signal"].isna()]
st.subheader("Meldungen")
st.dataframe(
    view[["published_at", "ticker", "signal", "richtung", "relevanz", "kategorie", "headline", "begruendung", "source", "url"]],
    use_container_width=True,
    column_config={"url": st.column_config.LinkColumn("Link")},
)
