"""Проверка Excel-отчётов: один файл на дорогу, листы по выбранным отчётам.

База не нужна: подменяем сессию БД, поиск дороги/High и выборку данных.
Запуск: .venv\\Scripts\\python.exe -m unittest tests.test_excel_road_report
"""

import os
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from openpyxl import load_workbook

import generators.excel_report_generator as gen
from generators.excel_report_generator import (
    CurveExcelReport,
    ExcelRoadReport,
    ProfileExcelReport,
    check_sheet_names,
)


class _FakeQuery:
    def __init__(self, result):
        self._result = result

    def join(self, *_):
        return self

    def filter(self, *_):
        return self

    def first(self):
        return self._result


class _FakeSession:
    def __init__(self, road, high):
        self._road = road
        self._high = high

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def query(self, model):
        return _FakeQuery(self._road if model is gen.Road else self._high)


class _FakeDb:
    def __init__(self, road, high):
        self._session = _FakeSession(road, high)

    def session(self):
        return self._session


def _fake_road(name="Тестовая дорога", length=1000):
    road = SimpleNamespace(id=1, Name=name)
    road.get_length = lambda s: (None, length)
    return road


class _FakeTableGen:
    """Заменяет таблицу-генератор: отдаёт пустой список строк."""

    def __init__(self, high_id, road, db, m_to=None):
        self.m_to = m_to

    def _get_raw_data(self):
        return []


class ExcelRoadReportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.road = _fake_road()
        self.high = SimpleNamespace(id=10)
        self.patches = [
            mock.patch.object(gen, "RoadsDB", lambda: _FakeDb(self.road, self.high)),
            mock.patch.object(ProfileExcelReport, "table_generator_class", _FakeTableGen),
            mock.patch.object(CurveExcelReport, "table_generator_class", _FakeTableGen),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _sheets(self, path):
        return load_workbook(path).sheetnames

    def test_both_reports_one_file_per_road(self):
        sheets = [
            (ProfileExcelReport, "Профиль"),
            (CurveExcelReport, "Кривые в плане"),
        ]
        path = ExcelRoadReport().generate(1, self.tmp, sheets)
        self.assertEqual(os.path.basename(path), "Тестовая дорога.xlsx")
        self.assertEqual(self._sheets(path), ["Профиль", "Кривые в плане"])
        self.assertEqual(len(os.listdir(self.tmp)), 1)

    def test_custom_sheet_names_and_single_report(self):
        path = ExcelRoadReport().generate(
            1, self.tmp, [(CurveExcelReport, "Мои кривые")]
        )
        self.assertEqual(self._sheets(path), ["Мои кривые"])

    def test_rerun_overwrites_same_file(self):
        sheets = [(ProfileExcelReport, "Профиль")]
        first = ExcelRoadReport().generate(1, self.tmp, sheets)
        second = ExcelRoadReport().generate(1, self.tmp, sheets)
        self.assertEqual(first, second)
        self.assertEqual(len(os.listdir(self.tmp)), 1)

    def test_road_name_is_sanitized(self):
        self.road.Name = 'A/B:"C"'
        path = ExcelRoadReport().generate(1, self.tmp, [(ProfileExcelReport, "П")])
        self.assertEqual(os.path.basename(path), "A-B--C-.xlsx")

    def test_missing_high_raises(self):
        self.high = None
        with mock.patch.object(gen, "RoadsDB", lambda: _FakeDb(self.road, None)):
            with self.assertRaises(ValueError):
                ExcelRoadReport().generate(1, self.tmp, [(ProfileExcelReport, "П")])


class SheetNameCheckTest(unittest.TestCase):
    def test_valid_names(self):
        self.assertIsNone(check_sheet_names(["Профиль", "Кривые в плане"]))

    def test_empty(self):
        self.assertIsNotNone(check_sheet_names([""]))

    def test_too_long(self):
        self.assertIsNotNone(check_sheet_names(["x" * 32]))
        self.assertIsNone(check_sheet_names(["x" * 31]))

    def test_forbidden_chars(self):
        for ch in "[]:*?/\\":
            self.assertIsNotNone(check_sheet_names([f"a{ch}b"]), ch)

    def test_apostrophe_edges(self):
        self.assertIsNotNone(check_sheet_names(["'a"]))
        self.assertIsNotNone(check_sheet_names(["a'"]))

    def test_duplicates_case_insensitive(self):
        self.assertIsNotNone(check_sheet_names(["Профиль", "профиль"]))


if __name__ == "__main__":
    unittest.main()
