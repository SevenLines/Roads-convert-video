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


class ConnectionPage:
    """Окно подключения к серверу (ui/connection_dialog.ui)."""

    def __init__(self, parent=None):
        self.dlg = load_ui("connection_dialog.ui", parent)
        self.dlg.logoBadge.setPixmap(logo_icon().pixmap(44, 44))
        self.params = None
        settings = load_settings()
        self.dlg.serverCombo.setCurrentText(settings.get("server") or DEFAULT_SERVER)
        self.dlg.loginEdit.setText(settings.get("login") or "")
        self.dlg.passwordEdit.setText(settings.get("password") or "")
        if settings.get("auth") == "sql":
            self.dlg.rbSql.setChecked(True)
        self.dlg.rbWindows.toggled.connect(self._sync_auth)
        self._sync_auth()
        self.dlg.btnConnect.clicked.connect(self._try_connect)
        self.dlg.btnCancel.clicked.connect(self.dlg.reject)

    def _sync_auth(self):
        sql_auth = self.dlg.rbSql.isChecked()
        self.dlg.loginEdit.setEnabled(sql_auth)
        self.dlg.passwordEdit.setEnabled(sql_auth)

    def _try_connect(self):
        dlg = self.dlg
        server = dlg.serverCombo.currentText().strip()
        if not server:
            QMessageBox.warning(dlg, "Подключение", "Укажите имя сервера.")
            return
        login = dlg.loginEdit.text().strip() if dlg.rbSql.isChecked() else None
        password = dlg.passwordEdit.text() if dlg.rbSql.isChecked() else None
        if dlg.rbSql.isChecked() and not login:
            QMessageBox.warning(dlg, "Подключение", "Введите логин.")
            return
        try:
            engine = make_engine(server, "master", login, password)
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            engine.dispose()
        except Exception as exc:
            QMessageBox.critical(dlg, "Ошибка подключения", str(exc))
            return
        self.params = {"server": server, "login": login, "password": password}
        updates = {"server": server, "auth": "sql" if login else "windows"}
        if login:
            updates.update(login=login, password=password)
        save_settings(**updates)
        dlg.accept()

    def exec(self):
        """Возвращает параметры подключения (server/login/password) или None."""
        if self.dlg.exec() == QDialog.Accepted:
            return self.params
        return None