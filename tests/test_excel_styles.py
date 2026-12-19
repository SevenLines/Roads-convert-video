import unittest
from types import SimpleNamespace

from generators.excel_styles import border, check_sheet_names, degrees_minutes, param_float


class ExcelStylesTests(unittest.TestCase):
    def test_border_maps_known_line_codes(self):
        result = border(top=1, bottom=5, left=6, right=0)
        self.assertEqual(result.top.style, "thin")
        self.assertEqual(result.bottom.style, "thick")
        self.assertEqual(result.left.style, "double")
        self.assertIsNone(result.right)

    def test_formatters(self):
        self.assertEqual(degrees_minutes(12.5), "12° 30'")
        self.assertEqual(param_float(SimpleNamespace(params={"R": "15.5"}), "R"), 15.5)
        self.assertIsNone(param_float(SimpleNamespace(params={"R": ""}), "R"))

    def test_sheet_name_validation(self):
        self.assertIsNone(check_sheet_names(["Профиль", "Кривые"]))
        self.assertIn("повторяется", check_sheet_names(["Road", "road"]))
        self.assertIn("недопустимые", check_sheet_names(["Bad/Name"]))


if __name__ == "__main__":
    unittest.main()
