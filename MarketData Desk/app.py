"""Native Windows shell and the MarketData download tab."""

import os
import tkinter as tk
from datetime import timedelta
from pathlib import Path
from queue import Empty, Queue
from tempfile import NamedTemporaryFile
from threading import Thread
from tkinter import filedialog, ttk

from backtest_ui import BacktestTab
from crosswatch_ui import CrosswatchTab
from provider import (
    CSV_COLUMNS, CUSTOM, INTRADAY, LONG_TERM, MARKETS, DataError, fetch, limit_text,
    make_request, normalize_symbol, range_choices, today_ist,
)


BG, SURFACE, FIELD = "#111517", "#1a2023", "#222a2e"
TEXT, MUTED, LINE, MINT = "#eef3f2", "#abb9bd", "#39464c", "#a8e2cd"
OUTPUT_FOLDER = Path.home() / "Documents" / "MarketData"
FOLDER_SETTING = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "MarketData Desk" / "output-folder.txt"


def theme(root):
    root.configure(background=BG)
    root.option_add("*TCombobox*Listbox.background", FIELD)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", MINT)
    root.option_add("*TCombobox*Listbox.selectForeground", BG)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", font=("Segoe UI", 10), background=BG, foreground=TEXT, bordercolor=LINE,
                    lightcolor=LINE, darkcolor=LINE, troughcolor=BG, focuscolor=MINT, arrowcolor=MUTED)
    hover = "#344249"
    pressed = "#293b42"
    # Clam supplies pale active surfaces, including separate checkbox indicators.
    style.map(".", background=[("disabled", BG), ("pressed", pressed), ("active", hover)],
              foreground=[("disabled", MUTED), ("active", TEXT)])
    for control in ("TCheckbutton", "TRadiobutton", "TMenubutton"):
        style.configure(control, background=SURFACE, foreground=TEXT)
        style.map(control, background=[("disabled", SURFACE), ("pressed", pressed), ("active", hover)],
                  foreground=[("disabled", MUTED), ("active", TEXT)])
    for control in ("TCheckbutton", "TRadiobutton"):
        style.configure(control, indicatorbackground=FIELD, indicatorforeground=TEXT)
        style.map(control, indicatorbackground=[("disabled", LINE), ("selected", MINT), ("active", hover)],
                  indicatorforeground=[("selected", "#101817"), ("!selected", TEXT)])
    for option, color in (("background", FIELD), ("foreground", TEXT),
                          ("activeBackground", hover), ("activeForeground", TEXT)):
        root.option_add("*Menu." + option, color)
    style.configure("Surface.TFrame", background=SURFACE)
    style.configure("Rule.TFrame", background=LINE)
    style.configure("Surface.TLabel", background=SURFACE)
    style.configure("PanelTitle.TLabel", background=SURFACE, font=("Segoe UI Semibold", 12))
    style.configure("Setting.TLabel", background=SURFACE, font=("Segoe UI", 10))
    style.configure("Title.TLabel", font=("Segoe UI Semibold", 20))
    style.configure("Section.TLabel", font=("Segoe UI Semibold", 15), background=SURFACE)
    style.configure("Status.TLabel", font=("Segoe UI Semibold", 11), background=SURFACE)
    style.configure("Success.TLabel", font=("Segoe UI Semibold", 11), background=SURFACE, foreground=MINT)
    style.configure("Error.TLabel", font=("Segoe UI Semibold", 11), background=SURFACE, foreground="#ffc2b6")
    style.configure("Muted.TLabel", background=SURFACE, foreground=MUTED)
    style.configure("Footer.TLabel", foreground=MUTED)
    style.configure("TEntry", fieldbackground=FIELD, padding=(7, 5), insertcolor=TEXT)
    style.configure("TCombobox", fieldbackground=FIELD, background=FIELD, padding=(7, 5))
    style.configure("Setting.TEntry", padding=(5, 3))
    style.configure("Setting.TCombobox", padding=(5, 3))
    style.map("TEntry", bordercolor=[("focus", MINT)])
    style.map("TCombobox", fieldbackground=[("readonly", FIELD)], foreground=[("readonly", TEXT)],
              selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", TEXT)],
              bordercolor=[("focus", MINT)], background=[("active", "#324046")])
    style.configure("TNotebook", borderwidth=0, tabmargins=(0, 0, 0, 4))
    style.configure("TNotebook.Tab", background=FIELD, foreground=MINT, padding=(12, 4),
                    font=("Segoe UI Semibold", 10))
    style.map("TNotebook.Tab", background=[("selected", "#30433f"), ("active", hover)],
              foreground=[("selected", MINT), ("active", TEXT)])
    style.configure("TButton", background=FIELD, padding=(12, 6), font=("Segoe UI Semibold", 10))
    style.configure("Analysis.TButton", padding=(8, 4), font=("Segoe UI", 9))
    style.map("TButton", background=[("active", "#344249")], foreground=[("disabled", "#8d9a9e")])
    style.configure("Primary.TButton", background=MINT, foreground=BG, focuscolor=BG, padding=(12, 7))
    style.map("Primary.TButton", background=[("disabled", "#354048"), ("active", "#c7efdf")],
              foreground=[("disabled", MUTED), ("!disabled", BG)])
    style.configure("Treeview", background=FIELD, fieldbackground=FIELD, rowheight=27, borderwidth=1)
    style.configure("Analysis.Treeview", font=("Segoe UI", 9), rowheight=22)
    style.configure("Treeview.Heading", background="#2b363c", font=("Segoe UI Semibold", 9))
    style.map("Treeview.Heading", background=[("active", "#3b4a52")])
    style.map("Treeview", background=[("selected", "#36554d")], foreground=[("selected", TEXT)])
    style.configure("TScrollbar", background=LINE, lightcolor=LINE, darkcolor=LINE, arrowsize=12)
    style.map("TScrollbar", background=[("active", "#5c6f77")])
    style.configure("TSeparator", background=LINE)
    style.configure("Horizontal.TProgressbar", background=MINT, lightcolor=MINT, darkcolor=MINT)


