import json
import math
import os
import struct
from pathlib import Path

import folium
from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)
from folium.plugins import PolyLineTextPath
from sqlalchemy import select
from sqlalchemy.orm import Session

from models.attribute import Attribute
from models.road import Road, align_to_track
from models.survey_item import SurveyItem
from models.survey_section import SurveySection
from trajectory import decode_track, export_trajectory
from utils.video import VideoFrameController

R = 6378137.0

_PLACEHOLDER = (
    "<html><body style='font-family:Segoe UI;background:#F4F7FB;color:#7A8794;"
    "display:flex;align-items:center;justify-content:center;height:100%'>{text}</body></html>"
)

# Формат Image_Points из [dbo].[Attribute]:
#   маркер (4 байта) + 5 doubles (40 байт) = 44 байта на запись
#   double[0] = X (метры, восток), double[1] = Y (метры, север),
#   double[2] = Z (высота), double[3] = L (пикетаж) — смещения от базы съёмки.
# Маркер у разных съёмок разный (DB, DC, DA, 1B8), поэтому по нему не фильтруем.
ATTR_RECORD_SIZE = 44
ATTR_HEADER_SIZE = 4
ATTR_COLS = 5
ATTR_X_IDX = 0
ATTR_Y_IDX = 1
ATTR_TYPE_TRAJECTORY = 303

# Индекс и текст пункта в trackCombo для траектории по всей дороге
ATTR_COMBO_IDX = 0
ATTR_COMBO_TEXT = "Траектория по дороге"


