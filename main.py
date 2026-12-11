import sys

from PySide6.QtWidgets import QApplication

from common import load_style, logo_icon
from pages.connection_page import ConnectionPage
from pages.roads_page import RoadsPage


def main():
    app = QApplication(sys.argv)
    app.setWindowIcon(logo_icon())
    app.setStyleSheet(load_style())
    params = ConnectionPage().exec()
    if params is None:
        return 0
    page = RoadsPage(params, params["database"])
    page.show()
    code = app.exec()
    page.engine.dispose()
    return code


if __name__ == "__main__":
    sys.exit(main())