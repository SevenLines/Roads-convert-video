"""Таблица дорог: только вид и выбор (promoted-виджет ui/main_window.ui)."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QTableWidget, QTableWidgetItem


class RoadsTable(QTableWidget):
    """Таблица «Выбор | ID | Название» с галочками, фильтром и счётчиком.

    Колонки объявлены в `.ui`, а ширины задаются здесь: Qt Designer их
    не хранит, и раньше они пересчитывались в коде страницы.
    """

    MARK_COLUMN = 0
    ID_COLUMN = 1
    NAME_COLUMN = 2
    MARK_WIDTH = 60
    ID_WIDTH = 70
    NAME_MIN_WIDTH = 140
    ROW_HEIGHT = 34

    # отмечено галочками, всего строк, видно после фильтра
    counts_changed = Signal(int, int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(self.ROW_HEIGHT)
        self.itemChanged.connect(self.update_count)

    # ----- данные -----

    def fill(self, rows, checked_ids=()):
        """Показать дороги [(ID, название)], сохранив отметки checked_ids."""
        marked = set(checked_ids)
        self.blockSignals(True)
        self.setRowCount(len(rows))
        for row, (road_id, name) in enumerate(rows):
            mark = QTableWidgetItem()
            mark.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            mark.setCheckState(Qt.Checked if road_id in marked else Qt.Unchecked)
            self.setItem(row, self.MARK_COLUMN, mark)
            id_item = QTableWidgetItem(str(road_id))
            id_item.setData(Qt.UserRole, road_id)
            self.setItem(row, self.ID_COLUMN, id_item)
            name_item = QTableWidgetItem("" if name is None else str(name))
            self.setItem(row, self.NAME_COLUMN, name_item)
        self.blockSignals(False)
        self.apply_column_widths()
        self.update_count()

    def road_id_at(self, row):
        """ID дороги в строке (или None)."""
        item = self.item(row, self.ID_COLUMN)
        return item.data(Qt.UserRole) if item is not None else None

    def road_name_at(self, row):
        """Название дороги в строке."""
        item = self.item(row, self.NAME_COLUMN)
        return item.text() if item is not None else ""

    def current_row(self):
        """Номер выделенной строки (или None)."""
        rows = self.selectionModel().selectedRows()
        return rows[0].row() if rows else None

    # ----- выбор -----

    def checked(self, row):
        """Стоит ли галочка в строке."""
        item = self.item(row, self.MARK_COLUMN)
        return item is not None and item.checkState() == Qt.Checked

    def selected_road_ids(self):
        """ID отмеченных галочками дорог в порядке строк."""
        return [
            self.road_id_at(row)
            for row in range(self.rowCount())
            if self.checked(row)
        ]

    def checked_ids(self):
        """Множество ID отмеченных дорог."""
        return set(self.selected_road_ids())

    def set_all(self, state):
        """Отметить или снять галочки у видимых строк."""
        self.blockSignals(True)
        for row in range(self.rowCount()):
            if not self.isRowHidden(row):
                item = self.item(row, self.MARK_COLUMN)
                if item is not None:
                    item.setCheckState(state)
        self.blockSignals(False)
        self.update_count()

    # ----- фильтр и счётчик -----

    def apply_filter(self, text):
        """Спрятать строки, в названии которых нет подстроки text."""
        needle = text.strip().casefold()
        for row in range(self.rowCount()):
            name = self.road_name_at(row).casefold()
            self.setRowHidden(row, bool(needle) and needle not in name)

    def counts(self):
        """(отмечено, всего, видно после фильтра)."""
        total = self.rowCount()
        checked = len(self.selected_road_ids())
        visible = sum(not self.isRowHidden(row) for row in range(total))
        return checked, total, visible

    def update_count(self, *_):
        """Сообщить наружу новые числа для подписи-счётчика."""
        self.counts_changed.emit(*self.counts())

    def apply_column_widths(self):
        """Подогнать колонку «Название» под оставшуюся ширину."""
        rest = self.viewport().width() - self.MARK_WIDTH - self.ID_WIDTH - 2
        self.setColumnWidth(self.MARK_COLUMN, self.MARK_WIDTH)
        self.setColumnWidth(self.ID_COLUMN, self.ID_WIDTH)
        self.setColumnWidth(self.NAME_COLUMN, max(self.NAME_MIN_WIDTH, rest))
