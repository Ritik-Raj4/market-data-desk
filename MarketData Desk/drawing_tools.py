"""Interactive chart annotations stored in candle and price coordinates."""
import tkinter as tk
from tkinter import simpledialog, messagebox
from datetime import date
from bisect import bisect_left

GROUPS = (
    ("+", "Cursor", ("Crosshair", "Pan")),
    ("╱", "Lines", ("Trend line", "Horizontal line", "Vertical line", "Arrow")),
    ("≡", "Fibonacci", ("Fibonacci retracement",)),
    ("◇", "Patterns", ("Triangle", "ABCD pattern", "XABCD pattern")),
    ("↕", "Projection", ("Long position", "Short position")),
    ("∿", "Shapes", ("Brush", "Rectangle", "Ellipse")),
    ("★", "Markers", ( "↑", "↓", "★", "☺")),
    ("↔", "Measure", ("Ruler", "Zoom range")),
)
POINTS = {"Horizontal line":1, "Vertical line":1, "Triangle":3, "ABCD pattern":4,
          "XABCD pattern":5, "Text":1, "↑":1, "↓":1, "★":1, "☺":1}

class DrawingTools:
    def __init__(self, chart, rail):
        self.chart = chart
        self.items = []
        self.widths = []
        self.history = []
        self.pending = []
        self.selected = self.edit = self.palette = None
        self.mode = "Crosshair"
        self.flags = {name: tk.BooleanVar(chart) for name in
                      ("Magnet to OHLC", "Stay in drawing mode", "Lock drawings", "Hide drawings")}
        self.buttons = {}
        symbols = ("✛", "✋", "╱", "━", "┃", "➚", "≋", "△", "⌁", "⋈",
                   "⇗", "⇘", "∿", "▭", "◯", "↑", "↓", "★", "☺", "↔", "⊕")
        names = [name for _, _, group in GROUPS for name in group]
        self.icons = dict(zip(names, symbols, strict=True))
        for symbol, title, names in GROUPS:
            button = self.button(rail, symbol, title)
            button.configure(command=lambda w=button, ns=names: self.open_group(w, ns))
            button.pack(fill="x")
            for name in names:
                self.buttons[name] = button
        for icon, title, command in (("⇥", "Go to date", self.go_to_date),
                                     ("⚙", "Drawing options", self.options)):
            button = self.button(rail, icon, title)
            button.configure(command=command)
            button.pack(fill="x")
            if title == "Drawing options":
                self.options_button = button
        self.bin_image = tk.PhotoImage(master=chart, width=20, height=20)
        for x1,y1,x2,y2 in ((7,2,13,4),(3,5,17,7),(5,8,7,17),(13,8,15,17),
                             (5,16,15,18),(9,8,11,15)):
            self.bin_image.put("#ffb29f", to=(x1,y1,x2,y2))
        self.bin = self.button(rail, "", "Remove drawings", self.remove_menu)
        self.bin.configure(image=self.bin_image, width=28, height=26)
        self.bin.pack(side="top", before=rail.winfo_children()[0], fill="x")
        self.editbar = tk.Frame(chart.head, bg="#334653")
        for icon,title,command in (("−","Thinner stroke",lambda:self.thickness(-1)),
                                  ("+","Thicker stroke",lambda:self.thickness(1)),
                                  ("✕","Delete selected drawing",self.delete)):
            button = self.button(self.editbar,icon,title,command)
            if command == self.delete:
                button.configure(image=self.bin_image, width=26)
            button.pack(side="left")

    def button(self, parent, icon, name, command=None):
        b = tk.Button(parent, text=icon, bg="#263642", fg="#d9ecff", relief="flat",
                      font=("Segoe UI Symbol", 12), padx=4, pady=0, width=2,
                      activebackground="#49657a", activeforeground="white", command=command)
        b.bind("<Enter>", lambda _: self.chart.readout.configure(text=name))
        b.bind("<Leave>", lambda _: self.chart.readout.configure(text=self.chart.hint))
        return b

    def dismiss(self):
        if self.palette:
            self.palette.destroy()
            self.palette = None

    def popup(self, button):
        self.dismiss()
        area = self.chart.plot_area
        self.palette = tk.Frame(area, bg="#516878", padx=2, pady=2)
        self.palette.place(x=button.winfo_width()+3,
                           y=max(0,min(button.winfo_y(),area.winfo_height()-42)))
        return self.palette

    def open_group(self, button, names):
        panel = self.popup(button)
        for name in names:
            self.button(panel,self.icons[name],name,lambda n=name:self.select(n)).pack(side="left")

    def options(self):
        panel = self.popup(self.options_button)
        for icon,name in zip(("∩","↻","⚿","◉"), self.flags):
            b = self.button(panel,icon,name,lambda n=name:self.toggle(n))
            if self.enabled(name):
                b.configure(bg="#427493")
            b.pack(side="left")
        for icon,name,fn in (("↶","Undo last drawing",self.undo),("⌫","Remove all drawings",self.clear)):
            self.button(panel,icon,name,fn).pack(side="left")

    def toggle(self, name):
        self.flags[name].set(not self.enabled(name))
        self.cancel()

    def selection(self, index):
        self.selected = index
        self.edit = None
        if index is None:
            self.editbar.pack_forget()
        else:
            self.editbar.pack(side="left", padx=4)

    def thickness(self, delta):
        if self.selected is not None and not self.enabled("Lock drawings"):
            i = self.selected
            self.widths[i] = min(8,max(1,self.widths[i]+delta))
            self.chart.draw()

    def checkpoint(self):
        self.history.append((self.items.copy(), self.widths.copy()))
        del self.history[:-64]

    def remove_menu(self):
        self.dismiss()
        menu = tk.Menu(self.bin, tearoff=False)
        locked = self.enabled("Lock drawings")
        if locked:
            menu.add_command(label="Unlock drawings", command=lambda:self.toggle("Lock drawings"))
        else:
            if self.selected is not None:
                menu.add_command(label="Delete selected drawing", command=self.delete)
            for index in reversed(range(len(self.items))):
                mode,points,_ = self.items[index]
                bar,price = points[0]
                stamp = self.chart.dataset.candles[bar].ist
                menu.add_command(label=f"{index+1}. {mode}   {stamp:%d %b %H:%M}   {price:,.2f}",
                                 command=lambda i=index:self.remove(i))
            if self.items:
                menu.add_separator()
                menu.add_command(label="Remove all drawings", command=self.clear)
            else:
                menu.add_command(label="No drawings",state="disabled")
            if self.history:
                menu.add_command(label="Undo",command=self.undo)
        self.show_menu(menu,self.bin.winfo_rootx()+self.bin.winfo_width(),self.bin.winfo_rooty())

    def show_menu(self, menu, x, y):
        if getattr(self,"context",None):
            self.context.destroy()
        self.context = menu
        menu.tk_popup(x,y)

    def hit(self,event):
        c = self.chart.canvas
        for item in reversed(c.find_overlapping(event.x-6,event.y-6,event.x+6,event.y+6)):
            tags = c.gettags(item)
            owner = next((int(t[4:]) for t in tags if t.startswith("obj-")),None)
            if owner is not None and owner < len(self.items):
                return owner,next((int(t[7:]) for t in tags if t.startswith("handle-")),None)

    def context_menu(self,event):
        hit = self.hit(event)
        if hit and not self.enabled("Lock drawings"):
            self.select("Crosshair")
            self.selection(hit[0])
            self.chart.draw()
            menu = tk.Menu(self.bin,tearoff=False)
            menu.add_command(label="Delete drawing",command=self.delete)
            self.show_menu(menu,event.x_root,event.y_root)
        else:
            self.remove_menu()
        return "break"

    def remove(self,index):
        self.selection(index)
        self.delete()

    def delete(self):
        if self.selected is not None and not self.enabled("Lock drawings"):
            self.checkpoint()
            self.items.pop(self.selected)
            self.widths.pop(self.selected)
            self.cancel()

    def go_to_date(self):
        chart = self.chart
        if not chart.geometry_x:
            return
        answer = simpledialog.askstring("Go to date", "IST date (YYYY-MM-DD)", parent=chart)
        if not answer:
            return
        try:
            day = date.fromisoformat(answer.strip())
        except ValueError:
            messagebox.showerror("Go to date", "Enter a date as YYYY-MM-DD.", parent=chart)
            return
        index = bisect_left(chart.dataset.candles, day, chart.first, chart.stop, key=lambda b: b.ist.date())
        chart.move(min(index, chart.stop-1) - chart.count//2)

    def enabled(self, name):
        return self.flags[name].get()

    def cancel(self):
        self.pending.clear()
        self.dismiss()
        self.selection(None)
        self.chart.draw()

    def select(self, mode):
        self.buttons[self.mode].configure(bg="#263642")
        self.mode = mode
        self.buttons[mode].configure(bg="#42667e", text=self.icons[mode])
        self.chart.canvas.configure(cursor="hand2" if mode == "Pan" else "crosshair")
        self.cancel()
        self.chart.canvas.focus_set()

    def undo(self):
        if self.history and not self.enabled("Lock drawings"):
            self.items,self.widths = self.history.pop()
        self.cancel()

    def clear(self):
        if not self.enabled("Lock drawings"):
            self.checkpoint()
            self.items.clear()
            self.widths.clear()
        self.cancel()

    def point(self, event):
        chart = self.chart
        if chart.geometry_x:
            left, step, size = chart.geometry_x
            offset = int((event.x-left)//step)
            value = chart.price_at(event.y)
            if value is not None and 0 <= offset < size:
                index = chart.left + offset
                if self.enabled("Magnet to OHLC"):
                    bar = chart.dataset.candles[index]
                    value = min((bar.low, bar.high, bar.open, bar.close), key=lambda v: abs(v-value))
                return index, value

    def press(self, event):
        self.dismiss()
        point = self.point(event)
        if self.mode == "Crosshair" and point and not self.enabled("Lock drawings"):
            hit = self.hit(event)
            if hit:
                index,anchor = hit
                self.selection(index)
                self.edit = anchor, point, self.items[index][1]
                self.chart.draw()
                return True
        if self.mode in ("Crosshair", "Pan"):
            self.selection(None)
            self.chart.draw()
            return False
        if self.mode != "Zoom range" and (self.enabled("Lock drawings") or self.enabled("Hide drawings")):
            return True
        if point is None:
            return True
        if self.pending and point == self.pending[-1]:
            return True
        self.pending.append(point)
        if self.mode == "Brush":
            return True
        total = POINTS.get(self.mode, 2)
        if len(self.pending) == total:
            self.finish()
        else:
            self.chart.readout.configure(text=f"{self.mode} · choose point {len(self.pending)+1} of {total}")
            self.chart.draw()
        return True

    def finish(self):
        mode, points = self.mode, tuple(self.pending)
        caption = ""
        if mode == "Zoom range":
            a,b = sorted(p[0] for p in points)
            self.chart.count = max(1,b-a+1)
            self.chart.move(a)
        else:
            self.checkpoint()
            self.items.append((mode,points,caption))
            self.widths.append(2)
        self.select(mode if self.enabled("Stay in drawing mode") else "Crosshair")

        if mode != "Zoom range" and self.mode == "Crosshair":
            self.selection(len(self.items)-1)
            self.chart.draw()

    def drag(self,event):
        if self.edit is not None:
            point = self.point(event)
            if point is None:
                return
            anchor, origin, original = self.edit
            mode, _, caption = self.items[self.selected]
            points = list(original)
            if anchor is None:
                dx = max(-min(i for i,p in original),min(point[0]-origin[0],
                         len(self.chart.dataset.candles)-1-max(i for i,p in original)))
                points = [(i+dx,p+point[1]-origin[1]) for i,p in original]
            elif mode == "Brush" and len(original) > 1:
                fixed = original[-1 if anchor == 0 else 0]
                moving = original[anchor]
                sx = (point[0]-fixed[0])/(moving[0]-fixed[0]) if moving[0]!=fixed[0] else 1
                sy = (point[1]-fixed[1])/(moving[1]-fixed[1]) if moving[1]!=fixed[1] else 1
                last = len(self.chart.dataset.candles)-1
                points = [(max(0,min(last,round(fixed[0]+(i-fixed[0])*sx))),
                           fixed[1]+(p-fixed[1])*sy) for i,p in original]
            else:
                points[anchor] = point
            self.items[self.selected] = mode,tuple(points),caption
            self.chart.draw()
            return
        if self.mode == "Brush" and self.pending:
            point = self.point(event)
            if point and point != self.pending[-1]:
                self.pending.append(point)
                self.chart.draw()

    def render(self, x, y, left, right, top, bottom):
        if self.enabled("Hide drawings"):
            return
        c = self.chart.canvas
        ink = "#89c8ff"
        def label(a,b,text,color=ink):
            c.create_text(a+1,b+1,text=text,fill="#101822",anchor="sw",tags=tags)
            c.create_text(a,b,text=text,fill=color,anchor="sw",tags=tags)
        def line(coords, **kw):
            c.create_line(*coords,fill="#111822",width=width+2,tags=tags,**kw)
            c.create_line(*coords,fill=ink,width=width,tags=tags,**kw)
        for idx,(mode, points, caption) in enumerate(self.items + ([(self.mode,self.pending,"")] if self.pending else [])):
            tags = ("drawing",f"obj-{idx}")
            width = self.widths[idx] if idx < len(self.widths) else 2
            xy = [(x(i-self.chart.left), y(p)) for i,p in points]
            a,b = xy[0]
            u,v = xy[-1]
            if mode == "Horizontal line":
                if top <= b <= bottom:
                    line((left,b,right,b))
                    label(left+3,b,f"{points[0][1]:,.2f}")
            elif mode == "Vertical line":
                line((a,top,a,bottom))
            elif mode in ("↑","↓","★","☺"):
                c.create_text(a,b,text=mode,font=("Segoe UI Symbol",10+2*width),fill="#ffdf92",tags=tags)
            elif len(xy)==1:
                c.create_oval(a-3,b-3,a+3,b+3,fill=ink,tags=tags)
            elif mode in ("Rectangle","Ellipse"):
                shape = c.create_rectangle if mode=="Rectangle" else c.create_oval
                shape(a,b,u,v,outline=ink,width=width,tags=tags)
            elif mode=="Fibonacci retracement":
                last_label = None
                for ratio in (0,.236,.382,.5,.618,.786,1):
                    h = v+(b-v)*ratio
                    line((a,h,u,h))
                    if last_label is None or abs(h-last_label)>15:
                        label(min(a,u),h,f"{ratio:g}")
                        last_label = h
            elif mode in ("Long position","Short position"):
                distance = abs(v-b) * (1 if mode=="Long position" else -1)
                for end,color in ((b-distance*2,"#49d5a7"),(b+distance,"#ff827f")):
                    c.create_rectangle(a,b,u,end,outline=color,fill=color,width=width,stipple="gray12",tags=tags)
                label(min(a,u),b,"Entry · 1:2")
            else:
                coords = xy + ([xy[0]] if mode=="Triangle" and len(xy)==3 else [])
                line(coords,arrow="last" if mode=="Arrow" else "none")
                if "pattern" in mode:
                    for (xx,yy),letter in zip(xy,mode.split()[0]):
                        label(xx,yy,letter)
                if mode=="Ruler":
                    change = points[-1][1]-points[0][1]
                    pct = f" ({change/points[0][1]:+.2%})" if points[0][1] else ""
                    label(min(a,u),min(b,v),f"{change:+,.2f}{pct} · {abs(points[-1][0]-points[0][0])} bars")

        if self.selected is not None:
            mode,points,_ = self.items[self.selected]
            anchors = range(len(points)) if mode != "Brush" else {0,len(points)-1}
            for j in anchors:
                i,p = points[j]
                xx,yy = x(i-self.chart.left),y(p)
                if left <= xx <= right and top <= yy <= bottom:
                    c.create_rectangle(xx-4,yy-4,xx+4,yy+4,fill="#ecf7ff",outline="#3187ad",
                                       tags=("drawing",f"obj-{self.selected}",f"handle-{j}"))
