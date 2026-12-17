"""Tests for data fetching."""

from datetime import date
from unittest.mock import Mock, patch

import pandas as pd
import pytest
import requests

from dm.data import (
    CorporateActions,
    ThetaDataFallbackWarning,
    _get_corporate_actions_yfinance,
    _get_price_history_thetadata,
    _get_price_history_twelvedata,
    _get_price_history_yfinance,
    _get_total_return_history_thetadata,
    get_price_history,
    get_tbill_rates,
    total_return_closes,
)


class TestGetTBillRates:
    """Tests for `get_tbill_rates` — the FRED DTB3 3-month T-bill series."""

    def _patched_fred(self, mock_fred_class, series):
        mock_fred = Mock()
        mock_fred_class.return_value = mock_fred
        mock_fred.get_series.return_value = series
        return mock_fred

    @patch("dm.data.Fred")
    @patch("dm.data.load_dotenv")
    @patch("dm.data.os.getenv")
    def test_returns_dated_decimal_rates(
        self, mock_getenv, _mock_load_dotenv, mock_fred_class
    ):
        mock_getenv.return_value = "fake_api_key"
        self._patched_fred(
            mock_fred_class,
            pd.Series(
                [5.25, 5.30, 5.28],
                index=pd.to_datetime(["2024-01-08", "2024-01-09", "2024-01-10"]),
            ),
        )

        rates = get_tbill_rates(date(2024, 1, 1), date(2024, 1, 10))

        assert rates == [
            (date(2024, 1, 8), pytest.approx(0.0525)),
            (date(2024, 1, 9), pytest.approx(0.0530)),
            (date(2024, 1, 10), pytest.approx(0.0528)),
        ]

    @patch("dm.data.Fred")
    @patch("dm.data.load_dotenv")
    @patch("dm.data.os.getenv")
    def test_requests_dtb3_over_the_window(
        self, mock_getenv, _mock_load_dotenv, mock_fred_class
    ):
        """PV's risk-free benchmark is the 3-month T-bill, not the 1-month."""
        mock_getenv.return_value = "fake_api_key"
        mock_fred = self._patched_fred(
            mock_fred_class,
            pd.Series([5.25], index=pd.to_datetime(["2024-01-10"])),
        )

        get_tbill_rates(date(2023, 6, 1), date(2024, 1, 10))

        args, _kwargs = mock_fred.get_series.call_args
        assert args[0] == "DTB3"
        assert args[1] == date(2023, 6, 1)
        assert args[2] == date(2024, 1, 10)

    @patch("dm.data.Fred")
    @patch("dm.data.load_dotenv")
    @patch("dm.data.os.getenv")
    def test_drops_nan_observations(
        self, mock_getenv, _mock_load_dotenv, mock_fred_class
    ):
        """FRED marks market holidays as NaN."""
        mock_getenv.return_value = "fake_api_key"
        self._patched_fred(
            mock_fred_class,
            pd.Series(
                [5.25, float("nan"), 5.28],
                index=pd.to_datetime(["2024-01-08", "2024-01-09", "2024-01-10"]),
            ),
        )

        rates = get_tbill_rates(date(2024, 1, 1), date(2024, 1, 10))

        assert [d for d, _ in rates] == [date(2024, 1, 8), date(2024, 1, 10)]

    @patch("dm.data.Fred")
    @patch("dm.data.load_dotenv")
    @patch("dm.data.os.getenv")
    def test_raises_when_api_key_missing(
        self, mock_getenv, _mock_load_dotenv, mock_fred_class
    ):
        mock_getenv.return_value = None

        with pytest.raises(ValueError, match="FRED_API_KEY"):
            get_tbill_rates(date(2024, 1, 1), date(2024, 1, 10))

        mock_fred_class.assert_not_called()

    @patch("dm.data.Fred")
    @patch("dm.data.load_dotenv")
    @patch("dm.data.os.getenv")
    def test_raises_on_empty_series(
        self, mock_getenv, _mock_load_dotenv, mock_fred_class
    ):
        mock_getenv.return_value = "fake_api_key"
        self._patched_fred(mock_fred_class, pd.Series(dtype=float))

        with pytest.raises(ValueError, match="No T-bill rate data"):
            get_tbill_rates(date(2024, 1, 1), date(2024, 1, 10))

    @patch("dm.data.Fred")
    @patch("dm.data.load_dotenv")
    @patch("dm.data.os.getenv")
    def test_raises_when_every_observation_is_nan(
        self, mock_getenv, _mock_load_dotenv, mock_fred_class
    ):
        mock_getenv.return_value = "fake_api_key"
        self._patched_fred(
            mock_fred_class,
            pd.Series(
                [float("nan"), float("nan")],
                index=pd.to_datetime(["2024-01-08", "2024-01-09"]),
            ),
        )

        with pytest.raises(ValueError, match="No T-bill rate data"):
            get_tbill_rates(date(2024, 1, 1), date(2024, 1, 10))


