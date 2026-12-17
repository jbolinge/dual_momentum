"""Data fetching from ThetaData (primary), yfinance (fallback), and FRED.

ThetaData's EOD closes are raw, so the primary path adjusts them to total
return with Yahoo's dividends and splits (ThetaData's corporate-action
endpoints need a paid plan).
"""

import math
import os
import warnings
from datetime import date, timedelta
from typing import NamedTuple

import requests
import yfinance as yf
from dotenv import load_dotenv
from fredapi import Fred

_TWELVEDATA_URL = "https://api.twelvedata.com/time_series"
_THETADATA_DEFAULT_BASE_URL = "http://127.0.0.1:25503"
_REQUEST_TIMEOUT_SECONDS = 10


class ThetaDataFallbackWarning(UserWarning):
    """Emitted when a price lookup falls back from ThetaData to yfinance."""


class CorporateActions(NamedTuple):
    """Yahoo's dividends and splits for a range, plus the sessions it has.

    Dividends are per share on Yahoo's split-adjusted basis; a split's ratio is
    new shares per old share (2.0 for a 2-for-1).
    """

    dividends: list[tuple[date, float]]
    splits: list[tuple[date, float]]
    sessions: list[date]


# Module-level latch: once a fallback warning has fired this process, stay silent.
_fallback_warned = False


def _reset_fallback_warning() -> None:
    """Reset the fallback-warning latch (for tests)."""
    global _fallback_warned
    _fallback_warned = False


