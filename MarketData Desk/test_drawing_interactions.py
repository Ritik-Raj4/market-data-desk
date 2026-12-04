import tkinter as tk
import unittest
from dataclasses import replace
from datetime import timedelta
from candle_chart import CandleChart
from drawing_tools import GROUPS, POINTS
from test_pine import sample


class DrawingInteractions(unittest.TestCase):
    def test_toolbar_placement_handles_and_delete(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.geometry("1050x650")
        chart = CandleChart(root)
        chart.pack(fill="both", expand=True)
        dataset, _ = sample()
        first = dataset.candles[0]
        dataset = replace(dataset, candles=tuple(
            replace(first, stamp=first.stamp + timedelta(days=i)) for i in range(80)))
        chart.set_range(dataset, *dataset.coverage, "Test", "1d")
        root.update()
        canvas, tools = chart.canvas, chart.tools
        for _, _, names in GROUPS:
            for n, name in enumerate(names):
                if name in ("Crosshair", "Pan", "Zoom range"):
                    continue
                with self.subTest(tool=name):
                    tools.buttons[name].invoke()
                    tools.palette.winfo_children()[n].invoke()
                    for i in range(1 if name == "Brush" else POINTS.get(name, 2)):
                        x,y = 140+80*i, 110+30*i
                        canvas.event_generate("<Button-1>", x=x,y=y)
                        if name == "Brush":
                            canvas.event_generate("<B1-Motion>", x=x+60,y=y+30)
                        canvas.event_generate("<ButtonRelease-1>", x=x,y=y)
                    self.assertEqual(tools.selected, 0)
                    self.assertTrue(tools.editbar.winfo_manager())
                    before = tools.items[0][1]
                    handle = canvas.find_withtag("handle-0")[0]
                    x,y,_,_ = canvas.coords(handle)
                    x,y = round(x+4),round(y+4)
                    canvas.event_generate("<Button-1>", x=x,y=y)
                    canvas.event_generate("<B1-Motion>", x=x+30,y=y+15)
                    canvas.event_generate("<ButtonRelease-1>", x=x+30,y=y+15)
                    self.assertNotEqual(tools.items[0][1], before)
                    tools.editbar.winfo_children()[1].invoke()
                    self.assertEqual(tools.widths,[3])
                    tools.editbar.winfo_children()[2].invoke()
                    self.assertFalse(canvas.find_withtag("drawing"))

        def place_line(y):
            tools.select("Horizontal line")
            canvas.event_generate("<Button-1>", x=180, y=y)
            canvas.event_generate("<ButtonRelease-1>", x=180, y=y)

        place_line(140)
        place_line(210)
        original = tools.items.copy()
        tools.cancel()
        from unittest.mock import patch
        popup = patch.object(tk.Menu, 'tk_popup')
        popup.start()
        self.addCleanup(popup.stop)
        tools.bin.invoke()
        menu = tools.context
        index = next(i for i in range(menu.index("end")+1)
                     if menu.type(i)=="command" and menu.entrycget(i,"label").startswith("1. "))
        menu.unpost()
        menu.invoke(index)
        self.assertEqual(tools.items, original[1:])
        canvas.event_generate("<Button-3>", x=180,y=210)
        menu = tools.context
        self.assertEqual(menu.entrycget(0,"label"), "Delete drawing")
        menu.unpost()
        menu.invoke(0)
        self.assertFalse(tools.items)
        tools.undo()
        self.assertEqual(tools.items, original[1:])
        tools.undo()
        self.assertEqual(tools.items, original)
