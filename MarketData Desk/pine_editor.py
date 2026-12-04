"""Local Pine text editor using the desktop app's existing theme."""

import tkinter as tk
import hashlib
from pathlib import Path
from tkinter import filedialog, ttk

from pine import PineError, compile_script
from candle_chart import CandleChart


class ChartPine(ttk.Frame):
    def __init__(self, parent, backtest):
        super().__init__(parent, style="Surface.TFrame", padding=(4, 4))
        self.pack_propagate(False)  # The Backtest viewport sets the height of the first section.
        ttk.Label(self, text="Chart & Pine Editor", style="PanelTitle.TLabel").pack(anchor="w", padx=8, pady=(5, 4))
        self.summary = ttk.Label(self, style="Surface.TLabel",
                                 padding=(8, 4), justify="left")
        self.switch = ttk.Frame(self, style="Surface.TFrame")
        self.choice = tk.StringVar(self, value="Chart")
        for name in ("Chart", "Pine Editor"):
            ttk.Radiobutton(self.switch, text=name, value=name, variable=self.choice,
                            command=self.layout).pack(side="left", padx=5)
        self.split = ttk.Panedwindow(self, orient="horizontal")
        self.split.pack(fill="both", expand=True)
        self.chart = CandleChart(self.split)
        self.editor = PineEditor(self.split, backtest)
        self.ratio = 0.6
        self.compact = None
        self.split.bind("<ButtonRelease-1>", self.remember_split)
        self.bind("<Configure>", self.resize)

    def set_summary(self, text):
        self.summary.configure(text=text)
        if text:
            self.summary.pack(side="bottom", fill="x", before=self.split)
        else:
            self.summary.pack_forget()

    def resize(self, e):
        self.summary.configure(wraplength=max(160, e.width - 20))
        compact = e.width < max(650, 260 + self.editor.toolbar.winfo_reqwidth() + 24)
        if self.compact != compact:
            self.compact = compact
            self.layout()
        elif not compact:
            self.place_sash()

    def layout(self):
        for widget in self.split.panes():
            self.split.forget(widget)
        if self.compact:
            self.switch.pack(side="top", fill="x", before=self.split)
            self.split.add(self.chart if self.choice.get() == "Chart" else self.editor)
        else:
            self.switch.pack_forget()
            self.split.add(self.chart, weight=3)
            self.split.add(self.editor, weight=2)
            self.after_idle(self.place_sash)

    def place_sash(self):
        if len(self.split.panes()) == 2:
            width = self.split.winfo_width()
            right_limit = width - self.editor.toolbar.winfo_reqwidth() - 22
            self.split.sashpos(0, max(240, min(right_limit, round(width * self.ratio))))

    def remember_split(self, _):
        if not self.compact and len(self.split.panes()) == 2:
            self.ratio = self.split.sashpos(0) / max(1, self.split.winfo_width())
            self.place_sash()
            self.ratio = self.split.sashpos(0) / max(1, self.split.winfo_width())

    def show(self, name):
        self.choice.set(name)
        if self.compact:
            self.layout()
        if name == "Pine Editor":
            self.after_idle(self.editor.text.focus_set)


