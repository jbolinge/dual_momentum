# dm - Dual Momentum Calculator

A CLI tool that implements the Dual Momentum investment strategy, scoring VOO (US equities) against VXUS (International equities) on trailing 1/3/6-month total returns as of the day you run it, and rotating to VGIT (intermediate treasuries) when neither clears the risk-free rate.

## The Strategy

This tool is inspired by Gary Antonacci's **Dual Momentum Investing** (2015), a groundbreaking approach that combines relative momentum (comparing assets against each other) with absolute momentum (comparing assets against a risk-free benchmark). The strategy seeks to capture upside during bull markets while rotating to safety during downturns.

The specific implementation reproduces [Portfolio Visualizer](https://www.portfoliovisualizer.com/)'s **Dual Momentum Model**, in the spirit of the **Accelerating Dual Momentum** methodology from [Engineered Portfolio](https://engineeredportfolio.com/2018/05/02/accelerating-dual-momentum-investing/).

### How It Works

1. **Anchor on the latest close.** Each run evaluates the rule at the most recent close on or before the run date (shared by both funds), so it can be run any day — weekly, for example.
2. **Score each equity fund.** The momentum score is the weighted average of dividend-adjusted (total return) trailing returns over 1, 3, and 6 months, weighted **33% / 33% / 34%**. An N-month return runs from the close on (or the last trading day before) the same calendar day N months earlier to the anchor close — run on Tuesday October 6 with Monday's close as the anchor, the 1-month window is September 5 → October 5, so the base is the Friday September 4 close.
3. **Relative momentum.** The higher-scoring equity fund wins.
4. **Absolute momentum.** If that winner's score is below the risk-free score — the 3-month Treasury bill return compounded over the same windows — the model holds VGIT instead.

The model is always 100% in exactly one of VOO, VXUS, or VGIT. The rules-based approach removes emotional decision-making from the investment process, replacing gut feelings with systematic, repeatable analysis.

**Month ends.** When the anchor is a month's final close (the month has ended, or only weekends and holidays remain in it), the windows snap to prior month ends: a September 30 anchor measures from August 31, June 30, and March 31. On those days the result is exactly Portfolio Visualizer's month-end signal (see `--month-end` below).

## Installation

```bash
uv sync
```

## Usage

```bash
uv run dm
```

Example output:

```
Dual Momentum Analysis
As of: 2026-10-05 (latest close, trailing windows)
Windows from: 1M 2026-09-05, 3M 2026-07-05, 6M 2026-04-05
==============================================

VOO:
  1-Month:    0.87%
  3-Month:    4.28%
  6-Month:   18.78%
  Score:      8.08%

VXUS:
  1-Month:   -2.72%
  3-Month:    1.37%
  6-Month:   11.50%
  Score:      3.47%

Risk-free (3-month T-bill):
  1-Month:    0.31%
  3-Month:    0.94%
  6-Month:    1.85%
  Score:      1.04%

==============================================
Relative momentum: VOO 8.08% beats VXUS 3.47%
Absolute momentum: VOO 8.08% clears the risk-free 1.04% -> stay in the market
Signal: VOO (as of 2026-10-05)
```

The `Signal:` line is stable and greppable:

```bash
uv run dm | grep '^Signal:'
```

`Windows from:` shows the calendar start date of each lookback; each base is
the latest close on or before that date.

### `--month-end`: Portfolio Visualizer's month-end signal

```bash
uv run dm --month-end
```

Evaluates the rule only at the last completed month-end close, with
month-end-to-month-end windows (header: `month-end close`; signal line:
`hold from`). This is Portfolio Visualizer's own convention and the mode the
`backtest/` suite validates against PV's trade history. A mid-month run reports
the prior month end, so a run on October 6 reports September 30. On a month's
last calendar day it reports that month only after 4:15pm ET, once the final
close has posted.

The default trailing mode is a weekly-run extension of that methodology: same
weights, same risk-free construction, same decision rule, but measured on
windows ending at the latest close. Away from month ends its returns will not
match PV's (PV publishes month-end values only), and the backtest's parity
claim covers the month-end mode.

### Caveats

- **Today's close counts only once it has posted.** Before 4:15pm New York
  time the run is dated the previous day, so a live mid-session quote is never
  mistaken for a close. Run after 4:15pm ET to include today's close.
- **Data gaps fail loudly.** If the latest shared close, or the latest close on
  or before a window's start date, is more than 10 days old, the run raises an
  error rather than silently reporting stale or stretched windows.
- **Lagging data never snaps.** The month-end snapping applies only when no
  series has a later bar in the anchor's month, so one fund missing the
  month's final bar yields plain trailing windows, not a mislabeled month-end
  signal.

## Configuration

Create a `.env` file:

```
FRED_API_KEY=your_api_key_here
THETADATA_BASE_URL=http://127.0.0.1:25503
```

- **FRED** — free key from the [Federal Reserve Bank of St. Louis](https://fred.stlouisfed.org/docs/api/api_key.html). Used for the 3-month Treasury bill rate (series `DTB3`).
- **ThetaData** — the Theta Terminal must be running locally; `THETADATA_BASE_URL` points at it (no API key). Used as the primary source for ETF closes. If the Terminal is unreachable or returns an error, the tool automatically falls back to yfinance and prints a warning to stderr.

Momentum is measured on **total return**, but ThetaData's closes are raw (neither split- nor dividend-adjusted), and its corporate-action endpoints need a paid plan. The tool therefore fetches dividends and splits from yfinance (`auto_adjust=False`) and adjusts the closes locally. The yfinance fallback uses `auto_adjust=True` directly.

Completeness guard: ThetaData posts a day's bar around 17:15 ET, an hour after the tool treats a close as posted (16:15 ET). If Yahoo has a session that ThetaData lacks, ThetaData's data is treated as incomplete and the run falls back to yfinance, so a run that evening never anchors one session early.

The tool fetches each ticker's full history window in a single request, so a run makes **2 ThetaData requests** of at most 365 days each. Any ThetaData stock plan is enough:

| Plan | EOD history from | Concurrent requests | Dividends and splits |
| --- | --- | --- | --- |
| FREE | 2023-06 | 1 (20 per minute) | No |
| VALUE | 2021-01 | 2 | No |

VALUE also unlocks intraday data, which the tool does not use. ThetaData's dividend and split endpoints start at the STANDARD plan, so on FREE and VALUE alike those come from yfinance.

## Development

```bash
# Run unit tests
uv run pytest -m "not integration"

# Run integration tests (calls real APIs)
uv run pytest -m integration

# Run all tests
uv run pytest
```

## References

- Portfolio Visualizer — Dual Momentum Model (the parity target; see `Model_Backtest_*.pdf` and `backtest/`)
- Antonacci, Gary. *Dual Momentum Investing: An Innovative Strategy for Higher Returns with Lower Risk*. McGraw-Hill, 2015.
- [Accelerating Dual Momentum Investing](https://engineeredportfolio.com/2018/05/02/accelerating-dual-momentum-investing/) - Engineered Portfolio

## License

GPL-3.0-or-later
