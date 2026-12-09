# Cluster Buys

A small Streamlit app that finds periods when three or more distinct company insiders report open-market purchases of their own company’s stock within 14 calendar days. It compares forward stock returns with SPY and keeps the underlying records in SQLite.

## Problem

The app turns quarterly SEC Form 3/4/5 insider data into inspectable cluster events. It is an exploratory screen, not investment advice or a signal recommendation.

## Dataset

The pipeline downloads the latest eight quarters posted on the SEC’s [Insider Transactions Data Sets](https://www.sec.gov/data-research/sec-markets-data/insider-transactions-data-sets) page (currently 2024 Q4 through 2026 Q3). It joins `SUBMISSION`, `REPORTINGOWNER`, and `NONDERIV_TRANS` on `ACCESSION_NUMBER`. Only non-derivative transactions with transaction code `P` and acquired/disposed code `A` are included. The SEC describes these archives as as-filed data and warns they may contain discrepancies. Prices are adjusted daily closes from Yahoo Finance via `yfinance`, with SPY as the benchmark.

## Method

A cluster is a 14-calendar-day window for one ticker with at least three distinct reporting-owner CIKs. The pipeline scans forward and does not create overlapping cluster events for the same ticker; after detecting a window, it skips the remaining trade dates inside that window. Purchase value is shares multiplied by the reported per-share price. A CEO/CFO flag is inferred from the reported owner title or relationship text. The displayed score combines percentile ranks of total purchase dollars (50%), insider count (35%), and an indicator for CEO/CFO participation (15%); it is a ranking aid, not a predictive probability.

Forward returns start at the first available trading close on or after the cluster’s first transaction date. The horizon is 30, 90, or 180 calendar days, measured at the first available close on or after the horizon date. Excess return is stock return minus SPY return over matching dates. Unavailable stock or SPY observations are omitted at that horizon and shown in its sample size.

## Results

The following table is populated from the actual run against the eight SEC archives and yfinance. It reports all observations with valid stock and SPY prices, including non-winning outcomes.

| Horizon | N | Average excess return | Median excess return | Win rate | Non-winning cases |
| --- | ---: | ---: | ---: | ---: | ---: |
| 30 days | 2,099 | 4.81% | 1.12% | 54.60% | 953 |
| 90 days | 2,054 | 3.11% | -1.28% | 46.59% | 1,097 |
| 180 days | 1,857 | 4.33% | -4.04% | 43.89% | 1,042 |

Measured on 2026-12-09 from the eight archives listed above: 60,877 qualifying purchase rows produced 2,361 cluster events. N varies by horizon because yfinance had no usable prices for some symbols or observation dates. No return figures are estimated or filled with example data; the exact values and run timestamp are saved in `run_summary.json`.

## How to run

Python 3.10 or newer is recommended.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# Optional, to open the analysis notebook locally:
pip install jupyter
export SEC_USER_AGENT='ClusterBuys research Your Name <you@example.com>'
python -m src.run_pipeline
streamlit run app.py
```

`SEC_USER_AGENT` is required for SEC downloads. On Streamlit Community Cloud, add it under **App settings → Secrets** as a string, for example:

```toml
SEC_USER_AGENT = "ClusterBuys research Your Name <you@example.com>"
```

The checked-in `data/cluster_buys.sqlite` and `run_summary.json` contain the real-data run. To rebuild, the pipeline downloads up to eight SEC ZIP archives, obtains Yahoo Finance prices, and rewrites the database. The app can then be deployed with `app.py` as the entry point. Keep the database file in the deployment workspace if you want to avoid rebuilding it on every cold start; Streamlit Community Cloud’s local filesystem is not durable across rebuilds. Re-run `python -m src.run_pipeline --refresh` to update inputs and results.

The SQLite file keeps analysis fields only and omits reporting-owner street and mailing-address columns. The checked-in database lets the Streamlit app start without a first-run data download; SEC_USER_AGENT is still required when rebuilding. The interactive table is sortable. Its sidebar filters by insider count, purchase dollars, and cluster date. Selecting a row shows price history with reported purchase dates marked. The back-test page shows average and median excess return, win rate, sample size, and non-winning case count.

## Limitations

- **Survivorship and ticker history:** the SEC archives identify issuers by filing-time ticker; yfinance may omit delisted securities or fail to map historical tickers. Missing matches reduce the measured sample and may bias results.
- **Small samples:** the latest eight quarters provide limited history, and longer horizons have fewer complete observations. Report N beside every statistic.
- **Event timing / look-ahead:** transaction dates can precede Form 4 filing dates and public disclosure. The simple back-test uses trade dates, not when investors could first have acted on the filing.
- **As-filed inputs:** amendments, delayed filings, errors, and inconsistent reported values can affect owner counts and dollar totals. The SEC dataset is not a substitute for the original filings.
- **Method assumptions:** CEO/CFO participation depends on text matching; transaction values use reported shares times reported per-share prices; overlapping qualifying windows are not emitted as separate events. The yfinance auto-adjusted close series incorporates split and distribution adjustments; the study omits transaction costs, taxes, slippage, and risk adjustment.
- **No causality:** descriptive excess returns do not show that insider purchases caused subsequent returns.

## Resume bullet

Built a Python/Streamlit insider-buy cluster screener that joins SEC Form 4 tables, ranks 14-day multi-insider purchase events, and measures forward returns versus SPY with a reproducible SQLite-backed workflow.