class PineEditor(ttk.Frame):
    def __init__(self, parent, backtest):
        super().__init__(parent, padding=(8, 6), style="Surface.TFrame")
        self.backtest = backtest
        self.origin = "Pasted script"
        panel = self
        ttk.Label(panel, text="Pine Script Editor", style="Status.TLabel").pack(anchor="w", pady=(0, 4))
        toolbar = self.toolbar = ttk.Frame(panel, style="Surface.TFrame")
        toolbar.pack(fill="x", pady=(0, 8))
        ttk.Button(toolbar, text="Open .pine…", command=self.open_file, style="Analysis.TButton").pack(side="left")
        ttk.Button(toolbar, text="Validate Script", command=self.validate, style="Analysis.TButton").pack(side="left", padx=5)
        ttk.Button(toolbar, text="Run Script Backtest", command=self.run, style="Analysis.TButton").pack(side="left")
        self.status = ttk.Label(panel, style="Muted.TLabel", justify="left")
        panel.bind("<Configure>", lambda event: self.status.configure(wraplength=max(250, event.width - 30)))
        body = self.body = ttk.Frame(panel)
        body.pack(fill="both", expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)
        self.gutter = tk.Canvas(body, width=34, height=1, bg="#222a2e", highlightthickness=0)
        self.gutter.grid(row=0, column=0, sticky="ns")
        self.text = tk.Text(body, wrap="none", undo=True, width=1, height=1, bg="#111517", fg="#eef3f2", insertbackground="#a8e2cd",
                            selectbackground="#36554d", font=("Consolas", 11), relief="flat", padx=7, pady=6)
        self.text.grid(row=0, column=1, sticky="nsew")
        self.hint = tk.Label(self.text, text="Paste a Pine v6 strategy or indicator…", bg="#111517", fg="#9ba9af",
                             font=("Consolas", 10), cursor="xterm", borderwidth=0)
        self.hint.place(x=7, y=6)
        self.hint.bind("<Button-1>", lambda _: self.text.focus_set())
        vertical = ttk.Scrollbar(body, orient="vertical", command=self.text.yview)
        horizontal = ttk.Scrollbar(body, orient="horizontal", command=self.text.xview)
        vertical.grid(row=0, column=2, sticky="ns")
        horizontal.grid(row=1, column=1, sticky="ew")
        self.text.configure(yscrollcommand=lambda a, b: (vertical.set(a, b), self.numbers()), xscrollcommand=horizontal.set)
        self.text.bind("<Configure>", lambda _: self.numbers())
        self.text.bind("<<Modified>>", self.changed)
        self.text.bind("<Tab>", self.indent)
        self.text.tag_configure("error-line", background="#5a3331", foreground="#ffffff")

    def digest(self):
        return hashlib.sha256(self.text.get("1.0", "end-1c").encode("utf-8")).hexdigest()

    def message(self, text):
        if self.text.compare("end-1c", "==", "1.0"):
            self.hint.place(x=7, y=6)
        else:
            self.hint.place_forget()
        self.status.configure(text=text)
        self.status.pack(side="bottom", fill="x", pady=(3, 0), before=self.body)

    def numbers(self):
        self.gutter.delete("all")
        index = self.text.index("@0,0 linestart")
        while (line := self.text.dlineinfo(index)) is not None:
            self.gutter.create_text(29, line[1] + line[3] / 2, anchor="e", text=index.split(".")[0],
                                    font=("Consolas", 10), fill="#abb9bd")
            following = self.text.index(f"{index} + 1 line")
            if following == index:
                break
            index = following

    def changed(self, _):
        if self.text.edit_modified():
            self.text.edit_modified(False)
            self.text.tag_remove("error-line", "1.0", "end")
            self.message("Script changed. Validate it or run a fresh backtest.")
            self.numbers()
            self.backtest.queue_chart()

    def indent(self, _):
        self.text.insert("insert", "    ")
        return "break"

    def open_file(self):
        selected = filedialog.askopenfilename(parent=self, title="Open Pine script", filetypes=[("Pine scripts", "*.pine")])
        if not selected:
            return
        path = Path(selected)
        try:
            with path.open(encoding="utf-8-sig") as stream:
                source = stream.read(65_537)
        except (OSError, UnicodeError):
            self.message("Could not open this .pine file. Choose a readable UTF-8 file.")
            return
        if len(source) > 65_536:
            self.message("This editor supports scripts up to 64 KiB of text.")
            return
        self.text.delete("1.0", "end")
        self.text.insert("1.0", source)
        self.text.edit_reset()
        self.text.edit_modified(False)
        self.origin = path.name
        self.message(f"Opened {path.name}. Validate before running.")
        self.numbers()
        self.backtest.queue_chart()

    def validate(self):
        self.text.edit_modified(False)
        self.text.tag_remove("error-line", "1.0", "end")
        try:
            program = compile_script(self.text.get("1.0", "end-1c"), origin=self.origin)
        except PineError as error:
            location = f"{error.line}.0"
            self.text.tag_add("error-line", location, f"{location} lineend + 1c")
            self.text.see(location)
            self.text.mark_set("insert", location)
            self.message(str(error))
            return None
        if program.indicator:
            self.message(self.backtest.plot_indicator(program))
            return program
        fill = program.identity.close_orders
        timing = "" if fill is None else (" • Script uses signal close" if fill else " • Script uses next open")
        self.message(f"Valid Pine v6 strategy • {program.identity.title} • {program.identity.digest[:12]}{timing}")
        return program

    def run(self):
        program = self.validate()
        if program is None:
            self.backtest.open_pine()
            return
        if program.indicator:
            if self.backtest.preview is not None:
                self.backtest.close_settings()
                self.backtest.workspace.show("Chart")
                self.backtest.view.yview_moveto(0)
            else:
                self.backtest.open_pine()
            return
        result = self.backtest.run(script=program)
        if result is None:
            self.message(self.backtest.status.cget("text"))
            return
        self.message(f"Completed · {program.identity.title} · {program.identity.digest[:12]}")
