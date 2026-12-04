"""Online, explained signals for MarketData Desk. No broker connection."""

import tkinter as tk
import webbrowser
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from tkinter import ttk
from urllib.parse import urlencode

from backtest import Candle, Dataset
from candle_chart import CandleChart
from crosswatch import AlertStore, INTERVALS, Rules, analyze
from provider import DataError, IST, fetch, make_request


BG, PANEL, TEXT = "#111517", "#1a2023", "#eef3f2"
GREEN, RED, GOLD, BLUE = "#49d5a7", "#ff827f", "#f1c46e", "#87bfff"
LOGIC = """CROSSWATCH ASSIST · HOW A SIGNAL QUALIFIES

DATA & TIMING
Internet is required to fetch Yahoo Finance chart candles through yfinance. TradingView opens the matching symbol/timeframe for visual review in your browser; this app does not read TradingView indicators or your drawings. No Chartink scanner connection is configured in this desktop feature. Feed values may differ from Chartink / TradingView.

Only completed regular NSE/BSE session candles are analyzed (09:15–15:30 IST). Intraday bars close at their interval boundary, capped at 15:30; daily bars close at 15:30. Holidays/special sessions need exchange-calendar support. Nonstandard session rows block analysis. Missing, non-finite, inconsistent or duplicate candles block signals. Missing time slots are not synthesized; check coverage in the chart. EMA seeding uses the first returned close and recursive alpha = 2/(period+1). At least 54 closed candles are required. More warm-up history can change the EMAs.

CROSSOVER · ALL REQUIRED
Bullish: previous EMA20 ≤ EMA50, current EMA20 > EMA50. Bearish: previous EMA20 ≥ EMA50, current EMA20 < EMA50. Parallel or already separated EMAs alone do not qualify.
Gap = abs(EMA20 − EMA50) / EMA50 × 100; default minimum 0.05%.
Movement = (current EMA / EMA three candles earlier − 1) × 100.
EMA20 must move ≥0.10% and EMA50 ≥0.03% in the signal direction. Bullish candles close above open; bearish candles below open. Volume must be positive.

VOLUME + RANGE BREAKOUT · OPTIONAL, ON BY DEFAULT
The crossover volume must be ≥3× the average of the previous 20 candles (editable). The crossover candle is excluded from this average. Bullish close must exceed the prior 20 highs; bearish close must fall below the prior 20 lows. Disabling volume confirmation disables this paired range-breakout rule too.

EMA20 RETEST · OPTIONAL, ON BY DEFAULT
A qualified crossover must first close beyond the EMA20 tolerance zone (default ±0.15%). Then wait for a later candle within 8 candles (editable). The EMA order must remain in the signal direction. The later candle must overlap the EMA20 zone, close beyond EMA20 in the signal direction, and have the correct candle body direction. Its preceding close must be beyond its own EMA20 zone in the signal direction. Separation and both slopes must still pass; volume must be positive. The retest does not require a second volume spike. Multiple qualifying retests after one crossover are allowed, each with its own confirmation time. Opposite/equal EMA order or an expired window cancels the waiting setup.

FILTER COMBINATIONS
Volume ON / retest ON: volume/range-qualified crossover, then retest.
Volume ON / retest OFF: volume/range-qualified crossover.
Volume OFF / retest ON: qualified crossover, then retest.
Both OFF: qualified crossover. Base validation always applies.

MONITORING & ALERTS
Analyze now checks once. Start monitoring checks immediately, then every 3 minutes after each completed scan while this app stays open. The first successful scan per symbol is a silent baseline. Later candle confirmations after that baseline are saved, including signals between polls. Changing inputs pauses monitoring, clears displayed analysis, and requires a new baseline. Failed fetches show an error and cannot produce signals; other symbols continue. The next successful scan catches up within available fetched history.

Alerts are stored locally in SQLite, newest detections first, up to 500 entries. Deduplication uses symbol, market, timeframe, rule settings, direction and exact confirmation time. Both candle-close confirmation and detection time are preserved. Restarting monitoring establishes a fresh baseline; it does not backfill notifications for time spent closed. Historical matches remain visible on the chart but are not labeled as newly detected alerts. A last candle from an earlier date is explicitly labeled historical. A successful fetch means the provider responded, not that prices are real-time.

HUMAN REVIEW
Green/red describes a bullish/bearish setup, amber means waiting or no confirmed setup. These are rule outcomes, not predicted win probabilities. Review the chart and make your own decision. This feature does not place orders, manage positions, compute win rates, or automate exits. The existing Backtest strategy remains separate.
"""


