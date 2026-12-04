import unittest
from dataclasses import replace

from backtest import run
from backtest_report import metrics, strategy_name
from pine import PineError, compile_script
from test_backtest import sample


BRACKET = '''//@version=6
strategy("Fixed bracket", overlay=true)
int signalBar = input.int(51, "Signal bar", minval=1)
if bar_index == signalBar and strategy.position_size == 0
    strategy.entry("Buy", strategy.long)
    strategy.exit("Bracket", "Buy", stop=101, limit=125)
'''

PENDING_RETEST = '''//@version=6
strategy("EMA 20/50 Crossover Retest | 1:2", overlay = true,
    pyramiding = 0, process_orders_on_close = true)

float ema20 = ta.ema(close, 20)
float ema50 = ta.ema(close, 50)

bool bullishCross = ta.crossover(ema20, ema50)
bool bearishCross = ta.crossunder(ema20, ema50)
bool longRetest = low <= ema20 and close > ema20
bool shortRetest = high >= ema20 and close < ema20

var int pendingDirection = 0

if barstate.isconfirmed
   if bullishCross
       pendingDirection := 1
   else if bearishCross
       pendingDirection := -1
   else if strategy.position_size == 0
       if pendingDirection == 1 and longRetest
           int riskTicks = int(math.round((close - low) / syminfo.mintick)) + 1
           strategy.entry("Long", strategy.long)
           strategy.exit("Long SL/TP", from_entry = "Long",
                loss = riskTicks, profit = riskTicks * 2)
           pendingDirection := 0
       else if pendingDirection == -1 and shortRetest
           int riskTicks = int(math.round((high - close) / syminfo.mintick)) + 1
           strategy.entry("Short", strategy.short)
           strategy.exit("Short SL/TP", from_entry = "Short",
                loss = riskTicks, profit = riskTicks * 2)
           pendingDirection := 0

plot(ema20, "20 EMA", color = color.teal, linewidth = 2)
plot(ema50, "50 EMA", color = color.orange, linewidth = 2)
'''


