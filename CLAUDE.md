# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

`dm` is a CLI application built on Portfolio Visualizer's Dual Momentum Model for the user's live tickers. Each run scores VOO (US) and VXUS (International) on the weighted average of their trailing 1, 3, and 6 month total returns as of the latest close, compares the winner against the 3-month Treasury bill return over the same windows, and prints the single ticker to hold — VOO, VXUS, or VGIT (intermediate treasuries) when equity momentum is below the risk-free rate. The user runs it weekly and shifts 25% of the portfolio toward the signal each week, so the default mode must reflect the run date, not the last month end.

## Commands

```bash
# Install dependencies
uv sync

# Run the CLI
uv run dm

# PV's month-end signal (last completed month end, month-end-to-month-end windows)
uv run dm --month-end

# Run unit tests only (fast, no external API calls)
uv run pytest -m "not integration"

# Run integration tests only (calls real APIs)
uv run pytest -m integration

# Run all tests
uv run pytest

# Run a single test
uv run pytest tests/test_file.py::test_function_name -v
```

## Architecture

```
src/dm/
├── cli.py          # Entry point, fetch orchestration, output formatting
├── data.py         # Data fetching (ThetaData primary, yfinance corporate actions + fallback, FRED)
└── signals.py      # Pure signal engine: trailing/month-end windows, scores, decision rule
tests/
└── ...             # Mirror structure of src/dm/
```

### Data Flow

1. `cli.py` fetches ~8 months of daily closes for VOO and VXUS (one request each) plus the DTB3 rate series, then hands them to the signal engine (`compute_signal_trailing` by default, `compute_signal` with `--month-end`)
2. `data.py` fetches raw ThetaData closes and adjusts them locally to total return with Yahoo's dividends and splits (falling back to yfinance `auto_adjust=True` on any failure), and the 3-month T-bill series from FRED (DTB3)
3. `signals.py` anchors on the latest shared close (or, with `--month-end`, the latest completed month end), computes 1/3/6-month total returns, weights them 33/33/34, and applies the dual-momentum rule

### Key Design Decisions

- **PV parity**: The methodology mirrors Portfolio Visualizer's Dual Momentum Model as documented in `Model_Backtest_20260725202812.pdf`; `backtest/` validates the month-end engine (`compute_signal` + `accumulate_rf_returns`) against PV's own trade history. Parity is defined on month ends only
- **Trailing windows (default)**: Anchor = the earlier of the two series' latest closes on or before today. An N-month window starts on the same calendar day N months before the anchor (`relativedelta`, clamped to shorter months); its base is the latest close on or before that date, and a base more than 10 days stale raises instead of stretching the window. Mid-month results will not match PV's published numbers — that is expected
- **Month-end snapping**: When the anchor is its month's final close (`is_month_end_anchor`: no series has a later bar that month, and either the month has ended by `today` or no trading weekday remains after the anchor — weekends, Good Friday and Memorial Day excluded, the only holidays that can fall in a month's final days), window starts snap to prior months' last calendar days (Sep 30 → Aug 31, not Aug 30). This makes the trailing engine reproduce `compute_signal` exactly on month-end closes; a test enforces it
- **`--month-end` mode**: Signals evaluated only at end-of-month closes and held the following month. Month M becomes eligible once its last calendar day arrives, so a mid-July run anchors on June 30. `session_date` keeps a month's last calendar day from qualifying before 4:15pm ET; without it (e.g. an explicit `today`), a pre-close run on that day would anchor on the second-to-last trading day (~3% historical signal-flip risk)
- **Total return required**: Momentum is computed on dividend-adjusted closes. ThetaData's EOD closes are raw and its corporate-action endpoints need a paid plan, so `total_return_closes` puts closes on a split-adjusted basis, then scales every close before each ex-date by `P / (P + dividend)`, where P is the last split-adjusted close before the ex-date (Yahoo's `auto_adjust` uses `1 - dividend / P`, up to ~3 bps different on VXUS). Dividends and splits come from yfinance (`auto_adjust=False`); an empty Yahoo history raises rather than meaning "no dividends"
- **Weighting**: 1, 3, and 6 month lookbacks weighted 33% / 33% / 34% (PV's weights), not equal thirds
- **Risk-free rate**: FRED DTB3 (3-month T-bill). The window is split into one-month steps matching the equity windows; each step earns the annual rate observed on or before the step's start date divided by 12, and window returns compound the steps (`trailing_rf_returns`). At month ends this is PV's convention: month m earns the rate observed at the end of month m-1
- **Decision rule**: Relative momentum picks the higher-scoring equity fund; absolute momentum swaps into VGIT only when that winner's score is strictly below the risk-free score
- **Tiebreakers**: Equal equity scores prefer VOO; a winner tied with the risk-free score stays in equities
- **Missing data handling**: If no observation exists for a target date, use the most recent data prior to that date
- **Run date**: `main` dates a run with `session_date` — today after 4:15pm America/New_York, else yesterday — so a provider's live in-progress bar is never priced as a close. Tests pass `today` explicitly
- **Date bounds**: ThetaData's `start_date`/`end_date` are both inclusive and a bar's session date is its `created` date; yfinance's `end` is exclusive and gets a +1 day. Both are filtered to `[start, end]`
- **ThetaData plan limits**: The user is on the stock VALUE plan (EOD history from 2021-01, 2 concurrent requests, intraday data that `dm` does not use), but the code stays within FREE (EOD only, history from 2023-06, 1 concurrent request, 20 requests/minute). Both cap a request at 365 days, and both return 403 for `/v3/corporate_action/dividend` and `/split`, which need STANDARD — hence the Yahoo corporate actions. A run makes two sequential requests (VOO, VXUS). The Theta Terminal must be running; its base URL is `THETADATA_BASE_URL`
- **Completeness guard**: ThetaData posts its EOD bar at about 17:15 ET, but `cli.py` treats closes as posted at 16:15 ET. If Yahoo has a session that ThetaData lacks (latest or mid-range), ThetaData is treated as incomplete and the fallback fires, so `--month-end` on a month's last evening cannot silently anchor one session early and a hole cannot shift a window's base
- **Staleness guards**: the trailing anchor must be within 10 days of the run date, and each base close within 10 days of its window start; otherwise `ValueError`

## Environment

Requires `.env` file with:
```
FRED_API_KEY=your_api_key_here
THETADATA_BASE_URL=http://127.0.0.1:25503
```

## Development Approach

This project follows test-driven development (TDD). Write tests first, expect them to fail, then implement code to pass tests.