class CrosswatchTab:
    def __init__(self, parent, store_path=None):
        self.parent = parent
        self.queue, self.busy, self.monitoring = Queue(), False, False
        self.generation, self.timer = 0, None
        self.baselines, self.results = {}, {}
        self.store = AlertStore(store_path or Path(__file__).with_name("crosswatch-alerts.sqlite3"))
        self.symbols = tk.StringVar(parent, "SBIN")
        self.market = tk.StringVar(parent, "NSE")
        self.interval = tk.StringVar(parent, "5m")
        self.gap, self.multiplier, self.tolerance, self.window = [tk.StringVar(parent, v) for v in ("0.05", "3", "0.15", "8")]
        self.volume, self.retest = tk.BooleanVar(parent, True), tk.BooleanVar(parent, True)
        self.status = tk.StringVar(parent, "Ready · internet required for analysis")
        header = tk.Frame(parent, bg="#20323d", padx=14, pady=9)
        header.pack(fill="x", pady=(0, 8))
        tk.Label(header, text="Crosswatch Assist", bg="#20323d", fg=BLUE, font=("Segoe UI Semibold", 18)).pack(anchor="w")
        tk.Label(header, text="Semi-automated chart review  ·  EMA20 / EMA50  ·  You make the trading decision", bg="#20323d", fg=TEXT,
                 font=("Segoe UI", 10)).pack(anchor="w")
        controls = ttk.Frame(parent, style="Surface.TFrame", padding=9)
        controls.pack(fill="x")
        for col, (label, variable, choices, width) in enumerate((
            ("Symbols, comma separated", self.symbols, None, 26), ("Exchange", self.market, ("NSE", "BSE"), 7),
            ("Candles", self.interval, tuple(INTERVALS), 6), ("Min gap %", self.gap, None, 7),
            ("Volume ×", self.multiplier, None, 7), ("Touch ±%", self.tolerance, None, 7), ("Window", self.window, None, 6))):
            ttk.Label(controls, text=label, style="Surface.TLabel").grid(row=0, column=col, sticky="w", padx=4)
            widget = ttk.Combobox(controls, textvariable=variable, values=choices, width=width, state="readonly") if choices else ttk.Entry(controls, textvariable=variable, width=width)
            widget.grid(row=1, column=col, sticky="ew", padx=4)
        controls.columnconfigure(0, weight=1)
        buttons = ttk.Frame(controls, style="Surface.TFrame")
        buttons.grid(row=2, column=0, columnspan=7, sticky="ew", pady=(8, 0))
        ttk.Checkbutton(buttons, text="Volume + breakout", variable=self.volume).pack(side="left")
        ttk.Checkbutton(buttons, text="Later EMA20 retest", variable=self.retest).pack(side="left", padx=10)
        self.scan_button = ttk.Button(buttons, text="Analyze now", style="Primary.TButton", command=self.scan)
        self.scan_button.pack(side="right")
        self.monitor_button = ttk.Button(buttons, text="Start monitoring · 3 min", command=self.toggle)
        self.monitor_button.pack(side="right", padx=6)
        self.banner = tk.Label(parent, textvariable=self.status, bg=BG, fg=GOLD, font=("Segoe UI", 10), anchor="w", justify="left", wraplength=900)
        self.banner.pack(fill="x", pady=7)
        self.tabs = ttk.Notebook(parent)
        self.tabs.pack(fill="both", expand=True)
        page, chart_page, rules_page, alerts_page = [ttk.Frame(self.tabs) for _ in range(4)]
        for p, title in ((page, "Signal desk & reasons"), (chart_page, "Chart · EMA20 / 50"), (rules_page, "Strategy logic"), (alerts_page, "Saved alerts")):
            self.tabs.add(p, text=title)
        page.columnconfigure(1, weight=1)
        page.rowconfigure(1, weight=1)
        self.verdict = tk.Label(page, text="Choose symbols and analyze completed candles", bg="#25333d", fg=BLUE,
                                font=("Segoe UI Semibold", 14), anchor="w", padx=12, pady=10)
        self.verdict.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        self.stocks = self.table(page, ("symbol", "state"), ("Symbol", "Latest closed candle"), (100, 205))
        self.stocks.master.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        self.stocks.bind("<<TreeviewSelect>>", self.selected)
        self.checks = self.table(page, ("pass", "rule", "value"), ("Check", "Confirmation rule", "Observed / required"), (65, 215, 290))
        self.checks.master.grid(row=1, column=1, sticky="nsew")
        for name, color in (("pass", GREEN), ("fail", RED), ("off", "#abb9bd")):
            self.checks.tag_configure(name, foreground=color)
        self.chart = CandleChart(chart_page)
        self.chart.pack(fill="both", expand=True)
        self.chart.empty = "Analyze online candles to view the price chart and both EMAs."
        footer = ttk.Frame(chart_page)
        footer.pack(fill="x")
        ttk.Button(footer, text="Open TradingView chart", command=self.open_chart).pack(side="left")
        ttk.Label(footer, text="Visual review · analysis uses Yahoo candles", style="Footer.TLabel").pack(side="left", padx=10)
        text = tk.Text(rules_page, wrap="word", bg=PANEL, fg=TEXT, font=("Segoe UI", 11), padx=20, pady=15, relief="flat")
        scroll = ttk.Scrollbar(rules_page, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        text.pack(fill="both", expand=True)
        text.insert("1.0", LOGIC)
        text.configure(state="disabled")
        self.alerts = self.table(alerts_page, ("detected", "confirmed", "symbol", "direction", "interval", "price"),
                                 ("Detected (IST)", "Confirmed (IST)", "Symbol", "Direction", "Candles", "Close"), (170, 170, 110, 95, 65, 100))
        self.alerts.master.pack(fill="both", expand=True)
        ttk.Button(alerts_page, text="Refresh saved alerts", command=self.load_alerts).pack(anchor="e", pady=4)
        self.load_alerts()
        for var in (self.symbols, self.market, self.interval, self.gap, self.multiplier, self.tolerance, self.window, self.volume, self.retest):
            var.trace_add("write", self.changed)
        self.poll_timer = parent.after(150, self.poll)
        parent.bind("<Destroy>", self.destroyed, add="+")

    def destroyed(self, event):
        if event.widget is self.parent:
            self.monitoring = False
            if self.timer:
                self.parent.after_cancel(self.timer)
            self.parent.after_cancel(self.poll_timer)

    @staticmethod
    def table(parent, columns, titles, widths):
        frame = ttk.Frame(parent)
        table = ttk.Treeview(frame, columns=columns, show="headings", selectmode="browse", height=6)
        for key, title, width in zip(columns, titles, widths):
            table.heading(key, text=title)
            table.column(key, width=width, minwidth=55, stretch=True)
        ys, xs = ttk.Scrollbar(frame, command=table.yview), ttk.Scrollbar(frame, orient="horizontal", command=table.xview)
        table.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        table.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        return table

    def changed(self, *_):
        self.generation += 1
        self.pause()
        self.baselines.clear()
        self.results.clear()
        for table in (self.stocks, self.checks):
            table.delete(*table.get_children())
        self.chart.set_range(None, None, None, "", "")
        self.verdict.configure(text="Settings changed · analyze again", fg=GOLD)
        self.status.set("Monitoring paused · the next monitoring scan establishes a new silent baseline")

    def pause(self):
        self.monitoring = False
        self.monitor_button.configure(text="Start monitoring · 3 min")
        if self.timer:
            self.parent.after_cancel(self.timer)
            self.timer = None

    def toggle(self):
        if self.monitoring:
            self.pause()
            self.status.set("Monitoring paused · saved alerts remain available")
        elif not self.busy:
            self.baselines.clear()
            self.monitoring = True
            self.monitor_button.configure(text="Pause monitoring")
            self.scan()

    def scan(self):
        if self.busy:
            return
        if self.timer:
            self.parent.after_cancel(self.timer)
            self.timer = None
        try:
            rules = Rules(float(self.gap.get()), self.volume.get(), float(self.multiplier.get()), self.retest.get(), float(self.tolerance.get()), int(self.window.get()))
            requests = list({r.symbol: r for r in (make_request(s, self.market.get(), self.interval.get(),
                        "Maximum available" if self.interval.get() != "1d" else "1 year") for s in self.symbols.get().split(","))}.values())
            if len(requests) > 25:
                raise ValueError("Use at most 25 symbols per watchlist.")
        except (ValueError, DataError) as error:
            self.pause()
            self.status.set(str(error))
            return
        self.busy = True
        self.scan_button.configure(state="disabled")
        self.status.set("Connecting to Yahoo Finance chart data… fetching completed candles")
        generation, monitoring = self.generation, self.monitoring

        def worker():
            outcomes = []
            for request in requests:
                try:
                    outcomes.append((request, analyze(fetch(request), request.interval, rules), None))
                except Exception as error:
                    outcomes.append((request, None, str(error)))
            self.queue.put((generation, monitoring, rules, outcomes))
        Thread(target=worker, daemon=True).start()

    def poll(self):
        try:
            generation, monitoring, rules, outcomes = self.queue.get_nowait()
        except Empty:
            pass
        else:
            self.busy = False
            self.scan_button.configure(state="normal")
            if generation == self.generation:
                self.show_outcomes(outcomes, rules, monitoring and self.monitoring)
                if self.monitoring:
                    self.timer = self.parent.after(180000, self.scan)
        self.poll_timer = self.parent.after(150, self.poll)

    def show_outcomes(self, outcomes, rules, monitoring):
        self.results.clear()
        self.stocks.delete(*self.stocks.get_children())
        detected, added, failures = datetime.now(IST).isoformat(timespec="seconds"), 0, 0
        storage_error = ""
        for request, result, error in outcomes:
            symbol = request.symbol
            self.results[symbol] = (request, result, error)
            if error:
                failures += 1
            elif monitoring:
                previous = self.baselines.get(symbol)
                if previous is not None:
                    try:
                        for event in result["events"]:
                            if datetime.fromisoformat(event["confirmed"]) > previous:
                                added += self.store.add(symbol, request.market, request.interval, rules, event, detected)
                    except Exception as exc:
                        storage_error = f" · Alerts could not be saved: {exc}"
                if not storage_error:
                    self.baselines[symbol] = result["latest"]["candle"].to_pydatetime()
                    # Watermark is candle close, not the provider's opening label.
                    from crosswatch import candle_close
                    self.baselines[symbol] = candle_close(self.baselines[symbol], request.interval)
            state = "Data unavailable" if error else result["latest"]["state"]
            self.stocks.insert("", "end", iid=symbol, values=(symbol, state))
        if self.stocks.get_children():
            self.stocks.selection_set(self.stocks.get_children()[0])
            self.selected()
        self.load_alerts()
        self.status.set(f"Checked {datetime.now(IST):%H:%M:%S} IST · Yahoo chart feed · {len(outcomes)-failures}/{len(outcomes)} symbols available"
                        + (f" · {added} new alert(s) · next check in 3 min" if monitoring else " · one-time analysis")
                        + storage_error)
        if added:
            self.parent.bell()

    def selected(self, *_):
        selection = self.stocks.selection()
        if not selection or selection[0] not in self.results:
            return
        request, result, error = self.results[selection[0]]
        self.checks.delete(*self.checks.get_children())
        if error:
            self.verdict.configure(text=f"{request.symbol} · Analysis blocked", fg=RED)
            self.checks.insert("", "end", values=("FAIL", "Data validation / connection", error), tags=("fail",))
            self.chart.set_range(None, None, None, "", "", error=error)
            return
        latest, frame = result["latest"], result["frame"]
        historical = latest["candle"].date() < datetime.now(IST).date()
        color = GREEN if latest["direction"] == "Bullish" else RED
        if not latest["state"].startswith("Alert-ready"):
            color = GOLD
        self.verdict.configure(text=f"{request.symbol} · {latest['direction']} · {latest['state']}"
                               + (" · HISTORICAL" if historical else "")
                               + f"\nCandle {latest['candle']:%d %b %H:%M} IST · close {latest['close']:.2f} · EMA20 {latest['ema20']:.2f} / EMA50 {latest['ema50']:.2f}", fg=color)
        for name, ok, detail in latest["checks"]:
            tag = "off" if ok is None else "pass" if ok else "fail"
            self.checks.insert("", "end", values=({"off": "OFF", "pass": "PASS", "fail": "WAIT"}[tag], name, detail), tags=(tag,))
        candles = tuple(Candle(t.to_pydatetime(), r.open, r.high, r.low, r.close, str(r.volume)) for t, r in frame.iterrows())
        dataset = Dataset(Path("online-chart"), candles, (), request.symbol, request.interval)
        self.chart.set_range(dataset, *dataset.coverage, request.symbol, request.interval)
        from types import SimpleNamespace
        plots = SimpleNamespace(styles=(SimpleNamespace(title="EMA20", color=GREEN, pane="price", width=2),
                                        SimpleNamespace(title="EMA50", color=BLUE, pane="price", width=2)),
                                rows={t.to_pydatetime(): (f, s) for t, f, s in zip(frame.index, result["fast"], result["slow"])})
        markers = {datetime.fromisoformat(e["candle"]): [(("Long" if e["direction"] == "Bullish" else "Short") + " setup confirmed", e["close"])] for e in result["events"]}
        self.chart.set_layers(plots, markers)
        self.chart.legend.configure(state="normal")
        self.chart.legend.delete("1.0", "end")
        self.chart.legend.insert("end", "EMA20 · mint    EMA50 · blue    Triangles: confirmed setups (no orders)")
        self.chart.legend.configure(state="disabled")

    def open_chart(self):
        try:
            request = next(iter(self.results.values()))[0]
            if self.stocks.selection():
                request = self.results[self.stocks.selection()[0]][0]
            url = "https://www.tradingview.com/chart/?" + urlencode(dict(symbol=f"{request.market}:{request.symbol}",
                  interval={"5m": "5", "15m": "15", "30m": "30", "1h": "60", "1d": "D"}[request.interval]))
            webbrowser.open(url)
        except (StopIteration, KeyError):
            self.status.set("Analyze a symbol first, then open its matching TradingView chart.")

    def load_alerts(self):
        self.alerts.delete(*self.alerts.get_children())
        try:
            for a in self.store.history():
                times = [datetime.fromisoformat(a[key]).astimezone(IST).strftime("%d %b %Y %H:%M:%S") for key in ("detected", "confirmed")]
                self.alerts.insert("", "end", values=(*times, a["symbol"], a["direction"], a["interval"], f"{a['close']:.2f}"))
        except Exception as error:
            self.status.set(f"Saved alerts unavailable: {error}")
