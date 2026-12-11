from PySide6.QtWidgets import QDialog
from sqlalchemy import text

from common import load_settings, load_ui, make_engine

# Системные БД, которые не нужно показывать в списке
_SYSTEM_DBS = frozenset({
    "master", "model", "tempdb", "msdb",
    "ReportServer", "ReportServerTempDB",
    "distribution",
})


class DatabasePage:
    """Окно выбора базы данных (ui/database_dialog.ui)."""

    def __init__(self, params, parent=None):
        engine = make_engine(params["server"], "master", params["login"], params["password"])
        try:
            with engine.connect() as conn:
                names = [
                    r[0]
                    for r in conn.execute(
                        text("SELECT name FROM sys.databases WHERE state = 0 ORDER BY name")
                    )
                    if r[0] not in _SYSTEM_DBS
                ]
        finally:
            engine.dispose()
        self.dlg = load_ui("database_dialog.ui", parent)
        self.dlg.databaseCombo.addItems(names)
        saved_db = load_settings().get("database")
        if saved_db:
            idx = self.dlg.databaseCombo.findText(saved_db)
            if idx >= 0:
                self.dlg.databaseCombo.setCurrentIndex(idx)
        self.dlg.btnOk.clicked.connect(self.dlg.accept)
        self.dlg.btnCancel.clicked.connect(self.dlg.reject)

    def exec(self):
        """Возвращает имя выбранной базы данных или None."""
        if self.dlg.exec() == QDialog.Accepted and self.dlg.databaseCombo.currentText():
            return self.dlg.databaseCombo.currentText()
        return None