def _td_response(values: list[dict] | None = None, body: dict | None = None) -> Mock:
    """Build a mock `requests.Response` for TwelveData."""
    resp = Mock(status_code=200)
    if body is not None:
        resp.json.return_value = body
    else:
        resp.json.return_value = {"meta": {"symbol": "VOO"}, "values": values or []}
    resp.raise_for_status = Mock()
    return resp


class TestGetPriceHistoryTwelveData:
    """Tests for `_get_price_history_twelvedata` — the wide-window TwelveData fetcher."""

    @patch("dm.data.requests.get")
    @patch("dm.data.os.getenv")
    def test_returns_list_of_bars(self, mock_getenv, mock_get):
        mock_getenv.return_value = "fake_key"
        mock_get.return_value = _td_response(
            values=[
                {"datetime": "2024-01-10", "close": "102.00"},
                {"datetime": "2024-01-09", "close": "101.00"},
                {"datetime": "2024-01-08", "close": "100.00"},
            ],
        )

        bars = _get_price_history_twelvedata("VOO", date(2024, 1, 1), date(2024, 1, 10))

        assert sorted(bars) == [
            (date(2024, 1, 8), 100.0),
            (date(2024, 1, 9), 101.0),
            (date(2024, 1, 10), 102.0),
        ]

    @patch("dm.data.requests.get")
    @patch("dm.data.os.getenv")
    def test_sends_start_and_end_date_params(self, mock_getenv, mock_get):
        mock_getenv.return_value = "fake_key"
        mock_get.return_value = _td_response(
            values=[{"datetime": "2024-06-10", "close": "500.00"}],
        )

        _get_price_history_twelvedata("VOO", date(2024, 1, 10), date(2024, 6, 10))

        args, kwargs = mock_get.call_args
        assert args[0] == "https://api.twelvedata.com/time_series"
        params = kwargs["params"]
        assert params["symbol"] == "VOO"
        assert params["interval"] == "1day"
        assert params["apikey"] == "fake_key"
        assert params["start_date"] == "2024-01-10"
        # TwelveData's end_date is exclusive; ask for the day after so the
        # caller's end date is included.
        assert params["end_date"] == "2024-06-11"

    @patch("dm.data.requests.get")
    @patch("dm.data.os.getenv")
    def test_drops_bars_after_the_end_date(self, mock_getenv, mock_get):
        mock_getenv.return_value = "fake_key"
        mock_get.return_value = _td_response(
            values=[
                {"datetime": "2024-06-11", "close": "999.00"},
                {"datetime": "2024-06-10", "close": "500.00"},
            ],
        )

        bars = _get_price_history_twelvedata(
            "VOO", date(2024, 1, 10), date(2024, 6, 10)
        )

        assert bars == [(date(2024, 6, 10), 500.0)]

    @patch("dm.data.requests.get")
    @patch("dm.data.os.getenv")
    def test_requests_dividend_adjusted_closes(self, mock_getenv, mock_get):
        """Momentum needs total return: TwelveData must adjust for dividends.

        TwelveData defaults to `adjust=splits`, which leaves dividends out and
        understates 6-month returns by tens of basis points.
        """
        mock_getenv.return_value = "fake_key"
        mock_get.return_value = _td_response(
            values=[{"datetime": "2024-06-10", "close": "500.00"}],
        )

        _get_price_history_twelvedata("VXUS", date(2024, 1, 10), date(2024, 6, 10))

        assert mock_get.call_args.kwargs["params"]["adjust"] == "all"

    @patch("dm.data.requests.get")
    @patch("dm.data.os.getenv")
    def test_parses_iso_datetime_with_time_component(self, mock_getenv, mock_get):
        mock_getenv.return_value = "fake_key"
        mock_get.return_value = _td_response(
            values=[{"datetime": "2024-01-10T00:00:00Z", "close": "99.50"}],
        )

        bars = _get_price_history_twelvedata("VOO", date(2024, 1, 1), date(2024, 1, 10))

        assert bars == [(date(2024, 1, 10), 99.5)]

    @patch("dm.data.requests.get")
    @patch("dm.data.os.getenv")
    def test_raises_when_api_key_missing(self, mock_getenv, mock_get):
        mock_getenv.return_value = None

        with pytest.raises(ValueError, match="TWELVEDATA_API_KEY"):
            _get_price_history_twelvedata("VOO", date(2024, 1, 1), date(2024, 1, 10))

        mock_get.assert_not_called()

    @patch("dm.data.requests.get")
    @patch("dm.data.os.getenv")
    def test_raises_on_empty_values(self, mock_getenv, mock_get):
        mock_getenv.return_value = "fake_key"
        mock_get.return_value = _td_response(values=[])

        with pytest.raises(ValueError, match="No price data"):
            _get_price_history_twelvedata("VOO", date(2024, 1, 1), date(2024, 1, 10))

    @patch("dm.data.requests.get")
    @patch("dm.data.os.getenv")
    def test_raises_on_api_error_body(self, mock_getenv, mock_get):
        mock_getenv.return_value = "fake_key"
        mock_get.return_value = _td_response(
            body={"code": 429, "message": "Rate limit", "status": "error"},
        )

        with pytest.raises(RuntimeError, match="Rate limit"):
            _get_price_history_twelvedata("VOO", date(2024, 1, 1), date(2024, 1, 10))

    @patch("dm.data.requests.get")
    @patch("dm.data.os.getenv")
    def test_raises_on_http_error(self, mock_getenv, mock_get):
        mock_getenv.return_value = "fake_key"
        resp = Mock(status_code=500)
        resp.raise_for_status.side_effect = requests.HTTPError("500 Server Error")
        mock_get.return_value = resp

        with pytest.raises(requests.HTTPError):
            _get_price_history_twelvedata("VOO", date(2024, 1, 1), date(2024, 1, 10))


