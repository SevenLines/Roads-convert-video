import json
import math
import os
import struct
from pathlib import Path

import folium
from folium.plugins import PolyLineTextPath
from PySide6.QtCore import QObject, Qt, QUrl
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QFileDialog, QMessageBox, QPushButton, QSizePolicy
from sqlalchemy import select

from models.attribute import Attribute
from models.high import High
from models.survey_item import SurveyItem
from models.survey_section import SurveySection
from models.way import Way
from trajectory import decode_track, export_trajectory

R = 6378137.0

_PLACEHOLDER = (
    "<html><body style='font-family:Segoe UI;background:#F4F7FB;color:#7A8794;"
    "display:flex;align-items:center;justify-content:center;height:100%'>{text}</body></html>"
)

# Формат Image_Points из [dbo].[Attribute]:
#   маркер DB000000 (4 байта) + 5 doubles (40 байт) = 44 байта на запись
#   double[2] = X (метры), double[3] = Y (метры) — смещения от базовой станции
# Последняя запись может быть неполной
ATTR_RECORD_SIZE = 44
ATTR_HEADER_SIZE = 4
ATTR_COLS = 5
ATTR_X_IDX = 2  # double[2] = X
ATTR_Y_IDX = 3  # double[3] = Y

# ID_Type_Attr для траектории
ATTR_TYPE_TRAJECTORY = 303

# Индекс в trackCombo для траектории по всей дороге
ATTR_COMBO_IDX = 0
# Текст пункта для траектории по дороге
ATTR_COMBO_TEXT = "Траектория"


def decode_image_points(blob):
    """Декодирует Image_Points из Attribute -> список (X, Y) в метрах."""
    if not blob or len(blob) < ATTR_HEADER_SIZE + ATTR_COLS * 8:
        return []
    marker = struct.unpack_from("<I", blob, 0)[0]
    if marker != 0x000000DB:
        return []
    n = (len(blob) - ATTR_HEADER_SIZE) // ATTR_RECORD_SIZE
    result = []
    for i in range(n):
        off = ATTR_HEADER_SIZE + i * ATTR_RECORD_SIZE
        if off + ATTR_COLS * 8 > len(blob):
            break
        d = struct.unpack_from(f"<{ATTR_COLS}d", blob, off)
        x, y = d[ATTR_X_IDX], d[ATTR_Y_IDX]
        if math.isfinite(x) and math.isfinite(y):
            result.append((x, y))
    return result


