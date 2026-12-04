"""Yahoo Finance request rules and the adapter that supplies local OHLCV data."""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo


IST = ZoneInfo("Asia/Kolkata")
MARKETS = {"NSE": ".NS", "BSE": ".BO"}
INTRADAY = {
    "1m": ("1 minute", 7, 30),
    "2m": ("2 minutes", 60, 60),
    "5m": ("5 minutes", 60, 60),
    "15m": ("15 minutes", 60, 60),
    "30m": ("30 minutes", 60, 60),
    "1h": ("60 minutes / 1 hour", 730, 730),
    "90m": ("90 minutes", 60, 60),
}
LONG_TERM = {"1d": "1 day", "5d": "5 days", "1wk": "1 week", "1mo": "1 month", "3mo": "3 months"}
LONG_PERIODS = {"1 year": "1y", "2 years": "2y", "5 years": "5y", "10 years": "10y"}
MAXIMUM = "Maximum available"
CUSTOM = "Custom dates"
SOURCE_COLUMNS = ["Open", "High", "Low", "Close", "Volume"]
CSV_COLUMNS = tuple(name.lower() for name in SOURCE_COLUMNS)


class DataError(Exception):
    """A validation or provider error suitable for display."""


def recent_days(interval):
    limit = INTRADAY[interval][1]
    return {f"{n} {'day' if n == 1 else 'days'}": n for n in (1, 2, 5, 10, 20) if n <= limit}


def range_choices(interval):
    periods = recent_days(interval) if interval in INTRADAY else LONG_PERIODS
    return (*periods, MAXIMUM, CUSTOM)


def limit_text(interval):
    if interval == "1m":
        return "Up to 7 calendar days per request, within the most recent 30 calendar days."
    if interval in INTRADAY:
        return f"Up to {INTRADAY[interval][1]} recent calendar days. Yahoo availability varies by symbol."
    return "Request the full history Yahoo has for this ticker, or select a range."


def today_ist():
    return datetime.now(IST).date()


@dataclass(frozen=True)
class Request:
    symbol: str
    market: str
    interval: str
    period: str | None = None
    start: date | None = None
    end: date | None = None

    @property
    def ticker(self):
        return self.symbol + MARKETS[self.market]

    def history_args(self):
        if self.period:
            return {"period": self.period}
        return {"start": self.start.isoformat(), "end": (self.end + timedelta(days=1)).isoformat()}


def normalize_symbol(value, market):
    if market not in MARKETS:
        raise DataError("Select NSE or BSE.")
    symbol = value.strip().upper()
    if symbol.endswith(tuple(MARKETS.values())):
        if not symbol.endswith(MARKETS[market]):
            raise DataError("The ticker suffix and selected market differ. Choose the matching market.")
        symbol = symbol[:-3]
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9&_-]{0,31}", symbol):
        raise DataError("Enter a stock symbol such as SBIN, RELIANCE or TCS.")
    return symbol


def make_request(value, market, interval, choice, start_text="", end_text="", *, today=None):
    symbol = normalize_symbol(value, market)
    if interval not in INTRADAY and interval not in LONG_TERM:
        raise DataError("Select a supported candle interval.")
    if choice not in range_choices(interval):
        raise DataError("Choose a range supported by the selected interval.")
    today = today or today_ist()
    if choice == CUSTOM:
        try:
            start, end = (date.fromisoformat(text.strip()) for text in (start_text, end_text))
            if any(d.isoformat() != text.strip() for d, text in ((start, start_text), (end, end_text))):
                raise ValueError
        except ValueError:
            raise DataError("Enter both dates in YYYY-MM-DD format.") from None
    elif interval in INTRADAY:
        days = INTRADAY[interval][1] if choice == MAXIMUM else recent_days(interval)[choice]
        start, end = today - timedelta(days=days - 1), today
    else:
        return Request(symbol, market, interval, "max" if choice == MAXIMUM else LONG_PERIODS[choice])
    if start > end:
        raise DataError("The end date must be on or after the start date.")
    if end > today:
        raise DataError("Choose an end date no later than today in IST.")
    if interval in INTRADAY:
        _, span, lookback = INTRADAY[interval]
        earliest = today - timedelta(days=lookback - 1)
        if (end - start).days + 1 > span or start < earliest:
            raise DataError(f"{limit_text(interval)} Choose at most {span} days starting on or after {earliest}.")
    return Request(symbol, market, interval, start=start, end=end)


def fetch(request):
    try:
        import yfinance as yf
        from yfinance.exceptions import YFPricesMissingError, YFRateLimitError, YFTzMissingError
    except ImportError:
        raise DataError("Install the dependencies from requirements.txt, then reopen MarketData Desk.") from None

    yf.config.debug.hide_exceptions = False
    try:
        frame = yf.Ticker(request.ticker).history(
            **request.history_args(), interval=request.interval, timeout=15,
            auto_adjust=False, repair=False, keepna=True, actions=False,
        )
    except YFRateLimitError:
        raise DataError("Yahoo Finance is rate limiting requests. Wait a few minutes before trying again.") from None
    except YFTzMissingError:
        raise DataError(f"Yahoo could not locate {request.ticker}. Check the symbol and market, then retry.") from None
    except YFPricesMissingError:
        raise DataError(f"Yahoo returned no candles for {request.ticker}. Check the ticker, trading dates, "
                        "and the interval’s available history.") from None
    except Exception:
        raise DataError("Yahoo Finance could not complete the request. Check your internet connection and try again.") from None
    return normalize_candles(frame, request)


def normalize_candles(frame, request):
    import pandas as pd

    if frame.empty:
        raise DataError(f"Yahoo returned no candles for {request.ticker} in this range.")
    if not set(SOURCE_COLUMNS) <= set(frame.columns) or not isinstance(frame.index, pd.DatetimeIndex) or frame.index.hasnans:
        raise DataError("Yahoo returned unexpected columns or timestamps. Nothing was saved.")
    output = frame.loc[:, SOURCE_COLUMNS].copy()
    if output.index.tz is None:
        if request.interval in INTRADAY:
            raise DataError("Yahoo returned intraday timestamps without a timezone. Nothing was saved.")
        output.index = output.index.tz_localize(IST)
    else:
        output.index = output.index.tz_convert(IST)
    output = output.sort_index()
    output.columns = CSV_COLUMNS
    output.index.name = "timestamp_ist"
    unpriced = output.loc[:, list(CSV_COLUMNS[:-1])].isna().all(axis=1)
    if unpriced.all():
        raise DataError(f"Yahoo returned no usable prices for {request.ticker} in this range.")
    # yfinance fills null volume with zero. Keep fully unpriced rows blank unless volume is present.
    output["volume"] = output["volume"].astype("Int64").mask(unpriced & output["volume"].eq(0))
    return output