class TestGetPriceHistoryYFinance:
    """Tests for `_get_price_history_yfinance` — the wide-window yfinance fetcher."""

    @patch("dm.data.yf.Ticker")
    def test_returns_list_of_bars(self, mock_ticker_class):
        mock_ticker = Mock()
        mock_ticker_class.return_value = mock_ticker
        mock_ticker.history.return_value = pd.DataFrame(
            {"Close": [100.0, 101.0, 102.0]},
            index=pd.to_datetime(["2024-01-08", "2024-01-09", "2024-01-10"]),
        )

        bars = _get_price_history_yfinance("VOO", date(2024, 1, 1), date(2024, 1, 10))

        assert bars == [
            (date(2024, 1, 8), 100.0),
            (date(2024, 1, 9), 101.0),
            (date(2024, 1, 10), 102.0),
        ]
        mock_ticker_class.assert_called_once_with("VOO")

    @patch("dm.data.yf.Ticker")
    def test_passes_inclusive_end_date_to_yfinance(self, mock_ticker_class):
        """yfinance.history treats `end` as exclusive — the fetcher must add a day."""
        mock_ticker = Mock()
        mock_ticker_class.return_value = mock_ticker
        mock_ticker.history.return_value = pd.DataFrame(
            {"Close": [100.0]}, index=pd.to_datetime(["2024-01-10"])
        )

        _get_price_history_yfinance("VOO", date(2024, 1, 1), date(2024, 1, 10))

        args, kwargs = mock_ticker.history.call_args
        assert kwargs["start"] == date(2024, 1, 1)
        assert kwargs["end"] == date(2024, 1, 11)  # exclusive, so +1 day

    @patch("dm.data.yf.Ticker")
    def test_requests_dividend_adjusted_closes(self, mock_ticker_class):
        """Momentum needs total return, so auto_adjust must be explicit."""
        mock_ticker = Mock()
        mock_ticker_class.return_value = mock_ticker
        mock_ticker.history.return_value = pd.DataFrame(
            {"Close": [100.0]}, index=pd.to_datetime(["2024-01-10"])
        )

        _get_price_history_yfinance("VOO", date(2024, 1, 1), date(2024, 1, 10))

        assert mock_ticker.history.call_args.kwargs["auto_adjust"] is True

    @patch("dm.data.yf.Ticker")
    def test_raises_on_empty_history(self, mock_ticker_class):
        mock_ticker = Mock()
        mock_ticker_class.return_value = mock_ticker
        mock_ticker.history.return_value = pd.DataFrame(
            {"Close": []}, index=pd.to_datetime([])
        )

        with pytest.raises(ValueError, match="No price data"):
            _get_price_history_yfinance("VOO", date(2024, 1, 1), date(2024, 1, 10))


