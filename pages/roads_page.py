from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QMessageBox

from common import Db, Ui
from pages.connection_page import ConnectionPage
from pages.convert_page import ConvertPage
from pages.excel_report_page import ExcelReportPage
from pages.report_page import ReportPage
from pages.svpd_import_page import SvpdImportPage
from pages.svpd_page import SvpdPage
from pages.track_page import TrackMap
from repositories.roads_repository import RoadsRepository


class RoadsPage(QObject):
    """Главное окно со списком дорог (ui/main_window.ui)."""

    def __init__(self, params, database):
        super().__init__()
        self.engine = Db.make_engine(
            params["server"], database, params["login"], params["password"]
        )
        self.win = Ui.load("main_window.ui")
        self.win.setWindowTitle(f"Дороги — {database} [{params['server']}]")
        self.table = self.win.roadsTable
        self.repository = RoadsRepository(self.engine)
        self.track_map = TrackMap(self.win, self.engine)
        QTimer.singleShot(0, self._apply_layout_sizes)
        self.win.installEventFilter(self)
        self._surveys = {}
        self.table.itemSelectionChanged.connect(self._on_selection)
        self.table.counts_changed.connect(self._show_count)
        self.win.filterEdit.textChanged.connect(lambda *_: self._apply_filter())
        self.win.chkSelectFiltered.toggled.connect(
            lambda checked: self.table.set_all(
                Qt.Checked if checked else Qt.Unchecked
            )
        )
        self.win.btnRefresh.clicked.connect(self.refresh)
        self.win.btnSelectAll.clicked.connect(lambda: self.table.set_all(Qt.Checked))
        self.win.btnClearAll.clicked.connect(lambda: self.table.set_all(Qt.Unchecked))
        self.win.btnConvert.clicked.connect(self._convert)
        self.win.btnSvpd.clicked.connect(self._export_svpd)
        self.win.btnSvpdImport.clicked.connect(self._import_svpd)
        self.win.btnReport.clicked.connect(self._create_reports)
        self.win.btnExcelReport.clicked.connect(self._excel_reports)
        self.win.btnReconnect.clicked.connect(self._reconnect)
        self.refresh()

    def show(self):
        self.win.show()

    def _show_count(self, checked, total, visible):
        if visible == total:
            self.win.lblCount.setText(f"Выбрано: {checked} из {total}")
        else:
            self.win.lblCount.setText(
                f"Показано: {visible} из {total}, выбрано: {checked}"
            )

    def _apply_filter(self):
        self.table.apply_filter(self.win.filterEdit.text())
        if self.win.chkSelectFiltered.isChecked():
            self.table.set_all(Qt.Checked)
        else:
            self.table.update_count()
        self.table.apply_column_widths()

    def _apply_layout_sizes(self):
        """Подгоняет ширину колонки «Название» под ширину столбца с таблицей.

        Пропорции трёх столбцов (таблица | карта | кадр видео) задаёт
        QHBoxLayout в main_window.ui (stretch 2 / 2 / 3), поэтому здесь
        остаётся только пересчёт колонок таблицы.
        """
        self.table.apply_column_widths()

    def _on_selection(self):
        row = self.table.current_row()
        if row is None:
            return
        road_id = self.table.road_id_at(row)
        entries = self._surveys.get(road_id) or []
        self.track_map.set_surveys(entries, self.table.road_name_at(row), road_id)

    def eventFilter(self, obj, event):
        if obj is self.win and event.type() == QEvent.Resize:
            QTimer.singleShot(0, self._apply_layout_sizes)
        return False

    def refresh(self):
        """Перечитать дороги и съёмки из БД и заполнить таблицу."""
        checked_ids = self.table.checked_ids()
        try:
            roads = self.repository.list_roads()
            surveys = self.repository.surveys_by_road(
                [road_id for road_id, _name in roads]
            )
        except Exception as exc:
            QMessageBox.critical(self.win, "Ошибка запроса", str(exc))
            return
        self._surveys = surveys
        self.table.fill(roads, checked_ids)
        self._apply_filter()

    def _reconnect(self):
        params = ConnectionPage(self.win).exec()
        if params is None:
            return
        database = params["database"]
        self.engine.dispose()
        self.engine = Db.make_engine(
            params["server"], database, params["login"], params["password"]
        )
        self.repository = RoadsRepository(self.engine)
        # Карта держит свою ссылку на engine — без этого она продолжала
        # читать траектории из прежней базы по id из новой
        self.track_map.set_engine(self.engine)
        self.win.setWindowTitle(f"Дороги — {database} [{params['server']}]")
        self.refresh()

    def _checked_roads(self, title, message):
        """ID отмеченных дорог; если ничего не отмечено — подсказка и None."""
        road_ids = self.table.selected_road_ids()
        if not road_ids:
            QMessageBox.information(self.win, title, message)
            return None
        return road_ids

    def _convert(self):
        road_ids = self._checked_roads(
            "Конвертация",
            "Отметьте галочками дороги, которые нужно сконвертировать.",
        )
        if road_ids is None:
            return
        ConvertPage(self.win, self.engine, road_ids).exec()

    def _create_reports(self):
        road_ids = self._checked_roads(
            "Отчёты",
            "Отметьте галочками дороги, по которым нужно создать отчёты.",
        )
        if road_ids is None:
            return
        ReportPage(self.win, self.engine, road_ids).exec()

    def _excel_reports(self):
        road_ids = self._checked_roads(
            "Отчёты в Excel",
            "Отметьте галочками дороги, по которым нужно создать Excel-отчёты.",
        )
        if road_ids is None:
            return
        ExcelReportPage(self.win, self.engine, road_ids).exec()

    def _import_svpd(self):
        page = SvpdImportPage(self.win, self.engine)
        page.exec()
        if page.imported:
            self.refresh()

    def _export_svpd(self):
        road_ids = self._checked_roads(
            "Выгрузка в СВПД",
            "Отметьте галочками дороги, которые нужно выгрузить в файлы СВПД.",
        )
        if road_ids is None:
            return
        SvpdPage(self.win, self.engine, road_ids).exec()
