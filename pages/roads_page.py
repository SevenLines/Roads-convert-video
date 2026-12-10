from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QMessageBox, QTableWidgetItem
from sqlalchemy import bindparam, text

from common import RES_DIR, load_ui, make_engine, save_settings
from pages.connection_page import ConnectionPage
from pages.convert_page import ConvertPage
from pages.database_page import DatabasePage
from pages.track_page import TrackMap

SURVEYS_QUERY = text("""
SELECT r.ID_ROAD, si.Description, si.Folder, si.ID_Survey_Item
FROM Survey_Item si
LEFT JOIN SurveySection ss ON si.ID_Survey_Item = ss.ID_Survey_Item
LEFT JOIN High h ON h.ID_High = ss.ID_High
LEFT JOIN Way w ON w.ID_Way = h.ID_Way
LEFT JOIN Road r ON r.ID_Road = w.ID_Road
WHERE r.ID_ROAD IN :ids
""").bindparams(bindparam("ids", expanding=True))


class RoadsPage(QObject):
    """Главное окно со списком дорог (ui/main_window.ui)."""

    def __init__(self, params, database):
        super().__init__()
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
        self.track_map = TrackMap(self.win, self.engine)
        self.win.splitter.handle(1).setEnabled(False)
        QTimer.singleShot(0, self._apply_layout_sizes)
        vlayout = self.win.centralwidget.layout()
        vlayout.setStretch(0, 0)
        vlayout.setStretch(1, 0)
        vlayout.setStretch(2, 1)
        self.win.installEventFilter(self)
        self._surveys = {}
        self.table.itemSelectionChanged.connect(self._on_selection)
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
        self._apply_column_widths()

    def _fill(self, rows, checked_ids, surveys):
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
        self._apply_column_widths()
        self._apply_filter()

    def _apply_column_widths(self):
        rest = self.table.viewport().width() - 60 - 70 - 2
        self.table.setColumnWidth(0, 60)
        self.table.setColumnWidth(1, 70)
        self.table.setColumnWidth(2, max(140, rest))

    def _apply_layout_sizes(self):
        w = self.win.splitter.width()
        if w > 0:
            self.win.mapPanel.setFixedWidth(max(240, w // 2))
        self._apply_column_widths()

    def _on_selection(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        row = rows[0].row()
        road_id = self.table.item(row, 1).data(Qt.UserRole)
        name = self.table.item(row, 2).text()
        entries = self._surveys.get(road_id) or []
        self.track_map.set_surveys(entries, name)

    def eventFilter(self, obj, event):
        if obj is self.win and event.type() == QEvent.Resize:
            QTimer.singleShot(0, self._apply_layout_sizes)
        return False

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
                    for road_id, desc, folder, sid in conn.execute(SURVEYS_QUERY, {"ids": ids}):
                        if folder:
                            surveys.setdefault(road_id, []).append((desc or "—", folder, sid))
        except Exception as exc:
            QMessageBox.critical(self.win, "Ошибка запроса", str(exc))
            return
        surveys = {k: list(dict.fromkeys(v)) for k, v in surveys.items()}
        self._surveys = surveys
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