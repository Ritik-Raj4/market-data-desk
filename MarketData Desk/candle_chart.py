"""Offline candle chart. All layers share the validated CSV's candle timestamps."""

import tkinter as tk
from bisect import bisect_left, bisect_right
from math import isfinite
from tkinter import ttk

from drawing_tools import DrawingTools
from backtest_report import price


PATTERNS = ("Doji", "Hammer", "Bullish Engulfing", "Bearish Engulfing")
UP, DOWN, GOLD = "#49d5a7", "#ff827f", "#f1c46e"
BG, GRID, MUTED = "#111517", "#334047", "#abb9bd"


def patterns_at(bars, index):
    b = bars[index]
    body, span = abs(b.close - b.open), b.high - b.low
    lower = min(b.close, b.open) - b.low
    upper = b.high - max(b.close, b.open)
    names = []
    if span > 0 and body <= span * 0.10:
        names.append("Doji")
    if body > 0 and lower >= 2 * body and upper <= body * 0.5:
        names.append("Hammer")
    if index:
        p = bars[index - 1]
        if p.close < p.open and b.close > b.open and b.open <= p.close and b.close >= p.open:
            names.append("Bullish Engulfing")
        if p.close > p.open and b.close < b.open and b.open >= p.close and b.close <= p.open:
            names.append("Bearish Engulfing")
    return names


def trade_markers(result):
    by_time = {}
    def entry(p):
        by_time.setdefault(p.entry_time, []).append((p.direction + " entry", p.entry))
    for t in result.trades:
        entry(t.position)
        by_time.setdefault(t.exit_time, []).append(("Exit · " + t.reason, t.exit))
    if result.position:
        entry(result.position)
    return by_time


def volume_of(bar):
    try:
        value = float(bar.volume)
        return value if isfinite(value) and value >= 0 else None
    except (ValueError, TypeError):
        return None


