"""Backtest tab for the existing Tk desktop shell."""

import tkinter as tk
from datetime import date, time
from math import isfinite
from pathlib import Path
from tkinter import filedialog, ttk

from backtest import BacktestError, INTERVAL_LABELS, IST, STRATEGY, Settings, gaps, read_csv, run, stamp_text
from backtest_report import (
    COST_NOTE, GAP_NOTE, TRADE_HEADERS, data_summary, equity_curve, fill_assumptions, metrics, money,
    open_note, price, save_pdf, setting_summary, strategy_details, strategy_name, trade_row,
)
from candle_chart import trade_markers
from pine_editor import ChartPine


class BacktestTab:
    def __init__(self, parent, downloader):
        self.parent = parent
        self.downloader = downloader
        self.dataset = self.result = None
        self.preview = self.refresh_job = self.chart_key = self.layer_key = None
        self.run_settings = ()
        self.fills = {}
        self.values = {}
        self.interval_codes = {f"{label} ({code})": code for code, label in INTERVAL_LABELS.items()}
        source = ttk.Frame(parent, style="Surface.TFrame", padding=(8, 5))
        source.pack(fill="x", pady=(0, 5))
        ttk.Button(source, text="Browse CSV…", command=self.browse, style="Analysis.TButton").pack(side="left")
        ttk.Button(source, text="Use last export", command=self.use_last, style="Analysis.TButton").pack(side="left", padx=5)
        ttk.Button(source, text="Open Pine Script Editor", command=self.open_pine, style="Analysis.TButton").pack(side="left", padx=(0, 5))
        self.settings_button = ttk.Button(source, text="⚙  Strategy settings", command=self.toggle_settings)
        self.settings_button.pack(side="right", padx=(8, 0))
        self.report_button = ttk.Button(source, text="Save PDF Report…", command=self.save, state="disabled", style="Analysis.TButton")
        self.report_button.pack(side="right")
        self.source_name = tk.StringVar(parent, value="Select a MarketData Desk CSV")
        ttk.Label(source, textvariable=self.source_name, style="Surface.TLabel", width=1).pack(
            side="left", fill="x", expand=True, padx=6)

        self.status = ttk.Label(parent, text="Backtests and reports run locally.", style="Footer.TLabel")
        self.status.pack(side="bottom", fill="x", pady=(4, 0))
        parent.bind("<Configure>", lambda event: self.status.configure(wraplength=max(300, event.width - 12)))
        desk = ttk.Frame(parent)
        desk.pack(fill="both", expand=True)
        self.view = tk.Canvas(desk, background="#39464c", highlightthickness=0, width=1, height=1,
                              yscrollincrement=18, takefocus=True)
        scrollbar = ttk.Scrollbar(desk, orient="vertical", command=self.view.yview)
        scrollbar.pack(side="right", fill="y")
        self.view.configure(yscrollcommand=scrollbar.set)
        self.view.pack(fill="both", expand=True)
        self.analysis = ttk.Frame(self.view, style="Rule.TFrame", padding=1)
        self.analysis.columnconfigure((0, 1), weight=1, uniform="panels")
        self.analysis_window = self.view.create_window(0, 0, anchor="nw", window=self.analysis)
        self.workspace = ChartPine(self.analysis, self)
        self.workspace.grid(row=0, column=0, columnspan=2, sticky="nsew", pady=(0, 6))
        self.pine_editor = self.workspace.editor
        self.build_results()
        self.view.bind("<Configure>", self.layout_analysis)
        self.view.bind("<Prior>", lambda _: self.view.yview_scroll(-1, "pages"))
        self.view.bind("<Next>", lambda _: self.view.yview_scroll(1, "pages"))
        self.analysis.bind("<Configure>", lambda e: self.view.configure(scrollregion=(0, 0, e.width, e.height)))
        self.bind_analysis_scroll(self.view)
        self.build_settings_panel(desk)
        self.parent.winfo_toplevel().bind("<Escape>", self.close_settings, add="+")
        for variable in self.values.values():
            variable.trace_add("write", self.queue_chart)

    def build_settings_panel(self, desk):
        panel = self.settings_panel = ttk.Frame(desk, style="Surface.TFrame", borderwidth=1, relief="solid", padding=12)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=1)
        head = ttk.Frame(panel, style="Surface.TFrame")
        head.grid(row=0, column=0, sticky="ew")
        ttk.Label(head, text="Strategy settings", style="PanelTitle.TLabel").pack(side="left")
        self.close_button = ttk.Button(head, text="Close", command=self.close_settings, style="Analysis.TButton")
        self.close_button.pack(side="right")
        ttk.Label(panel, textvariable=self.source_name, style="Muted.TLabel", wraplength="9c").grid(
            row=1, column=0, sticky="w", pady=(4, 10))
        body = ttk.Frame(panel, style="Surface.TFrame")
        body.grid(row=2, column=0, sticky="nsew")
        view = self.settings_view = tk.Canvas(body, bg="#1a2023", width="10c", height=1, highlightthickness=0)
        scroll = ttk.Scrollbar(body, orient="vertical", command=view.yview)
        scroll.pack(side="right", fill="y")
        view.pack(fill="both", expand=True)
        view.configure(yscrollcommand=scroll.set)
        controls = ttk.Frame(view, style="Surface.TFrame")
        self.build_controls(controls)
        window = view.create_window(0, 0, window=controls, anchor="nw")
        view.bind("<Configure>", lambda e: view.itemconfigure(window, width=e.width))
        controls.bind("<Configure>", lambda e: view.configure(scrollregion=(0, 0, e.width, e.height)))
        for widget in (view, controls, *controls.winfo_children()):
            widget.bind("<MouseWheel>", self.scroll_settings)
        footer = ttk.Frame(panel, style="Surface.TFrame")
        footer.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        ttk.Label(footer, text=f"Built-in strategy · {STRATEGY}", style="Muted.TLabel").pack(anchor="w", pady=(0, 5))
        self.run_button = ttk.Button(footer, text="Run EMA backtest", style="Primary.TButton", command=self.run, state="disabled")
        self.run_button.pack(side="left", fill="x", expand=True)
        self.pine_run_button = ttk.Button(footer, text="Run Pine script", command=self.pine_editor.run, state="disabled")
        self.pine_run_button.pack(side="left", fill="x", expand=True, padx=(6, 0))

    def toggle_settings(self):
        if self.settings_panel.winfo_ismapped():
            self.close_settings()
            return
        self.place_settings()
        self.settings_panel.lift()
        self.close_button.focus_set()

    def place_settings(self):
        panel = self.settings_panel
        panel.place(relx=1, anchor="ne", relheight=1, width=min(panel.winfo_reqwidth(), panel.master.winfo_width()))

    def close_settings(self, _=None):
        if self.settings_panel.winfo_ismapped():
            self.settings_panel.place_forget()
            self.settings_button.focus_set()
            return "break"

    def open_pine(self):
        self.close_settings()
        self.view.yview_moveto(0)
        self.workspace.show("Pine Editor")

    def layout_analysis(self, event):
        self.view.itemconfigure(self.analysis_window, width=event.width)
        if self.settings_panel.winfo_manager() == "place":
            self.place_settings()
        stacked = event.width < 690
        self.summary_page.grid_configure(columnspan=2 if stacked else 1, padx=(0, 0 if stacked else 1))
        self.trades_page.grid_configure(row=2 if stacked else 1, column=0 if stacked else 1,
                                        columnspan=2 if stacked else 1)
        self.data_page.grid_configure(row=3 if stacked else 2)
        self.analysis.rowconfigure(0, minsize=max(1, event.height - 2))
        self.analysis.rowconfigure(1, minsize=max(175, round(event.height * 0.35)))
        notes_height = round(event.height * 0.26)
        self.analysis.rowconfigure(2, minsize=175 if stacked else notes_height)
        self.analysis.rowconfigure(3, minsize=notes_height if stacked else 0)

    def bind_analysis_scroll(self, widget):
        if widget.winfo_class() in ("Text", "Treeview"):
            widget.bind("<MouseWheel>", self.scroll_at_edge, add="+")
        elif widget.winfo_class() in ("Canvas", "Label", "TFrame", "TLabel", "TButton", "TRadiobutton", "TMenubutton"):
            widget.bind("<MouseWheel>", self.scroll_analysis, add="+")
        if widget.winfo_class() in ("Text", "Treeview", "TButton", "TMenubutton", "TRadiobutton") or widget is self.workspace.chart.canvas:
            widget.bind("<FocusIn>", self.reveal_analysis_control, add="+")
        for child in widget.winfo_children():
            self.bind_analysis_scroll(child)

    def scroll_analysis(self, event):
        self.view.yview_scroll(-3 if event.delta > 0 else 3, "units")
        return "break"

    def scroll_at_edge(self, event):
        first, last = event.widget.yview()
        if (event.delta > 0 and first <= 0) or (event.delta < 0 and last >= 1):
            return self.scroll_analysis(event)

    def reveal_analysis_control(self, event):
        view, widget = self.view, event.widget
        offset = widget.winfo_rooty() - view.winfo_rooty()
        bottom = offset + widget.winfo_height() - view.winfo_height()
        if offset < 0 or bottom > 0:
            delta = offset if offset < 0 or widget.winfo_height() > view.winfo_height() else bottom
            self.view.yview_moveto((view.canvasy(0) + delta) / max(1, self.analysis.winfo_height()))

    def queue_chart(self, *_):
        if self.refresh_job is None:
            self.refresh_job = self.parent.after_idle(self.refresh_chart)

    def chart_dates(self):
        try:
            start, end = (date.fromisoformat(self.value(k)) for k in ("start", "end"))
        except ValueError:
            raise BacktestError("Enter chart dates as YYYY-MM-DD.") from None
        first, last = self.dataset.coverage
        if not first <= start <= end <= last:
            raise BacktestError(f"Choose chart dates between {first} and {last}, in chronological order.")
        return start, end

    def preview_key(self):
        return (id(self.dataset), self.pine_editor.digest(),
                *(self.value(k) for k in ("start", "end", "symbol", "interval", "tick")))

    def plot_indicator(self, program):
        self.preview = None
        if self.dataset is None:
            self.refresh_chart()
            return "Valid indicator. Import a CSV, then validate again to plot it."
        try:
            start, end = self.chart_dates()
            try:
                tick = float(self.value("tick"))
            except ValueError:
                tick = 0
            if not isfinite(tick) or tick <= 0:
                raise BacktestError("Enter a positive tick size for this indicator.")
            plots = program.indicator_plots(self.dataset, start, end, tick)
            if not plots.rows:
                raise BacktestError("No usable candles in the selected dates.")
        except BacktestError as error:
            self.refresh_chart()
            return str(error)
        self.preview = self.preview_key(), program.identity.title, plots
        self.refresh_chart()
        return f"Plotted {program.identity.title} on {len(plots.rows):,} candles. Indicator only."

    def refresh_chart(self, *, reveal=False):
        if self.refresh_job is not None:
            self.parent.after_cancel(self.refresh_job)
        self.refresh_job = None
        can_run_pine = self.dataset is not None and self.pine_editor.text.compare("end-1c", ">", "1.0")
        self.pine_run_button.state(["!disabled" if can_run_pine else "disabled"])
        chart = self.workspace.chart
        chart_key = (id(self.dataset), *(self.value(k) for k in ("start", "end", "symbol", "interval")))
        if self.chart_key != chart_key:
            self.chart_key = chart_key
            start = end = None
            error = ""
            if self.dataset:
                try:
                    start, end = self.chart_dates()
                except BacktestError as e:
                    error = str(e)
            chart.set_range(self.dataset, start, end, self.value("symbol"),
                            self.interval_codes.get(self.value("interval"), ""), error)
        if self.preview and self.preview[0] != self.preview_key():
            self.preview = None
            self.pine_editor.message("Indicator source or chart settings changed. Validate again to update the plot.")
        r = self.result
        stale = ""
        if r:
            if r.dataset is not self.dataset:
                stale = "CSV changed"
            elif self.run_settings != tuple(self.value(k) for k in self.values):
                stale = "Settings changed"
            elif r.script and r.script.digest != self.pine_editor.digest():
                stale = "Pine script changed"
            prefix = f"{stale} · Rerun to update. Showing the previous run.\n" if stale else ""
            self.run_label.configure(text=prefix + self.run_caption)
            self.trade_label.configure(text=prefix + self.trade_caption)
        plots = self.preview[2] if self.preview else r.plots if r and not stale else None
        key = id(plots), id(r), bool(stale)
        if self.layer_key != key or reveal:
            chart.set_layers(plots, self.fills if r and not stale else {}, reveal=reveal)
            self.layer_key = key
        parts = []
        if self.preview:
            parts.append(f"Indicator · {self.preview[1]}")
        if stale:
            parts.append(f"{stale} · Rerun to update. Results, Trades and PDF show the previous run.")
        elif r:
            parts.append(self.chart_caption)
        net = sum(t.net for t in r.trades) if r and not stale else 0
        self.workspace.summary.configure(foreground="#49d5a7" if net > 0 else "#ff827f" if net < 0 else "#dce7ef")
        self.workspace.set_summary("\n".join(parts))

    def build_controls(self, panel):
        panel.columnconfigure((0, 1), weight=1, uniform="settings")
        def field(row, col, key, title, initial, choices=()):
            variable = self.values[key] = tk.StringVar(value=initial)
            ttk.Label(panel, text=title, style="Setting.TLabel").grid(row=row, column=col, sticky="w", padx=3)
            if choices:
                widget = ttk.Combobox(panel, textvariable=variable, values=choices, state="readonly", width=11,
                                      font=("Segoe UI", 10), style="Setting.TCombobox")
            else:
                widget = ttk.Entry(panel, textvariable=variable, width=11, font=("Segoe UI", 10), style="Setting.TEntry")
            widget.grid(row=row + 1, column=col, sticky="ew", padx=4, pady=(1, 5))
            widget.bind("<FocusIn>", self.reveal_setting)
            return widget

        def heading(row, title):
            ttk.Label(panel, text=title, style="Status.TLabel").grid(row=row, columnspan=2, sticky="w", padx=3, pady=(4, 2))

        heading(0, "Instrument and dates")
        field(1, 0, "symbol", "Symbol", "")
        interval = field(1, 1, "interval", "Timeframe", "", tuple(self.interval_codes))
        interval.bind("<<ComboboxSelected>>", lambda _: self.show_data())
        field(3, 0, "start", "Start date (IST)", "")
        field(3, 1, "end", "End date (IST)", "")
        heading(5, "Position and costs")
        field(6, 0, "capital", "Capital (INR)", "10000")
        field(6, 1, "shares", "Fixed shares (optional)", "")
        field(8, 0, "allocation", "Allocation (%)", "100")
        field(8, 1, "side", "Direction", "Long only", ("Long only", "Long and short"))
        field(10, 0, "tick", "Tick size (INR)", "0.05")
        field(10, 1, "brokerage", "Brokerage / order (INR)", "0")
        field(12, 0, "charges", "Other charges (%)", "0")
        field(12, 1, "slippage", "Slippage (ticks)", "0")
        heading(14, "Execution and session")
        field(15, 0, "entry", "Entry fill", "Retest close", ("Retest close", "Next candle open"))
        holding = field(15, 1, "holding", "Holding", "Allow overnight", ("Allow overnight", "Intraday square-off"))
        self.session_fields = [field(17, 0, "session_start", "Session start (IST)", "09:15"),
                               field(17, 1, "session_end", "Session end (IST)", "15:30"),
                               field(19, 0, "square_off", "Square-off (IST)", "15:30")]
        holding.bind("<<ComboboxSelected>>", lambda _: self.session_state())
        self.session_state()

    def scroll_settings(self, event):
        self.settings_view.yview_scroll(-int(event.delta / 120), "units")
        return "break"

    def reveal_setting(self, event):
        canvas, widget = self.settings_view, event.widget
        top = canvas.canvasy(0)
        if widget.winfo_y() < top:
            canvas.yview_moveto(widget.winfo_y() / widget.master.winfo_height())
        elif widget.winfo_y() + widget.winfo_height() > top + canvas.winfo_height():
            bottom = widget.winfo_y() + widget.winfo_height() - canvas.winfo_height() + 2
            canvas.yview_moveto(bottom / widget.master.winfo_height())

    def session_state(self):
        enabled = self.value("holding") == "Intraday square-off"
        for field in self.session_fields:
            field.state(["!disabled" if enabled else "disabled"])

    def value(self, key):
        return self.values[key].get().strip()

    def build_results(self):
        summary = self.summary_page = ttk.Frame(self.analysis, style="Surface.TFrame", padding=(8, 5))
        summary.grid(row=1, column=0, sticky="nsew", padx=(0, 1), pady=(0, 1))
        ttk.Label(summary, text="Results", style="PanelTitle.TLabel").pack(anchor="w")
        self.run_label = ttk.Label(summary, text="Run a strategy to see results.", style="Surface.TLabel")
        self.run_label.pack(fill="x", pady=(0, 4))
        summary.bind("<Configure>", lambda event: self.run_label.configure(wraplength=max(200, event.width - 18)))
        cards = ttk.Frame(summary, style="Surface.TFrame")
        cards.pack(fill="x", pady=(5, 12))
        cards.columnconfigure((0, 1), weight=1, uniform="metrics")
        self.key_values = {}
        for index, (name, color) in enumerate((("Total return", "#55dec0"), ("Maximum drawdown", "#ff9a91"),
                                                ("Win rate", "#89bfff"), ("Profit factor", "#d1adff"))):
            card = tk.Frame(cards, bg="#233039", padx=10, pady=5)
            card.grid(row=index//2, column=index%2, sticky="nsew", padx=2, pady=2)
            tk.Label(card, text=name, bg="#233039", fg="#c2d1db", anchor="w").pack(fill="x")
            value = tk.Label(card, text="—", bg="#233039", fg=color, font=("Segoe UI", 12, "bold"),
                             width=1, anchor="w")
            value.pack(fill="x")
            self.key_values[name] = value
        ttk.Label(summary, text="Equity over time", style="PanelTitle.TLabel").pack(anchor="w")
        self.curve_hint = tk.StringVar(value="Run a strategy to plot equity.")
        tk.Label(summary, textvariable=self.curve_hint, fg="#bed5e3", bg="#1a2023",
                 anchor="w", width=1, font=("Segoe UI", 9)).pack(fill="x", pady=(2,4))
        self.chart = tk.Canvas(summary, bg="#142029", highlightthickness=0, height=240, width=1,
                               cursor="crosshair")
        self.curve_points = ()
        self.chart.pack(fill="both", expand=True, pady=(3, 0))
        self.chart.bind("<Configure>", self.draw_curve)
        self.chart.bind("<Motion>", self.hover_curve)
        self.chart.bind("<Leave>", lambda _: self.clear_curve_hover())

        ttk.Label(summary, text="Detailed metrics", style="PanelTitle.TLabel").pack(anchor="w", pady=(16, 6))
        outcome = tk.Frame(summary, bg="#1c2b34", padx=10, pady=8)
        outcome.pack(fill="x", pady=(0, 8))
        self.outcome_chart = tk.Canvas(outcome, width=108, height=108, bg="#1c2b34", highlightthickness=0)
        self.outcome_chart.pack(side="left", padx=(0, 14))
        tk.Label(outcome, text="Closed trade outcomes", bg="#1c2b34", fg="#e4eef4",
                 font=("Segoe UI Semibold", 11)).pack(anchor="w")
        self.outcome_rows = []
        for name, color in (("Wins", "#55dec0"), ("Losses", "#ff8998"), ("Break-even", "#f1c46e")):
            row = tk.Label(outcome, bg="#1c2b34", fg=color, font=("Segoe UI", 10))
            row.pack(anchor="w")
            self.outcome_rows.append((name, color, row))
        self.draw_outcomes(())
        self.stats = self.table(summary, ("Metric (INR)", "Value", "Metric", "Value"),
                                (166, 118, 160, 116), height=1)
        self.stats.tag_configure("even", background="#1e2b34", foreground="#d7eaf0")
        self.stats.tag_configure("odd", background="#26353e", foreground="#e4eff5")
        for col in self.stats["columns"]:
            self.stats.column(col, stretch=True)
        trades = self.trades_page = ttk.Frame(self.analysis, style="Surface.TFrame", padding=(8, 5))
        trades.grid(row=1, column=1, sticky="nsew", pady=(0, 1))
        ttk.Label(trades, text="Trades", style="PanelTitle.TLabel").pack(anchor="w")
        self.trade_label = ttk.Label(trades, text="No backtest run.", style="Surface.TLabel", justify="left")
        self.trade_label.pack(fill="x", pady=(0, 5))
        trades.bind("<Configure>", lambda event: self.trade_label.configure(wraplength=event.width - 20))
        self.trade_grid = self.table(trades, ("Trade #", "Symbol", *TRADE_HEADERS),
                                     (47, 55, 145, 145, 41, 80, 80, 55, 80, 80, 155, 85, 70),
                                     height=3, expand=True, leading=("Trade #", "Symbol", "Side", "Entry candle", "Exit candle", "Net P&L"))

        data = self.data_page = ttk.Frame(self.analysis, style="Surface.TFrame", padding=(8, 5))
        data.grid(row=2, column=0, columnspan=2, sticky="nsew")
        ttk.Label(data, text="Data and Notes", style="PanelTitle.TLabel").pack(anchor="w")
        self.data_label = ttk.Label(data, text="Import a CSV to inspect its coverage.", style="Surface.TLabel", justify="left")
        self.data_label.pack(fill="x", pady=(0, 5))
        data.bind("<Configure>", lambda event: self.data_label.configure(wraplength=event.width - 20))
        self.data_grid = self.table(data, ("Timestamp (original offset)", "Open", "High", "Low", "Close", "Volume"),
                                    (190, 76, 76, 76, 76, 80), height=1)
        ttk.Label(data, text="Validation and run notes", style="Surface.TLabel").pack(anchor="w", pady=(7, 3))
        notes = ttk.Frame(data)
        notes.pack(fill="both", expand=True)
        self.notes = tk.Text(notes, bg="#222a2e", fg="#eef3f2", font=("Segoe UI", 9), relief="flat",
                             wrap="word", width=28, height=2, state="disabled", padx=6, pady=4)
        scroll = ttk.Scrollbar(notes, orient="vertical", command=self.notes.yview)
        self.notes.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.notes.pack(side="left", fill="both", expand=True)

    @staticmethod
    def table(parent, headings, widths, height=5, expand=False, leading=()):
        box = ttk.Frame(parent)
        box.pack(fill="both" if expand else "x", expand=expand)
        columns = headings if leading else tuple(map(str, range(len(headings))))
        grid = ttk.Treeview(box, columns=columns, show="headings", style="Analysis.Treeview", height=height)
        for col, title, width in zip(columns, headings, widths):
            grid.heading(col, text=title, anchor="w")
            grid.column(col, width=width, minwidth=width, stretch=False)
        if leading:
            grid.configure(displaycolumns=(*leading, *(name for name in headings if name not in leading)))
        grid.grid(row=0, column=0, sticky="nsew")
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        vertical = ttk.Scrollbar(box, orient="vertical", command=grid.yview)
        horizontal = ttk.Scrollbar(box, orient="horizontal", command=grid.xview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        def track(scrollbar, first, last):
            scrollbar.set(first, last)
            if float(first) <= 0 and float(last) >= 1:
                scrollbar.grid_remove()
            else:
                scrollbar.grid()

        grid.configure(yscrollcommand=lambda a, b: track(vertical, a, b),
                       xscrollcommand=lambda a, b: track(horizontal, a, b))
        return grid

    def show_status(self, text):
        self.status.configure(text=text)

    def browse(self):
        initial = Path(self.downloader.output_folder.get().strip().strip('"'))
        chosen = filedialog.askopenfilename(parent=self.parent, title="Import market candles", initialdir=initial,
                                             filetypes=[("CSV files", "*.csv")])
        if chosen:
            self.load(Path(chosen))

    def use_last(self):
        if self.downloader.last_saved_csv is None:
            self.show_status("No CSV saved in this app session yet. Use Browse CSV to open a previously saved file.")
        else:
            self.load(self.downloader.last_saved_csv)

    def load(self, path):
        try:
            dataset = read_csv(path)
        except BacktestError as error:
            self.show_status(str(error).replace("\n", " | "))
            return
        self.dataset = dataset
        self.source_name.set(path.name)
        self.values["symbol"].set(dataset.symbol)
        self.values["interval"].set(next((label for label, code in self.interval_codes.items() if code == dataset.interval), ""))
        for key, day in zip(("start", "end"), dataset.coverage):
            self.values[key].set(day.isoformat())
        self.run_button.state(["!disabled"])
        self.data_grid.configure(height=3)
        self.show_data()
        self.view.yview_moveto(0)
        self.show_status("CSV loaded. Open Strategy settings to confirm the symbol, timeframe, and backtest dates." +
                         (" Results and PDF still refer to the last completed run." if self.result else ""))

    def show_data(self):
        d = self.dataset
        if d is None:
            return
        interval = self.interval_codes.get(self.value("interval"))
        possible = tuple(gaps(d.candles, interval)) if interval else ()
        first, last = d.coverage
        self.data_label.configure(text=f"{d.path.name}\n{first} to {last} IST | {len(d.candles):,} usable candles | "
                                       f"{len(d.excluded):,} excluded | First {min(5, len(d.candles))} rows below")
        self.data_grid.delete(*self.data_grid.get_children())
        for bar in d.candles[:5]:
            self.data_grid.insert("", "end", values=(stamp_text(bar.stamp), price(bar.open), price(bar.high),
                                                      price(bar.low), price(bar.close), bar.volume))
        text = [f"Excluded CSV rows: {len(d.excluded):,}", *d.excluded, ""]
        if interval:
            text.extend((f"Possible gaps: {len(possible):,}", GAP_NOTE, *possible))
        else:
            text.append("Confirm the timeframe to check for possible gaps.")
        if self.result and self.result.dataset is d:
            result = self.result
            text.extend(("", "Last run", strategy_name(result), *data_summary(result), *setting_summary(result),
                         *strategy_details(result), *fill_assumptions(result), COST_NOTE,
                         f"Skipped entries: {len(result.log):,}", *result.log))
        self.notes.configure(state="normal")
        self.notes.delete("1.0", "end")
        self.notes.insert("1.0", "\n".join(text))
        self.notes.configure(state="disabled")

    def read_settings(self):
        v = self.value
        intraday = v("holding") == "Intraday square-off"
        start, end = date.fromisoformat(v("start")), date.fromisoformat(v("end"))
        if (start.isoformat(), end.isoformat()) != (v("start"), v("end")):
            raise BacktestError("Enter dates as YYYY-MM-DD.")
        clocks = {}
        if intraday:
            for name in ("session_start", "session_end", "square_off"):
                parsed = time.fromisoformat(v(name))
                if parsed.strftime("%H:%M") != v(name):
                    raise BacktestError("Enter session times as HH:MM in IST.")
                clocks[name] = parsed
        return Settings(start, end, v("symbol"), self.interval_codes.get(v("interval"), ""),
                        capital=float(v("capital")), allocation=float(v("allocation")),
                        fixed_shares=int(v("shares")) if v("shares") else None, shorts=v("side") == "Long and short",
                        tick=float(v("tick")), brokerage=float(v("brokerage")), charges_pct=float(v("charges")),
                        slippage_ticks=int(v("slippage")), next_open=v("entry") == "Next candle open",
                        intraday=intraday, **clocks)

    def run(self, *, script=None):
        if self.dataset is None:
            self.show_status("Import a candle CSV in Backtest before running a strategy.")
            return None
        try:
            result = run(self.dataset, self.read_settings(), script=script)
        except BacktestError as error:
            self.show_status(str(error))
            return
        except (ValueError, OverflowError):
            self.show_status("Check the dates, session times, and numbers. Fixed shares and slippage must be whole numbers.")
            return
        self.result = result
        self.preview = None
        self.run_settings = tuple(self.value(k) for k in self.values)
        self.fills = trade_markers(result)
        self.report_button.state(["!disabled"])
        summary = metrics(result)
        self.draw_outcomes(result.trades)
        self.stats.configure(height=(len(summary) + 1) // 2)
        self.stats.delete(*self.stats.get_children())
        for i in range(0, len(summary), 2):
            self.stats.insert("", "end", values=(*summary[i], *summary[i + 1]),
                              tags=("odd" if (i//2) % 2 else "even",))
        s = result.settings
        identity = f"{strategy_name(result)} | {result.script.digest[:12]}\n" if result.script else ""
        applied = (f"\nINR {money(s.capital)} | Brokerage {money(s.brokerage)}/order | Other {s.charges_pct:g}% | "
                   f"Slip {s.slippage_ticks} ticks | {'Next open' if s.next_open else 'Close fill'}") if result.script else ""
        self.run_caption = f"{identity}{s.symbol} | {s.interval} | {s.start} to {s.end} | {len(result.trades):,} closed{applied}"
        self.trade_caption = f"{identity}{len(result.trades):,} closed trades | Costs and P&L in INR\n{open_note(result)}"
        m = dict(summary)
        change = result.equity[-1][1] - s.capital
        self.key_values["Total return"].configure(text=f"{change/s.capital:+.2%}  ·  ₹{change:+,.2f}",
                                                   fg="#55dec0" if change>=0 else "#ff9a91")
        for key in ("Win rate","Profit factor","Maximum drawdown"):
            self.key_values[key].configure(text=("₹" if key=="Maximum drawdown" else "")+m[key])
        self.clear_curve_hover()
        self.chart_caption = (f"{strategy_name(result)}  ·  {s.start} to {s.end}\n"
                              f"Closed / open {m['Closed / open trades']}   ·   Win rate {m['Win rate']}   ·   "
                              f"Net P&L ₹{m['Net realized P&L']}   ·   Max drawdown ₹{m['Maximum drawdown']}")
        self.trade_grid.delete(*self.trade_grid.get_children())
        self.trade_grid.tag_configure("gain", foreground="#49d5a7")
        self.trade_grid.tag_configure("loss", foreground="#ff827f")
        for number, trade in enumerate(result.trades, 1):
            self.trade_grid.insert("", "end", values=(number, s.symbol, *trade_row(trade)),
                                   tags=("gain" if trade.net > 0 else "loss" if trade.net < 0 else "",))
        self.show_data()
        self.close_settings()
        self.workspace.show("Chart")
        self.view.yview_moveto(0)
        self.refresh_chart(reveal=True)
        self.draw_curve()
        self.show_status("Backtest complete. Scroll down for Results, Trades, and Data and Notes." if result.trades else
                         "Backtest complete. No closed trades in the selected dates. See Trades for any open position.")
        return result

    def draw_outcomes(self, trades):
        chart = self.outcome_chart
        chart.delete("all")
        total = len(trades)
        wins = sum(t.net > 1e-8 for t in trades)
        losses = sum(t.net < -1e-8 for t in trades)
        start = 90
        bounds = (4, 4, 104, 104)
        chart.create_oval(*bounds, fill="#354953", outline="")
        for count, (name, color, row) in zip((wins, losses, total-wins-losses), self.outcome_rows):
            share = count / total if total else 0
            row.configure(text=f"●  {name}    {count:,}   ·   {share:.1%}" if total else f"●  {name}    0   ·   —")
            if count and count == total:
                chart.create_oval(*bounds, fill=color, outline="")
            elif count:
                chart.create_arc(*bounds, start=start, extent=-360*share, fill=color, outline="")
            start -= 360*share
        chart.create_oval(18, 18, 90, 90, fill="#1c2b34", outline="")
        chart.create_text(54, 47, text=f"{total:,}", fill="#ecf7fa", font=("Segoe UI Semibold", 15))
        chart.create_text(54, 67, text="closed", fill="#aec3cf", font=("Segoe UI", 9))

    def clear_curve_hover(self):
        self.chart.delete("equity-hover")
        if self.result:
            self.curve_hint.set("Hover for equity, gain or loss, and return from starting capital.")

    def draw_curve(self, _=None):
        canvas = self.chart
        canvas.delete("all")
        self.curve_points = ()
        if self.result is None or canvas.winfo_width() < 100 or canvas.winfo_height() < 48:
            return
        curve = equity_curve(self.result)
        x0, y0, width, height = 81, canvas.winfo_height() - 22, canvas.winfo_width() - 94, canvas.winfo_height() - 33
        for fraction in (0, 0.5, 1):
            y = y0 - height * fraction
            canvas.create_line(x0, y, x0 + width, y, fill="#39464c")
            canvas.create_text(5, y, text=money(curve.low + (curve.high - curve.low) * fraction), anchor="w",
                               fill="#abb9bd", font=("Segoe UI", 8))
        self.curve_points = tuple((x0 + x, y0 - y) for x, y in curve.points(width, height))
        baseline = self.curve_points[0][1]
        def paint(segment, above):
            if len(segment) < 2:
                return
            canvas.create_polygon((segment[0][0],baseline), *segment, (segment[-1][0],baseline),
                                  fill="#18433f" if above else "#4a303b", outline="")
            canvas.create_line(*segment, fill="#49d9b0" if above else "#ff8190", width=2)
        segment = [self.curve_points[0]]
        above = True
        for x,y in self.curve_points[1:]:
            next_above = y <= baseline
            if above != next_above:
                px,py = segment[-1]
                cross = (px+(x-px)*(baseline-py)/(y-py), baseline)
                segment.append(cross)
                paint(segment, above)
                segment = [cross]
                above = next_above
            segment.append((x,y))
        paint(segment, above)
        canvas.create_line(x0,baseline,x0+width,baseline,fill="#96aab5",dash=(2,5))
        canvas.create_text(x0, y0 + 13, text=str(self.result.equity[0][0].astimezone(IST).date()), anchor="w", fill="#abb9bd")
        canvas.create_text(x0 + width, y0 + 13, text=str(self.result.equity[-1][0].astimezone(IST).date()), anchor="e", fill="#abb9bd")

    def hover_curve(self, event):
        canvas, points, tag = self.chart, self.curve_points, "equity-hover"
        canvas.delete(tag)
        if not points:
            return
        index = round((event.x - points[0][0]) / (points[-1][0] - points[0][0]) * (len(points) - 1))
        index = max(0,min(len(points)-1,index))
        x, y = points[index]
        if index == 0:
            time_label, amount = "Starting equity", self.result.settings.capital
        else:
            stamp, amount = self.result.equity[index - 1]
            time_label = stamp.astimezone(IST).strftime("%Y-%m-%d %H:%M IST")
        canvas.create_line(x, 11, x, canvas.winfo_height() - 22, fill="#596e74", dash=(3, 3), tags=tag)
        canvas.create_oval(x - 4, y - 4, x + 4, y + 4, fill="#a8e2cd", outline="#111517", tags=tag)
        gain = amount-self.result.settings.capital
        performance = f"₹{gain:+,.2f}  ({gain/self.result.settings.capital:+.2%})"
        self.curve_hint.set(f"{time_label}   ·   Equity ₹{money(amount)}   ·   {performance}")
        text = canvas.create_text(event.x + 12, event.y + 12, text=f"{time_label}\nEquity ₹{money(amount)}\n{performance}",
                                  anchor="nw", fill="#eef3f2", font=("Segoe UI", 9), tags=tag)
        left, top, right, bottom = canvas.bbox(text)
        canvas.move(text, min(0, canvas.winfo_width() - right - 8), min(0, canvas.winfo_height() - bottom - 8))
        left, top, right, bottom = canvas.bbox(text)
        box = canvas.create_rectangle(left - 5, top - 4, right + 5, bottom + 4, fill="#222a2e", outline="#596e74", tags=tag)
        canvas.tag_lower(box, text)

    def save(self):
        result = self.result
        if result is None:
            return
        label = f"pine_{result.script.digest[:12]}" if result.script else "backtest"
        name = f"{result.dataset.path.stem[:60]}_{label}_{result.settings.start}_to_{result.settings.end}.pdf"
        destination = filedialog.asksaveasfilename(parent=self.parent, title="Save backtest report", defaultextension=".pdf",
                                                    initialdir=result.dataset.path.parent, initialfile=name,
                                                    filetypes=[("PDF report", "*.pdf")], confirmoverwrite=True)
        if not destination:
            return
        try:
            save_pdf(Path(destination), result)
        except ImportError:
            self.show_status("PDF support is missing. Install the project requirements once, then try again.")
        except Exception as error:
            self.show_status(f"Could not save the PDF. Check the folder and close the file in your PDF viewer. {error}")
        else:
            self.show_status(f"PDF saved to {destination}")
