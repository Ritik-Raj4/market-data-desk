import math
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

from backtest import BacktestError, Candle, Dataset, IST, Settings, read_csv, run
from backtest_report import metrics, trade_row


def sample(*later, short=False):
    first = datetime(2025, 1, 1, 9, 15, tzinfo=IST)
    crossed, retest = ((90, 110, 89, 90), (90, 99, 88, 89)) if short else ((110, 111, 90, 110), (110, 112, 101, 111))
    prices = [(100, 100, 100, 100)] * 50 + [crossed, retest, *later]
    bars = tuple(Candle(first + timedelta(days=i), *ohlc) for i, ohlc in enumerate(prices))
    data = Dataset(Path("example.csv"), bars, (), "TEST", "1d")
    return data, Settings(*data.coverage, "TEST", "1d", fixed_shares=10, shorts=short)


class BacktestChecks(unittest.TestCase):
    def test_import_offsets_row_diagnostics_order_and_gaps(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "SBIN_NSE_5m_2025-01-01_to_2025-01-01.csv"
            source = ("timestamp_ist,open,high,low,close,volume\n"
                      "2025-01-01 09:30:00+05:30,100,102,98,101,23\n"
                      "2025-01-01 09:15:00+05:30,100,102,98,101,23\n"
                      "2025-01-01 03:45:00+00:00,100,102,98,101,23\n"
                      "2025-01-01 09:20:00+05:30,100,102,,101,23\n"
                      "2025-01-01 09:25:00+05:30,100,98,102,101,23\n"
                      "2025-01-01 09:25:00,100,102,98,101,23\n")
            file.write_text(source, encoding="utf-8-sig")
            before = file.read_bytes()
            dataset = read_csv(file)
            self.assertEqual((dataset.symbol, dataset.interval), ("SBIN", "5m"))
            self.assertEqual([bar.row for bar in dataset.candles], [3, 2])
            self.assertEqual(dataset.candles[0].stamp.utcoffset(), timedelta(hours=5, minutes=30))
            self.assertEqual([line.split(": ")[0] for line in dataset.excluded], ["Row 4", "Row 5", "Row 6", "Row 7"])
            self.assertIn("duplicate", dataset.excluded[0])
            self.assertIn("blank price", dataset.excluded[1])
            self.assertIn("OHLC", dataset.excluded[2])
            self.assertIn("UTC offset", dataset.excluded[3])
            result = run(dataset, Settings(*dataset.coverage, "SBIN", "5m"))
            self.assertEqual(len(result.gaps), 1)
            self.assertEqual(file.read_bytes(), before)

    def test_later_retest_2r_stop_first_and_cost_reconciliation(self):
        dataset, settings = sample((111, 140, 95, 112))
        settings = replace(settings, brokerage=7.5, charges_pct=0.13, slippage_ticks=2)
        result = run(dataset, settings)
        self.assertEqual(len(result.trades), 1)
        trade = result.trades[0]
        p = trade.position
        self.assertEqual(p.signal.setup.cross, dataset.candles[50].stamp)
        self.assertEqual(p.entry_time, dataset.candles[51].stamp)
        self.assertEqual(p.stop, 101 - settings.tick)
        self.assertTrue(math.isclose(p.target - p.entry, 2 * (p.entry - p.stop)))
        self.assertEqual(trade.reason, "Stop first (both touched)")
        details = dict(metrics(result))
        self.assertEqual(details["Total incurred costs"], trade_row(trade)[-2])
        self.assertEqual(details["Net realized P&L"], trade_row(trade)[-1])
        self.assertAlmostEqual(trade.net, trade.gross - trade.costs)
        self.assertAlmostEqual(trade.net, (trade.exit - p.entry) * p.quantity - trade.fees, places=2)
        self.assertEqual((trade.gross, trade.slippage, trade.fees, trade.net), (-100.50, 2, 17.75, -120.25))
        self.assertEqual(details["Ending equity"], "9,879.75")
        self.assertEqual(details["Maximum drawdown"], "120.25 (1.20%)")

    def test_fractional_tick_and_exact_budget(self):
        data, settings = sample((111, 140, 95, 112))
        trade, = run(data, replace(settings, tick=0.002, fixed_shares=1, slippage_ticks=1)).trades
        self.assertEqual(trade.net, -10.01)
        data, settings = sample()
        bars = tuple(replace(bar, **{field: getattr(bar, field) * 0.05 / 111
                                    for field in ("open", "high", "low", "close")}) for bar in data.candles)
        bars = (*bars[:-1], replace(bars[-1], close=0.05))
        result = run(replace(data, candles=bars), replace(settings, capital=0.15, tick=0.0001, fixed_shares=None))
        self.assertEqual(result.position.quantity, 3)

    def test_target_gap_precedes_intrabar_stop_and_crossover_is_consumed(self):
        data, settings = sample((144, 145, 95, 110), (110, 115, 99, 113))
        result = run(data, settings)
        trade, = result.trades
        self.assertEqual((trade.reason, trade.exit), ("Target gap", 144))
        self.assertIsNone(result.position)

    def test_break_even_is_classified_after_costs(self):
        data, settings = sample((120, 135, 110, 132))
        result = run(data, replace(settings, brokerage=100.50))
        trade, = result.trades
        self.assertEqual((trade.reason, trade.gross, trade.costs, trade.net), ("Target", 201, 201, 0))
        summary = dict(metrics(result))
        self.assertEqual(summary["Wins / losses / break-even"], "0 / 0 / 1")
        self.assertEqual(summary["Win rate"], "0.00%")
        self.assertEqual(summary["Profit factor"], "N/A")

    def test_opposite_crossover_replaces_pending_setup(self):
        data, settings = sample((80, 104, 79, 81), (77, 80, 70, 75))
        bars = list(data.candles)
        bars[51] = replace(bars[51], open=110, high=111, low=79, close=80)
        result = run(replace(data, candles=tuple(bars)), replace(settings, shorts=True))
        position = result.position or result.trades[0].position
        self.assertEqual(position.direction, "Short")
        self.assertEqual(position.signal.setup.cross, bars[51].stamp)
        self.assertEqual(position.entry_time, bars[52].stamp)

    def test_next_open_gap_skips_long_and_short_entries(self):
        for short, next_bar in ((False, (100, 120, 99, 112)), (True, (100, 101, 87, 88))):
            with self.subTest(short=short):
                dataset, settings = sample(next_bar, short=short)
                result = run(dataset, replace(settings, next_open=True))
                self.assertEqual(result.trades, ())
                self.assertIsNone(result.position)
                self.assertIn("at or beyond the stop", result.log[0])

    def test_next_open_entry_and_exit_use_the_following_bar(self):
        data, settings = sample((112, 145, 95, 110))
        trade, = run(data, replace(settings, next_open=True)).trades
        self.assertEqual(trade.position.signal.retest.stamp, data.candles[-2].stamp)
        self.assertEqual(trade.position.entry_time, data.candles[-1].stamp)
        self.assertEqual(trade.exit_time, data.candles[-1].stamp)
        self.assertEqual(trade.position.entry, 112)
        self.assertEqual(trade.reason, "Stop first (both touched)")

    def test_short_price_gap_and_disabled_shorts(self):
        data, settings = sample((106, 108, 96, 99), short=True)
        result = run(data, settings)
        trade, = result.trades
        self.assertEqual((trade.reason, trade.exit), ("Stop gap", 106))
        p = trade.position
        self.assertTrue(math.isclose(p.entry - p.target, 2 * (p.stop - p.entry)))
        self.assertEqual(run(data, replace(settings, shorts=False)).trades, ())

    def test_open_mark_and_warmup_no_trade(self):
        dataset, settings = sample()
        result = run(dataset, replace(settings, brokerage=5))
        self.assertEqual(result.trades, ())
        self.assertIsNotNone(result.position)
        self.assertEqual(result.open_mtm, -5)
        self.assertEqual(result.equity[-1][1], settings.capital - 5)
        later = run(dataset, replace(settings, start=dataset.candles[-1].ist.date()))
        self.assertEqual(later.warmup, 51)
        self.assertIsNone(later.position)

    def test_intraday_forced_close_and_missing_cutoff(self):
        data, settings = sample((111, 113, 109, 112))
        clock = datetime(2025, 1, 1, 9, 15, tzinfo=IST)
        data = replace(data, candles=tuple(replace(bar, stamp=clock + timedelta(minutes=5 * index))
                                           for index, bar in enumerate(data.candles)))
        settings = replace(settings, start=clock.date(), end=clock.date(), interval="5m", intraday=True,
                           square_off=(clock + timedelta(minutes=53 * 5)).time())
        result = run(data, settings)
        self.assertEqual((result.trades[0].reason, result.trades[0].exit), ("Square-off", 112))
        day_two = clock + timedelta(days=1)
        data = replace(data, candles=(*data.candles[:-1], replace(data.candles[-1], stamp=day_two)))
        result = run(data, replace(settings, end=day_two.date()))
        self.assertEqual((result.trades[0].reason, result.trades[0].exit), ("Square-off (next available open)", 111))

    def test_cutoff_never_uses_prices_from_after_the_cutoff(self):
        data, settings = sample((111, 160, 90, 99), (115, 116, 114, 115))
        clock = datetime(2025, 1, 1, 9, 15, tzinfo=IST)
        bars = [replace(bar, stamp=clock + timedelta(minutes=5 * i)) for i, bar in enumerate(data.candles)]
        bars[-2] = replace(bars[-2], stamp=bars[-2].stamp + timedelta(minutes=2))
        bars[-1] = replace(bars[-1], stamp=bars[-1].stamp + timedelta(minutes=2))
        data = replace(data, candles=tuple(bars))
        settings = replace(settings, start=clock.date(), end=clock.date(), interval="5m", intraday=True,
                           square_off=(clock + timedelta(minutes=53 * 5)).time())
        trade, = run(data, settings).trades
        self.assertEqual((trade.reason, trade.exit, trade.exit_time), ("Square-off (next available open)", 115, bars[-1].stamp))
        invalid = (clock + timedelta(minutes=52 * 5 + 3)).time()
        with self.assertRaisesRegex(BacktestError, "Align square-off"):
            run(data, replace(settings, square_off=invalid, session_end=invalid))
