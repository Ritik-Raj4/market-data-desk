import tkinter as tk
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from app import create_app


class BacktestLayoutTests(unittest.TestCase):
    def setUp(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"A desktop display is needed for this layout check: {error}")
        self.addCleanup(root.destroy)
        root.attributes("-alpha", 0)
        self.root = root
        desk = self.desk = create_app(root).backtest
        desk.parent.master.select(desk.parent)
        root.geometry("1376x745")
        root.update()

    def test_full_width_chart_scroll_and_contained_settings(self):
        desk, root = self.desk, self.root
        self.assertFalse(desk.settings_panel.winfo_ismapped())
        self.assertTrue(desk.run_button.instate(["disabled"]))
        self.assertEqual(desk.workspace.grid_info()["columnspan"], 2)
        self.assertGreaterEqual(desk.workspace.winfo_width(), desk.view.winfo_width() - 3)
        self.assertGreaterEqual(desk.summary_page.winfo_y(), desk.view.winfo_height() - 2)
        self.assertEqual(desk.summary_page.winfo_y(), desk.trades_page.winfo_y())
        self.assertLess(desk.workspace.winfo_y(), desk.summary_page.winfo_y())
        self.assertLess(desk.summary_page.winfo_y(), desk.data_page.winfo_y())
        self.assertGreater(desk.data_page.winfo_width(), desk.trades_page.winfo_width())
        self.assertEqual(len(desk.workspace.split.panes()), 2)
        desk.pine_editor.text.insert("1.0", "// local draft")
        desk.settings_button.invoke()
        root.update()
        self.assertTrue(desk.settings_panel.winfo_ismapped())
        self.assertIs(desk.settings_panel.winfo_toplevel(), root)
        desk.values["capital"].set("17500")

        root.geometry("960x630")
        root.update()
        panel = desk.settings_panel
        self.assertGreaterEqual(panel.winfo_x(), 0)
        self.assertLessEqual(panel.winfo_x() + panel.winfo_width(), panel.master.winfo_width())
        self.assertLessEqual(panel.winfo_y() + panel.winfo_height(), panel.master.winfo_height())
        self.assertEqual(len(desk.workspace.split.panes()), 2)
        desk.close_button.invoke()
        root.update()
        self.assertFalse(panel.winfo_ismapped())
        button_y = desk.settings_button.winfo_rooty()
        desk.workspace.chart.canvas.event_generate("<MouseWheel>", delta=-120, x=20, y=20)
        root.update()
        self.assertGreater(desk.view.yview()[0], 0)
        desk.view.yview_moveto(1)
        root.update()
        self.assertEqual(desk.settings_button.winfo_rooty(), button_y)
        self.assertLess(desk.notes.winfo_rooty(), desk.view.winfo_rooty() + desk.view.winfo_height())
        desk.open_pine()
        root.update()
        self.assertEqual(desk.view.yview()[0], 0)
        self.assertTrue(desk.pine_editor.text.winfo_ismapped())
        self.assertEqual(desk.pine_editor.text.get("1.0", "end-1c"), "// local draft")
        self.assertEqual(desk.value("capital"), "17500")

    def test_settings_run_uses_loaded_csv_and_preserves_failed_edits(self):
        desk, root = self.desk, self.root
        with TemporaryDirectory() as tmp:
            csv = Path(tmp) / "TEST_NSE_1d_2025-01-01_to_2025-01-02.csv"
            csv.write_text("timestamp_ist,open,high,low,close,volume\n"
                           "2025-01-01 09:15:00+05:30,100,103,98,101,1000\n"
                           "2025-01-02 09:15:00+05:30,101,105,99,103,1200\n", encoding="utf-8")
            desk.load(csv)
        dataset = desk.dataset
        self.assertIsNotNone(dataset)
        desk.settings_button.invoke()
        root.update()
        desk.values["capital"].set("-1")
        desk.run_button.invoke()
        root.update()
        self.assertTrue(desk.settings_panel.winfo_ismapped())
        self.assertIsNone(desk.result)
        desk.values["capital"].set("17500")
        desk.run_button.invoke()
        root.update()
        self.assertFalse(desk.settings_panel.winfo_ismapped())
        self.assertIs(desk.result.dataset, dataset)
        self.assertEqual(desk.result.settings.capital, 17500)
        self.assertEqual(desk.view.yview()[0], 0)
        self.assertTrue(desk.report_button.instate(["!disabled"]))