def xy_to_latlon(points_xy, base_lat, base_lon):
    """Переводит список (X, Y) метров в список (lat, lon)."""
    meters_per_deg_lat = 111320.0
    meters_per_deg_lon = 111320.0 * math.cos(math.radians(base_lat))
    return [
        (base_lat + y / meters_per_deg_lat, base_lon + x / meters_per_deg_lon)
        for x, y in points_xy
    ]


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
        self.current = None  # (survey_id, road_name, desc)
        self._entries = []
        self._road_name = ""
        self._road_id = None      # ID текущей дороги (для загрузки траектории по дороге)
        self._attr_points = []     # точки из Attribute (lat, lon)
        self.view.setHtml(_PLACEHOLDER.format(text="Выберите дорогу в таблице"))
        win.btnMapFit.clicked.connect(self.fit)
        win.btnMapExport.clicked.connect(self._export)
        win.trackCombo.currentIndexChanged.connect(self._on_combo)
        self.view.loadFinished.connect(lambda ok: ok and self.fit())

    def set_surveys(self, entries, road_name, road_id=None):
        self._entries = entries
        self._road_name = road_name
        self._road_id = road_id
        self.show_folders(entries)
        combo = self.win.trackCombo
        combo.blockSignals(True)
        combo.clear()
        # Первый элемент — траектория по всей дороге (из Attribute, не из Survey_Item)
        combo.addItem(ATTR_COMBO_TEXT)
        # Остальные элементы — заезды
        combo.addItems([desc for desc, _, _ in entries])
        combo.setCurrentIndex(ATTR_COMBO_IDX + 1 if entries else ATTR_COMBO_IDX)
        combo.blockSignals(False)
        if entries:
            desc, folder, sid = entries[0]
            self.show_track(sid, road_name, desc)
        else:
            self.map_name = None
            self.view.setHtml(_PLACEHOLDER.format(text="Нет данных траектории"))

    def _on_combo(self, index):
        if index == ATTR_COMBO_IDX:
            # Выбрана траектория по дороге
            self.show_road_track()
        elif 0 <= index - 1 < len(self._entries):
            desc, folder, sid = self._entries[index - 1]
            self.show_track(sid, self._road_name, desc)

    def show_track(self, survey_id, road_name, desc):
        self.current = (survey_id, road_name, desc)

        with self.engine.connect() as conn:
            # Основная траектория из Local_Camera_Data + координаты базовой станции
            stmt_si = select(
                SurveyItem.Local_Camera_Data, SurveyItem.Latitude, SurveyItem.Longitude
            ).where(SurveyItem.ID_Survey_Item == survey_id)
            si_row = conn.execute(stmt_si).one_or_none()
            if si_row is not None:
                blob, base_lat, base_lon = si_row
            else:
                blob = base_lat = base_lon = None

            # Данные из Attribute (Image_Points) — только для этого ID_Survey_Item
            self._attr_points = []
            if si_row is not None and base_lat is not None and base_lon is not None:
                stmt_ss = select(SurveySection.ID_High).where(
                    SurveySection.ID_Survey_Item == survey_id
                )
                id_high_row = conn.execute(stmt_ss).one_or_none()
                if id_high_row is not None:
                    stmt_attr = select(Attribute.Image_Points).where(
                        Attribute.ID_High == id_high_row[0],
                        Attribute.ID_Type_Attr == ATTR_TYPE_TRAJECTORY,
                    )
                    attr_row = conn.execute(stmt_attr).one_or_none()
                    if attr_row is not None and attr_row[0]:
                        xy_points = decode_image_points(attr_row[0])
                        if xy_points:
                            self._attr_points = xy_to_latlon(xy_points, base_lat, base_lon)

        # Декодируем основную траекторию
        rows = decode_track(blob) if blob else []
        rows = [
            p for p in rows
            if math.isfinite(p[1]) and math.isfinite(p[2])
            and -90 <= p[1] <= 90 and -180 <= p[2] <= 180
            and (p[1] != 0 or p[2] != 0)
        ]

        # Если нет основной траектории и нет точек из Attribute
        if len(rows) < 2 and not self._attr_points:
            self.map_name = None
            self.view.setHtml(_PLACEHOLDER.format(text="Нет данных траектории"))
            return

        # Прореживаем основную траекторию если слишком много точек
        MAX_TRACK_POINTS = 3000
        if len(rows) > MAX_TRACK_POINTS:
            stride = math.ceil(len(rows) / MAX_TRACK_POINTS)
            last = rows[-1]
            rows = rows[::stride]
            if rows[-1] != last:
                rows.append(last)

        # Прореживаем точки из Attribute если их слишком много
        if len(self._attr_points) > MAX_TRACK_POINTS:
            stride = math.ceil(len(self._attr_points) / MAX_TRACK_POINTS)
            last = self._attr_points[-1]
            self._attr_points = self._attr_points[::stride]
            if self._attr_points[-1] != last:
                self._attr_points.append(last)

        # Определяем границы карты
        all_lats = [r[1] for r in rows] + [p[0] for p in self._attr_points]
        all_lons = [r[2] for r in rows] + [p[1] for p in self._attr_points]

        if all_lats:
            pad_lat = max((max(all_lats) - min(all_lats)) * 0.3, 0.001)
            pad_lon = max((max(all_lons) - min(all_lons)) * 0.3, 0.001)
            self.bounds = [
                [min(all_lats) - pad_lat, min(all_lons) - pad_lon],
                [max(all_lats) + pad_lat, max(all_lons) + pad_lon],
            ]
        else:
            self.bounds = [[50, 50], [52, 52]]

        center_lat = (min(all_lats) + max(all_lats)) / 2 if all_lats else 51
        center_lon = (min(all_lons) + max(all_lons)) / 2 if all_lons else 55

        m = folium.Map(
            location=[center_lat, center_lon],
            tiles="OpenStreetMap",
            control_scale=True,
            zoom_control=False,
            zoom_start=15,
            zoomAnimation=False,
            markerZoomAnimation=False,
            attribution_control=False,
        )

        # --- Основная траектория (красная) ---
        if len(rows) >= 2:
            line = folium.PolyLine(
                locations=[(lat, lon) for _, lat, lon in rows],
                color="#F0545C",
                weight=9,
                opacity=0.5,
            ).add_to(m)
            PolyLineTextPath(
                line,
                "▶   ",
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
                tooltip="Начало (камера)",
            ).add_to(m)
            folium.CircleMarker(
                location=(rows[-1][1], rows[-1][2]),
                radius=7,
                color="#FFFFFF",
                weight=2,
                fill=True,
                fill_color="#E14B53",
                fill_opacity=1,
                tooltip="Конец (камера)",
            ).add_to(m)

        # --- Траектория из Attribute (синяя) ---
        if len(self._attr_points) >= 2:
            line2 = folium.PolyLine(
                locations=self._attr_points,
                color="#3366FF",
                weight=9,
                opacity=0.5,
            ).add_to(m)
            PolyLineTextPath(
                line2,
                "●   ",
                repeat=True,
                offset=8,
                attributes={"fill": "#3366FF", "font-size": "14px", "font-weight": "bold"},
            ).add_to(m)
            folium.CircleMarker(
                location=self._attr_points[0],
                radius=7,
                color="#FFFFFF",
                weight=2,
                fill=True,
                fill_color="#3366FF",
                fill_opacity=1,
                tooltip="Начало (Attribute)",
            ).add_to(m)
            folium.CircleMarker(
                location=self._attr_points[-1],
                radius=7,
                color="#FFFFFF",
                weight=2,
                fill=True,
                fill_color="#0033CC",
                fill_opacity=1,
                tooltip="Конец (Attribute)",
            ).add_to(m)

        # --- Базовая станция ---
        if base_lat is not None and base_lon is not None:
            folium.Marker(
                location=(base_lat, base_lon),
                icon=folium.Icon(color="green", icon="home", prefix="fa"),
                tooltip="Базовая станция",
            ).add_to(m)

        m.fit_bounds(self.bounds)
        self.map_name = m.get_name()
        self.view.setHtml(m.get_root().render(), QUrl("https://www.openstreetmap.org/"))

    def show_road_track(self):
        """Загружает траекторию из Attribute для всей дороги (все High)."""
        self.current = None
        self._attr_points = []

        if self._road_id is None:
            self.map_name = None
            self.view.setHtml(_PLACEHOLDER.format(text="Нет данных дороги"))
            return

        with self.engine.connect() as conn:
            # Находим все ID_High для этой дороги
            stmt_highs = (
                select(High.ID_High)
                .join(Way, Way.ID_Way == High.ID_Way)
                .where(Way.ID_Road == self._road_id)
            )
            id_highs = [r[0] for r in conn.execute(stmt_highs).all()]
            if not id_highs:
                self.map_name = None
                self.view.setHtml(_PLACEHOLDER.format(text="Нет данных траектории по дороге"))
                return

            # Берём координаты базовой станции из первой съёмки этой дороги
            stmt_base = (
                select(SurveyItem.Latitude, SurveyItem.Longitude)
                .join(SurveySection, SurveySection.ID_Survey_Item == SurveyItem.ID_Survey_Item)
                .where(SurveySection.ID_High.in_(id_highs))
                .limit(1)
            )
            base_row = conn.execute(stmt_base).one_or_none()
            if base_row is None or base_row[0] is None or base_row[1] is None:
                self.map_name = None
                self.view.setHtml(_PLACEHOLDER.format(text="Нет координат базовой станции"))
                return
            base_lat, base_lon = base_row

            # Собираем все Image_Points для всех High этой дороги
            stmt_attr = select(Attribute.Image_Points).where(
                Attribute.ID_High.in_(id_highs),
                Attribute.ID_Type_Attr == ATTR_TYPE_TRAJECTORY,
                Attribute.Image_Points.isnot(None),
            )
            all_xy = []
            for (blob,) in conn.execute(stmt_attr).all():
                if blob:
                    all_xy.extend(decode_image_points(blob))

            if not all_xy:
                self.map_name = None
                self.view.setHtml(_PLACEHOLDER.format(text="Нет точек траектории по дороге"))
                return

            # Прореживаем если слишком много точек
            if len(all_xy) > 10000:
                stride = math.ceil(len(all_xy) / 10000)
                all_xy = all_xy[::stride]

            self._attr_points = xy_to_latlon(all_xy, base_lat, base_lon)

        # Отображаем только точки из Attribute (без основной траектории из Local_Camera_Data)
        self._render_map(attr_only=True)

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