def _theta_row(day: str, close: float) -> dict:
    """One ThetaData EOD row; the session date is the `created` timestamp's."""
    return {
        "created": f"{day}T17:15:21.518",
        "last_trade": f"{day}T17:13:03.701",
        "open": close,
        "close": close,
    }


def _theta_response(rows: list[dict] | None = None, status: int = 200, text: str = ""):
    """Build a mock `requests.Response` for the ThetaData EOD endpoint."""
    resp = Mock(status_code=status, text=text)
    resp.json.return_value = {"response": rows or []}
    return resp


@pytest.fixture
def theta_env(monkeypatch):
    """Isolate THETADATA_BASE_URL from the developer's real `.env`."""
    monkeypatch.delenv("THETADATA_BASE_URL", raising=False)
    with patch("dm.data.load_dotenv"):
        yield monkeypatch


class TestGetPriceHistoryThetaData:
    """Tests for `_get_price_history_thetadata` — raw ThetaData EOD closes."""

    @patch("dm.data.requests.get")
    def test_returns_ascending_bars_dated_by_created(self, mock_get, theta_env):
        mock_get.return_value = _theta_response(
            [
                _theta_row("2024-01-10", 102.0),
                _theta_row("2024-01-08", 100.0),
                _theta_row("2024-01-09", 101.0),
            ]
        )

        bars = _get_price_history_thetadata("VOO", date(2024, 1, 1), date(2024, 1, 10))

        assert bars == [
            (date(2024, 1, 8), 100.0),
            (date(2024, 1, 9), 101.0),
            (date(2024, 1, 10), 102.0),
        ]

    @patch("dm.data.requests.get")
    def test_requests_the_eod_endpoint_with_inclusive_dates(self, mock_get, theta_env):
        theta_env.setenv("THETADATA_BASE_URL", "http://theta.local:25503")
        mock_get.return_value = _theta_response([_theta_row("2024-06-10", 500.0)])

        _get_price_history_thetadata("VXUS", date(2024, 1, 10), date(2024, 6, 10))

        args, kwargs = mock_get.call_args
        assert args[0] == "http://theta.local:25503/v3/stock/history/eod"
        assert kwargs["params"] == {
            "symbol": "VXUS",
            "start_date": "20240110",
            "end_date": "20240610",
            "format": "json",
        }
        assert kwargs["timeout"] > 0

    @patch("dm.data.requests.get")
    def test_tolerates_a_trailing_slash_on_the_base_url(self, mock_get, theta_env):
        theta_env.setenv("THETADATA_BASE_URL", "http://theta.local:25503/")
        mock_get.return_value = _theta_response([_theta_row("2024-01-10", 1.0)])

        _get_price_history_thetadata("VOO", date(2024, 1, 1), date(2024, 1, 10))

        assert (
            mock_get.call_args.args[0]
            == "http://theta.local:25503/v3/stock/history/eod"
        )

    @patch("dm.data.requests.get")
    def test_defaults_to_the_local_terminal(self, mock_get, theta_env):
        mock_get.return_value = _theta_response([_theta_row("2024-01-10", 1.0)])

        _get_price_history_thetadata("VOO", date(2024, 1, 1), date(2024, 1, 10))

        assert (
            mock_get.call_args.args[0] == "http://127.0.0.1:25503/v3/stock/history/eod"
        )

    @patch("dm.data.requests.get")
    def test_drops_bars_outside_the_range(self, mock_get, theta_env):
        mock_get.return_value = _theta_response(
            [
                _theta_row("2023-12-29", 99.0),
                _theta_row("2024-01-10", 102.0),
                _theta_row("2024-01-11", 999.0),
            ]
        )

        bars = _get_price_history_thetadata("VOO", date(2024, 1, 1), date(2024, 1, 10))

        assert bars == [(date(2024, 1, 10), 102.0)]

    @patch("dm.data.requests.get")
    def test_raises_with_the_servers_plain_text_message(self, mock_get, theta_env):
        """Theta reports errors as plain-text bodies with non-200 codes."""
        mock_get.return_value = _theta_response(
            status=472, text="Unknown symbol: NOPE. Use /v3/stock/list/symbols"
        )

        with pytest.raises(RuntimeError, match="472.*Unknown symbol: NOPE"):
            _get_price_history_thetadata("NOPE", date(2024, 1, 1), date(2024, 1, 10))

    @patch("dm.data.requests.get")
    def test_raises_on_no_bars(self, mock_get, theta_env):
        mock_get.return_value = _theta_response([])

        with pytest.raises(ValueError, match="No price data"):
            _get_price_history_thetadata("VOO", date(2024, 1, 1), date(2024, 1, 10))

    @patch("dm.data.requests.get")
    def test_raises_when_every_bar_is_out_of_range(self, mock_get, theta_env):
        mock_get.return_value = _theta_response([_theta_row("2024-01-11", 1.0)])

        with pytest.raises(ValueError, match="No price data"):
            _get_price_history_thetadata("VOO", date(2024, 1, 1), date(2024, 1, 10))