def default_filename(request, frame):
    first, last = frame.index[0], frame.index[-1]
    return f"{request.symbol}_{request.market}_{request.interval}_{first:%Y-%m-%d}_to_{last:%Y-%m-%d}.csv"


def write_csv(frame, destination):
    with NamedTemporaryFile(dir=destination.parent, suffix=".tmp", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        export = frame.copy(deep=False)
        export.index = frame.index.map(lambda stamp: stamp.isoformat(sep=" ", timespec="seconds"))
        export.index.name = "timestamp_ist"
        export.to_csv(temporary, encoding="utf-8-sig", lineterminator="\r\n")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def folder_path(value):
    folder = Path(value.strip().strip('"')).expanduser()
    if not folder.is_absolute():
        raise ValueError("Enter an absolute folder path.")
    return folder


class Downloader:
    def __init__(self, root, tab, folder_setting):
        self.root = root
        self.folder_setting = folder_setting
        try:
            output_folder = folder_path(folder_setting.read_text(encoding="utf-8"))
        except (OSError, ValueError, RuntimeError):
            output_folder = OUTPUT_FOLDER
        self.output_folder = tk.StringVar(value=str(output_folder))
        self.queue = Queue()
        self.result = None
        self.last_saved_csv = None
        self.busy = False
        today = today_ist()
        self.symbol = tk.StringVar(value="SBIN")
        self.market = tk.StringVar(value="NSE")
        self.data_type = tk.StringVar(value="Intraday")
        self.interval = tk.StringVar()
        self.range = tk.StringVar()
        self.start = tk.StringVar(value=(today - timedelta(days=4)).isoformat())
        self.end = tk.StringVar(value=today.isoformat())
        self.ticker_hint = tk.StringVar()
        self.range_hint = tk.StringVar()
        tab.columnconfigure(1, weight=1)
        tab.rowconfigure(0, weight=1)
        controls = ttk.Frame(tab, style="Surface.TFrame", padding=(17, 15))
        controls.grid(row=0, column=0, padx=(0, 13), sticky="ns")
        results = ttk.Frame(tab, style="Surface.TFrame", padding=(17, 15))
        results.grid(row=0, column=1, sticky="nsew")
        self.build_controls(controls)
        self.build_results(results)
        self.change_type()
        self.symbol.trace_add("write", self.update_symbol)
        self.market.trace_add("write", self.update_symbol)
        self.update_symbol()

    def build_controls(self, panel):
        panel.columnconfigure(0, weight=1)
        ttk.Label(panel, text="Download setup", style="Section.TLabel").grid(sticky="w", columnspan=2)
        ttk.Label(panel, text="Stock symbol", style="Surface.TLabel").grid(row=1, column=0, sticky="w", pady=(11, 3))
        ttk.Label(panel, text="Market", style="Surface.TLabel").grid(row=1, column=1, sticky="w", padx=(8, 0))
        symbol_entry = ttk.Entry(panel, textvariable=self.symbol, width=23)
        symbol_entry.grid(row=2, column=0, sticky="ew")
        symbol_entry.focus_set()
        ttk.Combobox(panel, textvariable=self.market, values=tuple(MARKETS), state="readonly", width=8).grid(
            row=2, column=1, sticky="ew", padx=(8, 0))
        ttk.Label(panel, textvariable=self.ticker_hint, style="Muted.TLabel", wraplength=310).grid(
            row=3, columnspan=2, sticky="w", pady=(4, 0))

        def selector(row, name, variable, *, column=0, span=1, width=17, choices=()):
            inset = (8, 0) if column else 0
            ttk.Label(panel, text=name, style="Surface.TLabel").grid(
                row=row, column=column, columnspan=span, sticky="w", padx=inset, pady=(10, 3))
            picker = ttk.Combobox(panel, textvariable=variable, values=choices, state="readonly", width=width)
            picker.grid(row=row + 1, column=column, columnspan=span, sticky="ew", padx=inset)
            return picker

        kind = selector(4, "Data type", self.data_type, choices=("Intraday", "Daily / long-term"))
        kind.bind("<<ComboboxSelected>>", self.change_type)
        self.interval_picker = selector(4, "Candle interval", self.interval, column=1, width=19)
        self.interval_picker.bind("<<ComboboxSelected>>", self.change_interval)
        self.range_picker = selector(6, "Date range", self.range, span=2)
        self.range_picker.bind("<<ComboboxSelected>>", self.change_range)
        ttk.Label(panel, textvariable=self.range_hint, style="Muted.TLabel", wraplength=310, justify="left").grid(
            row=8, columnspan=2, sticky="w", pady=(5, 0))

        self.custom = ttk.Frame(panel, style="Surface.TFrame")
        self.custom.grid(row=9, columnspan=2, sticky="ew", pady=(8, 0))
        self.custom.columnconfigure((0, 1), weight=1, uniform="dates")
        for col, title, variable in ((0, "Start date (IST)", self.start), (1, "End date (IST)", self.end)):
            padx = (0, 4) if col == 0 else (4, 0)
            ttk.Label(self.custom, text=title, style="Surface.TLabel").grid(row=0, column=col, sticky="w", padx=padx)
            ttk.Entry(self.custom, textvariable=variable, width=13).grid(row=1, column=col, sticky="ew", padx=padx, pady=(3, 0))

        self.download_button = ttk.Button(panel, text="Download candles", style="Primary.TButton", command=self.download)
        self.download_button.grid(row=10, columnspan=2, sticky="ew", pady=(13, 0))

    def build_results(self, panel):
        heading = ttk.Frame(panel, style="Surface.TFrame")
        heading.pack(fill="x")
        ttk.Label(heading, text="Candle preview", style="Section.TLabel").pack(side="left")
        self.save_button = ttk.Button(heading, text="Save CSV…", command=self.save, state="disabled")
        self.save_button.pack(side="right")
        self.status = ttk.Label(panel, text="Ready to download", style="Status.TLabel")
        self.status.pack(fill="x", pady=(9, 2))
        self.detail = ttk.Label(panel, text="Choose a symbol and range to fetch candles from Yahoo Finance.",
                                style="Muted.TLabel", justify="left")
        self.detail.pack(fill="x")
        self.progress = ttk.Progressbar(panel, mode="indeterminate", length=100)
        ttk.Separator(panel).pack(fill="x", pady=(9, 8))
        self.summary = ttk.Label(panel, text="No candles loaded  ·  Timestamps in Asia/Kolkata (IST)",
                                 style="Surface.TLabel", justify="left")
        self.summary.pack(fill="x", pady=(0, 6))

        grid = ttk.Frame(panel, style="Surface.TFrame")
        grid.pack(fill="both", expand=True)
        self.table = ttk.Treeview(grid, columns=("timestamp", *CSV_COLUMNS), show="headings", height=5)
        for key, title, width in zip(("timestamp", *CSV_COLUMNS),
                                     ("Timestamp (IST)", "Open", "High", "Low", "Close", "Volume"),
                                     (146, 68, 68, 68, 68, 82)):
            anchor = "w" if key == "timestamp" else "e"
            self.table.heading(key, text=title, anchor=anchor)
            self.table.column(key, width=width, minwidth=width, anchor=anchor)
        self.table.tag_configure("alternating", background="#263035")
        yscroll = ttk.Scrollbar(grid, orient="vertical", command=self.table.yview)
        xscroll = ttk.Scrollbar(grid, orient="horizontal", command=self.table.xview)
        self.table.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.table.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        grid.rowconfigure(0, weight=1)
        grid.columnconfigure(0, weight=1)
        self.table.bind("<Shift-Left>", lambda _: self.table.xview_scroll(-1, "units"))
        self.table.bind("<Shift-Right>", lambda _: self.table.xview_scroll(1, "units"))
        ttk.Label(panel, text="Save folder", style="Surface.TLabel").pack(anchor="w", pady=(8, 3))
        destination = ttk.Frame(panel, style="Surface.TFrame")
        destination.pack(fill="x")
        ttk.Entry(destination, textvariable=self.output_folder).pack(side="left", fill="x", expand=True)
        ttk.Button(destination, text="Browse…", command=self.browse_folder).pack(side="left", padx=(7, 0))
        panel.bind("<Configure>", self.resize_notes)

    def resize_notes(self, event):
        for label in (self.detail, self.summary):
            label.configure(wraplength=max(150, event.width - 36))

    def update_symbol(self, *_):
        try:
            symbol = normalize_symbol(self.symbol.get(), self.market.get())
        except DataError:
            self.ticker_hint.set("Examples  SBIN, RELIANCE, TCS")
        else:
            self.ticker_hint.set(f"Yahoo ticker  {symbol}{MARKETS[self.market.get()]}")

    def change_type(self, *_):
        intraday = self.data_type.get() == "Intraday"
        options = {code: entry[0] for code, entry in INTRADAY.items()} if intraday else LONG_TERM
        self.intervals = {label: code for code, label in options.items()}
        self.interval_picker.configure(values=tuple(self.intervals))
        self.interval.set("5 minutes" if intraday else "1 day")
        self.range.set("5 days" if intraday else "1 year")
        self.change_interval()

    def change_interval(self, *_):
        interval = self.intervals[self.interval.get()]
        choices = range_choices(interval)
        self.range_picker.configure(values=choices)
        if self.range.get() not in choices:
            self.range.set("")
        self.change_range()

    def change_range(self, *_):
        interval = self.intervals[self.interval.get()]
        hint = limit_text(interval)
        if self.range.get() == CUSTOM:
            self.custom.grid()
            if interval in INTRADAY:
                first = today_ist() - timedelta(days=INTRADAY[interval][2] - 1)
                hint += f" Earliest start {first}."
            hint += " Use YYYY-MM-DD, both dates inclusive."
        else:
            self.custom.grid_remove()
            if not self.range.get():
                hint += " Select a new range."
            elif interval in INTRADAY:
                hint += " Quick ranges include today in IST."
        self.range_hint.set(hint)

    def set_status(self, title, detail, style="Status.TLabel"):
        self.status.configure(text=title, style=style)
        self.detail.configure(text=detail)

    def download(self):
        if self.busy:
            return
        try:
            request = make_request(self.symbol.get(), self.market.get(), self.intervals[self.interval.get()],
                                   self.range.get(), self.start.get(), self.end.get())
        except DataError as error:
            self.set_status("Check download setup", str(error), "Error.TLabel")
            return
        self.busy = True
        self.download_button.state(["disabled"])
        self.save_button.state(["disabled"])
        span = f"{request.start} through {request.end} IST" if request.start else self.range.get()
        self.set_status(f"Downloading {request.ticker}", f"{self.interval.get()} candles · {span}")
        self.progress.pack(fill="x", pady=(5, 4), after=self.detail)
        self.progress.start(15)
        Thread(target=self.download_worker, args=(request,), daemon=True).start()
        self.root.after(60, self.poll)

    def download_worker(self, request):
        try:
            frame = fetch(request)
        except DataError as error:
            self.queue.put((request, str(error), None))
        except Exception:
            self.queue.put((request, "Yahoo returned data the app could not read. Try another range.", None))
        else:
            self.queue.put((request, "", frame))

    def poll(self):
        try:
            request, error, frame = self.queue.get_nowait()
        except Empty:
            self.root.after(60, self.poll)
            return
        self.busy = False
        self.progress.stop()
        self.progress.pack_forget()
        self.download_button.state(["!disabled"])
        if error:
            self.set_status("Download unsuccessful", error, "Error.TLabel")
            if self.result is not None:
                self.save_button.state(["!disabled"])
            return
        self.result = (request, frame)
        self.save_button.state(["!disabled"])
        self.set_status(f"Downloaded {len(frame):,} rows", "The candles are ready to preview and save as CSV.", "Success.TLabel")
        self.render_preview(request, frame)

    def render_preview(self, request, frame):
        first, last = frame.index[0], frame.index[-1]
        interval = INTRADAY[request.interval][0] if request.interval in INTRADAY else LONG_TERM[request.interval]
        self.summary.configure(text=f"{request.ticker}  ·  {interval}  ·  {len(frame):,} rows\n"
                                    f"{first:%Y-%m-%d %H:%M} → {last:%Y-%m-%d %H:%M} IST")
        self.table.delete(*self.table.get_children())
        display = frame.astype(object)
        display = display.where(display.notna(), "")
        for index, (stamp, *values) in enumerate(display.itertuples(name=None)):
            prices = [f"{value:,.4f}".rstrip("0").rstrip(".") if value != "" else "" for value in values[:-1]]
            volume = f"{values[-1]:,}" if values[-1] != "" else ""
            self.table.insert("", "end", values=(stamp.strftime("%Y-%m-%d %H:%M"), *prices, volume),
                              tags=("alternating",) if index % 2 else ())
        self.table.yview_moveto(0)

    def remember_folder(self, folder):
        self.output_folder.set(str(folder))
        try:
            self.folder_setting.parent.mkdir(parents=True, exist_ok=True)
            self.folder_setting.write_text(str(folder), encoding="utf-8")
        except OSError:
            return False
        return True

    def browse_folder(self):
        try:
            initial = folder_path(self.output_folder.get())
            if not initial.is_dir():
                initial = Path.home()
        except (OSError, ValueError, RuntimeError):
            initial = Path.home()
        chosen = filedialog.askdirectory(parent=self.root, title="Choose CSV save folder", initialdir=initial)
        if chosen and not self.remember_folder(Path(chosen)):
            self.set_status("Save folder selected", "The app could use this folder now but could not remember it for next time.")

    def save(self):
        if self.result is None or self.busy:
            return
        request, frame = self.result
        try:
            initial = folder_path(self.output_folder.get())
            initial.mkdir(parents=True, exist_ok=True)
        except (OSError, ValueError, RuntimeError):
            self.set_status("Check the save folder", "Enter a writable absolute folder path or choose one with Browse.",
                            "Error.TLabel")
            return
        filename = filedialog.asksaveasfilename(parent=self.root, title="Save candles as CSV", initialdir=initial,
                                                initialfile=default_filename(request, frame), defaultextension=".csv",
                                                filetypes=(("CSV files", "*.csv"),), confirmoverwrite=True)
        if not filename:
            return
        destination = Path(filename)
        try:
            write_csv(frame, destination)
        except (OSError, ValueError):
            self.set_status("CSV could not be saved", "Choose a writable folder or close the destination file in Excel.",
                            "Error.TLabel")
            return
        remembered = self.remember_folder(destination.parent)
        self.last_saved_csv = destination
        detail = str(destination)
        if not remembered:
            detail += "\nThe app could not remember this folder for next time."
        self.set_status(f"Saved {len(frame):,} rows", detail, "Success.TLabel")


def create_app(root, folder_setting=FOLDER_SETTING):
    theme(root)
    root.title("MarketData Desk")
    width = min(1560, max(960, root.winfo_screenwidth() - 54))
    height = min(940, max(630, root.winfo_screenheight() - 90))
    root.geometry(f"{width}x{height}")
    root.minsize(960, 630)
    shell = ttk.Frame(root, padding=(16, 6, 16, 6))
    shell.pack(fill="both", expand=True)
    ttk.Label(shell, text="MarketData Desk", style="Title.TLabel").pack(anchor="w")
    ttk.Label(shell, text="Indian market history  /  Yahoo Finance", style="Footer.TLabel").pack(anchor="w", pady=(0, 5))
    tabs = ttk.Notebook(shell)
    tabs.pack(fill="both", expand=True)
    tabs.enable_traversal()
    tab = ttk.Frame(tabs)
    tabs.add(tab, text="Market Data", underline=0)
    backtest_page = ttk.Frame(tabs)
    tabs.add(backtest_page, text="Backtest", underline=0)
    ttk.Label(shell, text="For research and backtesting. Data can contain gaps or incomplete candles. Check it before relying on your results.",
              style="Footer.TLabel", wraplength=890).pack(anchor="w", pady=(7, 0))
    downloader = Downloader(root, tab, folder_setting)
    downloader.backtest = BacktestTab(backtest_page, downloader)
    assist_page = ttk.Frame(tabs)
    tabs.add(assist_page, text="Crosswatch Assist")
    downloader.crosswatch = CrosswatchTab(assist_page)
    root.bind("<Control-d>", lambda _: downloader.download() if tabs.select() == str(tab) else None)
    root.bind("<Control-s>", lambda _: downloader.save() if tabs.select() == str(tab)
              else downloader.backtest.save() if tabs.select() == str(backtest_page) else None)
    return downloader


if __name__ == "__main__":
    window = tk.Tk()
    create_app(window)
    window.mainloop()
