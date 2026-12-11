import json
import math
import os
from pathlib import Path

import folium
from folium.plugins import PolyLineTextPath
from PySide6.QtCore import QObject, Qt, QUrl
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QFileDialog, QMessageBox, QPushButton, QSizePolicy
from sqlalchemy import text

from trajectory import decode_track, export_trajectory

R = 6378137.0

_PLACEHOLDER = (
    "<html><body style='font-family:Segoe UI;background:#F4F7FB;color:#7A8794;"
    "display:flex;align-items:center;justify-content:center;height:100%'>{text}</body></html>"
)


class TrackMap(QObject):
    """Карта траектории справа от таблицы дорог (folium + QWebEngineView)."""

    def __init__(self, win, engine):
        super().__init__(win)
        self.win = win
        self.engine = engine
        self.view = QWebEngineView(win.mapContainer)
        win.mapContainer.layout().addWidget(self.view)
        self.map_name = None
        self.bounds = None
        self.current = None
        self._entries = []
        self._road_name = ""
        self.view.setHtml(_PLACEHOLDER.format(text="Выберите дорогу в таблице"))
        win.btnMapFit.clicked.connect(self.fit)
        win.btnMapExport.clicked.connect(self._export)
        win.trackCombo.currentIndexChanged.connect(self._on_combo)
        self.view.loadFinished.connect(lambda ok: ok and self.fit())

    def set_surveys(self, entries, road_name):
        self._entries = entries
        self._road_name = road_name
        self.show_folders(entries)
        combo = self.win.trackCombo
        combo.blockSignals(True)
        combo.clear()
        combo.addItems([desc for desc, _, _ in entries])
        combo.setCurrentIndex(0)
        combo.blockSignals(False)
        if entries:
            desc, folder, sid = entries[0]
            self.show_track(sid, road_name, desc)
        else:
            self.map_name = None
            self.view.setHtml(_PLACEHOLDER.format(text="Нет данных траектории"))

    def _on_combo(self, index):
        if 0 <= index < len(self._entries):
            desc, folder, sid = self._entries[index]
            self.show_track(sid, self._road_name, desc)

    def show_track(self, survey_id, road_name, desc):
        self.current = (survey_id, road_name, desc)
        with self.engine.connect() as conn:
            blob = conn.execute(
                text("SELECT Local_Camera_Data FROM Survey_Item WHERE ID_Survey_Item = :i"),
                {"i": survey_id},
            ).scalar()
        rows = decode_track(blob) if blob else []
        rows = [
            p for p in rows
            if math.isfinite(p[1]) and math.isfinite(p[2])
            and -90 <= p[1] <= 90 and -180 <= p[2] <= 180
            and (p[1] != 0 or p[2] != 0)
        ]
        if len(rows) < 2:
            self.map_name = None
            self.view.setHtml(_PLACEHOLDER.format(text="Нет данных траектории"))
            return
        if len(rows) > 6000:
            stride = math.ceil(len(rows) / 6000)
            last = rows[-1]
            rows = rows[::stride]
            if rows[-1] != last:
                rows.append(last)
        lats = [r[1] for r in rows]
        lons = [r[2] for r in rows]
        pad_lat = max((max(lats) - min(lats)) * 0.3, 0.001)
        pad_lon = max((max(lons) - min(lons)) * 0.3, 0.001)
        self.bounds = [
            [min(lats) - pad_lat, min(lons) - pad_lon],
            [max(lats) + pad_lat, max(lons) + pad_lon],
        ]
        m = folium.Map(
            location=[(min(lats) + max(lats)) / 2, (min(lons) + max(lons)) / 2],
            tiles="OpenStreetMap",
            control_scale=True,
            zoom_control=False,
            zoom_start=15,
            zoomAnimation=False,
            markerZoomAnimation=False,
        )
        line = folium.PolyLine(
            locations=[(lat, lon) for _, lat, lon in rows],
            color="#F0545C",
            weight=9,
            opacity=0.5,
        ).add_to(m)
        PolyLineTextPath(
            line,
            "➤  ",
            repeat=True,
            offset=8,
            attributes={"fill": "#E14B53", "font-size": "16px", "font-weight": "bold"},
        ).add_to(m)
        folium.CircleMarker(
            location=(rows[0][1], rows[0][2]),
            radius=7,
            color="#FFFFFF",
            weight=2,
            fill=True,
            fill_color="#256D4F",
            fill_opacity=1,
            tooltip="Начало",
        ).add_to(m)
        folium.CircleMarker(
            location=(rows[-1][1], rows[-1][2]),
            radius=7,
            color="#FFFFFF",
            weight=2,
            fill=True,
            fill_color="#E14B53",
            fill_opacity=1,
            tooltip="Конец",
        ).add_to(m)
        m.fit_bounds(self.bounds)
        self.map_name = m.get_name()
        self.view.setHtml(m.get_root().render(), QUrl("https://www.openstreetmap.org/"))

    def show_folders(self, entries):
        layout = self.win.foldersLayout
        while layout.count():
            widget = layout.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        for desc, folder, sid in entries:
            btn = QPushButton(desc)
            btn.setObjectName("btnFolder")
            btn.setToolTip(f"Открыть папку: {folder}")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            btn.clicked.connect(lambda checked=False, path=folder: self._open_folder(path))
            layout.addWidget(btn)

    def _open_folder(self, path):
        try:
            os.startfile(path)
        except OSError as exc:
            QMessageBox.warning(self.win, "Папка не найдена", f"{path}\n{exc}")

    def fit(self):
        if self.map_name:
            self.view.page().runJavaScript(
                f"{self.map_name}.fitBounds({json.dumps(self.bounds)}, {{animate: false}});"
            )

    def _export(self):
        if not self.current:
            QMessageBox.information(
                self.win, "Траектория", "Сначала выберите дорогу в таблице."
            )
            return
        survey_id, road_name, desc = self.current
        default = f"{road_name}_траектория.txt"
        path, _ = QFileDialog.getSaveFileName(
            self.win, "Сохранить траекторию", str(Path.home() / default), "Текстовый файл (*.txt)"
        )
        if not path:
            return
        try:
            points = export_trajectory(self.engine, survey_id, road_name, desc, path)
        except Exception as exc:
            QMessageBox.critical(self.win, "Выгрузка траектории", str(exc))
            return
        QMessageBox.information(
            self.win, "Траектория", f"Сохранено: {path}\nТочек траектории (БД): {points}"
        )