def _yahoo_history(rows: dict[str, tuple[float, float, float]]) -> pd.DataFrame:
    """Unadjusted Yahoo history: date -> (Close, Dividends, Stock Splits)."""
    index = pd.to_datetime(list(rows)).tz_localize("America/New_York")
    close, dividends, splits = zip(*rows.values()) if rows else ((), (), ())
    return pd.DataFrame(
        {
            "Close": list(close),
            "Dividends": list(dividends),
            "Stock Splits": list(splits),
        },
        index=index,
    )


class TestGetCorporateActionsYFinance:
    """Tests for `_get_corporate_actions_yfinance` — Yahoo dividends and splits."""

    def _patched(self, mock_ticker_class, history):
        mock_ticker = Mock()
        mock_ticker_class.return_value = mock_ticker
        mock_ticker.history.return_value = history
        return mock_ticker

    @patch("dm.data.yf.Ticker")
    def test_returns_dividends_splits_and_sessions(self, mock_ticker_class):
        self._patched(
            mock_ticker_class,
            _yahoo_history(
                {
                    "2024-03-20": (100.0, 0.0, 0.0),
                    "2024-03-21": (99.0, 0.95, 0.0),
                    "2024-03-22": (50.0, 0.0, 2.0),
                    "2024-03-25": (51.0, 0.0, 0.0),
                }
            ),
        )

        actions = _get_corporate_actions_yfinance(
            "VXUS", date(2024, 3, 20), date(2024, 3, 25)
        )

        mock_ticker_class.assert_called_once_with("VXUS")
        assert actions == CorporateActions(
            dividends=[(date(2024, 3, 21), 0.95)],
            splits=[(date(2024, 3, 22), 2.0)],
            sessions=[
                date(2024, 3, 20),
                date(2024, 3, 21),
                date(2024, 3, 22),
                date(2024, 3, 25),
            ],
        )

    @patch("dm.data.yf.Ticker")
    def test_a_row_without_a_close_is_not_a_session(self, mock_ticker_class):
        self._patched(
            mock_ticker_class,
            _yahoo_history(
                {
                    "2024-03-20": (100.0, 0.0, 0.0),
                    "2024-03-21": (float("nan"), 0.95, 0.0),
                }
            ),
        )

        actions = _get_corporate_actions_yfinance(
            "VXUS", date(2024, 3, 20), date(2024, 3, 21)
        )

        assert actions.sessions == [date(2024, 3, 20)]
        assert actions.dividends == [(date(2024, 3, 21), 0.95)]

    @patch("dm.data.yf.Ticker")
    def test_requests_unadjusted_history_with_inclusive_end(self, mock_ticker_class):
        """auto_adjust=False keeps the Dividends and Stock Splits columns raw."""
        mock_ticker = self._patched(
            mock_ticker_class, _yahoo_history({"2024-01-10": (100.0, 0.0, 0.0)})
        )

        _get_corporate_actions_yfinance("VOO", date(2024, 1, 1), date(2024, 1, 10))

        kwargs = mock_ticker.history.call_args.kwargs
        assert kwargs["start"] == date(2024, 1, 1)
        assert kwargs["end"] == date(2024, 1, 11)  # exclusive, so +1 day
        assert kwargs["auto_adjust"] is False

    @patch("dm.data.yf.Ticker")
    def test_raises_on_empty_history(self, mock_ticker_class):
        """A Yahoo outage must not pass for "no dividends": that would silently
        price momentum on raw closes."""
        self._patched(mock_ticker_class, _yahoo_history({}))

        with pytest.raises(ValueError, match="VOO"):
            _get_corporate_actions_yfinance("VOO", date(2024, 1, 1), date(2024, 1, 10))


