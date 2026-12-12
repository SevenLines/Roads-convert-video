"""Диалог загрузки файлов СВПД (Access) в базу (ui/svpd_import_dialog.ui).

Файлы загружаются штатной процедурой ``[dbo].[ExportImport]`` (@bexport = 0),
новой дороге присваивается имя файла — то же, что делает ручной скрипт:

.. code-block:: sql

    exec ExportImport '<файл>.svpd', '', 0, 1;
    UPDATE Road SET Name = '<имя файла>' WHERE ID_Road = <новая дорога>;

Несколько файлов обрабатываются по очереди (каждый — своя дорога).
"""

from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QStandardPaths, Qt
from PySide6.QtWidgets import QFileDialog, QListWidgetItem, QMessageBox

from common import load_ui
from utils.svpd_service import IMPORT_STEPS, SVPDImportWorker


class SvpdImportPage:
    """Диалог загрузки файлов СВПД в базу."""

    def __init__(self, parent, engine):
        self.dlg = None
        self.worker = None
        self.engine = engine
        #: итоги успешных загрузок (по ним главное окно обновляет таблицу)
        self.imported = []
        self._queue = []
        self._total = 0
        self._current = 0
        self._cancelled = False
        self._finished = False

        self.dlg = load_ui("svpd_import_dialog.ui", parent)
        self.dlg.lblInfo.setText(
            "Файлы СВПД (*.svpd, *.mdb) загружаются в базу процедурой "
            "[dbo].[ExportImport] — как при запуске скрипта вручную. "
            "Если процедура на сервере недоступна (OLE DB Jet 4.0, ошибки "
            "7303/7412), файл грузится напрямую: Access ODBC → SQL Server. "
            "Каждый файл добавляет в базу новую дорогу."
        )

        page = self

        class CloseGuard(QObject):
            def eventFilter(self, obj, event):
                if (
                        event.type() == QEvent.Close
                        and page.worker is not None
                        and page.worker.isRunning()
                ):
                    # импорт внутри процедуры прервать нельзя — не закрываем
                    page.dlg.lblStatus.setText(
                        "Идёт загрузка дороги — дождитесь её окончания."
                    )
                    return True
                return False

        self._guard = CloseGuard(self.dlg)
        self.dlg.installEventFilter(self._guard)
        self.dlg.btnAdd.clicked.connect(self._add)
        self.dlg.btnRemove.clicked.connect(self._remove)
        self.dlg.btnStart.clicked.connect(self._start)
        self.dlg.btnCancel.clicked.connect(self._cancel)
        self.dlg.btnClose.clicked.connect(self.dlg.close)
        self._set_running(False)

    # ----- показ -----

    def exec(self):
        if self.dlg is not None:
            self.dlg.exec()

    def _set_running(self, running):
        self.dlg.fileList.setEnabled(not running)
        self.dlg.btnAdd.setEnabled(not running)
        self.dlg.btnRemove.setEnabled(not running)
        self.dlg.chkRename.setEnabled(not running)
        self.dlg.btnStart.setEnabled(not running)
        self.dlg.btnCancel.setEnabled(running)

    def _log(self, text):
        self.dlg.logEdit.appendPlainText(text)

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
                self.dlg, "Загрузка из СВПД",
                "Добавьте хотя бы один файл СВПД.",
            )
            return

        self._queue = list(files)
        self._total = len(files)
        self._current = 0
        self._cancelled = False
        self._finished = False
        self.imported = []
        self.dlg.logEdit.clear()
        self.dlg.progressBar.setRange(0, self._total * IMPORT_STEPS)
        self.dlg.progressBar.setValue(0)
        self._set_running(True)
        self._start_next()

    def _start_next(self):
        if self._cancelled or not self._queue:
            self._finish()
            return
        path = self._queue.pop(0)
        self._current += 1
        self.dlg.lblStatus.setText(
            f"Файл {self._current} из {self._total}: {Path(path).name}"
        )
        self._log(f"--- {Path(path).name}")
        self.worker = SVPDImportWorker(
            self.engine, path, rename=self.dlg.chkRename.isChecked()
        )
        self.worker.progress.connect(self._on_progress)
        self.worker.done.connect(self._on_done)
        self.worker.start()

    # ----- сигналы воркера -----

    def _on_progress(self, step, total, message):
        self.dlg.progressBar.setValue((self._current - 1) * IMPORT_STEPS + step)
        self.dlg.lblStatus.setText(
            f"Файл {self._current} из {self._total}: {message}"
        )

    def _on_done(self, result):
        self.worker = None
        if result.cancelled:
            self._cancelled = True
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

    def _finish(self):
        if self._finished:
            return
        self._finished = True
        self._set_running(False)
        if self._cancelled:
            self.dlg.lblStatus.setText("Загрузка отменена.")
            self._log("Загрузка отменена.")
            return
        failed = self._total - len(self.imported)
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
        self._cancelled = True
        self.dlg.btnCancel.setEnabled(False)
        self.dlg.lblStatus.setText(
            "Отмена: текущий файл догружается, остальные не начнутся..."
        )