class PineChecks(unittest.TestCase):
    def test_user_retest_script_keeps_state_and_places_brackets_from_fill(self):
        p = compile_script(PENDING_RETEST)
        d, s = sample((132, 135, 110, 133), (112, 115, 99, 113))
        # The next retest has no new crossover. Only the first can enter.
        result = run(d, replace(s, next_open=True, slippage_ticks=1), script=p)
        trade, = result.trades
        self.assertFalse(result.settings.next_open)
        self.assertEqual(trade.position.entry_time, d.candles[51].stamp)
        self.assertAlmostEqual(trade.position.entry, 111.05)
        self.assertAlmostEqual(trade.position.stop, 101)
        self.assertAlmostEqual(trade.position.target, 131.15)
        self.assertEqual(trade.reason, "Target gap")
        self.assertIsNone(result.position)

        d, s = sample((106, 108, 96, 99), short=True)
        trade, = run(d, replace(s, next_open=True, slippage_ticks=1), script=p).trades
        self.assertEqual(trade.position.direction, "Short")
        self.assertAlmostEqual(trade.position.entry, 88.95)
        self.assertAlmostEqual(trade.position.stop, 99)
        self.assertAlmostEqual(trade.position.target, 68.85)

    def test_relative_tick_bracket_is_anchored_after_a_next_open_gap(self):
        script = compile_script(PENDING_RETEST.replace("process_orders_on_close = true", "process_orders_on_close = false"))
        data, settings = sample((150, 152, 149, 151))
        result = run(data, settings, script=script)
        self.assertTrue(result.settings.next_open)
        self.assertEqual(result.trades, ())
        position = result.position
        self.assertEqual(position.entry_time, data.candles[-1].stamp)
        self.assertAlmostEqual(position.entry, 150)
        self.assertAlmostEqual(position.stop, 139.95)
        self.assertAlmostEqual(position.target, 170.10)

    def test_pine_orders_use_shared_costs_and_keep_the_script_target(self):
        dataset, s = sample((114, 128, 108, 124))
        s = replace(s, brokerage=2.5, slippage_ticks=1)
        program = compile_script(BRACKET, "example.pine")
        result = run(dataset, s, script=program)
        trade, = result.trades
        self.assertEqual(trade.position.entry_time, dataset.candles[-2].stamp)
        self.assertAlmostEqual(trade.position.entry, 111.05)
        self.assertEqual((trade.position.stop, trade.position.target, trade.exit), (101, 125, 125))
        self.assertEqual((trade.costs, trade.net), (5.50, 134.50))
        self.assertEqual(dict(metrics(result))["Planned risk-to-reward"], "Script-defined")
        self.assertEqual(strategy_name(result), "Pine v6 | Fixed bracket")
        self.assertEqual(result.script.origin, "example.pine")
        self.assertEqual(result.script.inputs, ("Signal bar = 51",))

    def test_next_open_skips_an_entry_that_gaps_past_its_target(self):
        dataset, s = sample((130, 135, 110, 120))
        result = run(dataset, replace(s, next_open=True), script=compile_script(BRACKET))
        self.assertEqual(result.trades, ())
        self.assertIsNone(result.position)
        self.assertIn("at or beyond the script target", result.log[0])

    def test_wilder_rsi_ema_and_crossovers_update_during_warmup(self):
        states = '''//@version=6
strategy("Study math")
period = input.int(2)
src = input.source(close)
fast = ta.ema(src, period)
r = ta.rsi(src, period)
up = ta.crossover(close, fast)
down = ta.crossunder(close, fast)
if down and r > 30
    strategy.entry("S", strategy.short)
    strategy.exit("Stop and target", "S", stop=close + 10, limit=close - 10)
'''
        r = compile_script(states).runtime(0.05)
        data, _ = sample()
        for i, close in enumerate((100, 101, 99, 102)):
            bar = replace(data.candles[i], close=close)
            signal, _ = r.on_close(bar, 0, allow_orders=False, shorts=True)
            self.assertIsNone(signal)
            if i == 2:
                self.assertAlmostEqual(r.values["fast"], 99 + 5 / 9)
                self.assertAlmostEqual(r.values["r"], 100 / 3)
                self.assertTrue(r.values["down"])
        self.assertAlmostEqual(r.values["r"], 100 * 7 / 9)
        self.assertTrue(r.values["up"])

    def test_validation_rejects_whole_script_even_in_unreachable_branches(self):
        cases = (
            (BRACKET.replace("//@version=6", "//@version=5"), 1, "version"),
            (BRACKET.replace('strategy("Fixed bracket"', 'indicator("Fixed bracket"'), 4, "Position size"),
            (BRACKET.replace("if bar_index", "if (bar_index"), 4, "syntax"),
            (BRACKET.replace('signalBar = input.int(51, "Signal bar", minval=1)', 'signalBar = request.security("A", "D", close)'),
             3, "request.security"),
            (BRACKET + 'if false\n    plot(close)\n', 8, "plot"),
            (BRACKET.split("    strategy.exit")[0], 5, "paired"),
            (BRACKET.replace('    strategy.exit', 'strategy.exit'), 5, "paired"),
            (BRACKET.replace('overlay=true', 'initial_capital=20000'), 2, "initial_capital"),
        )
        for source, line, message in cases:
            with self.subTest(line=line, message=message), self.assertRaisesRegex(PineError, message) as error:
                compile_script(source)
            self.assertEqual(error.exception.line, line)

    def test_long_only_and_date_warmup_use_backtest_controls(self):
        script = BRACKET.replace('strategy.long', 'strategy.short').replace('stop=101, limit=125', 'stop=120, limit=90')
        dataset, s = sample((110, 122, 85, 101))
        program = compile_script(script)
        blocked = run(dataset, s, script=program)
        self.assertIn("Long only", blocked.log[0])
        trade, = run(dataset, replace(s, shorts=True), script=program).trades
        self.assertEqual(trade.position.direction, "Short")
        warmup = run(dataset, replace(s, shorts=True, start=dataset.candles[-1].ist.date()), script=program)
        self.assertEqual(warmup.trades, ())
        self.assertIsNone(warmup.position)
