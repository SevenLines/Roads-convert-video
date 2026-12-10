import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from common import load_style, logo_icon, save_settings
from pages.connection_page import ConnectionPage
from pages.database_page import DatabasePage
from pages.roads_page import RoadsPage


def main():
    app = QApplication(sys.argv)
    app.setWindowIcon(logo_icon())
    app.setStyleSheet(load_style())
    params = ConnectionPage().exec()
    if params is None:
        return 0
    try:
        database = DatabasePage(params).exec()
    except Exception as exc:
        QMessageBox.critical(None, "Ошибка", str(exc))
        return 1
    if database is None:
        return 0
    save_settings(database=database)
    page = RoadsPage(params, database)
    page.show()
    code = app.exec()
    page.engine.dispose()
    return code


if __name__ == "__main__":
    sys.exit(main())