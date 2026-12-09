import os
from pathlib import Path
import pandas as pd
import streamlit as st
import plotly.graph_objects as go
try:
    if not os.getenv("SEC_USER_AGENT") and "SEC_USER_AGENT" in st.secrets:
        os.environ["SEC_USER_AGENT"] = str(st.secrets["SEC_USER_AGENT"])
except Exception:
    pass
from src.pipeline import (DATA_DIR, DB_PATH, QUARTERS, load_purchases, detect_clusters,
                          calculate_backtests, backtest_summary, download_quarters, save_results)

st.set_page_config(page_title="Cluster Buys", page_icon="📈", layout="wide")
st.title("Cluster Buys")
st.caption("SEC Form 4 open-market insider purchases grouped within 14 calendar days")

@st.cache_data(show_spinner=False)
def load_or_build():
    if not DB_PATH.exists():
        download_quarters()
        purchases = load_purchases()
        clusters = detect_clusters(purchases)
        results = calculate_backtests(clusters)
        save_results(purchases, results)
    import sqlite3
    with sqlite3.connect(DB_PATH) as con:
        p = pd.read_sql_query("SELECT * FROM purchases", con, parse_dates=["TRADE_DATE"])
        c = pd.read_sql_query("SELECT * FROM clusters", con)
    return p, c

try:
    purchases, clusters = load_or_build()
except Exception as exc:
    st.error(f"Data could not be loaded: {exc}")
    st.info("Set SEC_USER_AGENT to an identifying string with your contact email, then restart. The app does not substitute sample data.")
    st.stop()

page = st.sidebar.radio("View", ["Recent clusters", "Back-test summary"])

if page == "Recent clusters":
    st.sidebar.subheader("Filters")
    min_insiders = st.sidebar.slider("Minimum distinct insiders", 3, 20, 3)
    min_dollars = st.sidebar.number_input("Minimum purchase dollars", min_value=0, value=0, step=25000)
    dates = pd.to_datetime(clusters.start_date, errors="coerce")
    default_min = dates.min().date() if len(dates.dropna()) else pd.Timestamp.today().date()
    default_max = dates.max().date() if len(dates.dropna()) else pd.Timestamp.today().date()
    selected = st.sidebar.date_input("Cluster start date", value=(default_min, default_max))
    view = clusters[(clusters.insiders >= min_insiders) & (clusters.total_dollars >= min_dollars)].copy()
    if isinstance(selected, (tuple, list)) and len(selected) == 2:
        d = pd.to_datetime(view.start_date)
        view = view[(d.dt.date >= selected[0]) & (d.dt.date <= selected[1])]
    st.subheader(f"{len(view):,} matching clusters")
    columns = [c for c in ["ticker", "company", "start_date", "end_date", "insiders", "total_dollars", "ceo_cfo", "score", "excess_30d", "excess_90d", "excess_180d"] if c in view]
    view = view.sort_values("start_date", ascending=False)
    st.dataframe(view[columns], use_container_width=True, hide_index=True, column_config={
        "total_dollars": st.column_config.NumberColumn("Purchase $", format="$%,.0f"),
        "score": st.column_config.NumberColumn("Score", format="%.1f"),
        "ceo_cfo": st.column_config.CheckboxColumn("CEO/CFO"),
        "excess_30d": st.column_config.NumberColumn("30d excess", format="%.1%%"),
        "excess_90d": st.column_config.NumberColumn("90d excess", format="%.1%%"),
        "excess_180d": st.column_config.NumberColumn("180d excess", format="%.1%%"),
    })
    if len(view):
        options = view.apply(lambda r: f"{r.ticker} — {r.start_date} — {r.company}", axis=1).tolist()
        chosen = st.selectbox("Inspect a cluster", options)
        row = view.iloc[options.index(chosen)]
        ticker, start = row.ticker, pd.Timestamp(row.start_date)
        from src.pipeline import _prices
        try:
            prices = _prices(ticker, (start-pd.Timedelta(days=30)).date().isoformat(), (start+pd.Timedelta(days=200)).date().isoformat())
            fig = go.Figure()
            fig.add_trace(go.Scatter(x=prices.index, y=prices.values, name=ticker, mode="lines"))
            buys = pd.to_datetime([d for d in str(row.get("buy_dates", "")).split(",") if d])
            buy_prices = prices.reindex(buys, method="nearest") if len(buys) and len(prices) else []
            if len(buys) and len(prices):
                fig.add_trace(go.Scatter(x=buy_prices.index, y=buy_prices.values, name="Insider buy date", mode="markers", marker={"size": 10, "color": "red"}))
            fig.update_layout(title=f"{ticker} around cluster start", xaxis_title="Date", yaxis_title="Adjusted price", hovermode="x unified")
            st.plotly_chart(fig, use_container_width=True)
            st.write(f"**Insiders:** {row.insider_names}")
            st.caption("Buy dates are transaction dates, not necessarily the dates the filings became public.")
        except Exception as exc:
            st.warning(f"Price chart unavailable for {ticker}: {exc}")
else:
    st.subheader("Historical excess returns versus SPY")
    summary = backtest_summary(clusters)
    for _, r in summary.iterrows():
        pass
    def pct(x): return "—" if pd.isna(x) else f"{x:.1%}"
    display = summary.copy()
    for col in ["average_excess", "median_excess", "win_rate"]:
        display[col] = display[col].map(pct)
    st.dataframe(display.rename(columns={"horizon":"Horizon", "n":"Sample size", "average_excess":"Average excess return", "median_excess":"Median excess return", "win_rate":"Win rate", "losses":"Non-winning cases"}), use_container_width=True, hide_index=True)
    st.markdown("### Reading the results")
    st.write("A win means the stock's adjusted-price return from the first trade date to the first trading day on or after the horizon date exceeded SPY's return over the same dates. Missing stock or benchmark prices are excluded at that horizon; sample size is shown.")
    st.write("This is a descriptive back-test, not a trading strategy. It uses transaction dates that may precede public disclosure, so the event timing may contain look-ahead bias. Results also face survivorship and ticker-mapping bias, incomplete/as-filed SEC data, reporting delays, overlapping clusters, small samples, and no transaction costs or risk adjustment.")
    st.caption(f"Source quarters: {', '.join(QUARTERS)}. Database: {DB_PATH.name}.")
