import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QTableWidgetItem,
    QWidget,
)
from sqlalchemy import bindparam, text

from common import RES_DIR, load_ui, make_engine, save_settings
from pages.connection_page import ConnectionPage
from pages.convert_page import ConvertPage
from pages.database_page import DatabasePage

SURVEYS_QUERY = text("""
SELECT r.ID_ROAD, si.Description, si.Folder
FROM Survey_Item si
LEFT JOIN SurveySection ss ON si.ID_Survey_Item = ss.ID_Survey_Item
LEFT JOIN High h ON h.ID_High = ss.ID_High
LEFT JOIN Way w ON w.ID_Way = h.ID_Way
LEFT JOIN Road r ON r.ID_Road = w.ID_Road
WHERE r.ID_ROAD IN :ids
""").bindparams(bindparam("ids", expanding=True))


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
        self.table.setColumnWidth(1, 70)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        self.table.itemChanged.connect(lambda *_: self._update_count())
        self.win.filterEdit.textChanged.connect(lambda *_: self._apply_filter())
        self.win.chkSelectFiltered.toggled.connect(
            lambda checked: self._set_all(Qt.Checked if checked else Qt.Unchecked)
        )
        self.win.btnRefresh.clicked.connect(self.refresh)
        self.win.btnSelectAll.clicked.connect(lambda: self._set_all(Qt.Checked))
        self.win.btnClearAll.clicked.connect(lambda: self._set_all(Qt.Unchecked))
        self.win.btnConvert.clicked.connect(self._convert)
        self.win.btnReconnect.clicked.connect(self._reconnect)
        for btn_name, icon_name in (
            ("btnRefresh", "refresh"),
            ("btnSelectAll", "select_all"),
            ("btnClearAll", "clear_all"),
            ("btnReconnect", "reconnect"),
        ):
            btn = getattr(self.win, btn_name)
            btn.setIcon(QIcon(str(RES_DIR / "icons" / f"{icon_name}.svg")))
            btn.setIconSize(QSize(18, 18))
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

    def _fill(self, rows, checked_ids, surveys):
        self.table.blockSignals(True)
        for i in range(self.table.rowCount()):
            self.table.setCellWidget(i, 3, None)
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
            entries = surveys.get(road_id, [])
            cell = None
            if entries:
                cell = QWidget()
                layout = QHBoxLayout(cell)
                layout.setContentsMargins(4, 2, 4, 2)
                layout.setSpacing(4)
                for desc, folder in entries:
                    btn = QPushButton(desc)
                    btn.setObjectName("btnFolder")
                    btn.setToolTip(folder)
                    btn.setCursor(Qt.PointingHandCursor)
                    btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
                    btn.clicked.connect(
                        lambda checked=False, path=folder: self._open_folder(path)
                    )
                    layout.addWidget(btn)
                layout.addStretch(1)
            self.table.setCellWidget(i, 3, cell)
        self.table.blockSignals(False)
        surveys_width = 220
        for i in range(self.table.rowCount()):
            cell = self.table.cellWidget(i, 3)
            if cell is not None:
                surveys_width = max(surveys_width, cell.layout().sizeHint().width() + 8)
        self.table.setColumnWidth(3, surveys_width)
        self._apply_filter()

    def _open_folder(self, path):
        try:
            os.startfile(path)
        except OSError as exc:
            QMessageBox.warning(self.win, "Папка не найдена", f"{path}\n{exc}")

    def refresh(self):
        checked_ids = {
            self.table.item(i, 1).data(Qt.UserRole)
            for i in range(self.table.rowCount())
            if self.table.item(i, 0).checkState() == Qt.Checked
        }
        try:
            with self.engine.connect() as conn:
                rows = conn.execute(text("SELECT ID_ROAD, Name FROM Road ORDER BY Name")).all()
                surveys = {}
                ids = [r[0] for r in rows]
                if ids:
                    for road_id, desc, folder in conn.execute(SURVEYS_QUERY, {"ids": ids}):
                        if folder:
                            surveys.setdefault(road_id, []).append((desc or "—", folder))
        except Exception as exc:
            QMessageBox.critical(self.win, "Ошибка запроса", str(exc))
            return
        surveys = {k: list(dict.fromkeys(v)) for k, v in surveys.items()}
        self._fill(rows, checked_ids, surveys)

    def _set_all(self, state):
        self.table.blockSignals(True)
        for i in range(self.table.rowCount()):
            if not self.table.isRowHidden(i):
                self.table.item(i, 0).setCheckState(state)
        self.table.blockSignals(False)
        self._update_count()

    def _reconnect(self):
        params = ConnectionPage(self.win).exec()
        if params is None:
            return
        try:
            database = DatabasePage(params, self.win).exec()
        except Exception as exc:
            QMessageBox.critical(self.win, "Ошибка", str(exc))
            return
        if database is None:
            return
        save_settings(database=database)
        self.engine.dispose()
        self.engine = make_engine(
            params["server"], database, params["login"], params["password"]
        )
        self.win.setWindowTitle(f"Дороги — {database} [{params['server']}]")
        self.refresh()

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