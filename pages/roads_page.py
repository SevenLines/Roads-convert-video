from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QTableWidgetItem
from sqlalchemy import text

from common import load_ui, make_engine
from pages.convert_page import ConvertPage


class RoadsPage:
    """Главное окно со списком дорог (ui/main_window.ui)."""

    def __init__(self, params, database):
        self.engine = make_engine(
            params["server"], database, params["login"], params["password"]
        )
        self.win = load_ui("main_window.ui")
        self.win.setWindowTitle(f"Дороги — {database} [{params['server']}]")
        self.table = self.win.roadsTable
        self.table.setColumnWidth(0, 60)
        self.table.setColumnWidth(1, 100)
        self.table.itemChanged.connect(lambda *_: self._update_count())
        self.win.filterEdit.textChanged.connect(lambda *_: self._apply_filter())
        self.win.chkSelectFiltered.toggled.connect(
            lambda checked: self._set_all(Qt.Checked if checked else Qt.Unchecked)
        )
        self.win.btnRefresh.clicked.connect(self.refresh)
        self.win.btnSelectAll.clicked.connect(lambda: self._set_all(Qt.Checked))
        self.win.btnClearAll.clicked.connect(lambda: self._set_all(Qt.Unchecked))
        self.win.btnConvert.clicked.connect(self._convert)
        self.refresh()

    def show(self):
        self.win.show()

    def _update_count(self):
        checked = sum(
            self.table.item(i, 0).checkState() == Qt.Checked
            for i in range(self.table.rowCount())
        )
        total = self.table.rowCount()
        visible = sum(not self.table.isRowHidden(i) for i in range(total))
        if visible == total:
            self.win.lblCount.setText(f"Выбрано: {checked} из {total}")
        else:
            self.win.lblCount.setText(f"Показано: {visible} из {total}, выбрано: {checked}")

    def _apply_filter(self):
        needle = self.win.filterEdit.text().strip().casefold()
        for i in range(self.table.rowCount()):
            name = self.table.item(i, 2).text().casefold()
            self.table.setRowHidden(i, bool(needle) and needle not in name)
        if self.win.chkSelectFiltered.isChecked():
            self._set_all(Qt.Checked)
        else:
            self._update_count()

    def _fill(self, rows, checked_ids):
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        for i, (road_id, name) in enumerate(rows):
            mark = QTableWidgetItem()
            mark.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            mark.setCheckState(Qt.Checked if road_id in checked_ids else Qt.Unchecked)
            self.table.setItem(i, 0, mark)
            id_item = QTableWidgetItem(str(road_id))
            id_item.setData(Qt.UserRole, road_id)
            self.table.setItem(i, 1, id_item)
            self.table.setItem(i, 2, QTableWidgetItem("" if name is None else str(name)))
        self.table.blockSignals(False)
        self._apply_filter()

    def refresh(self):
        checked_ids = {
            self.table.item(i, 1).data(Qt.UserRole)
            for i in range(self.table.rowCount())
            if self.table.item(i, 0).checkState() == Qt.Checked
        }
        try:
            with self.engine.connect() as conn:
                rows = conn.execute(text("SELECT ID_ROAD, Name FROM Road ORDER BY Name")).all()
        except Exception as exc:
            QMessageBox.critical(self.win, "Ошибка запроса", str(exc))
            return
        self._fill(rows, checked_ids)

    def _set_all(self, state):
        self.table.blockSignals(True)
        for i in range(self.table.rowCount()):
            if not self.table.isRowHidden(i):
                self.table.item(i, 0).setCheckState(state)
        self.table.blockSignals(False)
        self._update_count()

    def _convert(self):
        road_ids = [
            self.table.item(i, 1).data(Qt.UserRole)
            for i in range(self.table.rowCount())
            if self.table.item(i, 0).checkState() == Qt.Checked
        ]
        if not road_ids:
            QMessageBox.information(
                self.win, "Конвертация",
                "Отметьте галочками дороги, которые нужно сконвертировать.",
            )
            return
        ConvertPage(self.win, self.engine, road_ids).exec()