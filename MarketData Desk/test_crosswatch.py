import tempfile
import tkinter as tk
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from crosswatch import AlertStore, Rules, analyze, candle_close, closed_frame
from provider import DataError, IST, Request


def candles(bearish=False):
    index = pd.bdate_range("2026-07-01", periods=57, tz=IST)
    rows = [[100, 100, 100, 100, 100] for _ in range(54)]
    rows += [[100, 111, 99, 110, 300], [110, 112, 101, 111, 100], [110, 113, 102, 112, 100]]
    frame = pd.DataFrame(rows, index=index, columns=("open", "high", "low", "close", "volume"))
    if bearish:
        old = frame.copy()
        for key in ("open", "close"):
            frame[key] = 200-old[key]
        frame["high"], frame["low"] = 200-old.low, 200-old.high
    return frame


class SignalTests(unittest.TestCase):
    def test_filter_combinations_directions_and_multiple_retests(self):
        for bearish in (False, True):
            for volume in (False, True):
                for retest in (False, True):
                    with self.subTest(bearish=bearish, volume=volume, retest=retest):
                        frame = candles(bearish)
                        result = analyze(frame, "1d", Rules(volume=volume, retest=retest))
                        self.assertEqual(len(result["events"]), 2 if retest else 1)
                        event = result["events"][0]
                        self.assertEqual(event["direction"], "Bearish" if bearish else "Bullish")
                        self.assertEqual(event["kind"], "retest" if retest else "crossover")
                        self.assertEqual(event["candle"], frame.index[55 if retest else 54].isoformat())

    def test_previous_volume_excludes_cross_and_both_breakout_rules_apply(self):
        frame = candles()
        self.assertEqual(len(analyze(frame, "1d")["events"]), 2)
        frame.loc[frame.index[54], "volume"] = 299
        self.assertFalse(analyze(frame, "1d")["events"])
        self.assertTrue(analyze(frame, "1d", Rules(volume=False))["events"])
        frame = candles()
        frame.loc[frame.index[53], "high"] = 120
        self.assertFalse(analyze(frame, "1d")["events"])

    def test_no_parallel_signals_expiry_and_strict_validation(self):
        self.assertFalse(analyze(candles().iloc[:54], "1d")["events"])
        self.assertEqual(len(analyze(candles(), "1d", Rules(window=1))["events"]), 1)
        for column, value in (("close", float("nan")), ("high", 1), ("volume", -1)):
            f = candles()
            f.loc[f.index[10], column] = value
            with self.assertRaises(DataError):
                analyze(f, "1d")
        with self.assertRaises(DataError):
            analyze(pd.concat([candles(), candles().iloc[-1:]]), "1d")

    def test_closed_candle_exclusion_and_session_cap(self):
        frame = candles()
        now = frame.index[-1].to_pydatetime().replace(hour=15, minute=29)
        result = closed_frame(frame, "1d", now)
        self.assertEqual(len(result), 56)
        stamp = now.replace(hour=15, minute=15)
        self.assertEqual(candle_close(stamp, "1h"), now.replace(hour=15, minute=30))
        with self.assertRaises(ValueError):
            Rules(multiplier=float("nan"))

    def test_durable_deduplication_settings_and_capacity(self):
        with tempfile.TemporaryDirectory() as directory:
            store = AlertStore(Path(directory)/"alerts.db")
            event = analyze(candles(), "1d")["events"][0]
            self.assertTrue(store.add("SBIN", "NSE", "1d", Rules(), event, "2026-11-28T10:00:00+05:30"))
            self.assertFalse(store.add("SBIN", "NSE", "1d", Rules(), event, "2026-11-28T10:01:00+05:30"))
            self.assertTrue(store.add("SBIN", "NSE", "1d", Rules(window=9), event, "2026-11-28T10:02:00+05:30"))
            self.assertEqual(len(AlertStore(store.path).history()), 2)
            for i in range(501):
                store.add(f"S{i}", "NSE", "1d", Rules(), event, "2026-11-28T11:00:00+05:30")
            self.assertEqual(len(store.history()), 500)
            self.assertEqual(store.history()[0]["symbol"], "S500")


class AssistLayoutTests(unittest.TestCase):
    def test_chart_reasons_monitoring_baseline_and_input_reset(self):
        from app import theme
        from crosswatch_ui import CrosswatchTab
        root = tk.Tk()
        root.withdraw()
        try:
            theme(root)
            page = tk.Frame(root)
            page.pack(fill="both", expand=True)
            with tempfile.TemporaryDirectory() as directory:
                desk = CrosswatchTab(page, Path(directory)/"alerts.db")
                request = Request("SBIN", "NSE", "1d")
                frame = candles()
                before = analyze(frame.iloc[:55], "1d")
                desk.show_outcomes([(request, before, None)], Rules(), True)
                self.assertEqual(desk.store.history(), [])
                desk.show_outcomes([(request, analyze(frame, "1d"), None)], Rules(), True)
                self.assertEqual(len(desk.store.history()), 2)
                desk.show_outcomes([(request, analyze(frame, "1d"), None)], Rules(), True)
                self.assertEqual(len(desk.store.history()), 2)
                self.assertTrue(desk.chart.plots)
                self.assertEqual(len(desk.chart.plots.styles), 2)
                self.assertIn("Alert-ready", desk.verdict.cget("text"))
                root.deiconify()
                root.geometry("960x630")
                desk.tabs.select(1)
                root.update()
                self.assertGreater(desk.chart.canvas.winfo_width(), 400)
                self.assertTrue(desk.chart.canvas.find_withtag("plot"))
                desk.interval.set("5m")
                self.assertFalse(desk.monitoring)
                self.assertFalse(desk.baselines)
                self.assertFalse(desk.results)
                root.update()
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