class CandleChart(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent, style="Surface.TFrame", padding=(8, 6))
        self.dataset = self.plots = self.geometry_x = self.drag_start = None
        self.pointer = None
        self.markers = {}
        self.first = self.stop = self.left = 0
        self.count = 80
        self.empty = "Import a candle CSV to view its chart."
        head = self.head = ttk.Frame(self, style="Surface.TFrame")
        head.pack(fill="x")
        self.title = ttk.Label(head, style="Status.TLabel", width=1, text="Candles")
        self.title.pack(side="left", fill="x", expand=True)
        button = ttk.Menubutton(head, text="Patterns")
        menu = tk.Menu(button, tearoff=False, background="#222a2e", foreground="#eef3f2",
                       activebackground="#36554d", activeforeground="white")
        self.enabled = {name: tk.BooleanVar(self) for name in PATTERNS}
        for name, var in self.enabled.items():
            menu.add_checkbutton(label=name, variable=var, command=self.draw)
        button.configure(menu=menu)
        button.pack(side="left", padx=3)
        for label, scale in (("−", 1.4), ("+", 1 / 1.4)):
            ttk.Button(head, text=label, width=2, command=lambda f=scale: self.zoom(f)).pack(side="left")
        self.legend = tk.Text(self, height=1, width=1, wrap="none", font=("Segoe UI", 9), borderwidth=0,
                              highlightthickness=0, bg="#1a2023", fg=MUTED, takefocus=False)
        self.legend.insert("end", "Volume below price")
        self.legend.configure(state="disabled")
        self.plot_area = ttk.Frame(self)
        self.plot_area.pack(fill="both", expand=True)
        rail = tk.Frame(self.plot_area, bg="#253541")
        rail.pack(side="left", fill="y")
        self.tools = DrawingTools(self, rail)
        self.canvas = c = tk.Canvas(self.plot_area, bg="#161b23", highlightthickness=1, highlightbackground=GRID,
                                    highlightcolor=UP, takefocus=True, width=1, height=110, cursor="crosshair")
        c.pack(fill="both", expand=True)
        self.scroll = ttk.Scrollbar(self, orient="horizontal", command=self.scroll_to)
        self.hint = "Drag to pan · Wheel to zoom · Hover for candle values"
        self.readout = tk.Label(self, text=self.hint, width=1, height=2, anchor="w", justify="left",
                                bg="#1a2023", fg="#dce7ef", font=("Segoe UI", 9))
        self.bind("<Configure>", lambda e: self.readout.configure(wraplength=max(120, e.width - 20)))
        c.bind("<Configure>", self.draw)
        c.bind("<Motion>", self.hover)
        c.bind("<Leave>", lambda _: self.clear_hover())
        c.bind("<Button-1>", self.start_pan)
        c.bind("<B1-Motion>", self.pan)
        c.bind("<ButtonRelease-1>", self.end_pan)
        c.bind("<MouseWheel>", self.wheel)
        c.bind("<Control-MouseWheel>", self.wheel)
        for key, delta in (("Left", -1), ("Right", 1)):
            c.bind(f"<{key}>", lambda _, d=delta: self.move(self.left + d))
        c.bind("<Escape>", lambda _: self.tools.select("Crosshair"))
        c.bind("<Button-3>", self.tools.context_menu)
        c.bind("<Delete>", lambda _: self.tools.delete())
        c.bind("<Control-z>", lambda _: self.tools.undo())
        c.bind("<Home>", lambda _: self.move(self.first))
        c.bind("<End>", lambda _: self.move(self.stop))

    def set_range(self, dataset, start, end, symbol, interval, error=""):
        bars = dataset.candles if dataset else ()
        first = bisect_left(bars, start, key=lambda b: b.ist.date()) if start else 0
        stop = bisect_right(bars, end, key=lambda b: b.ist.date()) if end else 0
        if error:
            first = stop = 0
        changed = self.dataset is not dataset or (self.first, self.stop) != (first, stop)
        if self.dataset is not dataset:
            self.tools.items.clear()
            self.tools.pending.clear()
            self.tools.widths.clear()
            self.tools.history.clear()
            self.tools.selection(None)
        self.dataset, self.first, self.stop = dataset, first, stop
        self.empty = error or ("No usable candles in these dates." if dataset else "Import a candle CSV to view its chart.")
        self.title.configure(text="  ·  ".join(filter(None, (symbol or "Candles", interval, "INR" if dataset else ""))))
        if changed:
            self.left = max(first, stop - self.count)
        if stop > first:
            self.legend.pack(fill="x", pady=(2, 4), before=self.plot_area)
            self.scroll.pack(fill="x")
            self.readout.pack(fill="x", pady=(4, 0))
            self.canvas.configure(height=170)
        else:
            for widget in (self.legend, self.scroll, self.readout):
                widget.pack_forget()
            self.canvas.configure(height=110)
        self.draw()

    def set_layers(self, plots, markers, *, reveal=False):
        self.plots, self.markers = plots, markers
        self.legend.configure(state="normal")
        self.legend.delete("1.0", "end")
        for s in plots.styles if plots else ():
            self.legend.tag_configure(s.color, foreground=s.color)
            self.legend.insert("end", "━ ", s.color)
            self.legend.insert("end", s.title + "    ")
        if markers:
            self.legend.insert("end", "▲ Long   ▼ Short   ○ Exit")
        elif not plots or not plots.styles:
            self.legend.insert("end", "Volume below price")
        self.legend.configure(state="disabled")
        if reveal and markers and self.dataset:
            index = bisect_left(self.dataset.candles, max(markers), key=lambda b: b.stamp)
            if not self.left <= index < self.left + self.count and self.first <= index < self.stop:
                self.left = min(max(self.first, index - self.count // 2), max(self.first, self.stop - self.count))
        self.draw()

    def move(self, left):
        self.left = min(max(self.first, int(left)), max(self.first, self.stop - self.count))
        self.draw()

    def scroll_to(self, action, amount, unit=None):
        if action == "moveto":
            self.move(self.first + round(float(amount) * (self.stop - self.first)))
        else:
            self.move(self.left + int(amount) * (max(1, self.count - 1) if unit == "pages" else 1))

    def zoom(self, factor, x=None):
        if not self.geometry_x:
            return
        left, step, size = self.geometry_x
        anchor = 0.5 if x is None else max(0, min(1, (x - left) / (step * size)))
        count = min(self.stop - self.first, max(5, min(500, round(size * factor))))
        self.count = max(1, count)
        self.move(round(self.left + (size - count) * anchor))

    def wheel(self, event):
        if not self.geometry_x:
            return
        self.zoom(1 / 1.4 if event.delta > 0 else 1.4, event.x)
        self.hover(event)
        return "break"

    def price_at(self, y):
        lo, hi, top, base = self.price_axis
        if top <= y <= base:
            return hi - (y - top) * (hi - lo) / (base - top)

    def start_pan(self, event):
        self.canvas.focus_set()
        self.clear_hover()
        if self.tools.press(event):
            return
        self.drag_start = (event.x, self.left)

    def pan(self, event):
        self.tools.drag(event)
        if self.geometry_x and self.drag_start:
            x, left = self.drag_start
            self.move(left + round((x - event.x) / self.geometry_x[1]))

    def end_pan(self, event):
        self.drag_start = None
        self.tools.edit = None
        if self.tools.mode == "Brush" and self.tools.pending:
            self.tools.finish()
        self.hover(event)

    def clear_hover(self):
        self.pointer = None
        self.canvas.delete("crosshair")
        self.readout.configure(text=self.hint)

    def hover(self, event):
        self.canvas.delete("crosshair")
        if not self.geometry_x:
            self.clear_hover()
            return
        left, step, size = self.geometry_x
        offset = int((event.x - left) // step)
        if not 0 <= offset < size:
            self.clear_hover()
            return
        self.pointer = event
        i = self.left + offset
        b = self.dataset.candles[i]
        x = left + (offset + 0.5) * step
        c = self.canvas
        c.create_line(x, 2, x, c.winfo_height() - 18, fill=MUTED, dash=(2, 4), tags="crosshair")
        c.create_line(left, event.y, left + size * step, event.y, fill=MUTED, dash=(2, 4), tags="crosshair")
        value = self.price_at(event.y)
        if value is not None:
            label = c.create_text(c.winfo_width()-3, event.y, text=f"{value:,.2f}", anchor="e",
                                  fill="white", font=("Segoe UI", 9, "bold"), tags="crosshair")
            box = c.create_rectangle(*c.bbox(label), fill="#245a80", outline="", tags="crosshair")
            c.tag_lower(box, label)
        volume = volume_of(b)
        info = [f"{b.ist:%d %b %Y %H:%M} IST", f"O {b.open:,.2f}   H {b.high:,.2f}   L {b.low:,.2f}   C {b.close:,.2f}",
                f"Vol {price(volume) if volume is not None else '—'}"]
        if self.plots:
            for style, v in zip(self.plots.styles, self.plots.rows.get(b.stamp, ())):
                info.append(f"{style.title} {format(v, ',.2f') if v is not None else '—'}")
        info.extend(name for name in patterns_at(self.dataset.candles, i) if self.enabled[name].get())
        info.extend(f"{name} {price(value)}" for name, value in self.markers.get(b.stamp, ()))
        self.readout.configure(text="   ·   ".join(info))

    def draw(self, _=None):
        c = self.canvas
        c.delete("all")
        self.geometry_x = None
        w, h = c.winfo_width(), c.winfo_height()
        if w < 90 or h < 90:
            return
        size = min(self.count, self.stop - self.left)
        if size <= 0:
            self.clear_hover()
            self.scroll.set(0, 1)
            c.create_text(w / 2, h / 2, text=self.empty, width=w - 24, fill=MUTED)
            return
        n = self.stop - self.first
        self.scroll.set((self.left - self.first) / n, (self.left + size - self.first) / n)
        bars = self.dataset.candles[self.left:self.left + size]
        x0, right = 8, w - 66
        step = (right - x0) / size
        self.geometry_x = x0, step, size
        def x(i):
            return x0 + (i + 0.5) * step
        styles = self.plots.styles if self.plots else ()
        rows = [self.plots.rows.get(b.stamp, (None,) * len(styles)) for b in bars] if styles else []
        lower = any(s.pane == "indicator" for s in styles)
        bottom = h - 21
        vol_top = bottom - max(20, (bottom - 12) * 0.15)
        split = vol_top - max(25, (bottom - 12) * 0.22) if lower else vol_top
        def axis(values, top, base, ticks):
            lo, hi = min(values), max(values)
            pad = (hi - lo) * 0.07 or max(abs(hi) * 0.003, 0.01)
            lo, hi = lo - pad, hi + pad
            if top == 10:
                self.price_axis = lo, hi, top, base
            def y(v):
                return base - (v - lo) / (hi - lo) * (base - top)
            for j in range(ticks):
                v = lo + (hi - lo) * j / (ticks - 1)
                yy = y(v)
                c.create_line(x0, yy, right, yy, fill=GRID)
                c.create_text(right + 4, yy, text=f"{v:,.2f}", anchor="w", fill=MUTED, font=("Segoe UI", 8))
            return y
        prices = [v for b in bars for v in (b.low, b.high)]
        prices.extend(v for b in bars for _, v in self.markers.get(b.stamp, ()))
        indicators = []
        for row in rows:
            for s, v in zip(styles, row):
                if v is not None:
                    (prices if s.pane == "price" else indicators).append(v)
        py = axis(prices, 10, split - 6, 3)
        iy = axis(indicators or [0, 100], split + 5, vol_top - 6, 2) if lower else None
        if lower:
            c.create_text(right + 4, (split + vol_top) / 2, text="Indicator", anchor="w", fill=MUTED,
                          font=("Segoe UI", 8))
        vols = [volume_of(b) for b in bars]
        vmax = max((v for v in vols if v is not None), default=0) or 1
        half = max(0.5, step * 0.32)
        active_patterns = {name for name, var in self.enabled.items() if var.get()}
        for i, (b, vol) in enumerate(zip(bars, vols)):
            xx = x(i)
            color = UP if b.close >= b.open else DOWN
            c.create_line(xx, py(b.high), xx, py(b.low), fill=color)
            top, base = sorted((py(b.open), py(b.close)))
            c.create_rectangle(xx-half, top, xx+half, max(top + 1, base), fill=color, outline="", tags="candle")
            if vol is not None and vol > 0:
                c.create_rectangle(xx-half, bottom - vol / vmax * (bottom-vol_top-3), xx+half, bottom,
                                   fill="#507d70" if b.close >= b.open else "#865c58", outline="", tags="volume")
            if active_patterns:
                colors = ("#ffe399", "#cbb3ff", "#89f1cd", "#ffa8a2")
                found = patterns_at(self.dataset.candles, self.left+i)
                yy = max(8, py(b.high)-7)
                for name,color in zip(PATTERNS,colors):
                    if name in active_patterns and name in found:
                        c.create_polygon(xx,yy-4,xx+4,yy,xx,yy+4,xx-4,yy,
                                         fill=color, outline="#18232d",
                                         tags=("pattern",f"bar-{self.left+i}"))
                        yy += 10
        for j, s in enumerate(styles):
            coords = []
            for i, row in enumerate([*rows, (None,) * len(styles)]):
                if row[j] is not None:
                    coords.extend((x(i), (py if s.pane == "price" else iy)(row[j])))
                else:
                    if len(coords) >= 4:
                        c.create_line(*coords, fill=s.color, width=min(6, s.width), tags=("plot", s.pane))
                    elif coords:
                        xx, yy = coords
                        c.create_oval(xx-1, yy-1, xx+1, yy+1, fill=s.color, outline="", tags=("plot", s.pane))
                    coords.clear()
        for i, b in enumerate(bars):
            for name, value in self.markers.get(b.stamp, ()):
                xx, yy = x(i), py(value)
                tags = ("trade", f"bar-{self.left+i}")
                if name.startswith("Exit"):
                    c.create_oval(xx-4, yy-4, xx+4, yy+4, outline="#f1e5bf", width=2, tags=tags)
                else:
                    dy = 1 if name.startswith("Long") else -1
                    c.create_polygon(xx, yy, xx-4, yy+7*dy, xx+4, yy+7*dy,
                                     fill=UP if dy == 1 else DOWN, outline=BG, tags=tags)
        self.tools.render(x, py, x0, right, 10, split - 6)
        c.create_line(x0, vol_top, right, vol_top, fill=GRID)
        c.create_text(right + 4, (vol_top + bottom)/2, text="Vol", anchor="w", fill=MUTED)
        for b, xx, anchor in ((bars[0], x0, "w"), (bars[-1], right, "e")):
            c.create_text(xx, h - 3, text=f"{b.ist:%d %b %y %H:%M}", anchor="s" + anchor, fill=MUTED,
                          font=("Segoe UI", 8))
        if self.pointer:
            self.hover(self.pointer)
