from __future__ import annotations
import io, os, re, sqlite3, zipfile
from pathlib import Path
from datetime import timedelta
import pandas as pd
import requests
import yfinance as yf

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
DB_PATH = DATA_DIR / "cluster_buys.sqlite"
QUARTERS = ["2024q4", "2025q1", "2025q2", "2025q3", "2025q4", "2026q1", "2026q2", "2026q3"]


def sec_headers():
    ua = os.getenv("SEC_USER_AGENT", "").strip()
    if not ua:
        raise RuntimeError("Set SEC_USER_AGENT to identify your application and contact email before downloading SEC data.")
    return {"User-Agent": ua, "Accept-Encoding": "gzip, deflate", "Host": "www.sec.gov"}


def download_quarters(quarters=QUARTERS, data_dir=DATA_DIR):
    headers = sec_headers()
    data_dir.mkdir(parents=True, exist_ok=True)
    sess = requests.Session()
    for q in quarters:
        dest = data_dir / f"{q}_form345.zip"
        if dest.exists() and zipfile.is_zipfile(dest):
            continue
        base = ("https://www.sec.gov/files/datastandardsinnovation/data/insider-transactions-data-sets/"
                if q >= "2026q2" else "https://www.sec.gov/files/structureddata/data/insider-transactions-data-sets/")
        resp = sess.get(f"{base}{q}_form345.zip", headers=headers, timeout=90)
        resp.raise_for_status()
        dest.write_bytes(resp.content)


def _tsv(z, file):
    with z.open(file) as f:
        return pd.read_csv(f, sep="\t", dtype=str, keep_default_na=False, low_memory=False)


def load_purchases(data_dir=DATA_DIR, quarters=QUARTERS):
    parts = []
    for q in quarters:
        path = data_dir / f"{q}_form345.zip"
        if not path.exists():
            continue
        with zipfile.ZipFile(path) as z:
            sub, own, trans = (_tsv(z, f) for f in ("SUBMISSION.tsv", "REPORTINGOWNER.tsv", "NONDERIV_TRANS.tsv"))
        base = trans.merge(sub, on="ACCESSION_NUMBER", how="inner", suffixes=("", "_SUB"))
        base = base.merge(own, on="ACCESSION_NUMBER", how="inner", suffixes=("", "_OWNER"))
        base.columns = [c.upper() for c in base.columns]
        if "TRANS_CODE" not in base or "TRANS_ACQUIRED_DISP_CD" not in base:
            raise ValueError(f"Required transaction fields absent in {path.name}")
        base = base[(base.TRANS_CODE == "P") & (base.TRANS_ACQUIRED_DISP_CD == "A")].copy()
        # SEC date strings are normally DD-MON-YYYY. Support alternate documented exports.
        base["TRADE_DATE"] = pd.to_datetime(base.TRANS_DATE, errors="coerce", format="%d-%b-%Y")
        missing = base.TRADE_DATE.isna()
        base.loc[missing, "TRADE_DATE"] = pd.to_datetime(base.loc[missing, "TRANS_DATE"], errors="coerce")
        base["FILING_DATE_PARSED"] = pd.to_datetime(base.FILING_DATE, errors="coerce", format="%d-%b-%Y")
        base["SHARES"] = pd.to_numeric(base.TRANS_SHARES, errors="coerce")
        base["PRICE"] = pd.to_numeric(base.TRANS_PRICEPERSHARE, errors="coerce")
        base["DOLLARS"] = base.SHARES * base.PRICE
        base["TICKER"] = base.ISSUERTRADINGSYMBOL.astype(str).str.strip().str.upper()
        base["INSIDER_ID"] = base.RPTOWNERCIK.astype(str)
        base["ROLE_TEXT"] = (base.get("RPTOWNER_TITLE", "").astype(str) + " " + base.get("RPTOWNER_RELATIONSHIP", "").astype(str)).str.upper()
        base["IS_CEO_CFO"] = base.ROLE_TEXT.str.contains(r"\b(?:CEO|CHIEF EXECUTIVE OFFICER|CFO|CHIEF FINANCIAL OFFICER)\b", regex=True, na=False)
        parts.append(base)
    if not parts:
        raise RuntimeError("No SEC quarterly files found. Run the downloader first.")
    df = pd.concat(parts, ignore_index=True)
    df = df[(df.TRADE_DATE.notna()) & (df.TICKER.notna()) & (df.TICKER != "") & (df.DOLLARS > 0)]
    df = df.drop_duplicates(["ACCESSION_NUMBER", "NONDERIV_TRANS_SK", "INSIDER_ID"])
    return df


