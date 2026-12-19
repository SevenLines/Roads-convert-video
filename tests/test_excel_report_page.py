"""Проверка формы Excel-отчётов: выбор отчётов, имена листов, блокировки запуска."""

import sys
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QFile
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pages.excel_report_page as P  # noqa: E402
from generators.excel_report_generator import CurveExcelReport, ProfileExcelReport  # noqa: E402

app = QApplication.instance() or QApplication([])


def _load_dialog():
    f = QFile(str(ROOT / "ui" / "excel_report_dialog.ui"))
    f.open(QFile.ReadOnly)
    dlg = QUiLoader().load(f)
    f.close()
    return dlg


class ExcelReportPageTest(unittest.TestCase):
    def setUp(self):
        self.dlg = _load_dialog()
        self.page = P.ExcelReportPage.__new__(P.ExcelReportPage)
        self.page.dlg = self.dlg
        self.page.worker = None
        self.page.tasks = [(1, "A")]
        self.page._set_running = lambda r: None
        self.page._reset_progress = lambda n: None
        self.page._make_folder = lambda f: True
        self.started = []
        self.page._start_worker = lambda w: self.started.append(w)
        self.dlg.folderEdit.setText("out")

    def test_defaults_both_checked_with_report_names(self):
        self.assertEqual(
            self.page._selected_sheets(),
            [(ProfileExcelReport, "Профиль"), (CurveExcelReport, "Кривые в плане")],
        )

    def test_only_checked_reports_are_selected(self):
        self.dlg.chkCurves.setChecked(False)
        self.assertEqual(self.page._selected_sheets(), [(ProfileExcelReport, "Профиль")])

    def test_custom_sheet_name_is_passed(self):
        self.dlg.chkProfile.setChecked(False)
        self.dlg.sheetCurves.setText("  Мои кривые ")
        self.assertEqual(self.page._selected_sheets(), [(CurveExcelReport, "Мои кривые")])

    def test_start_blocked_without_reports(self):
        self.dlg.chkProfile.setChecked(False)
        self.dlg.chkCurves.setChecked(False)
        with mock.patch.object(P.QMessageBox, "warning") as warn:
            self.page._start()
        warn.assert_called_once()
        self.assertEqual(self.started, [])

    def test_start_blocked_on_bad_sheet_name(self):
        self.dlg.sheetProfile.setText("a/b")
        with mock.patch.object(P.QMessageBox, "warning") as warn:
            self.page._start()
        warn.assert_called_once()
        self.assertEqual(self.started, [])

    def test_start_passes_sheets_to_worker(self):
        self.page._start()
        self.assertEqual(len(self.started), 1)
        worker = self.started[0]
        self.assertEqual(
            worker.sheets,
            [(ProfileExcelReport, "Профиль"), (CurveExcelReport, "Кривые в плане")],
        )
        self.assertEqual(worker.folder, "out")


if __name__ == "__main__":
    unittest.main()
