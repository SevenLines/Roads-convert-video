from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtWidgets import QDialog, QMessageBox
from sqlalchemy import text

from common import (
    DEFAULT_SERVER,
    load_settings,
    load_ui,
    logo_icon,
    make_engine,
    save_settings,
)

# Системные БД, которые не нужно показывать в списке
_SYSTEM_DBS = frozenset({
    "master", "model", "tempdb", "msdb",
    "ReportServer", "ReportServerTempDB",
    "distribution",
})


class _DbLoader(QThread):
    """Загружает список БД в фоне."""
    finished = Signal(list)  # сигнал со списком имён БД
    error = Signal(str)

    def __init__(self, server, login, password):
        super().__init__()
        self.server = server
        self.login = login
        self.password = password

    def run(self):
        try:
            engine = make_engine(self.server, "master", self.login, self.password)
            with engine.connect() as conn:
                names = [
                    r[0]
                    for r in conn.execute(
                        text("SELECT name FROM sys.databases WHERE state = 0 ORDER BY name")
                    )
                    if r[0] not in _SYSTEM_DBS
                ]
            engine.dispose()
            if not self.isInterruptionRequested():
                self.finished.emit(names)
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.error.emit(str(exc))


class ConnectionPage:
    """Окно подключения к серверу с выбором БД (ui/connection_dialog.ui)."""

    def __init__(self, parent=None):
        self.dlg = load_ui("connection_dialog.ui", parent)
        self.dlg.logoBadge.setPixmap(logo_icon().pixmap(44, 44))
        self.params = None
        self._loader = None  # текущий фоновый загрузчик

        settings = load_settings()
        self.dlg.serverCombo.setCurrentText(settings.get("server") or DEFAULT_SERVER)
        self.dlg.loginEdit.setText(settings.get("login") or "")
        self.dlg.passwordEdit.setText(settings.get("password") or "")
        if settings.get("auth") == "sql":
            self.dlg.rbSql.setChecked(True)
        self.dlg.rbWindows.toggled.connect(self._sync_auth)
        self._sync_auth()

        # При изменении полей — запускаем загрузку БД в фоне
        self.dlg.serverCombo.currentTextChanged.connect(self._schedule_load)
        self.dlg.rbWindows.toggled.connect(self._schedule_load)
        self.dlg.rbSql.toggled.connect(self._schedule_load)
        self.dlg.loginEdit.textChanged.connect(self._schedule_load)
        self.dlg.passwordEdit.textChanged.connect(self._schedule_load)

        self.dlg.btnConnect.clicked.connect(self._try_connect)
        self.dlg.btnCancel.clicked.connect(self.dlg.reject)

        # Если все данные уже есть — сразу запускаем загрузку
        if self._can_load():
            self._schedule_load()

    def _sync_auth(self):
        sql_auth = self.dlg.rbSql.isChecked()
        self.dlg.loginEdit.setEnabled(sql_auth)
        self.dlg.passwordEdit.setEnabled(sql_auth)

    def _can_load(self):
        """Можно ли пытаться загрузить список БД."""
        dlg = self.dlg
        if not dlg.serverCombo.currentText().strip():
            return False
        if dlg.rbSql.isChecked():
            if not dlg.loginEdit.text().strip() or not dlg.passwordEdit.text():
                return False
        return True

    def _cancel_loader(self):
        """Отменяет текущий фоновый загрузчик."""
        if self._loader is not None:
            self._loader.requestInterruption()
            try:
                self._loader.quit()
                self._loader.wait(1000)
            except RuntimeError:
                pass
            self._loader = None

    def _schedule_load(self):
        """Запускает загрузку БД в фоне, отменяя предыдущую."""
        if not self._can_load():
            # Не хватает данных — очищаем список БД
            self.dlg.databaseCombo.clear()
            self.dlg.databaseCombo.setEnabled(False)
            return

        # Отменяем старый загрузчик
        self._cancel_loader()

        dlg = self.dlg
        server = dlg.serverCombo.currentText().strip()
        login = dlg.loginEdit.text().strip() if dlg.rbSql.isChecked() else None
        password = dlg.passwordEdit.text() if dlg.rbSql.isChecked() else None

        # Показываем что идёт загрузка
        self.dlg.databaseCombo.clear()
        self.dlg.databaseCombo.setEnabled(False)
        self.dlg.databaseCombo.setPlaceholderText("Загрузка...")

        # Запоминаем параметры запроса, чтобы потом сверить
        self._pending = (server, login, password)

        self._loader = _DbLoader(server, login, password)
        self._loader.finished.connect(self._on_databases_loaded)
        self._loader.error.connect(self._on_load_error)
        self._loader.start()

    def _is_still_relevant(self):
        """Проверяет, актуален ли ещё последний запущенный запрос."""
        if self._loader is None:
            return False
        dlg = self.dlg
        server = dlg.serverCombo.currentText().strip()
        login = dlg.loginEdit.text().strip() if dlg.rbSql.isChecked() else None
        password = dlg.passwordEdit.text() if dlg.rbSql.isChecked() else None
        return (server, login, password) == self._pending

    def _on_databases_loaded(self, names):
        """Обрабатывает успешную загрузку списка БД."""
        if not self._is_still_relevant():
            return  # устаревший запрос — игнорируем

        self._loader = None
        dlg = self.dlg
        dlg.databaseCombo.blockSignals(True)
        dlg.databaseCombo.clear()
        dlg.databaseCombo.addItems(names)
        dlg.databaseCombo.setEnabled(True)
        dlg.databaseCombo.setPlaceholderText("")

        # Если есть сохранённая БД и она в списке — выбираем её
        saved_db = load_settings().get("database")
        if saved_db and saved_db in names:
            dlg.databaseCombo.setCurrentText(saved_db)
        dlg.databaseCombo.blockSignals(False)

    def _on_load_error(self, err_msg):
        """Обрабатывает ошибку загрузки — просто сбрасываем список."""
        if not self._is_still_relevant():
            return  # устаревший запрос — игнорируем

        self._loader = None
        dlg = self.dlg
        dlg.databaseCombo.clear()
        dlg.databaseCombo.setEnabled(False)
        dlg.databaseCombo.setPlaceholderText("Ошибка подключения")

    def _try_connect(self):
        dlg = self.dlg
        server = dlg.serverCombo.currentText().strip()
        if not server:
            QMessageBox.warning(dlg, "Подключение", "Укажите имя сервера.")
            return
        database = dlg.databaseCombo.currentText().strip()
        if not database:
            QMessageBox.warning(dlg, "Подключение", "Выберите базу данных.")
            return
        login = dlg.loginEdit.text().strip() if dlg.rbSql.isChecked() else None
        password = dlg.passwordEdit.text() if dlg.rbSql.isChecked() else None
        if dlg.rbSql.isChecked() and not login:
            QMessageBox.warning(dlg, "Подключение", "Введите логин.")
            return

        try:
            engine = make_engine(server, database, login, password)
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            engine.dispose()
        except Exception as exc:
            QMessageBox.critical(dlg, "Ошибка подключения", str(exc))
            return

        self.params = {"server": server, "database": database, "login": login, "password": password}
        updates = {
            "server": server,
            "database": database,
            "auth": "sql" if login else "windows",
        }
        if login:
            updates.update(login=login, password=password)
        save_settings(**updates)
        dlg.accept()

    def exec(self):
        """Возвращает параметры подключения (server/login/password) или None."""
        try:
            if self.dlg.exec() == QDialog.Accepted:
                return self.params
            return None
        finally:
            # Гарантированно отменяем загрузчик при закрытии
            self._cancel_loader()