def detect_clusters(purchases, minimum_insiders=3, days=14):
    clusters = []
    trades = purchases.copy()
    for ticker, g in trades.groupby("TICKER"):
        g = g.sort_values("TRADE_DATE").reset_index(drop=True)
        dates = g.TRADE_DATE
        i = 0
        while i < len(g):
            start = dates.iloc[i]
            end = start + pd.Timedelta(days=days - 1)
            w = g[(g.TRADE_DATE >= start) & (g.TRADE_DATE <= end)]
            if w.INSIDER_ID.nunique() < minimum_insiders:
                i += 1
                continue
            insiders = w.drop_duplicates("INSIDER_ID")
            clusters.append({
                "ticker": ticker,
                "company": str(w.ISSUERNAME.iloc[0]),
                "start_date": start.date().isoformat(),
                "end_date": w.TRADE_DATE.max().date().isoformat(),
                "insiders": int(w.INSIDER_ID.nunique()),
                "total_dollars": float(w.DOLLARS.sum()),
                "ceo_cfo": bool(w.IS_CEO_CFO.any()),
                "insider_names": ", ".join(sorted(set(w.RPTOWNERNAME.astype(str)))),
                "buy_dates": ",".join(sorted(set(w.TRADE_DATE.dt.strftime("%Y-%m-%d")))),
                "accessions": ",".join(sorted(set(w.ACCESSION_NUMBER.astype(str)))),
            })
            # Do not chain adjacent qualifying windows into events longer than 14 days.
            while i < len(g) and dates.iloc[i] <= end:
                i += 1
    out = pd.DataFrame(clusters)
    if out.empty:
        return out
    out["score"] = out.total_dollars.rank(pct=True) * 50 + out.insiders.rank(pct=True) * 35 + out.ceo_cfo.astype(int) * 15
    return out.sort_values(["start_date", "score"], ascending=[False, False]).reset_index(drop=True)


def _prices(ticker, start, end):
    ticker = str(ticker).strip().upper().lstrip("$")
    if not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,9}", ticker) or ticker in {"NONE", "NA", "N/A"}:
        return pd.Series(dtype=float)
    data = yf.download(ticker, start=start, end=end, auto_adjust=True, progress=False, threads=False)
    if data.empty:
        return pd.Series(dtype=float)
    s = data["Close"]
    if isinstance(s, pd.DataFrame):
        s = s.iloc[:, 0]
    s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
    return s.dropna()


def _bulk_prices(tickers, start, end, batch_size=35):
    raw = {str(t).strip().upper() for t in tickers if str(t).strip()}
    symbols = sorted({t.lstrip("$") for t in raw if re.fullmatch(r"\$?[A-Z][A-Z0-9.-]{0,9}", t) and t.lstrip("$") not in {"NONE", "NA", "N/A"}})
    result = {}
    for offset in range(0, len(symbols), batch_size):
        batch = symbols[offset:offset + batch_size]
        print(f"Yahoo Finance batch {offset // batch_size + 1}/{(len(symbols) + batch_size - 1) // batch_size}: {len(batch)} symbols", flush=True)
        try:
            data = yf.download(" ".join(batch), start=start, end=end, auto_adjust=True,
                               progress=False, threads=True, timeout=35, group_by="column")
        except Exception:
            data = pd.DataFrame()
        for symbol in batch:
            try:
                if isinstance(data.columns, pd.MultiIndex):
                    s = data["Close"][symbol]
                elif len(batch) == 1 and "Close" in data:
                    s = data["Close"]
                else:
                    s = pd.Series(dtype=float)
                s = s.dropna()
                s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
                result[symbol] = s
            except Exception:
                result[symbol] = pd.Series(dtype=float)
    return result


