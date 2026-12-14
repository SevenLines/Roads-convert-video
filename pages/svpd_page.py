"""Диалог выгрузки выбранных дорог в отдельные файлы СВПД (ui/svpd_dialog.ui).

Каждая отмеченная дорога сохраняется в свой ``.mdb``-файл в выбранной папке —
мини-копию базы, которую открывает СВПД (см. ``utils/svpd_service.py``).
"""

from pathlib import Path

from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import QMessageBox

from pages.dialog_base import JobDialog
from repositories.roads_repository import RoadsRepository
from utils.svpd_service import ALL_SOURCES, SVPDWorker, default_file_name


class SvpdPage(JobDialog):
    """Диалог выгрузки дорог в файлы СВПД."""

    ui_name = "svpd_dialog.ui"
    title = "Выгрузка в СВПД"
    browse_caption = "Папка для файлов СВПД"
    idle_control_names = ("folderEdit", "btnBrowse", "btnStart")
    #: Столько шагов прогресса даёт выгрузка одной дороги.
    steps_per_item = len(ALL_SOURCES) + 1

    def __init__(self, parent, engine, road_ids):
        super().__init__()
        self.engine = engine
        self._results = []
        try:
            self.roads = RoadsRepository(engine).roads_by_ids(road_ids)
        except Exception as exc:
            QMessageBox.critical(
                parent, self.title, f"Ошибка запроса дорог:\n{exc}"
            )
            return

        if not self.roads:
            QMessageBox.critical(parent, self.title, "Дороги не найдены в базе.")
            return
        self._open(parent)

    # ----- построение -----

    def _setup(self):
        self.dlg.lblInfo.setText(
            f"Дорог к выгрузке: {len(self.roads)}. Каждая будет сохранена "
            f"в отдельный файл СВПД (*.mdb)."
        )
        default_dir = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
        self.dlg.folderEdit.setText(default_dir)

    def _wire(self):
        super()._wire()
        self.dlg.btnBrowse.clicked.connect(self._browse)

    # ----- прогресс и статус -----

    def _progress_value(self, step):
        return self.queue.progress_base + step

    def _status_text(self, message):
        return (
            f"Дорога {self.queue.current} из {self.queue.total}: {message}"
        )

    # ----- запуск -----

    def _start(self):
        folder = self.dlg.folderEdit.text().strip()
        if not folder:
            QMessageBox.warning(self.dlg, self.title, "Укажите папку для файлов СВПД.")
            return
        if not self._make_folder(folder):
            return

        self.folder = folder
        self._results = []
        self.queue.reset(self.roads)
        self._reset_progress(len(self.roads) * self.steps_per_item)
        self._set_running(True)
        self._start_next()

    def _start_next(self):
        item = self.queue.next_item()
        if item is None:
            self._finish()
            return
        road_id, name = item
        dest = Path(self.folder) / default_file_name(road_id, name)
        self.dlg.lblStatus.setText(
            f"Дорога {self.queue.current} из {self.queue.total}: {name or road_id}"
        )
        self._log(f"--- {name or road_id} → {dest.name}")
        self._start_worker(SVPDWorker(self.engine, road_id, dest))

    # ----- итог одной дороги -----

    def _on_done(self, result):
        self.worker = None
        if result.cancelled:
            self.queue.cancel()
            self._log("Отменено пользователем.")
            self._finish()
            return

        self._results.append(result)
        size_mb = result.size / (1024 * 1024)
        self._log(
            f"    файл: {result.path.name} — {result.total_rows} строк, "
            f"{size_mb:.2f} МБ"
        )
        for warning in result.warnings:
            self._log(f"    ! {warning}")
        for error in result.errors:
            self._log(f"    ! {error}")
        self._start_next()

    # ----- итог всей выгрузки -----

    def _finish(self):
        self._set_running(False)
        if self.queue.cancelled:
            self.dlg.lblStatus.setText("Выгрузка отменена.")
            self._log("Выгрузка отменена.")
            return
        failed = sum(1 for r in self._results if r.errors)
        self.dlg.progressBar.setValue(self.dlg.progressBar.maximum())
        self.dlg.lblStatus.setText(
            f"Готово: файлов {len(self._results)}, с ошибками {failed}."
        )
        self._log(f"Выгрузка завершена. Файлов: {len(self._results)}.")

    def _cancel(self):
        if self.worker is not None:
            self.dlg.btnCancel.setEnabled(False)
            self.dlg.lblStatus.setText("Отмена...")
            self.worker.cancel()
        else:
            self.queue.cancel()
