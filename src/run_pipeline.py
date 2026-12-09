import argparse, json
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd
from .pipeline import DATA_DIR, QUARTERS, download_quarters, load_purchases, detect_clusters, calculate_backtests, backtest_summary, save_results


def main():
    parser = argparse.ArgumentParser(description="Build the SEC insider cluster-buy database.")
    parser.add_argument("--refresh", action="store_true", help="redownload SEC archives before calculating")
    args = parser.parse_args()
    if args.refresh:
        for q in QUARTERS:
            p = DATA_DIR / f"{q}_form345.zip"
            if p.exists(): p.unlink()
    download_quarters()
    print("Loading SEC purchase records...", flush=True)
    purchases = load_purchases()
    print(f"Purchase rows: {len(purchases):,}", flush=True)
    clusters = detect_clusters(purchases)
    print(f"Detected clusters: {len(clusters):,}; fetching adjusted price histories...", flush=True)
    results = calculate_backtests(clusters)
    save_results(purchases, results)
    summary = backtest_summary(results)
    rows=[]
    for _, r in summary.iterrows():
        rows.append({"horizon":r.horizon,"n":int(r.n),"average_excess":None if pd.isna(r.average_excess) else float(r.average_excess),"median_excess":None if pd.isna(r.median_excess) else float(r.median_excess),"win_rate":None if pd.isna(r.win_rate) else float(r.win_rate),"non_winning_cases":int(r.losses)})
    payload={"run_at_utc":datetime.now(timezone.utc).isoformat(),"quarters":QUARTERS,"purchase_rows":len(purchases),"cluster_count":len(results),"backtest":rows,"database":"data/cluster_buys.sqlite"}
    (DATA_DIR.parent / "run_summary.json").write_text(json.dumps(payload,indent=2)+"\n")
    print(summary.to_string(index=False), flush=True)
    print(f"Saved {DATA_DIR / 'cluster_buys.sqlite'} and run_summary.json", flush=True)

if __name__ == "__main__": main()
