from PySide6.QtWidgets import QMessageBox

from pages.dialog_base import JobDialog
from repositories.roads_repository import RoadsRepository
from utils.video import ConvertWorker, FfmpegProbe, VideoConverter


class ConvertPage(JobDialog):
    """Диалог конвертации видео из выбранных дорог (ui/convert_dialog.ui)."""

    ui_name = "convert_dialog.ui"
    title = "Конвертация"
    browse_caption = "Путь для сохранения видео"
    idle_control_names = ("folderEdit", "btnBrowse", "btnStart")

    def __init__(self, parent, engine, road_ids):
        super().__init__()
        try:
            self.tasks = RoadsRepository(engine).video_tasks(road_ids)
        except Exception as exc:
            QMessageBox.critical(parent, self.title, f"Ошибка запроса данных:\n{exc}")
            return
        if not self.tasks:
            QMessageBox.information(
                parent, self.title, "Нет выбранных дорог с данными (Survey_Item)."
            )
            return
        self.road_count = len(road_ids)
        self._open(parent)

    # ----- построение -----

    def _setup(self):
        self.dlg.lblInfo.setText(
            f"Выбрано дорог: {self.road_count} в конвертации: {len(self.tasks)}"
        )

    def _wire(self):
        super()._wire()
        self.dlg.btnBrowse.clicked.connect(self._browse)

    # ----- запуск -----

    def make_worker(self, dest):
        return ConvertWorker(self.tasks, dest)

    def _start(self):
        dest = self.dlg.folderEdit.text().strip()
        if not dest:
            QMessageBox.warning(
                self.dlg, self.title, "Укажите путь для сохранения файлов."
            )
            return
        if not FfmpegProbe.available():
            QMessageBox.critical(
                self.dlg, self.title,
                "ffmpeg не найден в PATH. Установите ffmpeg и добавьте его в PATH.",
            )
            return
        if not self._make_folder(dest):
            return
        self._reset_progress(len(self.tasks) * VideoConverter.STEPS_PER_TASK)
        self._set_running(True)
        self._start_worker(self.make_worker(dest))

    # ----- итог -----

    def _on_done(self, cancelled, errors):
        self.worker = None
        for err in errors:
            self._log("Ошибка " + err)
        self._set_finished(
            cancelled,
            cancel_text="Операция отменена.",
            done_text=f"Готово. Ошибок: {len(errors)}",
            done_log="Конвертация завершена.",
        )
