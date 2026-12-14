"""Диалог загрузки файлов СВПД (Access) в базу (ui/svpd_import_dialog.ui).

Файлы загружаются штатной процедурой ``[dbo].[ExportImport]`` (@bexport = 0),
новой дороге присваивается имя файла — то же, что делает ручной скрипт:

.. code-block:: sql

    exec ExportImport '<файл>.svpd', '', 0, 1;
    UPDATE Road SET Name = '<имя файла>' WHERE ID_Road = <новая дорога>;

Несколько файлов обрабатываются по очереди (каждый — своя дорога).
"""

from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt
from PySide6.QtWidgets import QFileDialog, QListWidgetItem, QMessageBox

from pages.dialog_base import JobDialog, WorkerCloseGuard
from utils.svpd_service import IMPORT_STEPS, SVPDImportWorker


class SvpdImportPage(JobDialog):
    """Диалог загрузки файлов СВПД в базу."""

    ui_name = "svpd_import_dialog.ui"
    title = "Загрузка из СВПД"
    close_policy = WorkerCloseGuard.BLOCK
    idle_control_names = ("fileList", "btnAdd", "btnRemove", "chkRename", "btnStart")
    steps_per_item = IMPORT_STEPS

    def __init__(self, parent, engine):
        super().__init__()
        self.engine = engine
        #: итоги успешных загрузок (по ним главное окно обновляет таблицу)
        self.imported = []
        self._finished = False
        self._open(parent)

    # ----- построение -----

    def _setup(self):
        self.dlg.lblInfo.setText(
            "Файлы СВПД (*.svpd, *.mdb) загружаются в базу процедурой "
            "[dbo].[ExportImport] — как при запуске скрипта вручную. "
            "Если процедура на сервере недоступна (OLE DB Jet 4.0, ошибки "
            "7303/7412), файл грузится напрямую: Access ODBC → SQL Server. "
            "Каждый файл добавляет в базу новую дорогу."
        )

    def _wire(self):
        super()._wire()
        self.dlg.btnAdd.clicked.connect(self._add)
        self.dlg.btnRemove.clicked.connect(self._remove)

    # ----- прогресс и статус -----

    def _progress_value(self, step):
        return self.queue.progress_base + step

    def _status_text(self, message):
        return f"Файл {self.queue.current} из {self.queue.total}: {message}"

    # ----- список файлов -----

    def _add(self):
        start_dir = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
        files, _ = QFileDialog.getOpenFileNames(
            self.dlg,
            "Файлы СВПД",
            start_dir,
            "Файлы СВПД (*.svpd *.mdb *.accdb);;Все файлы (*)",
        )
        known = {
            self.dlg.fileList.item(i).data(Qt.UserRole)
            for i in range(self.dlg.fileList.count())
        }
        for file in files:
            path = str(Path(file))
            if path in known:
                continue
            item = QListWidgetItem(f"{Path(file).name}    —    {Path(file).parent}")
            item.setData(Qt.UserRole, path)
            item.setToolTip(path)
            self.dlg.fileList.addItem(item)
            known.add(path)

    def _remove(self):
        for item in self.dlg.fileList.selectedItems():
            self.dlg.fileList.takeItem(self.dlg.fileList.row(item))

    def _files(self):
        return [
            self.dlg.fileList.item(i).data(Qt.UserRole)
            for i in range(self.dlg.fileList.count())
        ]

    # ----- запуск -----

    def _start(self):
        files = self._files()
        if not files:
            QMessageBox.warning(
                self.dlg, self.title, "Добавьте хотя бы один файл СВПД."
            )
            return

        self._finished = False
        self.imported = []
        self.queue.reset(files)
        self._reset_progress(len(files) * self.steps_per_item)
        self._set_running(True)
        self._start_next()

    def _start_next(self):
        path = self.queue.next_item()
        if path is None:
            self._finish()
            return
        self.dlg.lblStatus.setText(
            f"Файл {self.queue.current} из {self.queue.total}: {Path(path).name}"
        )
        self._log(f"--- {Path(path).name}")
        self._start_worker(
            SVPDImportWorker(self.engine, path, rename=self.dlg.chkRename.isChecked())
        )

    # ----- итог одного файла -----

    def _on_done(self, result):
        self.worker = None
        if result.cancelled:
            self.queue.cancel()
            self._log("Отменено пользователем.")
            self._finish()
            return

        for warning in result.warnings:
            self._log(f"    ! {warning}")

        if result.error is not None:
            self._log(f"    ! ошибка: {result.error}")
        else:
            rows = result.file_total
            mode = " (напрямую, без процедуры)" if result.direct else ""
            self._log(
                f"    дорога: {result.road_name or '—'}, "
                f"ID {result.road_id}, строк в файле {rows}, "
                f"{result.seconds:.1f} с{mode}"
            )
            self.imported.append(result)
        self._start_next()

    # ----- итог всей загрузки -----

    def _finish(self):
        if self._finished:
            return
        self._finished = True
        self._set_running(False)
        if self.queue.cancelled:
            self.dlg.lblStatus.setText("Загрузка отменена.")
            self._log("Загрузка отменена.")
            return
        failed = self.queue.total - len(self.imported)
        self.dlg.progressBar.setValue(self.dlg.progressBar.maximum())
        self.dlg.lblStatus.setText(
            f"Готово: загружено дорог {len(self.imported)}, с ошибками {failed}."
        )
        self._log(
            f"Загрузка завершена. Дорог: {len(self.imported)}"
            + (f", ошибок: {failed}" if failed else "")
            + "."
        )

    def _cancel(self):
        # текущий файл догружается: вызов процедуры прервать нельзя
        self.queue.cancel()
        self.dlg.btnCancel.setEnabled(False)
        self.dlg.lblStatus.setText(
            "Отмена: текущий файл догружается, остальные не начнутся..."
        )

    # ----- политика закрытия -----

    def on_close_blocked(self):
        self.dlg.lblStatus.setText("Идёт загрузка дороги — дождитесь её окончания.")