def _on_or_after(prices, date):
    if prices is None or len(prices) == 0:
        return None
    date = pd.Timestamp(date).normalize()
    found = prices[prices.index >= date]
    return None if found.empty else (found.index[0], float(found.iloc[0]))


def calculate_backtests(clusters):
    if clusters.empty:
        return clusters.copy()
    results = []
    history_start = (pd.to_datetime(clusters.start_date).min() - pd.Timedelta(days=5)).date().isoformat()
    symbols = list(clusters.ticker.astype(str).str.upper().unique()) + ["SPY"]
    price_cache = _bulk_prices(symbols, history_start, (pd.Timestamp.today() + pd.Timedelta(days=10)).date().isoformat())
    for _, row in clusters.iterrows():
        start = pd.Timestamp(row.start_date)
        end = start + pd.Timedelta(days=185)
        try:
            px = price_cache.get(str(row.ticker).upper().lstrip("$"), pd.Series(dtype=float))
            spy = price_cache["SPY"]
        except Exception:
            px, spy = pd.Series(dtype=float), pd.Series(dtype=float)
        result = row.to_dict()
        entry = _on_or_after(px, start)
        bentry = _on_or_after(spy, start)
        for horizon in (30, 90, 180):
            label = f"{horizon}d"
            stock_exit = _on_or_after(px, start + pd.Timedelta(days=horizon))
            spy_exit = _on_or_after(spy, start + pd.Timedelta(days=horizon))
            if entry and bentry and stock_exit and spy_exit:
                stock_ret = stock_exit[1] / entry[1] - 1
                spy_ret = spy_exit[1] / bentry[1] - 1
                result[f"stock_{label}"] = stock_ret
                result[f"spy_{label}"] = spy_ret
                result[f"excess_{label}"] = stock_ret - spy_ret
            else:
                result[f"stock_{label}"] = None
                result[f"spy_{label}"] = None
                result[f"excess_{label}"] = None
        results.append(result)
    return pd.DataFrame(results)


def backtest_summary(results):
    rows = []
    for h in (30, 90, 180):
        x = pd.to_numeric(results.get(f"excess_{h}d", pd.Series(dtype=float)), errors="coerce").dropna()
        rows.append({"horizon": f"{h} days", "n": len(x), "average_excess": x.mean() if len(x) else None,
                     "median_excess": x.median() if len(x) else None,
                     "win_rate": (x > 0).mean() if len(x) else None,
                     "losses": int((x <= 0).sum()) if len(x) else 0})
    return pd.DataFrame(rows)


def save_results(purchases, results, db_path=DB_PATH):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    keep = ["ACCESSION_NUMBER", "NONDERIV_TRANS_SK", "TRADE_DATE", "FILING_DATE_PARSED", "TICKER",
            "ISSUERNAME", "INSIDER_ID", "RPTOWNERNAME", "ROLE_TEXT", "IS_CEO_CFO", "SHARES", "PRICE", "DOLLARS"]
    stored_purchases = purchases[[c for c in keep if c in purchases.columns]].copy()
    with sqlite3.connect(db_path) as con:
        stored_purchases.to_sql("purchases", con, if_exists="replace", index=False)
        results.to_sql("clusters", con, if_exists="replace", index=False)
        backtest_summary(results).to_sql("backtest_summary", con, if_exists="replace", index=False)