def decode_image_points(blob):
    """Декодирует Image_Points из Attribute -> список (X, Y) в метрах."""
    if not blob or len(blob) < ATTR_RECORD_SIZE:
        return []
    result = []
    for i in range(len(blob) // ATTR_RECORD_SIZE):
        off = i * ATTR_RECORD_SIZE
        d = struct.unpack_from(f"<{ATTR_COLS}d", blob, off + ATTR_HEADER_SIZE)
        x, y = d[ATTR_X_IDX], d[ATTR_Y_IDX]
        # отбрасываем мусор: точки дальше 1000 км от базы съёмки не бывает
        if math.isfinite(x) and math.isfinite(y) and abs(x) < 1e6 and abs(y) < 1e6:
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


def densify_points(points, step_m=2.0):
    """Досыпает точки между вершинами маршрута (шаг ~``step_m`` метров).

    Вершин у оси дороги немного (десятки на километр): если водить маркер
    только по ним, он прыгает через десятки метров. Линейная интерполяция
    даёт плавное движение, длина маршрута при этом не меняется.
    """
    if len(points) < 2:
        return list(points)
    result = [points[0]]
    for (lat1, lon1), (lat2, lon2) in zip(points, points[1:]):
        dlat = (lat2 - lat1) * 111320.0
        dlon = (lon2 - lon1) * 111320.0 * math.cos(math.radians((lat1 + lat2) / 2))
        steps = max(1, int(math.hypot(dlat, dlon) // step_m))
        for i in range(1, steps + 1):
            f = i / steps
            result.append((lat1 + (lat2 - lat1) * f, lon1 + (lon2 - lon1) * f))
    return result


def _cumulative_distance(rows):
    """Накопленное расстояние (м) вдоль траектории [(t, lat, lon)]."""
    cum = [0.0]
    total = 0.0
    for (_, lat1, lon1), (_, lat2, lon2) in zip(rows, rows[1:]):
        dlat = (lat2 - lat1) * 111320.0
        dlon = (lon2 - lon1) * 111320.0 * math.cos(math.radians((lat1 + lat2) / 2))
        total += math.hypot(dlat, dlon)
        cum.append(total)
    return cum


def _format_distance(meters):
    """Метры -> «1 км 234 м» (км показываем только когда он есть)."""
    meters = max(0.0, float(meters or 0.0))
    km, m = divmod(int(round(meters)), 1000)
    if km:
        return f"{km} км {m} м"
    return f"{m} м"


def _add_label_to_pixmap(pixmap, text):
    """Рисует подпись поверх изображения."""
    pm = pixmap.copy()
    p = QPainter(pm)
    p.setRenderHint(QPainter.TextAntialiasing)
    p.setFont(QFont("Segoe UI", 13, QFont.Bold))
    p.setPen(QPen(QColor(255, 255, 255, 220), 2))
    p.drawText(pm.rect().adjusted(1, 1, 0, 0), Qt.AlignTop | Qt.AlignHCenter, text)
    p.setPen(QPen(QColor(0, 0, 0, 200), 2))
    p.drawText(pm.rect(), Qt.AlignTop | Qt.AlignHCenter, text)
    p.end()
    return pm


class _FrameLabel(QLabel):
    """QLabel с обработкой колеса и кликов для перемотки кадров."""

    # Размер метки изменился (окно, сплиттер) — кадр нужно перерисовать
    resized = Signal()

    def __init__(self, role, text="", parent=None):
        super().__init__(text, parent)
        self._track_map = None
        self._role = role
        # Постоянный размер, в который масштабируются кадры: чтобы метка
        # не меняла sizeHint от картинки к картинке (иначе раскладка дёргается)
        self._frame_box = None
        # Исходный кадр и подпись: нужны, чтобы перерисовать при resize
        self._raw = None  # (pixmap, text, time)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.SizeVerCursor)
        self.setToolTip("Колесо мыши — перемотка; левый клик — вперёд, правый — назад")

    def wheelEvent(self, event):
        if self._track_map is not None:
            try:
                delta = event.angleDelta().y()
                if delta:
                    # Один щелчок колеса = один кадр; Shift — по 10 кадров,
                    # Ctrl — шаг в секундах
                    mods = event.modifiers()
                    notches = max(1, abs(delta) // 120)
                    frames = notches * (10 if mods & Qt.ShiftModifier else 1)
                    self._track_map.step_frame(
                        self._role,
                        1 if delta > 0 else -1,
                        frames,
                        seconds=bool(mods & Qt.ControlModifier),
                    )
            except Exception:
                pass
            event.accept()
            return
        super().wheelEvent(event)

    def mousePressEvent(self, event):
        if self._track_map is not None:
            try:
                if event.button() == Qt.LeftButton:
                    self._track_map.step_frame(self._role, 1)
                    event.accept()
                    return
                if event.button() == Qt.RightButton:
                    self._track_map.step_frame(self._role, -1)
                    event.accept()
                    return
            except Exception:
                pass
        super().mousePressEvent(event)

    def resizeEvent(self, event):
        # Размер изменился — кадр масштабируем под новый
        self._frame_box = None
        super().resizeEvent(event)
        self.resized.emit()

    def enterEvent(self, event):
        self.setFocus()
        super().enterEvent(event)


class TrackMap(QObject):
    """Карта траектории справа от таблицы дорог (folium + QWebEngineView)."""

    # Насколько близко должна пройти точка нового маршрута к прежней
    # координате, чтобы считать её «тем же местом» при переключении заезда.
    # Дальше — маршруты не пересекаются, открываем видео с начала.
    MAX_SNAP_M = 200.0

    def __init__(self, win, engine):
        super().__init__(win)
        self.win = win
        self.engine = engine
        self.view = win.mapView
        self.map_name = None
        self.bounds = None
        self.current = None  # (survey_id, road_name, desc)
        self._entries = []
        self._road_name = ""
        self._road_id = None
        self._attr_points = []
        self._traj_rows = []  # [(t, lat, lon)] полная траектория камеры
        # Накопленное расстояние вдоль траектории: маркер двигается по пути,
        # а не по времени лога (в логе есть стоянки, из-за которых маркер
        # «доезжал» до конца раньше последнего кадра видео)
        self._traj_cum = []
        self._traj_total = 0.0
        # То же самое для точек траектории из Attribute (режим «по дороге»)
        self._attr_cum = []
        self._attr_total = 0.0
        self._current_mode = "camera"  # "camera" | "attr"
        self._cursor_js = None
        self._pending_cursor = None
        # Последняя показанная координата маркера: по ней при переключении
        # заезда (У1 → У1об) ищется ближайшая точка нового маршрута
        self._cursor_point = None
        # Доля видео 0…1, с которой открывать ролик после переключения
        # заезда (None — с начала)
        self._start_fraction = None

        # Видео текущего заезда: кадры начала/конца и перемотка.
        # Вся работа с ffmpeg/кадрами — в utils.video.VideoFrameController.
        self._video = VideoFrameController(self)
        self._video.frames_ready.connect(self._on_frames_ready)
        self._video.frame_ready.connect(self._on_frame_ready)

        # Кадр видео — третий столбец окна: одна метка, которую и листаем
        self._replace_label(win.lblStartPhoto, "_lbl_start", VideoFrameController.START)
        self._lbl_start.setText("-")
        self._lbl_start._track_map = self
        self._lbl_distance = self._add_distance_label()

        # Перерисовка кадра после resize, слипшаяся по времени: при перетаскивании
        # сплиттера resizeEvent приходит на каждый пиксель и пересчёт картинки
        # на каждый вызов только тормозил бы раскладку
        self._rescale_timer = QTimer(self)
        self._rescale_timer.setSingleShot(True)
        self._rescale_timer.setInterval(120)
        self._rescale_timer.timeout.connect(self._rescale_frame)
        self._lbl_start.resized.connect(self._rescale_timer.start)

        self.view.setHtml(_PLACEHOLDER.format(text="Выберите дорогу в таблице"))
        win.btnMapFit.clicked.connect(self.fit)
        win.btnMapExport.clicked.connect(self._export)
        win.trackCombo.currentIndexChanged.connect(self._on_combo)
        self.view.loadFinished.connect(self._on_map_loaded)

        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._shutdown_workers)

    def set_engine(self, engine):
        """Переключает карту на соединение с другой базой (кнопка «Подключиться»).

        Карта создаётся один раз при запуске окна, поэтому после
        переподключения в ней остаётся прежний engine: id дорог и съёмок из
        новой базы в нём не находятся, и траектория не рисуется, хотя видео
        показывается (папки заездов берутся из новой базы). Здесь меняем
        engine и сбрасываем всё, что было загружено из старой базы.
        """
        if engine is self.engine:
            return
        self.engine = engine
        self.current = None
        self._entries = []
        self._road_name = ""
        self._road_id = None
        self._traj_rows = []
        self._traj_cum = []
        self._traj_total = 0.0
        self._attr_points = []
        self._attr_cum = []
        self._attr_total = 0.0
        self._current_mode = "camera"
        self._cursor_js = None
        self._pending_cursor = None
        self._cursor_point = None
        self._start_fraction = None
        self.map_name = None
        self.bounds = None

        combo = self.win.trackCombo
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(ATTR_COMBO_TEXT)
        combo.setCurrentIndex(ATTR_COMBO_IDX)
        combo.blockSignals(False)
        self.show_folders([])

        self._video.shutdown()
        self._video.set_folder(None)
        self._video.set_start_fraction(0.0)
        self._video.set_track_span(0.0, 0.0)
        self._lbl_start.setText("-")
        self._lbl_distance.setText("Пройдено: —")
        self.view.setHtml(_PLACEHOLDER.format(text="Выберите дорогу в таблице"))

    # ---------- Карта ----------

    def _on_map_loaded(self, ok):
        if not ok:
            return
        self.fit()
        if self._pending_cursor and self._cursor_js:
            lat, lon = self._pending_cursor
            self._update_cursor_js(lat, lon)

    def _add_cursor_marker(self, m, lat, lon):
        cursor = folium.CircleMarker(
            location=(lat, lon), radius=9, color="#FFFFFF", weight=3,
            fill=True, fill_color="#FFC400", fill_opacity=1, tooltip="Текущий кадр",
        )
        cursor.add_to(m)
        self._cursor_js = cursor.get_name()
        self._pending_cursor = (lat, lon)

    def _update_cursor_js(self, lat, lon):
        if not self._cursor_js:
            return
        self.view.page().runJavaScript(
            f"{self._cursor_js}.setLatLng([{lat:.8f}, {lon:.8f}]);"
        )

    def _move_cursor(self, t):
        """Ставит маркер на карте в точку траектории, соответствующую кадру t.

        Доля пройденного видео разворачивается в долю пройденного **пути**,
        а не времени лога: в логе бывают стоянки в начале и в конце записи,
        и по времени маркер «доезжал» до конца, пока кадров оставалось ещё
        на десяток щелчков колеса.
        """
        # Строку «Пройдено» обновляем всегда — даже если карты нет
        self._update_distance_label(t)
        point = self._point_for_time(t)
        if point is None:
            return
        # Координату запоминаем в любом случае: по ней при переключении на
        # соседний заезд ищется ближайший кадр нового маршрута
        self._cursor_point = point
        if not self._cursor_js:
            return
        lat, lon = point
        self._pending_cursor = (lat, lon)
        self._update_cursor_js(lat, lon)

    def _point_for_time(self, t):
        """Координата (lat, lon) траектории, соответствующая кадру t."""
        frac = self._video.position_fraction(t)
        if self._current_mode == "camera" and self._traj_rows:
            return self._point_at_fraction(frac)
        if self._attr_points:
            idx = int(round(frac * (len(self._attr_points) - 1)))
            idx = min(len(self._attr_points) - 1, max(0, idx))
            return self._attr_points[idx]
        return None

    def _route_for_snap(self):
        """Маршрут для поиска точки по координате: (точки, путь, длина)."""
        if self._current_mode == "camera" and self._traj_rows:
            rows = self._traj_rows
            return [(r[1], r[2]) for r in rows], self._traj_cum, self._traj_total
        if self._attr_points:
            return self._attr_points, self._attr_cum, self._attr_total
        return [], [], 0.0

    def _fraction_at_point(self, lat, lon):
        """Доля пройденного пути маршрута, ближайшая к координате (lat, lon).

        Нужна при переключении заезда: место, где остановился прежний заезд,
        ищется на новом маршруте — по нему открывается кадр видео вместо
        начала ролика. ``None`` — маршрута нет или он проходит далеко
        (дальше :attr:`MAX_SNAP_M`), тогда видео открывается с начала.
        """
        if lat is None or lon is None:
            return None
        points, cum, total = self._route_for_snap()
        if not points:
            return None
        cos_lat = math.cos(math.radians(lat))
        best_idx = -1
        best_d2 = None
        for idx, (plat, plon) in enumerate(points):
            dlat = (plat - lat) * 111320.0
            dlon = (plon - lon) * 111320.0 * cos_lat
            d2 = dlat * dlat + dlon * dlon
            if best_d2 is None or d2 < best_d2:
                best_d2 = d2
                best_idx = idx
        if best_idx < 0 or best_d2 is None:
            return None
        if math.sqrt(best_d2) > self.MAX_SNAP_M:
            return None
        if total > 0 and len(cum) == len(points):
            return max(0.0, min(1.0, cum[best_idx] / total))
        if len(points) > 1:
            return best_idx / (len(points) - 1)
        return 0.0

    def _point_at_fraction(self, frac):
        """Точка (lat, lon) на доле ``frac`` пройденного пути траектории."""
        rows = self._traj_rows
        if not rows:
            return None
        frac = max(0.0, min(1.0, float(frac)))
        cum = self._traj_cum
        if len(cum) != len(rows) or self._traj_total <= 0:
            # Расстояний нет (стоянка на месте) — раскладываем по точкам
            idx = int(round(frac * (len(rows) - 1)))
            return rows[idx][1], rows[idx][2]
        target = frac * self._traj_total
        lo, hi = 0, len(cum) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            if cum[mid] < target:
                lo = mid + 1
            else:
                hi = mid
        idx = lo
        if idx > 0 and abs(cum[idx - 1] - target) <= abs(cum[idx] - target):
            idx -= 1
        return rows[idx][1], rows[idx][2]

    def set_surveys(self, entries, road_name, road_id=None):
        self._entries = entries
        self._road_name = road_name
        self._road_id = road_id
        self.show_folders(entries)
        combo = self.win.trackCombo
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(ATTR_COMBO_TEXT)
        combo.addItems([desc for desc, _, _ in entries])
        combo.setCurrentIndex(ATTR_COMBO_IDX + 1 if entries else ATTR_COMBO_IDX)
        combo.blockSignals(False)
        if entries:
            desc, folder, sid = entries[0]
            self.show_track(sid, road_name, desc)
        else:
            self.map_name = None
            self.view.setHtml(_PLACEHOLDER.format(text="Нет данных траектории"))
        self._load_frames()

    def _on_combo(self, index):
        if index == ATTR_COMBO_IDX:
            self.show_road_track()
        elif 0 <= index - 1 < len(self._entries):
            desc, folder, sid = self._entries[index - 1]
            self.show_track(sid, self._road_name, desc)
        self._load_frames()

    def show_track(self, survey_id, road_name, desc):
        self.current = (survey_id, road_name, desc)
        # Новая траектория: по умолчанию видео открывается с начала,
        # доля стартового кадра считается ниже — по прежней координате
        self._start_fraction = None
        with self.engine.connect() as conn:
            stmt_si = select(
                SurveyItem.Local_Camera_Data, SurveyItem.Latitude, SurveyItem.Longitude
            ).where(SurveyItem.ID_Survey_Item == survey_id)
            si_row = conn.execute(stmt_si).one_or_none()
            if si_row is not None:
                blob, base_lat, base_lon = si_row
                # В Survey_Item координаты базовой станции хранятся в радианах
                if base_lat is not None:
                    base_lat = math.degrees(base_lat)
                if base_lon is not None:
                    base_lon = math.degrees(base_lon)
            else:
                blob = base_lat = base_lon = None

            self._attr_points = []
            self._attr_cum = []
            self._attr_total = 0.0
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

        rows = decode_track(blob) if blob else []
        rows = [
            p for p in rows
            if math.isfinite(p[1]) and math.isfinite(p[2])
               and -90 <= p[1] <= 90 and -180 <= p[2] <= 180
               and (p[1] != 0 or p[2] != 0)
        ]
        # Полная траектория и расстояния по ней — для позиционирования курсора
        self._traj_rows = rows
        self._traj_cum = _cumulative_distance(rows)
        self._traj_total = self._traj_cum[-1] if self._traj_cum else 0.0
        self._current_mode = "camera"
        # Домен времени траектории: по нему пересчитывается время кадра
        if rows:
            self._video.set_track_span(rows[0][0], rows[-1][0])
        else:
            self._video.set_track_span(0.0, 0.0)

        if len(rows) < 2 and not self._attr_points:
            self.map_name = None
            self.view.setHtml(_PLACEHOLDER.format(text="Нет данных траектории"))
            return

        max_points = 3000
        draw_rows = rows
        if len(draw_rows) > max_points:
            stride = math.ceil(len(draw_rows) / max_points)
            last = draw_rows[-1]
            draw_rows = draw_rows[::stride]
            if draw_rows[-1] != last:
                draw_rows.append(last)
        if len(self._attr_points) > max_points:
            stride = math.ceil(len(self._attr_points) / max_points)
            last = self._attr_points[-1]
            self._attr_points = self._attr_points[::stride]
            if self._attr_points[-1] != last:
                self._attr_points.append(last)
        # Линия атрибута отложена от той же общей базы проекта, что и ось
        # дороги, поэтому совмещаем её с GPS-треком камеры тем же сдвигом
        if self._attr_points and len(rows) > 1:
            self._attr_points = align_to_track(self._attr_points, rows)
        # Длину маршрута по точкам Attribute считаем после прореживания
        self._recalc_attr_cum()
        # То же место на новом маршруте -> доля пути -> кадр видео
        if self._cursor_point is not None:
            self._start_fraction = self._fraction_at_point(*self._cursor_point)
        self._update_distance_label(self._video.time_start)
        self._render_combined_map(draw_rows)

    def _render_combined_map(self, rows):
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
            location=[center_lat, center_lon], tiles="OpenStreetMap", control_scale=True,
            zoom_control=False, zoom_start=15, zoomAnimation=False,
            markerZoomAnimation=False, attribution_control=False,
        )

        if len(rows) >= 2:
            line = folium.PolyLine(
                locations=[(lat, lon) for _, lat, lon in rows],
                color="#F0545C", weight=9, opacity=0.5,
            ).add_to(m)
            PolyLineTextPath(
                line, "▶   ", repeat=True, offset=8,
                attributes={"fill": "#E14B53", "font-size": "16px", "font-weight": "bold"},
            ).add_to(m)
            folium.CircleMarker(
                location=(rows[0][1], rows[0][2]), radius=7, color="#FFFFFF", weight=2,
                fill=True, fill_color="#256D4F", fill_opacity=1, tooltip="Начало (камера)",
            ).add_to(m)
            folium.CircleMarker(
                location=(rows[-1][1], rows[-1][2]), radius=7, color="#FFFFFF", weight=2,
                fill=True, fill_color="#E14B53", fill_opacity=1, tooltip="Конец (камера)",
            ).add_to(m)

        if len(self._attr_points) >= 2:
            line2 = folium.PolyLine(
                locations=self._attr_points, color="#3366FF", weight=9, opacity=0.5,
            ).add_to(m)
            PolyLineTextPath(
                line2, "●   ", repeat=True, offset=8,
                attributes={"fill": "#3366FF", "font-size": "14px", "font-weight": "bold"},
            ).add_to(m)
            folium.CircleMarker(
                location=self._attr_points[0], radius=7, color="#FFFFFF", weight=2,
                fill=True, fill_color="#3366FF", fill_opacity=1, tooltip="Начало (Attribute)",
            ).add_to(m)
            folium.CircleMarker(
                location=self._attr_points[-1], radius=7, color="#FFFFFF", weight=2,
                fill=True, fill_color="#0033CC", fill_opacity=1, tooltip="Конец (Attribute)",
            ).add_to(m)

        if len(rows) >= 2:
            self._add_cursor_marker(m, rows[0][1], rows[0][2])
        elif self._attr_points:
            self._add_cursor_marker(m, self._attr_points[0][0], self._attr_points[0][1])

        m.fit_bounds(self.bounds)
        self.map_name = m.get_name()
        self.view.setHtml(m.get_root().render(), QUrl("https://www.openstreetmap.org/"))

    def show_road_track(self):
        """Рисует главную ось дороги (атрибут 0303) и листает видео вдоль неё.

        Раньше ось собиралась вручную из Image_Points всех High дороги, а
        координаты базовой станции из Survey_Item подставлялись как градусы.
        В базе они хранятся в радианах, поэтому маршрут уезжал к (0.9, 1.8) и
        на карте его не было видно. Берём готовые координаты у модели дороги.
        """
        self.current = None
        # По умолчанию видео с начала; доля стартового кадра — ниже
        self._start_fraction = None
        self._attr_points = []
        self._attr_cum = []
        self._attr_total = 0.0
        self._traj_rows = []
        self._traj_cum = []
        self._traj_total = 0.0
        self._current_mode = "attr"
        # В режиме "attr" время привязывается к доле видео, домен траектории не нужен
        self._video.set_track_span(0.0, 0.0)

        points = []
        if self._road_id is not None:
            with Session(self.engine) as session:
                road = session.get(Road, self._road_id)
                if road is not None:
                    points = [
                        (p["lat"], p["lng"])
                        for p in road.get_main_axe_coordinates(session)
                    ]
        if len(points) < 2:
            self.map_name = None
            self.view.setHtml(_PLACEHOLDER.format(text="Нет главной оси дороги"))
            return

        self._attr_points = densify_points(points)
        self._recalc_attr_cum()
        # То же место на маршруте по дороге -> доля пути -> кадр видео
        if self._cursor_point is not None:
            self._start_fraction = self._fraction_at_point(*self._cursor_point)
        self._update_distance_label(self._video.time_start)
        self._render_map_attr_only()

    def _render_map_attr_only(self):
        if not self._attr_points:
            return
        pts = self._attr_points
        lats = [p[0] for p in pts]
        lons = [p[1] for p in pts]
        pad_lat = max((max(lats) - min(lats)) * 0.3, 0.001)
        pad_lon = max((max(lons) - min(lons)) * 0.3, 0.001)
        self.bounds = [
            [min(lats) - pad_lat, min(lons) - pad_lon],
            [max(lats) + pad_lat, max(lons) + pad_lon],
        ]
        m = folium.Map(
            location=[(min(lats) + max(lats)) / 2, (min(lons) + max(lons)) / 2],
            tiles="OpenStreetMap", control_scale=True, zoom_control=False,
            zoom_start=15, zoomAnimation=False, markerZoomAnimation=False,
            attribution_control=False,
        )
        line = folium.PolyLine(locations=pts, color="#E67300", weight=9, opacity=0.5).add_to(m)
        PolyLineTextPath(
            line, "●   ", repeat=True, offset=8,
            attributes={"fill": "#E67300", "font-size": "14px", "font-weight": "bold"},
        ).add_to(m)
        folium.CircleMarker(
            location=pts[0], radius=7, color="#FFFFFF", weight=2,
            fill=True, fill_color="#E67300", fill_opacity=1, tooltip="Начало",
        ).add_to(m)
        folium.CircleMarker(
            location=pts[-1], radius=7, color="#FFFFFF", weight=2,
            fill=True, fill_color="#B35900", fill_opacity=1, tooltip="Конец",
        ).add_to(m)
        self._add_cursor_marker(m, pts[0][0], pts[0][1])
        m.fit_bounds(self.bounds)
        self.map_name = m.get_name()
        self.view.setHtml(m.get_root().render(), QUrl("https://www.openstreetmap.org/"))

    # ---------- Интерфейс ----------

    def _add_distance_label(self, parent=None):
        """Строка «Пройдено: N км M м» над кадром видео.

        Метку создаём программно и вставляем в раскладку панели кадра, а не
        правим .ui: так строка не потеряется при правках дизайна в дизайнере.
        """
        label = QLabel("Пройдено: —")
        label.setObjectName("lblFrameDistance")
        label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        label.setIndent(6)
        label.setContentsMargins(4, 3, 4, 3)
        label.setMinimumHeight(22)
        label.setStyleSheet("font-weight: 700;")
        label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)

        holder = parent if parent is not None else self._lbl_start
        panel = holder.parentWidget() if holder is not None else None
        layout = panel.layout() if panel is not None else None
        if layout is not None:
            idx = layout.indexOf(holder)
            if idx < 0:
                idx = 0
            layout.insertWidget(idx, label)
        return label

    def _recalc_attr_cum(self):
        """Пересчитывает накопленный путь по точкам траектории из Attribute."""
        rows = [(0.0, lat, lon) for lat, lon in self._attr_points]
        self._attr_cum = _cumulative_distance(rows)
        self._attr_total = self._attr_cum[-1] if self._attr_cum else 0.0

    def _distance_total(self):
        """Длина маршрута (м), по которой считается пройденный путь."""
        if self._current_mode == "camera":
            return self._traj_total or self._attr_total
        return self._attr_total

    def _done_distance(self, t):
        """Пройденный путь (м) от начала траектории для кадра t (None — нет данных)."""
        total = self._distance_total()
        if total <= 0:
            return None
        return self._video.position_fraction(t) * total

    def _update_distance_label(self, t):
        """Обновляет строку над кадром: сколько проехали от начала траектории."""
        label = getattr(self, "_lbl_distance", None)
        if label is None:
            return
        done = self._done_distance(t)
        if done is None:
            label.setText("Пройдено: —")
        else:
            label.setText(f"Пройдено: {_format_distance(done)}")

    def _replace_label(self, old_widget, attr_name, role):
        parent = old_widget.parentWidget()
        layout = parent.layout() if parent is not None else None
        if parent is not None and layout is None:
            # В дизайнере метку можно положить прямо в контейнер, без layout:
            # тогда она живёт по координатам и не растягивается. Создаём layout
            # сами, чтобы кадр занимал всю панель (и после правок в дизайнере)
            layout = QVBoxLayout(parent)
            layout.setContentsMargins(2, 2, 2, 2)
            layout.setSpacing(0)
        new_label = _FrameLabel(role)
        new_label.setMinimumSize(old_widget.minimumSize())
        new_label.setSizePolicy(old_widget.sizePolicy())
        new_label.setAlignment(old_widget.alignment())
        new_label.setScaledContents(old_widget.hasScaledContents())
        # Размер метки задаёт раскладка, а не картинка: иначе sizeHint меняется
        # от кадра к кадру и изображение при перемотке дёргается
        new_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        new_label.setStyleSheet(old_widget.styleSheet())
        new_label.setText(old_widget.text())
        new_label.setObjectName(old_widget.objectName())
        if layout is not None:
            idx = layout.indexOf(old_widget)
            if idx < 0:
                idx = layout.count()
            layout.insertWidget(idx, new_label)
            layout.removeWidget(old_widget)
        elif parent is not None:
            new_label.setParent(parent)
        old_widget.hide()
        old_widget.deleteLater()
        setattr(self, attr_name, new_label)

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

    # ---------- Кадры видео ----------

    def _selected_folder(self):
        """Папка съёмки, выбранной в combo; для «Траектория по дороге» — первая."""
        idx = self.win.trackCombo.currentIndex()
        if idx == ATTR_COMBO_IDX:
            return self._entries[0][1] if self._entries else None
        entry_idx = idx - 1
        if 0 <= entry_idx < len(self._entries):
            return self._entries[entry_idx][1]
        return None

    def _load_frames(self):
        """Запускает загрузку первого кадра в фоне (не блокирует UI)."""
        self._video.set_folder(self._selected_folder())
        # При переключении заезда открываем не начало ролика, а ближайший
        # по координате кадр нового маршрута (см. _fraction_at_point)
        self._video.set_start_fraction(self._start_fraction or 0.0)
        if self._video.load():
            self._lbl_start.setText("…")
        else:
            self._lbl_start.setText("-")
        # Строка «Пройдено» обновится по готовности кадра; до этого — по нулю
        self._update_distance_label(self._video.time_start)

    def _on_frames_ready(self, start_pix, end_pix, duration, seek_end):
        # Кадр конца не показываем: до него можно домотать колесом, а
        # второй столбик картинки в окне не нужен
        t = self._video.time_start
        self._set_frame_label(self._lbl_start, start_pix, self._caption(t), t)
        self._move_cursor(t)

    def _caption(self, t):
        """Подпись на кадре: номер кадра и время видео."""
        return self._video.frame_label(t)

    def _track_label(self, t):
        """Положение кадра на траектории: «путь N км M м из …» ('' — нет данных)."""
        done = self._done_distance(t)
        if done is None:
            return ""
        return f"путь {_format_distance(done)} из {_format_distance(self._distance_total())}"

    def _frame_tooltip(self, t):
        """Подсказка метки: что делает мышь, время видео и пройденный путь."""
        detail = f"кадр {self._video.frame_label(t)}"
        track = self._track_label(t)
        if track:
            detail = f"{detail} · {track}"
        return (
                "Колесо мыши — покадровая перемотка, "
                "Shift+колесо — по 10 кадров, "
                "Ctrl+колесо — по секундам; "
                "левый клик — вперёд, правый — назад\n" + detail
        )

    def _on_frame_ready(self, role, pixmap, time_text, seek):
        label = self._lbl_start
        # Подпись — из самого запроса: при быстром вращении колеса ответ
        # может относиться к кадру раньше текущей позиции, а подпись
        # «кадр N» должна соответствовать показанной картинке
        t = seek if seek is not None else self._video.current_time(role)
        text = time_text or self._caption(t)
        if pixmap is None:
            # ffmpeg не отдал кадр — оставляем предыдущий кадр на месте,
            # чтобы не было пустой метки и мерцания
            label.setToolTip(self._frame_tooltip(t))
            return
        self._set_frame_label(label, pixmap, text, t)

    def _rescale_frame(self):
        """Перерисовывает последний кадр под новый размер метки."""
        raw = self._lbl_start._raw
        if raw is None:
            return
        pixmap, text, t = raw
        self._set_frame_label(self._lbl_start, pixmap, text, t)

    def _set_frame_label(self, label, pixmap, text, t):
        if pixmap is not None:
            # Сначала уменьшаем, потом подписываем: иначе шрифт «съедается».
            # Размер берём постоянный, чтобы метка не меняла sizeHint
            # и раскладка не дёргалась при каждой смене кадра.
            box = label._frame_box or (label.width() or 200, label.height() or 100)
            scaled = pixmap.scaled(
                box[0], box[1],
                Qt.KeepAspectRatio, Qt.SmoothTransformation,
            )
            # Один setPixmap: картинка подменяется целиком, без промежуточной
            # очистки метки (иначе виден пустой кадр)
            label.setPixmap(_add_label_to_pixmap(scaled, text))
            label._frame_box = (label.width() or box[0], label.height() or box[1])
            label._raw = (pixmap, text, t)
        elif label.pixmap() is None or label.pixmap().isNull():
            label.setText("-")
        label.setToolTip(self._frame_tooltip(t))

    def step_frame(self, role, direction, frames=1, seconds=False):
        """Перематывает кадр роли ('start'/'end') покадрово.

        ``seconds=True`` — шаг в секундах (ускоренная перемотка при Ctrl).
        """
        try:
            fps = self._video.fps or VideoFrameController.DEFAULT_FPS
            if seconds:
                frames = max(1, int(round(fps * frames)))
            if not self._video.step(role, direction, frames):
                return
        except RuntimeError:
            # C++-объект уже удалён (например, при закрытии окна)
            return
        label = self._lbl_start
        # Кадр не очищаем («…»/пусто) — старый кадр висит до прихода нового,
        # поэтому при перемотке нет мерцания; сразу обновляем подсказку
        t = self._video.current_time(role)
        label.setToolTip(self._frame_tooltip(t))
        self._move_cursor(t)

    # ---------- Остановка воркеров ----------

    def _shutdown_workers(self):
        """Останавливает все фоновые потоки при выходе из приложения."""
        self._video.shutdown()
