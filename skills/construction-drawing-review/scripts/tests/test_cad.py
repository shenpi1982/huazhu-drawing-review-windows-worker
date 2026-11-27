"""Unit tests for AutoCAD Core Console -PLOT command sequence building."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _review_cad import build_plot
from _review_common import ReviewError


class BuildPlotTests(unittest.TestCase):
    def setUp(self):
        self.layouts = {
            "Model": {"name": "Model"},
            "Layout1": {"name": "Layout1"},
        }
        self.model_base = {
            "sheet_id": "S-01",
            "layout": "Model",
            "paper": "ISO full bleed A3 (420.00 x 297.00 毫米)",
            "paper_mm": [420, 297],
            "orientation": "Landscape",
            "scale": "1=100",
            "window": [1000, 2000, 43000, 31700],
        }
        self.paper_base = {
            "sheet_id": "A-01",
            "layout": "Layout1",
            "paper": "ISO full bleed A3 (420.00 x 297.00 毫米)",
            "paper_mm": [420, 297],
            "orientation": "Landscape",
            "scale": "1=1",
        }

    def test_model_space_with_plot_style(self):
        cmds = build_plot({**self.model_base, "style": "monochrome.ctb"}, self.layouts, Path("out/sheet.pdf"))
        idx = cmds.index("_Center")
        self.assertEqual(cmds[idx:idx + 5], ["_Center", "_Yes", "monochrome.ctb", "_Yes", "_As"])

    def test_model_space_with_empty_plot_style(self):
        cmds = build_plot({**self.model_base, "style": ""}, self.layouts, Path("out/sheet.pdf"))
        idx = cmds.index("_Center")
        self.assertEqual(cmds[idx:idx + 5], ["_Center", "_No", ".", "_Yes", "_As"])

    def test_paper_space_with_plot_style(self):
        cmds = build_plot({**self.paper_base, "style": "monochrome.ctb"}, self.layouts, Path("out/sheet.pdf"))
        idx = cmds.index("0,0")
        self.assertEqual(cmds[idx:idx + 7], ["0,0", "_Yes", "monochrome.ctb", "_Yes", "_No", "_No", "_No"])

    def test_paper_space_with_empty_plot_style(self):
        cmds = build_plot({**self.paper_base, "style": ""}, self.layouts, Path("out/sheet.pdf"))
        idx = cmds.index("0,0")
        self.assertEqual(cmds[idx:idx + 7], ["0,0", "_No", ".", "_Yes", "_No", "_No", "_No"])

    def test_invalid_plot_style_rejected(self):
        with self.assertRaises(ReviewError):
            build_plot({**self.model_base, "style": "bad.txt"}, self.layouts, Path("out/sheet.pdf"))
        with self.assertRaises(ReviewError):
            build_plot({**self.model_base, "style": "(evil).ctb"}, self.layouts, Path("out/sheet.pdf"))


if __name__ == "__main__":
    unittest.main()
