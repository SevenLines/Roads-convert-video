import json
import math
import os
import struct
import subprocess
import tempfile
from pathlib import Path

import folium
from folium.plugins import PolyLineTextPath
from PySide6.QtCore import QEvent, QObject, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QWidget,
)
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
ATTR_RECORD_SIZE = 44
ATTR_HEADER_SIZE = 4
ATTR_COLS = 5
ATTR_X_IDX = 2
ATTR_Y_IDX = 3
ATTR_TYPE_TRAJECTORY = 303

# Индекс и текст пункта в trackCombo для траектории по всей дороге
ATTR_COMBO_IDX = 0
ATTR_COMBO_TEXT = "Траектория по дороге"

# Кэш длительностей видео: path -> duration
_DURATION_CACHE = {}


def decode_image_points(blob):
    """Декодирует Image_Points из Attribute -> список (X, Y) в метрах."""
    if not blob or len(blob) < ATTR_HEADER_SIZE + ATTR_COLS * 8:
        return []
    marker = struct.unpack_from("<I", blob, 0)[0]
    if marker != 0x000000DB:
        return []
    # Каждая запись включает свой 4-байтовый маркер: 4 + 5*8 = 44 байта
    n = len(blob) // ATTR_RECORD_SIZE
    result = []
    for i in range(n):
        off = i * ATTR_RECORD_SIZE
        if off + ATTR_RECORD_SIZE > len(blob):
            break
        if struct.unpack_from("<I", blob, off)[0] != 0x000000DB:
            continue
        d = struct.unpack_from(f"<{ATTR_COLS}d", blob, off + ATTR_HEADER_SIZE)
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


def _probe_duration(video_path):
    """Длительность видео через ffprobe. Возвращает float или None."""
    key = str(video_path)
    if key in _DURATION_CACHE:
        return _DURATION_CACHE[key]
    value = None
    try:
        res = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", key],
            capture_output=True, text=True, timeout=10,
        )
        if res.returncode == 0 and res.stdout.strip():
            value = float(res.stdout.strip())
    except (subprocess.SubprocessError, ValueError, OSError):
        value = None
    _DURATION_CACHE[key] = value
    return value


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


def _is_descendant(obj, ancestor):
    """Проверяет, является ли obj потомком ancestor."""
    if not isinstance(obj, QWidget):
        return False
    parent = obj.parentWidget()
    while parent is not None:
        if parent is ancestor:
            return True
        parent = parent.parentWidget()
    return False


