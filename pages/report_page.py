from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QMessageBox

from db import RoadsDB
from generators.tech_passport_generator import TechPassportGenerator
from generators.tech_passport_generator_20241019 import (
    TechPassportGenerator20241019,
)
from pages.dialog_base import JobDialog
from repositories.roads_repository import RoadsRepository
from services.report_data_service import ReportDataService

# Список генераторов в диалоге: чтобы добавить новый — допишите класс сюда.
GENERATORS = {
    "Технический паспорт": TechPassportGenerator,
    "Технический паспорт (2024-10-19)": TechPassportGenerator20241019,
}

DEFAULT_OUTPUT = Path(__file__).resolve().parent.parent / "output"


class ReportWorker(QThread):
    """Создаёт отчёты по дорогам в отдельном потоке."""

    progress = Signal(int, int, str)
    done = Signal(bool, list)

    def __init__(self, generator_class, tasks, folder):
        super().__init__()
        self.generator_class = generator_class
        self.tasks = tasks
        self.folder = folder
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        errors = []
        total = len(self.tasks)
        generator = self.generator_class()
        for step, (road_id, name) in enumerate(self.tasks, start=1):
            if self._cancelled:
                self.done.emit(True, errors)
                return
            self.progress.emit(step - 1, total, f"Дорога {step} из {total}: {name}")
            try:
                generator.generate(road_id, save_folder=self.folder, with_image=False)
            except Exception as exc:
                errors.append(f"{name}: {exc}")
            self.progress.emit(step, total, f"Обработано: {name}")
        self.done.emit(self._cancelled, errors)


class ReportPage(JobDialog):
    """Диалог создания отчётов по выбранным дорогам (ui/report_dialog.ui)."""

    ui_name = "report_dialog.ui"
    title = "Отчёты"
    browse_caption = "Папка для отчётов"
    idle_control_names = ("comboGenerator", "folderEdit", "btnBrowse", "btnStart")

    def __init__(self, parent, engine, road_ids):
        super().__init__()
        RoadsDB.configure(engine)
        try:
            rows = ReportDataService(engine).roads(road_ids)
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
        for title in GENERATORS:
            self.dlg.comboGenerator.addItem(title)
        self.dlg.folderEdit.setText(str(DEFAULT_OUTPUT))
        skipped = self.road_count - len(self.tasks)
        info = f"Выбрано дорог: {self.road_count} в отчётах: {len(self.tasks)}"
        if skipped:
            info += f", пропущено без данных: {skipped}"
        self.dlg.lblInfo.setText(info)

    def _wire(self):
        super()._wire()
        self.dlg.btnBrowse.clicked.connect(self._browse)

    # ----- запуск -----

    def make_worker(self, folder):
        generator_class = GENERATORS[self.dlg.comboGenerator.currentText()]
        return ReportWorker(generator_class, self.tasks, folder)

    def _start(self):
        folder = self.dlg.folderEdit.text().strip()
        if not folder:
            QMessageBox.warning(self.dlg, self.title, "Укажите папку для отчётов.")
            return
        if not self._make_folder(folder):
            return
        self._reset_progress(len(self.tasks))
        self._set_running(True)
        self._start_worker(self.make_worker(folder))

    # ----- итог -----

    def _on_done(self, cancelled, errors):
        self.worker = None
        for err in errors:
            self._log("Ошибка " + err)
        self._set_finished(
            cancelled,
            cancel_text="Операция отменена.",
            done_text=f"Готово. Ошибок: {len(errors)}",
            done_log="Отчёты созданы.",
        )
