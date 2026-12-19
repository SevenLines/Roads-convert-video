"""Навигация по папкам съёмок и экспорт траекторий."""

import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QListWidgetItem, QMessageBox

from trajectory import Trajectory


class TrackFolderController:
    """Управляет списком папок заездов, открытием папок и экспортом."""

    def __init__(self, win, get_current, get_engine):
        self.win = win
        self.get_current = get_current
        self.get_engine = get_engine

    def show(self, entries):
        """Заполняет существующий UI-список, не создавая виджеты динамически."""
        folders = self.win.foldersList
        folders.clear()
        for description, folder, _survey_id in entries:
            item = QListWidgetItem(description)
            item.setData(Qt.UserRole, folder)
            item.setToolTip(f"Открыть папку: {folder}")
            folders.addItem(item)
        self.win.btnOpenFolder.setEnabled(bool(entries))

    def open_selected(self):
        """Открывает папку текущего элемента списка."""
        folders = self.win.foldersList
        item = folders.currentItem()
        if item is None and folders.count() == 1:
            item = folders.item(0)
        if item is not None:
            self.open_item(item)

    def open_item(self, item):
        folder = item.data(Qt.UserRole) if item is not None else None
        if folder:
            try:
                os.startfile(folder)
            except OSError as exc:
                QMessageBox.warning(self.win, "Папка не найдена", f"{folder}\n{exc}")

    def export(self):
        """Сохраняет текстовую траекторию выбранного заезда."""
        current = self.get_current()
        if not current:
            QMessageBox.information(self.win, "Траектория", "Сначала выберите дорогу в таблице.")
            return
        survey_id, road_name, description = current
        default = f"{road_name}_траектория.txt"
        path, _ = QFileDialog.getSaveFileName(
            self.win, "Сохранить траекторию", str(Path.home() / default), "Текстовый файл (*.txt)"
        )
        if not path:
            return
        try:
            points = Trajectory.export(self.get_engine(), survey_id, road_name, description, path)
        except Exception as exc:
            QMessageBox.critical(self.win, "Выгрузка траектории", str(exc))
            return
        QMessageBox.information(self.win, "Траектория", f"Сохранено: {path}\nТочек траектории (БД): {points}")
