from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QMessageBox

from db import RoadsDB
from generators.excel_report_generator import (
    CurveExcelReport,
    ExcelRoadReport,
    ProfileExcelReport,
    check_sheet_names,
)
from pages.dialog_base import JobDialog
from repositories.roads_repository import RoadsRepository

DEFAULT_OUTPUT = Path(__file__).resolve().parent.parent / "output"


class ExcelReportWorker(QThread):
    """Создаёт по одному Excel-файлу на дорогу в отдельном потоке."""

    progress = Signal(int, int, str)
    done = Signal(bool, list)

    def __init__(self, sheets, tasks, folder):
        super().__init__()
        self.sheets = sheets
        self.tasks = tasks
        self.folder = folder
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        errors = []
        total = len(self.tasks)
        report = ExcelRoadReport()
        for step, (road_id, name) in enumerate(self.tasks, start=1):
            if self._cancelled:
                self.done.emit(True, errors)
                return
            self.progress.emit(step - 1, total, f"Дорога {step} из {total}: {name}")
            try:
                report.generate(road_id, self.folder, self.sheets)
            except Exception as exc:
                errors.append(f"{name}: {exc}")
            self.progress.emit(step, total, f"Обработано: {name}")
        self.done.emit(self._cancelled, errors)


class ExcelReportPage(JobDialog):
    """Диалог Excel-отчётов СВПД по выбранным дорогам (ui/excel_report_dialog.ui)."""

    ui_name = "excel_report_dialog.ui"
    title = "Отчёты в Excel"
    browse_caption = "Папка для отчётов"
    idle_control_names = (
        "chkProfile", "sheetProfile", "chkCurves", "sheetCurves",
        "folderEdit", "btnBrowse", "btnStart",
    )

    def __init__(self, parent, engine, road_ids):
        super().__init__()
        RoadsDB.configure(engine)
        try:
            rows = RoadsRepository(engine).report_roads(road_ids)
        except Exception as exc:
            QMessageBox.critical(parent, self.title, f"Ошибка запроса данных:\n{exc}")
            return
        self.tasks = [(road_id, name or f"ID {road_id}") for road_id, name in rows]
        if not self.tasks:
            QMessageBox.information(
                parent, self.title, "Нет выбранных дорог с данными (High)."
            )
            return
        self.road_count = len(road_ids)
        self._open(parent)

    # ----- построение -----

    def _setup(self):
        self.dlg.folderEdit.setText(str(DEFAULT_OUTPUT))
        self.dlg.sheetProfile.setText(ProfileExcelReport.title)
        self.dlg.sheetCurves.setText(CurveExcelReport.title)
        skipped = self.road_count - len(self.tasks)
        info = f"Выбрано дорог: {self.road_count} в отчётах: {len(self.tasks)}"
        if skipped:
            info += f", пропущено без данных: {skipped}"
        self.dlg.lblInfo.setText(info)

    def _wire(self):
        super()._wire()
        self.dlg.btnBrowse.clicked.connect(self._browse)

    # ----- запуск -----

    def _selected_sheets(self):
        """Пары (класс отчёта, имя листа) для отмеченных отчётов."""
        candidates = (
            (self.dlg.chkProfile, self.dlg.sheetProfile, ProfileExcelReport),
            (self.dlg.chkCurves, self.dlg.sheetCurves, CurveExcelReport),
        )
        return [
            (report_class, sheet.text().strip())
            for check, sheet, report_class in candidates
            if check.isChecked()
        ]

    def _start(self):
        folder = self.dlg.folderEdit.text().strip()
        if not folder:
            QMessageBox.warning(self.dlg, self.title, "Укажите папку для отчётов.")
            return
        sheets = self._selected_sheets()
        if not sheets:
            QMessageBox.warning(self.dlg, self.title, "Отметьте хотя бы один отчёт.")
            return
        error = check_sheet_names([name for _, name in sheets])
        if error:
            QMessageBox.warning(self.dlg, self.title, error)
            return
        if not self._make_folder(folder):
            return
        self._reset_progress(len(self.tasks))
        self._set_running(True)
        self._start_worker(ExcelReportWorker(sheets, self.tasks, folder))

    # ----- итог -----

    def _on_done(self, cancelled, errors):
        self.worker = None
        for err in errors:
            self._log("Ошибка " + err)
        self._set_finished(
            cancelled,
            cancel_text="Операция отменена.",
            done_text=f"Готово. Ошибок: {len(errors)}",
            done_log="Excel-отчёты созданы.",
        )
