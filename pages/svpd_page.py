"""Диалог выгрузки выбранных дорог в отдельные файлы СВПД (ui/svpd_dialog.ui).

Каждая отмеченная дорога сохраняется в свой ``.mdb``-файл в выбранной папке —
мини-копию базы, которую открывает СВПД (см. ``utils/svpd_service.py``).
"""

from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QStandardPaths
from PySide6.QtWidgets import QFileDialog, QMessageBox
from sqlalchemy import select

from common import load_ui
from models.road import Road
from utils.svpd_service import ALL_SOURCES, SVPDWorker, default_file_name


class SvpdPage:
    """Диалог выгрузки дорог в файлы СВПД."""

    #: Столько шагов прогресса даёт выгрузка одной дороги.
    STEPS_PER_ROAD = len(ALL_SOURCES) + 1

    def __init__(self, parent, engine, road_ids):
        self.dlg = None
        self.worker = None
        self.engine = engine
        self._results = []
        self._queue = []
        self._current = 0
        self._cancelled = False

        try:
            with engine.connect() as conn:
                rows = conn.execute(
                    select(Road.ID_Road, Road.Name).where(
                        Road.ID_Road.in_(list(road_ids))
                    )
                ).all()
        except Exception as exc:
            QMessageBox.critical(
                parent, "Выгрузка в СВПД", f"Ошибка запроса дорог:\n{exc}"
            )
            return

        names = {rid: (name or "") for rid, name in rows}
        self.roads = [(rid, names.get(rid, "")) for rid in road_ids]
        if not self.roads:
            QMessageBox.critical(parent, "Выгрузка в СВПД", "Дороги не найдены в базе.")
            return

        self.dlg = load_ui("svpd_dialog.ui", parent)
        self.dlg.lblInfo.setText(
            f"Дорог к выгрузке: {len(self.roads)}. Каждая будет сохранена "
            f"в отдельный файл СВПД (*.mdb)."
        )
        default_dir = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
        self.dlg.folderEdit.setText(default_dir)

        page = self

        class CloseGuard(QObject):
            def eventFilter(self, obj, event):
                if (
                        event.type() == QEvent.Close
                        and page.worker is not None
                        and page.worker.isRunning()
                ):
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

    # ----- показ -----

    def exec(self):
        if self.dlg is not None:
            self.dlg.exec()

    def _set_running(self, running):
        self.dlg.folderEdit.setEnabled(not running)
        self.dlg.btnBrowse.setEnabled(not running)
        self.dlg.btnStart.setEnabled(not running)
        self.dlg.btnCancel.setEnabled(running)

    def _log(self, text):
        self.dlg.logEdit.appendPlainText(text)

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(
            self.dlg, "Папка для файлов СВПД", self.dlg.folderEdit.text()
        )
        if folder:
            self.dlg.folderEdit.setText(folder)

    # ----- запуск -----

    def _start(self):
        folder = self.dlg.folderEdit.text().strip()
        if not folder:
            QMessageBox.warning(
                self.dlg, "Выгрузка в СВПД", "Укажите папку для файлов СВПД."
            )
            return
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.critical(
                self.dlg, "Выгрузка в СВПД", f"Не удалось создать папку:\n{exc}"
            )
            return

        self.folder = folder
        self._queue = list(self.roads)
        self._results = []
        self._current = 0
        self._cancelled = False
        self.dlg.logEdit.clear()
        self.dlg.progressBar.setRange(0, len(self.roads) * self.STEPS_PER_ROAD)
        self.dlg.progressBar.setValue(0)
        self._set_running(True)
        self._start_next()

    def _start_next(self):
        if self._cancelled or not self._queue:
            self._finish()
            return
        road_id, name = self._queue.pop(0)
        self._current += 1
        dest = Path(self.folder) / default_file_name(road_id, name)
        self.dlg.lblStatus.setText(
            f"Дорога {self._current} из {len(self.roads)}: {name or road_id}"
        )
        self._log(f"--- {name or road_id} → {dest.name}")
        self.worker = SVPDWorker(self.engine, road_id, dest)
        self.worker.progress.connect(self._on_progress)
        self.worker.done.connect(self._on_done)
        self.worker.start()

    # ----- сигналы воркера -----

    def _on_progress(self, step, total, message):
        base = (self._current - 1) * self.STEPS_PER_ROAD
        self.dlg.progressBar.setValue(base + step)
        self.dlg.lblStatus.setText(
            f"Дорога {self._current} из {len(self.roads)}: {message}"
        )

    def _on_done(self, result):
        self.worker = None
        if result.cancelled:
            self._cancelled = True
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

    def _finish(self):
        self._set_running(False)
        if self._cancelled:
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
            self._cancelled = True
