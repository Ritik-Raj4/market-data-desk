import csv
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

import pandas as pd
from yfinance.exceptions import YFRateLimitError

from app import default_filename, write_csv
from provider import CUSTOM, MAXIMUM, SOURCE_COLUMNS, DataError, fetch, make_request, normalize_candles, range_choices


TODAY = date(2026, 11, 19)


def request(interval="5m", choice="5 days", start="", end="", market="NSE", symbol="sbin"):
    return make_request(symbol, market, interval, choice, start, end, today=TODAY)


def sample_frame():
    return pd.DataFrame(
        [[100, 104, 99, 102, 10000], [None, None, None, None, 0], [102, 106, 100, 105, 9000]],
        columns=SOURCE_COLUMNS, index=pd.to_datetime([
            "2026-11-19 03:45Z", "2026-11-19 03:50Z", "2026-11-19 04:00Z",
        ]),
    )


class MarketDataChecks(unittest.TestCase):
    def test_tickers_and_long_term_periods(self):
        self.assertEqual(request().ticker, "SBIN.NS")
        self.assertEqual(request(market="BSE", symbol="RELIANCE.BO").ticker, "RELIANCE.BO")
        with self.assertRaisesRegex(DataError, "matching market"):
            request(market="BSE", symbol="SBIN.NS")
        with self.assertRaisesRegex(DataError, "stock symbol"):
            request(symbol="=SBIN")
        self.assertEqual(request("1wk", MAXIMUM).history_args(), {"period": "max"})
        self.assertEqual(request("3mo", "10 years").history_args(), {"period": "10y"})

    def test_intraday_limits_at_boundaries(self):
        self.assertNotIn("10 days", range_choices("1m"))
        self.assertIn("20 days", range_choices("90m"))
        for interval, span in (("1m", 7), ("2m", 60), ("5m", 60), ("15m", 60),
                               ("30m", 60), ("90m", 60), ("1h", 730)):
            with self.subTest(interval=interval):
                maximum = request(interval, MAXIMUM)
                self.assertEqual((maximum.end - maximum.start).days + 1, span)
                self.assertEqual(maximum.history_args()["end"], "2026-11-20")
        self.assertEqual(request("1m", CUSTOM, "2026-10-21", "2026-10-27").start.isoformat(), "2026-10-21")
        for start, end in (("2026-10-20", "2026-10-21"), ("2026-10-21", "2026-10-28")):
            with self.assertRaisesRegex(DataError, "7 calendar days"):
                request("1m", CUSTOM, start, end)
        for start, end in (("20261116", "2026-11-17"), ("2026-11-18", "2026-11-17"),
                           ("2026-11-18", "2026-11-20"), ("2026-09-20", "2026-11-19")):
            with self.assertRaises(DataError):
                request("5m", CUSTOM, start, end)

    @patch("yfinance.Ticker")
    def test_provider_request_settings_and_errors(self, ticker):
        history = ticker.return_value.history
        history.return_value = sample_frame()
        output = fetch(request())
        ticker.assert_called_once_with("SBIN.NS")
        history.assert_called_once_with(start="2026-11-15", end="2026-11-20", interval="5m", timeout=15,
                                        auto_adjust=False, repair=False, keepna=True, actions=False)
        self.assertEqual(len(output), 3)
        history.side_effect = YFRateLimitError()
        with self.assertRaisesRegex(DataError, "rate limiting"):
            fetch(request())
        history.side_effect = OSError("network unavailable")
        with self.assertRaisesRegex(DataError, "internet connection"):
            fetch(request())
        history.side_effect = None
        history.return_value = pd.DataFrame()
        with self.assertRaisesRegex(DataError, "no candles"):
            fetch(request())

    def test_export_preserves_ist_missing_values_and_timestamp_gaps(self):
        selection = request()
        output = normalize_candles(sample_frame(), selection)
        self.assertEqual(default_filename(selection, output), "SBIN_NSE_5m_2026-11-19_to_2026-11-19.csv")
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / default_filename(selection, output)
            write_csv(output, destination)
            self.assertTrue(destination.read_bytes().startswith(b"\xef\xbb\xbf"))
            with destination.open(encoding="utf-8-sig", newline="") as stream:
                header, *rows = csv.reader(stream)
            self.assertEqual(header, ["timestamp_ist", "open", "high", "low", "close", "volume"])
            self.assertEqual(rows[0][0], "2026-11-19 09:15:00+05:30")
            self.assertEqual(rows[1][1:], [""] * 5)
            self.assertEqual(rows[2][0], "2026-11-19 09:30:00+05:30")
            self.assertEqual(rows[2][-1], "9000")
            original = destination.read_bytes()
            with patch.object(pd.DataFrame, "to_csv", Mock(side_effect=OSError)), self.assertRaises(OSError):
                write_csv(output, destination)
            self.assertEqual(destination.read_bytes(), original)
            self.assertEqual(list(Path(folder).iterdir()), [destination])

    def test_naive_intraday_rejected_and_naive_daily_uses_ist_dates(self):
        frame = sample_frame()
        frame.index = frame.index.tz_localize(None)
        with self.assertRaisesRegex(DataError, "without a timezone"):
            normalize_candles(frame, request())
        self.assertEqual(normalize_candles(frame, request("1d", "1 year")).index.tz.key, "Asia/Kolkata")
