from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QMessageBox, QTableWidgetItem
from sqlalchemy import select

from common import RES_DIR, load_ui, make_engine
from models.high import High
from models.road import Road
from models.survey_item import SurveyItem
from models.survey_section import SurveySection
from models.way import Way
from pages.connection_page import ConnectionPage
from pages.convert_page import ConvertPage
from pages.report_page import ReportPage
from pages.svpd_import_page import SvpdImportPage
from pages.svpd_page import SvpdPage
from pages.track_page import TrackMap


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
        self.win.btnSvpd.clicked.connect(self._export_svpd)
        self.win.btnSvpdImport.clicked.connect(self._import_svpd)
        self.win.btnReport.clicked.connect(self._create_reports)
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
        """Подгоняет ширину колонки «Название» под ширину столбца с таблицей.

        Пропорции трёх столбцов (таблица | карта | кадр видео) задаёт
        QHBoxLayout в main_window.ui (stretch 2 / 2 / 3), поэтому здесь
        остаётся только пересчёт колонок таблицы.
        """
        self._apply_column_widths()

    def _on_selection(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        row = rows[0].row()
        road_id = self.table.item(row, 1).data(Qt.UserRole)
        name = self.table.item(row, 2).text()
        entries = self._surveys.get(road_id) or []
        self.track_map.set_surveys(entries, name, road_id)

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
                # Загружаем все дороги
                stmt_roads = select(Road.ID_Road, Road.Name).order_by(Road.Name)
                rows = conn.execute(stmt_roads).all()

                # Загружаем съёмки для всех дорог
                surveys = {}
                ids = [r[0] for r in rows]
                if ids:
                    stmt_surveys = (
                        select(
                            Road.ID_Road,
                            SurveyItem.Description,
                            SurveyItem.Folder,
                            SurveyItem.ID_Survey_Item,
                        )
                        .select_from(SurveyItem)
                        .join(SurveySection, SurveySection.ID_Survey_Item == SurveyItem.ID_Survey_Item)
                        .join(High, High.ID_High == SurveySection.ID_High)
                        .join(Way, Way.ID_Way == High.ID_Way)
                        .join(Road, Road.ID_Road == Way.ID_Road)
                        .where(Road.ID_Road.in_(ids))
                    )
                    for road_id, desc, folder, sid in conn.execute(stmt_surveys):
                        if folder:
                            surveys.setdefault(road_id, []).append(
                                (desc or "—", folder, sid)
                            )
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
        database = params["database"]
        self.engine.dispose()
        self.engine = make_engine(
            params["server"], database, params["login"], params["password"]
        )
        # Карта держит свою ссылку на engine — без этого она продолжала
        # читать траектории из прежней базы по id из новой
        self.track_map.set_engine(self.engine)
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

    def _create_reports(self):
        road_ids = [
            self.table.item(i, 1).data(Qt.UserRole)
            for i in range(self.table.rowCount())
            if self.table.item(i, 0).checkState() == Qt.Checked
        ]
        if not road_ids:
            QMessageBox.information(
                self.win, "Отчёты",
                "Отметьте галочками дороги, по которым нужно создать отчёты.",
            )
            return
        ReportPage(self.win, self.engine, road_ids).exec()

    def _import_svpd(self):
        page = SvpdImportPage(self.win, self.engine)
        page.exec()
        if page.imported:
            self.refresh()

    def _export_svpd(self):
        road_ids = [
            self.table.item(i, 1).data(Qt.UserRole)
            for i in range(self.table.rowCount())
            if self.table.item(i, 0).checkState() == Qt.Checked
        ]
        if not road_ids:
            QMessageBox.information(
                self.win, "Выгрузка в СВПД",
                "Отметьте галочками дороги, которые нужно выгрузить в файлы СВПД.",
            )
            return
        SvpdPage(self.win, self.engine, road_ids).exec()
