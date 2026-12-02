"""Dashboard im Browser. Start: streamlit run src/aktien_radar/dashboard.py"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aktien_radar import db  # noqa: E402
from aktien_radar.themes import THEMES  # noqa: E402
from aktien_radar.universe import load_universe  # noqa: E402

st.set_page_config(page_title="Aktien-Radar", layout="wide")
st.title("Aktien-Radar")
st.caption("Persönliches Analysewerkzeug. Keine Anlageberatung. KI-Bewertungen sind ungeprüft, bis ihre Trefferquote gemessen ist.")

tab_themen, tab_news = st.tabs(["Themen & Universum", "Nachrichten"])

with db.connect() as conn:
    themes_df = pd.read_sql_query(
        """SELECT t.ticker, t.market, t.thema, t.staerke, t.begruendung, c.beschreibung
           FROM company_themes t JOIN companies c USING (ticker, market)""",
        conn,
    )
    news_df = pd.read_sql_query(
        """SELECT n.published_at, n.ticker, n.headline, n.source, n.url,
                  s.signal, s.relevanz, s.richtung, s.ueberraschung, s.quellenqualitaet, s.kategorie, s.begruendung
           FROM news n LEFT JOIN news_scores s ON s.uid = n.uid
           ORDER BY n.published_at DESC LIMIT 2000""",
        conn,
    )

with tab_themen:
    universe = pd.DataFrame(load_universe())
    if universe.empty:
        st.info("Noch kein Universum. Starte zuerst 'universum_aktualisieren.bat'.")
    else:
        c1, c2, c3 = st.columns([2, 1, 2])
        thema = c1.selectbox("Thema", ["(alle)"] + THEMES)
        min_staerke = c2.slider("Mindest-Stärke", 1, 10, 5)
        suche = c3.text_input("Suche (Name, Ticker oder Stichwort)")

        view = universe.copy()
        if thema != "(alle)":
            sel = themes_df[(themes_df["thema"] == thema) & (themes_df["staerke"] >= min_staerke)]
            view = view.merge(sel[["ticker", "market", "staerke", "begruendung"]], on=["ticker", "market"])
            view = view.sort_values("staerke", ascending=False)
        desc = themes_df.drop_duplicates(["ticker", "market"])[["ticker", "market", "beschreibung"]]
        view = view.merge(desc, on=["ticker", "market"], how="left")
        if suche:
            q = suche.lower()
            hay = (view["ticker"] + " " + view["name"] + " " + view["beschreibung"].fillna("")).str.lower()
            view = view[hay.str.contains(q, regex=False)]
        st.write(f"{len(view)} von {len(universe)} Aktien")
        if themes_df.empty:
            st.warning("Themen fehlen noch. Starte 'themen_zuordnen.bat' (einmalig, einige Minuten).")
        st.dataframe(view, width="stretch", hide_index=True)

with tab_news:
    if news_df.empty:
        st.info("Noch keine Nachrichten. Starte zuerst 'nachrichten_holen.bat'.")
    else:
        news_df["published_at"] = pd.to_datetime(news_df["published_at"], utc=True)
        col1, col2 = st.columns([1, 3])
        with col1:
            tickers = st.multiselect("Aktien", sorted(news_df["ticker"].unique()))
            min_rel = st.slider("Mindest-Relevanz", 0, 10, 4)
        with col2:
            ranking = (
                news_df.dropna(subset=["signal"])
                .groupby("ticker")
                .agg(news=("signal", "size"), signal_summe=("signal", "sum"), max_relevanz=("relevanz", "max"))
                .sort_values("signal_summe", ascending=False)
            )
            st.subheader("Rangliste nach News-Signal")
            st.dataframe(ranking, width="stretch")
        view = news_df
        if tickers:
            view = view[view["ticker"].isin(tickers)]
        view = view[(view["relevanz"].fillna(0) >= min_rel) | view["signal"].isna()]
        st.subheader("Meldungen")
        st.dataframe(
            view[["published_at", "ticker", "signal", "richtung", "relevanz", "kategorie", "headline", "begruendung", "source", "url"]],
            width="stretch",
            column_config={"url": st.column_config.LinkColumn("Link")},
        )