D1, D2, D3, D4 = (
    date(2024, 3, 18),
    date(2024, 3, 19),
    date(2024, 3, 20),
    date(2024, 3, 21),
)


class TestTotalReturnCloses:
    """Tests for `total_return_closes` — raw closes to split- and dividend-adjusted."""

    def test_no_actions_leaves_closes_unchanged(self):
        bars = [(D1, 100.0), (D2, 101.0)]

        assert total_return_closes(bars, [], []) == bars

    def test_dividend_scales_closes_before_the_ex_date(self):
        bars = [(D1, 100.0), (D2, 102.0), (D3, 101.0), (D4, 103.0)]

        adjusted = total_return_closes(bars, [(D3, 1.02)], [])

        # factor = 102 / (102 + 1.02), from the last close before the ex-date
        assert adjusted == [
            (D1, pytest.approx(100.0 / 1.01)),
            (D2, pytest.approx(102.0 / 1.01)),
            (D3, 101.0),
            (D4, 103.0),
        ]

    def test_dividend_factor_matches_twelvedata_adjust_all(self):
        """TwelveData's adjust=all, the provider being replaced, scales by
        P / (P + dividend), not Yahoo's 1 - dividend / P. The two differ by
        about (dividend / P)^2: up to ~3 bps on VXUS's December dividends."""
        bars = [(D1, 10.0), (D2, 10.0), (D3, 10.0)]

        adjusted = total_return_closes(bars, [(D3, 10.0)], [])

        assert adjusted == [
            (D1, pytest.approx(5.0)),
            (D2, pytest.approx(5.0)),
            (D3, 10.0),
        ]

    def test_dividend_between_bars_uses_the_last_earlier_close(self):
        bars = [(D1, 100.0), (D3, 101.0)]

        adjusted = total_return_closes(bars, [(D2, 1.0)], [])

        assert adjusted == [(D1, pytest.approx(100.0 * 100 / 101)), (D3, 101.0)]

    def test_dividend_with_no_earlier_bar_has_no_effect(self):
        bars = [(D2, 100.0), (D3, 101.0)]

        assert total_return_closes(bars, [(D1, 5.0), (D2, 5.0)], []) == bars

    def test_split_divides_closes_before_the_ex_date(self):
        bars = [(D1, 200.0), (D2, 204.0), (D3, 101.0), (D4, 103.0)]

        adjusted = total_return_closes(bars, [], [(D3, 2.0)])

        assert adjusted == [
            (D1, pytest.approx(100.0)),
            (D2, pytest.approx(102.0)),
            (D3, 101.0),
            (D4, 103.0),
        ]

    def test_splits_are_applied_before_dividends(self):
        """Yahoo's dividends are split-adjusted, so the dividend factor must
        divide by a split-adjusted close (100), not the raw one (200)."""
        bars = [(D1, 200.0), (D2, 204.0), (D3, 101.0)]

        adjusted = total_return_closes(bars, [(D2, 1.0)], [(D3, 2.0)])

        assert adjusted == [
            (D1, pytest.approx(100.0 * 100 / 101)),
            (D2, pytest.approx(102.0)),
            (D3, 101.0),
        ]

    def test_dividend_factors_compound_from_unadjusted_closes(self):
        bars = [(D1, 100.0), (D2, 100.0), (D3, 100.0)]

        adjusted = total_return_closes(bars, [(D2, 1.0), (D3, 2.0)], [])

        # D3's factor is 100 / (100 + 2), from D2's raw close, not its adjusted one.
        assert adjusted == [
            (D1, pytest.approx(100.0 * 100 / 101 * 100 / 102)),
            (D2, pytest.approx(100.0 * 100 / 102)),
            (D3, 100.0),
        ]