def _get_price_history_twelvedata(
    symbol: str, start_date: date, end_date: date
) -> list[tuple[date, float]]:
    """Fetch daily close bars from TwelveData for `symbol` in [start_date, end_date].

    Closes are dividend- and split-adjusted (`adjust=all`), i.e. total return.
    TwelveData's default is `adjust=splits`, which drops dividends and
    understates momentum lookbacks.

    Raises:
        ValueError: if TWELVEDATA_API_KEY is unset or the response has no bars.
        RuntimeError: if the API returns a JSON error body.
        requests.RequestException: on network or HTTP errors.
    """
    load_dotenv()
    api_key = os.getenv("TWELVEDATA_API_KEY")
    if not api_key:
        raise ValueError("TWELVEDATA_API_KEY not found in environment")

    response = requests.get(
        _TWELVEDATA_URL,
        params={
            "symbol": symbol,
            "interval": "1day",
            "start_date": start_date.isoformat(),
            # TwelveData's end_date is exclusive; ask for the next day so
            # end_date's own bar is included.
            "end_date": (end_date + timedelta(days=1)).isoformat(),
            "adjust": "all",
            "apikey": api_key,
        },
        timeout=_REQUEST_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    payload = response.json()

    if payload.get("status") == "error":
        raise RuntimeError(
            f"TwelveData API error: {payload.get('message', 'unknown error')}"
        )

    values = payload.get("values", [])
    if not values:
        raise ValueError(f"No price data found for {symbol}")

    bars = [(date.fromisoformat(v["datetime"][:10]), float(v["close"])) for v in values]
    return [bar for bar in bars if start_date <= bar[0] <= end_date]


def _thetadata_base_url() -> str:
    """THETADATA_BASE_URL from the environment, without a trailing slash."""
    load_dotenv()
    base_url = os.getenv("THETADATA_BASE_URL") or _THETADATA_DEFAULT_BASE_URL
    return base_url.rstrip("/")


def _get_price_history_thetadata(
    symbol: str, start_date: date, end_date: date
) -> list[tuple[date, float]]:
    """Fetch raw daily closes from ThetaData for `symbol` in [start_date, end_date].

    Closes are NOT adjusted for splits or dividends. Both request dates are
    inclusive, and a bar's session date is its `created` timestamp's date.

    Raises:
        RuntimeError: on a non-200 response, with the server's plain-text message.
        ValueError: if no bars fall in the range.
        requests.RequestException: on network errors.
    """
    response = requests.get(
        f"{_thetadata_base_url()}/v3/stock/history/eod",
        params={
            "symbol": symbol,
            "start_date": start_date.strftime("%Y%m%d"),
            "end_date": end_date.strftime("%Y%m%d"),
            "format": "json",
        },
        timeout=_REQUEST_TIMEOUT_SECONDS,
    )
    if response.status_code != 200:
        raise RuntimeError(
            f"ThetaData HTTP {response.status_code}: {response.text.strip()}"
        )

    bars = sorted(
        (date.fromisoformat(row["created"][:10]), float(row["close"]))
        for row in response.json().get("response", [])
    )
    bars = [bar for bar in bars if start_date <= bar[0] <= end_date]
    if not bars:
        raise ValueError(f"No price data found for {symbol}")
    return bars


def _get_corporate_actions_yfinance(
    symbol: str, start_date: date, end_date: date
) -> CorporateActions:
    """Fetch Yahoo's dividends, splits and session dates in [start_date, end_date].

    Raises:
        ValueError: if Yahoo returns no history. An outage must not pass for
            "no dividends", which would silently price momentum on raw closes.
    """
    history = yf.Ticker(symbol).history(
        start=start_date, end=end_date + timedelta(days=1), auto_adjust=False
    )
    if history.empty:
        raise ValueError(f"No Yahoo history found for {symbol}")

    days = [ts.date() for ts in history.index.tz_localize(None)]
    return CorporateActions(
        dividends=[
            (day, float(amount))
            for day, amount in zip(days, history["Dividends"])
            if amount > 0
        ],
        splits=[
            (day, float(ratio))
            for day, ratio in zip(days, history["Stock Splits"])
            if ratio > 0
        ],
        sessions=[day for day, close in zip(days, history["Close"].notna()) if close],
    )


def total_return_closes(
    bars: list[tuple[date, float]],
    dividends: list[tuple[date, float]],
    splits: list[tuple[date, float]],
) -> list[tuple[date, float]]:
    """Adjust ascending raw closes for splits, then dividends (total return).

    Each split divides every earlier close by its ratio. Each dividend then
    multiplies every close before its ex-date by P / (P + dividend), where P is
    the last split-adjusted close before the ex-date; a dividend with no
    earlier bar has no effect. This is TwelveData's `adjust=all` convention;
    Yahoo's 1 - dividend / P differs by about (dividend / P)^2, up to ~3 bps on
    VXUS's December dividends.
    """
    split_adjusted = [
        (day, close / math.prod(r for ex, r in splits if day < ex))
        for day, close in bars
    ]

    factors = []
    for ex_date, amount in dividends:
        earlier = [close for day, close in split_adjusted if day < ex_date]
        if earlier:
            factors.append((ex_date, earlier[-1] / (earlier[-1] + amount)))

    return [
        (day, close * math.prod(f for ex, f in factors if day < ex))
        for day, close in split_adjusted
    ]


def _get_total_return_history_thetadata(
    symbol: str, start_date: date, end_date: date
) -> list[tuple[date, float]]:
    """ThetaData closes adjusted to total return with Yahoo's corporate actions.

    Raises:
        ValueError: if Yahoo has a session later than ThetaData's last bar.
            ThetaData posts its EOD bar around 17:15 ET, an hour after the CLI
            treats closes as posted; using its data before then would anchor
            the signal one session early.
    """
    bars = _get_price_history_thetadata(symbol, start_date, end_date)
    actions = _get_corporate_actions_yfinance(symbol, start_date, end_date)

    last_bar = bars[-1][0]
    missing = [day for day in actions.sessions if day > last_bar]
    if missing:
        raise ValueError(
            f"ThetaData has no {symbol} bar for {missing[-1]} (latest is {last_bar})"
        )

    return total_return_closes(bars, actions.dividends, actions.splits)


def _get_price_history_yfinance(
    symbol: str, start_date: date, end_date: date
) -> list[tuple[date, float]]:
    """Fetch daily close bars from yfinance for `symbol` in [start_date, end_date].

    Closes are dividend- and split-adjusted (`auto_adjust=True`), i.e. total
    return, matching the adjusted ThetaData primary path.

    The end_date is inclusive from the caller's perspective — yfinance's
    `history()` treats `end` as exclusive, so we add one day internally.
    """
    ticker = yf.Ticker(symbol)
    history = ticker.history(
        start=start_date, end=end_date + timedelta(days=1), auto_adjust=True
    )

    if history.empty:
        raise ValueError(f"No price data found for {symbol}")

    history.index = history.index.tz_localize(None)
    return [
        (ts.date(), float(close)) for ts, close in zip(history.index, history["Close"])
    ]


def _call_with_fallback(primary, fallback):
    """Run `primary()`; on any exception, warn once per process and run `fallback()`."""
    global _fallback_warned
    try:
        return primary()
    except Exception as primary_error:
        if not _fallback_warned:
            warnings.warn(
                f"ThetaData unavailable ({primary_error}); using yfinance fallback",
                ThetaDataFallbackWarning,
                stacklevel=3,
            )
            _fallback_warned = True
        return fallback()


def get_price_history(
    symbol: str, start_date: date, end_date: date
) -> list[tuple[date, float]]:
    """Fetch daily close bars for a symbol in [start_date, end_date].

    Both sources return dividend- and split-adjusted (total return) closes.
    Tries ThetaData first; on any failure, warns and falls back to yfinance.
    """
    return _call_with_fallback(
        lambda: _get_total_return_history_thetadata(symbol, start_date, end_date),
        lambda: _get_price_history_yfinance(symbol, start_date, end_date),
    )


def get_tbill_rates(start_date: date, end_date: date) -> list[tuple[date, float]]:
    """Fetch the 3-month Treasury bill rate from FRED for [start_date, end_date].

    Series DTB3 (3-Month Treasury Bill Secondary Market Rate, daily) is the
    risk-free benchmark for absolute momentum. Holidays come back as NaN and
    are dropped.

    Returns:
        Ascending (date, annualized rate as decimal) pairs, e.g. 0.0525 for 5.25%.
    """
    load_dotenv()
    api_key = os.getenv("FRED_API_KEY")

    if not api_key:
        raise ValueError("FRED_API_KEY not found in environment")

    fred = Fred(api_key=api_key)
    series = fred.get_series("DTB3", start_date, end_date).dropna()

    if series.empty:
        raise ValueError(
            f"No T-bill rate data found between {start_date} and {end_date}"
        )

    # FRED returns rates as percentages (e.g., 5.25), convert to decimals.
    return [(timestamp.date(), float(rate) / 100) for timestamp, rate in series.items()]