class _FrameLabel(QLabel):
    """QLabel с обработкой колеса и кликов для перемотки кадров."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._track_map = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.SizeVerCursor)
        self.setToolTip("Колесо мыши — перемотка; левый клик — вперёд, правый — назад")

    def wheelEvent(self, event):
        if self._track_map is not None:
            delta = event.angleDelta().y()
            if delta:
                _step_frame(self, 1 if delta > 0 else -1)
            event.accept()
            return
        super().wheelEvent(event)

    def mousePressEvent(self, event):
        if self._track_map is not None:
            if event.button() == Qt.LeftButton:
                _step_frame(self, 1)
                event.accept()
                return
            if event.button() == Qt.RightButton:
                _step_frame(self, -1)
                event.accept()
                return
        super().mousePressEvent(event)

    def enterEvent(self, event):
        self.setFocus()
        super().enterEvent(event)


class _FramesWorker(QThread):
    """Извлекает первый и последний кадр видео в фоне (non-blocking)."""

    done = Signal(int, object, object, float, float)  # gen, start, end, duration, seek_end

    def __init__(self, gen, video_path):
        super().__init__()
        self.gen = gen
        self.video_path = str(video_path)
        self._proc = None
        self._cancelled = False

    def cancel(self):
        """Просит поток остановиться и убивает текущий процесс ffmpeg."""
        self._cancelled = True
        self.requestInterruption()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    def _extract(self, seek, out_path):
        cmd = [
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{seek:.3f}", "-i", self.video_path,
            "-vframes", "1", "-q:v", "2", out_path,
        ]
        try:
            self._proc = subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            self._proc.communicate(timeout=60)
            ok = self._proc.returncode == 0
        except (subprocess.SubprocessError, OSError):
            ok = False
        finally:
            self._proc = None
        if self._cancelled or self.isInterruptionRequested():
            return None
        if not ok or not Path(out_path).is_file():
            return None
        pix = QPixmap(out_path)
        return None if pix.isNull() else pix

    def run(self):
        duration = _probe_duration(self.video_path)
        seek_start = 0.001
        if duration and duration > 2.0:
            seek_end = duration - 1.0
        elif duration:
            seek_end = max(duration * 0.8, 0.5)
        else:
            seek_end = 10.0
        if seek_end <= seek_start:
            seek_end = seek_start + 1.0

        tmp_start = Path(tempfile.mktemp(suffix=".jpg"))
        tmp_end = Path(tempfile.mktemp(suffix=".jpg"))
        start_pix = end_pix = None
        try:
            start_pix = self._extract(seek_start, str(tmp_start))
            if self._cancelled or self.isInterruptionRequested():
                return
            end_pix = self._extract(seek_end, str(tmp_end))
        finally:
            for p in (tmp_start, tmp_end):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
        if self._cancelled or self.isInterruptionRequested():
            return
        self.done.emit(self.gen, start_pix, end_pix, duration or 0.0, seek_end)


class _ScrollWorker(QThread):
    """Извлекает один кадр по заданному времени в фоне."""

    frame = Signal(int, object, str, str)  # gen, pixmap, tag, time_text

    def __init__(self, gen, video_path, seek, tag):
        super().__init__()
        self.gen = gen
        self.video_path = str(video_path)
        self.seek = seek
        self.tag = tag
        self._proc = None
        self._cancelled = False

    def cancel(self):
        self._cancelled = True
        self.requestInterruption()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    def run(self):
        tmp = Path(tempfile.mktemp(suffix=".jpg"))
        pix = None
        try:
            cmd = [
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-ss", f"{self.seek:.3f}", "-i", self.video_path,
                "-vframes", "1", "-q:v", "2", str(tmp),
            ]
            try:
                self._proc = subprocess.Popen(
                    cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
                self._proc.communicate(timeout=60)
                if self._proc.returncode == 0 and tmp.is_file():
                    candidate = QPixmap(str(tmp))
                    if not candidate.isNull():
                        pix = candidate
            except (subprocess.SubprocessError, OSError):
                pix = None
            finally:
                self._proc = None
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        if self._cancelled or self.isInterruptionRequested():
            return
        self.frame.emit(self.gen, pix, self.tag, f"{self.seek:.1f}s")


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
        self._road_id = None
        self._attr_points = []
        self._traj_rows = []            # [(t, lat, lon)] полная траектория камеры
        self._current_mode = "camera"   # "camera" | "attr"
        self._cursor_js = None
        self._pending_cursor = None

        self._current_video = None
        self._current_duration = 0.0
        self._current_frame_time_start = 0.001
        self._current_frame_time_end = 0.0

        # Воркеры кадров и поколения (для игнорирования устаревших ответов)
        self._frame_gen = 0
        self._scroll_gen = 0
        self._frame_worker = None
        self._scroll_worker = None
        self._workers = set()

        self._replace_label(win.lblStartPhoto, "_lbl_start")
        self._replace_label(win.lblEndPhoto, "_lbl_end")
        self._lbl_start.setText("-")
        self._lbl_end.setText("-")
        self._lbl_start._track_map = self
        self._lbl_end._track_map = self

        self.view.setHtml(_PLACEHOLDER.format(text="Выберите дорогу в таблице"))
        win.btnMapFit.clicked.connect(self.fit)
        win.btnMapExport.clicked.connect(self._export)
        win.trackCombo.currentIndexChanged.connect(self._on_combo)
        self.view.loadFinished.connect(self._on_map_loaded)

        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
            app.aboutToQuit.connect(self._shutdown_workers)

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

    def set_cursor_time(self, t):
        """Ставит маркер на карте в позицию, соответствующую времени кадра t."""
        if not self._cursor_js:
            return
        if self._current_mode == "camera" and self._traj_rows:
            rows = self._traj_rows
            lo, hi = 0, len(rows) - 1
            while lo < hi:
                mid = (lo + hi) // 2
                if rows[mid][0] < t:
                    lo = mid + 1
                else:
                    hi = mid
            idx = lo
            if idx > 0 and abs(rows[idx - 1][0] - t) <= abs(rows[idx][0] - t):
                idx -= 1
            lat, lon = rows[idx][1], rows[idx][2]
        elif self._attr_points:
            duration = self._current_duration or 3600.0
            frac = max(0.0, min(1.0, t / duration))
            idx = int(round(frac * (len(self._attr_points) - 1)))
            lat, lon = self._attr_points[idx]
        else:
            return
        self._pending_cursor = (lat, lon)
        self._update_cursor_js(lat, lon)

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
        _load_frames(self)

    def _on_combo(self, index):
        if index == ATTR_COMBO_IDX:
            self.show_road_track()
        elif 0 <= index - 1 < len(self._entries):
            desc, folder, sid = self._entries[index - 1]
            self.show_track(sid, self._road_name, desc)
        _load_frames(self)

    def show_track(self, survey_id, road_name, desc):
        self.current = (survey_id, road_name, desc)
        with self.engine.connect() as conn:
            stmt_si = select(
                SurveyItem.Local_Camera_Data, SurveyItem.Latitude, SurveyItem.Longitude
            ).where(SurveyItem.ID_Survey_Item == survey_id)
            si_row = conn.execute(stmt_si).one_or_none()
            if si_row is not None:
                blob, base_lat, base_lon = si_row
            else:
                blob = base_lat = base_lon = None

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

        rows = decode_track(blob) if blob else []
        rows = [
            p for p in rows
            if math.isfinite(p[1]) and math.isfinite(p[2])
            and -90 <= p[1] <= 90 and -180 <= p[2] <= 180
            and (p[1] != 0 or p[2] != 0)
        ]
        # Полная траектория для позиционирования курсора по времени
        self._traj_rows = rows
        self._current_mode = "camera"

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
        self.current = None
        self._attr_points = []
        self._traj_rows = []
        self._current_mode = "attr"

        if self._road_id is None:
            self.map_name = None
            self.view.setHtml(_PLACEHOLDER.format(text="Нет данных дороги"))
            return

        with self.engine.connect() as conn:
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
            if len(all_xy) > 10000:
                stride = math.ceil(len(all_xy) / 10000)
                all_xy = all_xy[::stride]
            self._attr_points = xy_to_latlon(all_xy, base_lat, base_lon)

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

    def _replace_label(self, old_widget, attr_name):
        parent = old_widget.parentWidget()
        layout = parent.layout() if parent is not None else None
        new_label = _FrameLabel()
        new_label.setMinimumSize(old_widget.minimumSize())
        new_label.setSizePolicy(old_widget.sizePolicy())
        new_label.setAlignment(old_widget.alignment())
        new_label.setScaledContents(old_widget.hasScaledContents())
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

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Wheel:
            if obj is self._lbl_start or _is_descendant(obj, self._lbl_start):
                _step_frame(self._lbl_start, 1 if event.angleDelta().y() > 0 else -1)
                return True
            if obj is self._lbl_end or _is_descendant(obj, self._lbl_end):
                _step_frame(self._lbl_end, 1 if event.angleDelta().y() > 0 else -1)
                return True
        return super().eventFilter(obj, event)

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

    # ---------- Остановка воркеров ----------

    def _shutdown_workers(self):
        """Останавливает все фоновые потоки при выходе из приложения."""
        for worker in list(self._workers):
            try:
                worker.cancel()
                worker.wait(2000)
            except RuntimeError:
                pass
        self._workers.clear()
        self._frame_worker = None
        self._scroll_worker = None


# ---------- Работа с видео-кадрами ----------

def _get_current_folder(track_map):
    combo = track_map.win.trackCombo
    idx = combo.currentIndex()
    if idx == ATTR_COMBO_IDX:
        return track_map._entries[0][1] if track_map._entries else None
    entry_idx = idx - 1
    if 0 <= entry_idx < len(track_map._entries):
        return track_map._entries[entry_idx][1]
    return None


def _get_video_path(track_map):
    folder = _get_current_folder(track_map)
    if not folder or not Path(folder).is_dir():
        return None
    for cam in ("Cam1.dav", "Cam2.dav", "Cam1.avi", "Cam2.avi"):
        path = Path(folder) / cam
        if path.is_file():
            return path
    return None


def _cancel_frame_worker(track_map):
    worker = track_map._frame_worker
    if worker is not None:
        worker.cancel()
        track_map._frame_worker = None


def _cancel_scroll_worker(track_map):
    worker = track_map._scroll_worker
    if worker is not None:
        worker.cancel()
        track_map._scroll_worker = None


def _load_frames(track_map):
    """Запускает загрузку кадров начала/конца в фоне (не блокирует UI)."""
    track_map._frame_gen += 1
    gen = track_map._frame_gen
    _cancel_frame_worker(track_map)

    video = _get_video_path(track_map)
    if not video:
        track_map._current_video = None
        track_map._lbl_start.setText("-")
        track_map._lbl_end.setText("-")
        return

    track_map._current_video = video
    track_map._lbl_start.setText("…")
    track_map._lbl_end.setText("…")

    worker = _FramesWorker(gen, video)
    worker.done.connect(
        lambda g, sp, ep, dur, se: _on_frames_ready(track_map, g, sp, ep, dur, se)
    )
    worker.finished.connect(lambda: _worker_finished(track_map, worker))
    track_map._workers.add(worker)
    track_map._frame_worker = worker
    worker.start()


def _on_frames_ready(track_map, gen, start_pix, end_pix, duration, seek_end):
    if gen != track_map._frame_gen:
        return  # устаревший результат
    track_map._current_duration = duration
    track_map._current_frame_time_start = 0.001
    track_map._current_frame_time_end = seek_end
    _set_frame_label(track_map._lbl_start, start_pix, "Начало")
    _set_frame_label(track_map._lbl_end, end_pix, "Конец")
    track_map.set_cursor_time(0.001)


def _set_frame_label(label, pixmap, text):
    if pixmap is not None:
        labeled = _add_label_to_pixmap(pixmap, text)
        label.setPixmap(labeled.scaled(
            label.width() or 200, label.height() or 100,
            Qt.KeepAspectRatio, Qt.SmoothTransformation,
        ))
    else:
        label.setText("-")


def _worker_finished(track_map, worker):
    track_map._workers.discard(worker)
    if track_map._frame_worker is worker:
        track_map._frame_worker = None
    if track_map._scroll_worker is worker:
        track_map._scroll_worker = None
    worker.deleteLater()


def _step_frame(label, direction):
    """Перематывает кадр на direction шагов."""
    track_map = getattr(label, "_track_map", None)
    if track_map is None or track_map._current_video is None:
        return

    duration = track_map._current_duration
    known = duration > 0
    if not known:
        duration = 3600.0

    is_end = label is track_map._lbl_end
    current = (
        track_map._current_frame_time_end if is_end
        else track_map._current_frame_time_start
    )

    step = max(1.0, min(duration, 600.0) * 0.05) * direction
    if direction > 0:
        limit = (duration - 0.1 if duration > 0.5 else duration * 0.9) if known else duration
        new_time = min(current + step, limit)
    else:
        new_time = max(current + step, 0.001)

    if abs(new_time - current) < 0.05:
        return

    if is_end:
        track_map._current_frame_time_end = new_time
    else:
        track_map._current_frame_time_start = new_time

    track_map.set_cursor_time(new_time)

    track_map._scroll_gen += 1
    gen = track_map._scroll_gen
    _cancel_scroll_worker(track_map)
    label.setText("…")

    tag = "Конец" if is_end else "Начало"
    worker = _ScrollWorker(gen, track_map._current_video, new_time, tag)
    worker.frame.connect(
        lambda g, pix, tg, ts: _on_scroll_frame(track_map, g, label, pix, tg, ts)
    )
    worker.finished.connect(lambda: _worker_finished(track_map, worker))
    track_map._workers.add(worker)
    track_map._scroll_worker = worker
    worker.start()


def _on_scroll_frame(track_map, gen, label, pixmap, tag, time_text):
    if gen != track_map._scroll_gen:
        return  # устаревший результат
    _set_frame_label(label, pixmap, f"{tag} {time_text}")