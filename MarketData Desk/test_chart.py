import unittest
from dataclasses import replace

from backtest import BacktestError, run
from candle_chart import patterns_at, trade_markers, volume_of
from pine import PineError, compile_script
from test_backtest import sample
from test_pine import BRACKET


STUDY = '''//@version=6
indicator("Price and momentum", overlay=true)
ema = ta.ema(close, 2)
plot(ema, "EMA", color=color.teal)
r = ta.rsi(close, 2)
alias = r
plot(alias, "RSI", color=color.orange)
'''


class ChartChecks(unittest.TestCase):
    def test_pattern_candle_and_previous_real_body(self):
        d, _ = sample()
        bars = [replace(d.candles[i], open=o, high=h, low=l, close=c) for i, (o,h,l,c) in enumerate((
            (105, 106, 99, 100), (99, 108, 98, 107), (107, 108, 97, 98),
            (100, 101.2, 97, 101), (100, 102, 98, 100), (100, 100, 100, 100)))]
        self.assertEqual([patterns_at(bars, i) for i in range(len(bars))],
                         [[], ["Bullish Engulfing"], ["Bearish Engulfing"], ["Hammer"], ["Doji"], []])
        for value in ("", "NaN", "inf", "-3", "abc"):
            self.assertIsNone(volume_of(replace(bars[0], volume=value)))

    def test_indicator_uses_warmup_and_preserves_missing_rsi(self):
        d, s = sample()
        closes = [100, 101, 99, 102]
        d = replace(d, candles=tuple(replace(b, close=c) for b,c in zip(d.candles, closes)))
        p = compile_script(STUDY)
        self.assertEqual([style.pane for style in p.styles], ["price", "indicator"])
        self.assertTrue(compile_script(STUDY.replace("indicator(", "strategy(")).indicator)
        all_rows = p.indicator_plots(d, *d.coverage, s.tick).rows
        self.assertEqual(all_rows[d.candles[0].stamp], (100, None))
        start = d.candles[2].ist.date()
        end = d.candles[3].ist.date()
        rows = p.indicator_plots(d, start, end, s.tick).rows
        self.assertEqual(list(rows), [b.stamp for b in d.candles[2:]])
        self.assertAlmostEqual(rows[d.candles[2].stamp][0], 99 + 5 / 9)
        self.assertAlmostEqual(rows[d.candles[3].stamp][1], 100 * 7 / 9)
        with self.assertRaisesRegex(BacktestError, "indicator"):
            run(d, s, script=p)
        with self.assertRaisesRegex(PineError, "Line 8"):
            compile_script(STUDY + 'strategy.entry("L", strategy.long)\n')

    def test_plot_values_follow_source_order_and_markers_follow_fills(self):
        d, s = sample((114, 128, 108, 124))
        p = compile_script(BRACKET + """var int value = 1
plot(value)
value := 2
plot(value)
plot(strategy.position_size)
""")
        r = run(d, replace(s, next_open=True, slippage_ticks=1), script=p)
        t, = r.trades
        self.assertEqual(r.plots.rows[d.candles[0].stamp], (1, 2, 0))
        self.assertEqual(tuple(r.plots.rows), tuple(stamp for stamp, _ in r.equity))
        self.assertEqual(t.position.entry_time, t.exit_time)
        self.assertEqual(trade_markers(r), {d.candles[-1].stamp: [
            ("Long entry", t.position.entry), ("Exit · Target", t.exit)]})
        opened = run(replace(d, candles=d.candles[:-1]), replace(s, end=d.candles[-2].ist.date()), script=p)
        self.assertEqual(trade_markers(opened), {opened.position.entry_time: [("Long entry", opened.position.entry)]})