class TestGetTotalReturnHistoryThetaData:
    """Tests for `_get_total_return_history_thetadata` — Theta closes plus Yahoo
    corporate actions."""

    @patch("dm.data._get_corporate_actions_yfinance")
    @patch("dm.data._get_price_history_thetadata")
    def test_adjusts_theta_closes_with_yahoo_actions(self, mock_theta, mock_actions):
        mock_theta.return_value = [(D1, 200.0), (D2, 204.0), (D3, 101.0)]
        mock_actions.return_value = CorporateActions(
            dividends=[(D2, 1.0)], splits=[(D3, 2.0)], sessions=[D1, D2, D3]
        )

        bars = _get_total_return_history_thetadata("VOO", D1, D3)

        mock_theta.assert_called_once_with("VOO", D1, D3)
        mock_actions.assert_called_once_with("VOO", D1, D3)
        assert bars == [
            (D1, pytest.approx(100.0 * 100 / 101)),
            (D2, pytest.approx(102.0)),
            (D3, 101.0),
        ]

    @patch("dm.data._get_corporate_actions_yfinance")
    @patch("dm.data._get_price_history_thetadata")
    def test_raises_when_yahoo_has_a_later_session(self, mock_theta, mock_actions):
        """Theta posts its EOD bar ~17:15 ET; between the CLI's 16:15 cutoff and
        then, Theta's newest session is missing and the anchor would slip."""
        mock_theta.return_value = [(D1, 100.0), (D2, 101.0)]
        mock_actions.return_value = CorporateActions(
            dividends=[], splits=[], sessions=[D1, D2, D3]
        )

        with pytest.raises(ValueError, match=str(D3)):
            _get_total_return_history_thetadata("VOO", D1, D3)

    @patch("dm.data._get_corporate_actions_yfinance")
    @patch("dm.data._get_price_history_thetadata")
    def test_accepts_theta_ending_at_or_after_yahoo(self, mock_theta, mock_actions):
        mock_theta.return_value = [(D1, 100.0), (D2, 101.0), (D3, 102.0)]
        mock_actions.return_value = CorporateActions(
            dividends=[], splits=[], sessions=[D1, D2]
        )

        bars = _get_total_return_history_thetadata("VOO", D1, D3)

        assert bars == [(D1, 100.0), (D2, 101.0), (D3, 102.0)]

    @patch("dm.data._get_corporate_actions_yfinance")
    @patch("dm.data._get_price_history_thetadata")
    def test_propagates_a_yahoo_failure(self, mock_theta, mock_actions):
        mock_theta.return_value = [(D1, 100.0)]
        mock_actions.side_effect = ValueError("No Yahoo history for VOO")

        with pytest.raises(ValueError, match="No Yahoo history"):
            _get_total_return_history_thetadata("VOO", D1, D1)


