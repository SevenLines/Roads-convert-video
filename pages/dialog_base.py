"""Общие классы диалогов с фоновой задачей.

Здесь собрана логика, которая раньше копировалась в каждой странице:

* :class:`WorkerCloseGuard` — политика закрытия окна во время работы;
* :class:`JobQueue` — очередь однотипных задач (по одной на воркер);
* :class:`JobDialog` — диалог: построение, кнопки, прогресс, лог, отмена.

Страница-наследник задаёт ``ui_name``, ``title``, наборы управляемых
виджетов и реализует ``_start`` и ``_on_done``.
"""

from pathlib import Path

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QFileDialog, QMessageBox

from common import Ui


class WorkerCloseGuard(QObject):
    """Фильтр событий окна: не даёт закрыть его во время работы воркера.

    Политика ``CANCEL`` — задача отменяется, окно закрывается.
    Политика ``BLOCK`` — окно не закрывается, страница показывает статус
    (для операций, которые нельзя прервать).
    """

    CANCEL = "cancel"
    BLOCK = "block"

    def __init__(self, page, policy=CANCEL):
        super().__init__(page.dlg)
        self.page = page
        self.policy = policy

    def eventFilter(self, obj, event):
        if event.type() != QEvent.Close:
            return False
        worker = self.page.worker
        if worker is None or not worker.isRunning():
            return False
        if self.policy == self.BLOCK:
            self.page.on_close_blocked()
            return True
        self.page.on_close_cancel()
        return False


class JobQueue:
    """Очередь однотипных задач: очередной элемент уходит в новый воркер.

    ``steps_per_item`` — сколько шагов прогресса даёт одна задача; по нему
    считается смещение прогресса (``progress_base``) для текущей задачи.
    """

    def __init__(self, steps_per_item=1):
        self.steps_per_item = steps_per_item
        self._items = []
        self._current = 0
        self._cancelled = False

    def reset(self, items):
        """Начать новый проход по списку задач."""
        self._items = list(items)
        self._current = 0
        self._cancelled = False

    def next_item(self):
        """Забрать следующую задачу или ``None``, если очередь пуста."""
        if self._cancelled or not self._items:
            return None
        self._current += 1
        return self._items.pop(0)

    def cancel(self):
        self._cancelled = True

    @property
    def cancelled(self):
        return self._cancelled

    @property
    def current(self):
        """Номер текущей задачи (1-based)."""
        return self._current

    @property
    def total(self):
        """Всего задач в проходе."""
        return self._current + len(self._items)

    @property
    def empty(self):
        return not self._items

    @property
    def progress_base(self):
        """Шагов прогресса, отработанных предыдущими задачами."""
        return (self._current - 1) * self.steps_per_item


class JobDialog:
    """Диалог с одной фоновой задачей.

    Наследник определяет ``ui_name`` (файл в ``ui/``), заголовки сообщений,
    списки включаемых/выключаемых виджетов и методы ``_start`` и ``_on_done``.
    """

    ui_name = ""
    title = "Операция"
    browse_caption = "Выберите папку"
    close_policy = WorkerCloseGuard.CANCEL
    steps_per_item = 1
    #: виджеты, доступные только в покое (поля ввода, запуск)
    idle_control_names = ("btnStart",)
    #: виджеты, доступные только во время работы (отмена)
    running_control_names = ("btnCancel",)

    def __init__(self):
        self.dlg = None
        self.worker = None
        self._guard = None
        self.queue = JobQueue(self.steps_per_item)

    # ----- построение -----

    def _open(self, parent):
        """Загрузить ``ui_name`` и подключить общие обработчики."""
        self.dlg = Ui.load(self.ui_name, parent)
        self._setup()
        self._guard = WorkerCloseGuard(self, self.close_policy)
        self.dlg.installEventFilter(self._guard)
        self._wire()
        self._set_running(False)

    def _setup(self):
        """Заполнить поля диалога до показа (переопределяется)."""

    def _wire(self):
        """Подключить кнопки к обработчикам (переопределяется)."""
        self.dlg.btnStart.clicked.connect(self._start)
        self.dlg.btnCancel.clicked.connect(self._cancel)
        self.dlg.btnClose.clicked.connect(self.dlg.close)

    # ----- состояние -----

    def _set_running(self, running):
        for name in self.idle_control_names:
            if hasattr(self.dlg, name):
                getattr(self.dlg, name).setEnabled(not running)
        for name in self.running_control_names:
            if hasattr(self.dlg, name):
                getattr(self.dlg, name).setEnabled(running)

    def _log(self, text):
        self.dlg.logEdit.appendPlainText(text)

    def exec(self):
        if self.dlg is not None:
            self.dlg.exec()

    # ----- ход работы -----

    def _reset_progress(self, total_steps):
        self.dlg.logEdit.clear()
        self.dlg.progressBar.setRange(0, total_steps)
        self.dlg.progressBar.setValue(0)

    def _progress_value(self, step):
        """Значение прогресса для шага воркера (смещение — у очереди)."""
        return step

    def _status_text(self, message):
        """Текст статуса для сообщения воркера."""
        return message

    def _on_progress(self, step, total, message):
        self.dlg.progressBar.setValue(self._progress_value(step))
        self.dlg.lblStatus.setText(self._status_text(message))

    def _on_done(self, *args):
        """Обработчик сигнала ``done`` воркера (реализуется наследником)."""
        raise NotImplementedError

    def _start_worker(self, worker):
        """Запустить воркер, подключив общие сигналы."""
        self.worker = worker
        worker.progress.connect(self._on_progress)
        worker.done.connect(self._on_done)
        worker.start()

    def _set_finished(self, cancelled, cancel_text, done_text, done_log=None):
        """Завершить работу: вернуть интерфейс в покой и показать итог."""
        self._set_running(False)
        if cancelled:
            self.dlg.lblStatus.setText(cancel_text)
            self._log(cancel_text)
            return
        self.dlg.progressBar.setValue(self.dlg.progressBar.maximum())
        self.dlg.lblStatus.setText(done_text)
        self._log(done_log or done_text)

    # ----- действия пользователя -----

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(
            self.dlg, self.browse_caption, self.dlg.folderEdit.text()
        )
        if folder:
            self.dlg.folderEdit.setText(folder)

    def _make_folder(self, folder):
        """Создать папку назначения, показав ошибку пользователю при сбое."""
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
            return True
        except OSError as exc:
            QMessageBox.critical(
                self.dlg, self.title, f"Не удалось создать папку:\n{exc}"
            )
            return False

    def _cancel(self):
        if self.worker is not None:
            self.dlg.btnCancel.setEnabled(False)
            self.dlg.lblStatus.setText("Отмена...")
            self.worker.cancel()

    # ----- политика закрытия -----

    def on_close_cancel(self):
        if self.worker is not None:
            self.worker.cancel()
            self.worker.wait(10000)

    def on_close_blocked(self):
        self.dlg.lblStatus.setText("Идёт работа — дождитесь её окончания.")
