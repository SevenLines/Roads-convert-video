from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QThread, Signal
from PySide6.QtWidgets import QFileDialog, QMessageBox
from sqlalchemy import select

from common import load_ui
from db import RoadsDB
from generators.tech_passport_generator import TechPassportGenerator
from generators.tech_passport_generator_20241019 import (
    TechPassportGenerator20241019,
)
from models.high import High
from models.road import Road
from models.way import Way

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


class ReportPage:
    """Диалог создания отчётов по выбранным дорогам (ui/report_dialog.ui)."""

    def __init__(self, parent, engine, road_ids):
        self.dlg = None
        self.worker = None
        RoadsDB.configure(engine)
        try:
            with engine.connect() as conn:
                stmt = (
                    select(Road.ID_Road, Road.Name)
                    .select_from(Road)
                    .join(Way, Way.ID_Road == Road.ID_Road)
                    .join(High, High.ID_Way == Way.ID_Way)
                    .where(Road.ID_Road.in_(list(road_ids)))
                    .distinct()
                    .order_by(Road.Name)
                )
                rows = conn.execute(stmt).all()
        except Exception as exc:
            QMessageBox.critical(parent, "Отчёты", f"Ошибка запроса данных:\n{exc}")
            return
        self.tasks = [(road_id, name or f"ID {road_id}") for road_id, name in rows]
        if not self.tasks:
            QMessageBox.information(
                parent, "Отчёты", "Нет выбранных дорог с данными (High)."
            )
            return

        self.dlg = load_ui("report_dialog.ui", parent)
        for title in GENERATORS:
            self.dlg.comboGenerator.addItem(title)
        self.dlg.folderEdit.setText(str(DEFAULT_OUTPUT))
        skipped = len(road_ids) - len(self.tasks)
        info = f"Выбрано дорог: {len(road_ids)} в отчётах: {len(self.tasks)}"
        if skipped:
            info += f", пропущено без данных: {skipped}"
        self.dlg.lblInfo.setText(info)

        page = self

        class CloseGuard(QObject):
            def eventFilter(self, obj, event):
                if event.type() == QEvent.Close and page.worker is not None and page.worker.isRunning():
                    page.worker.cancel()
                    page.worker.wait(10000)
                return False

        self._guard = CloseGuard(self.dlg)
        self.dlg.installEventFilter(self._guard)
        self.dlg.btnBrowse.clicked.connect(self._browse)
        self.dlg.btnStart.clicked.connect(self._start)
        self.dlg.btnCancel.clicked.connect(self._cancel)
        self.dlg.btnClose.clicked.connect(self.dlg.close)
        self._set_running(False)

    def exec(self):
        if self.dlg is not None:
            self.dlg.exec()

    def _set_running(self, running):
        self.dlg.comboGenerator.setEnabled(not running)
        self.dlg.folderEdit.setEnabled(not running)
        self.dlg.btnBrowse.setEnabled(not running)
        self.dlg.btnStart.setEnabled(not running)
        self.dlg.btnCancel.setEnabled(running)

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(
            self.dlg, "Папка для отчётов", self.dlg.folderEdit.text()
        )
        if folder:
            self.dlg.folderEdit.setText(folder)

    def _on_progress(self, step, total, message):
        self.dlg.progressBar.setValue(step)
        self.dlg.lblStatus.setText(message)

    def _on_done(self, cancelled, errors):
        self._set_running(False)
        for err in errors:
            self.dlg.logEdit.appendPlainText("Ошибка " + err)
        if cancelled:
            self.dlg.lblStatus.setText("Операция отменена.")
            self.dlg.logEdit.appendPlainText("Операция отменена.")
        else:
            self.dlg.progressBar.setValue(self.dlg.progressBar.maximum())
            self.dlg.lblStatus.setText(f"Готово. Ошибок: {len(errors)}")
            self.dlg.logEdit.appendPlainText("Отчёты созданы.")
        self.worker = None

    def _start(self):
        folder = self.dlg.folderEdit.text().strip()
        if not folder:
            QMessageBox.warning(self.dlg, "Отчёты", "Укажите папку для отчётов.")
            return
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.critical(self.dlg, "Отчёты", f"Не удалось создать папку:\n{exc}")
            return
        generator_class = GENERATORS[self.dlg.comboGenerator.currentText()]
        self.dlg.logEdit.clear()
        self.dlg.progressBar.setRange(0, len(self.tasks))
        self.dlg.progressBar.setValue(0)
        self._set_running(True)
        self.worker = ReportWorker(generator_class, self.tasks, folder)
        self.worker.progress.connect(self._on_progress)
        self.worker.done.connect(self._on_done)
        self.worker.start()

    def _cancel(self):
        if self.worker is not None:
            self.dlg.btnCancel.setEnabled(False)
            self.dlg.lblStatus.setText("Отмена...")
            self.worker.cancel()
