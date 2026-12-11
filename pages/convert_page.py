import shutil
import subprocess
import threading
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QThread, Signal
from PySide6.QtWidgets import QFileDialog, QMessageBox
from sqlalchemy import select

from common import load_ui
from models.road import Road
from models.survey_item import SurveyItem
from models.survey_section import SurveySection
from models.high import High
from models.way import Way


class _Cancelled(Exception):
    pass


class ConvertWorker(QThread):
    progress = Signal(int, int, str)
    done = Signal(bool, list)

    def __init__(self, tasks, dest):
        super().__init__()
        self.tasks = tasks
        self.dest = Path(dest)
        self._cancel = threading.Event()
        self._proc = None

    def cancel(self):
        self._cancel.set()
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()

    def _check_cancel(self):
        if self._cancel.is_set():
            raise _Cancelled()

    def _ffmpeg(self, dav, avi):
        self._proc = subprocess.Popen(
            ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
             "-f", "mjpeg", "-i", str(dav), "-c:v", "copy", "-c:a", "copy", str(avi)],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        while self._proc.poll() is None:
            if self._cancel.wait(0.2):
                self._proc.terminate()
                try:
                    self._proc.wait(5)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                raise _Cancelled()
        err = self._proc.stderr.read().decode("utf-8", "replace").strip()
        if self._proc.returncode != 0:
            raise RuntimeError(f"ffmpeg (код {self._proc.returncode}): {err or 'неизвестная ошибка'}")

    def run(self):
        errors = []
        total = len(self.tasks) * 4
        step = 0
        for idx, (name, desc, folder) in enumerate(self.tasks):
            base = f"{name}_{desc}"
            dav = self.dest / (base + ".dav")
            smi = self.dest / (base + ".smi")
            avi = self.dest / (base + ".avi")
            try:
                cam = "Cam1" if (Path(folder) / "NOVATEL").is_dir() else "Cam2"
                self._check_cancel()
                self.progress.emit(step, total, f"Копируем {base}.dav ({cam})")
                shutil.copy2(Path(folder) / f"{cam}.dav", dav)
                step += 1
                self._check_cancel()
                self.progress.emit(step, total, f"Копируем {base}.smi")
                smi_src = Path(folder) / f"{cam}.smi"
                if smi_src.exists():
                    shutil.copy2(smi_src, smi)
                step += 1
                self._check_cancel()
                self.progress.emit(step, total, f"Конвертируем {base}.avi")
                self._ffmpeg(dav, avi)
                step += 1
                self._check_cancel()
                self.progress.emit(step, total, f"Удаляем {base}.dav")
                dav.unlink(missing_ok=True)
                step += 1
                self.progress.emit(step, total, f"Готово: {base}.avi")
            except _Cancelled:
                self.done.emit(True, errors)
                return
            except Exception as exc:
                errors.append(f"{base}: {exc}")
                step = (idx + 1) * 4
                self.progress.emit(step, total, f"Ошибка: {base}")
        self.done.emit(False, errors)


class ConvertPage:
    """Диалог конвертации видео из выбранных дорог (ui/convert_dialog.ui)."""

    def __init__(self, parent, engine, road_ids):
        self.dlg = None
        self.worker = None
        try:
            with engine.connect() as conn:
                stmt = (
                    select(Road.Name, SurveyItem.Description, SurveyItem.Folder)
                    .select_from(SurveyItem)
                    .join(SurveySection, SurveySection.ID_Survey_Item == SurveyItem.ID_Survey_Item)
                    .join(High, High.ID_High == SurveySection.ID_High)
                    .join(Way, Way.ID_Way == High.ID_Way)
                    .join(Road, Road.ID_Road == Way.ID_Road)
                    .where(Road.ID_Road.in_(list(road_ids)))
                )
                rows = conn.execute(stmt).all()
        except Exception as exc:
            QMessageBox.critical(parent, "Конвертация", f"Ошибка запроса данных:\n{exc}")
            return
        self.tasks = list(dict.fromkeys(
            (name, desc or "", folder) for name, desc, folder in rows if folder
        ))
        if not self.tasks:
            QMessageBox.information(
                parent, "Конвертация", "Нет выбранных дорог с данными (Survey_Item)."
            )
            return

        self.dlg = load_ui("convert_dialog.ui", parent)
        self.dlg.lblInfo.setText(
            f"Выбрано дорог: {len(road_ids)} в конвертации: {len(self.tasks)}"
        )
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
        self.dlg.folderEdit.setEnabled(not running)
        self.dlg.btnBrowse.setEnabled(not running)
        self.dlg.btnStart.setEnabled(not running)
        self.dlg.btnCancel.setEnabled(running)

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(
            self.dlg, "Путь для сохранения видео", self.dlg.folderEdit.text()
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
            self.dlg.logEdit.appendPlainText("Конвертация завершена.")
        self.worker = None

    def _start(self):
        dest = self.dlg.folderEdit.text().strip()
        if not dest:
            QMessageBox.warning(self.dlg, "Конвертация", "Укажите путь для сохранения файлов.")
            return
        if shutil.which("ffmpeg") is None:
            QMessageBox.critical(
                self.dlg, "Конвертация",
                "ffmpeg не найден в PATH. Установите ffmpeg и добавьте его в PATH.",
            )
            return
        try:
            Path(dest).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.critical(self.dlg, "Конвертация", f"Не удалось создать папку:\n{exc}")
            return
        self.dlg.logEdit.clear()
        self.dlg.progressBar.setRange(0, len(self.tasks) * 4)
        self.dlg.progressBar.setValue(0)
        self._set_running(True)
        self.worker = ConvertWorker(self.tasks, dest)
        self.worker.progress.connect(self._on_progress)
        self.worker.done.connect(self._on_done)
        self.worker.start()

    def _cancel(self):
        if self.worker is not None:
            self.dlg.btnCancel.setEnabled(False)
            self.dlg.lblStatus.setText("Отмена...")
            self.worker.cancel()