class TestGetPriceHistoryFallback:
    """Tests for `get_price_history` — ThetaData-first with yfinance fallback."""

    @patch("dm.data._get_price_history_yfinance")
    @patch("dm.data._get_total_return_history_thetadata")
    def test_uses_thetadata_when_successful(self, mock_theta, mock_yf, recwarn):
        bars = [(date(2024, 1, 10), 102.0)]
        mock_theta.return_value = bars

        result = get_price_history("VOO", date(2024, 1, 1), date(2024, 1, 10))

        assert result == bars
        mock_theta.assert_called_once_with("VOO", date(2024, 1, 1), date(2024, 1, 10))
        mock_yf.assert_not_called()
        assert [w for w in recwarn.list if issubclass(w.category, UserWarning)] == []

    @patch("dm.data._get_price_history_yfinance")
    @patch("dm.data._get_total_return_history_thetadata")
    def test_falls_back_on_thetadata_error(self, mock_theta, mock_yf):
        mock_theta.side_effect = RuntimeError("Terminal not running")
        mock_yf.return_value = [(date(2024, 1, 10), 99.0)]

        with pytest.warns(ThetaDataFallbackWarning, match="ThetaData unavailable"):
            result = get_price_history("VOO", date(2024, 1, 1), date(2024, 1, 10))

        assert result == [(date(2024, 1, 10), 99.0)]
        mock_yf.assert_called_once_with("VOO", date(2024, 1, 1), date(2024, 1, 10))

    @patch("dm.data._get_price_history_yfinance")
    @patch("dm.data._get_total_return_history_thetadata")
    def test_raises_when_both_fail(self, mock_theta, mock_yf):
        mock_theta.side_effect = RuntimeError("Theta down")
        mock_yf.side_effect = ValueError("yfinance empty")

        with pytest.warns(ThetaDataFallbackWarning, match="yfinance fallback"):
            with pytest.raises(ValueError, match="yfinance empty"):
                get_price_history("VOO", date(2024, 1, 1), date(2024, 1, 10))

    @patch("dm.data._get_price_history_yfinance")
    @patch("dm.data._get_total_return_history_thetadata")
    def test_warning_fires_only_once_per_process(self, mock_theta, mock_yf, recwarn):
        """One warning per run, however many symbols fall back."""
        mock_theta.side_effect = RuntimeError("down")
        mock_yf.return_value = [(date(2024, 1, 10), 99.0)]

        for symbol in ["VOO", "VXUS", "VGIT"]:
            get_price_history(symbol, date(2024, 1, 1), date(2024, 1, 10))

        fallback_warnings = [
            w for w in recwarn.list if issubclass(w.category, UserWarning)
        ]
        assert len(fallback_warnings) == 1
        assert mock_yf.call_count == 3
