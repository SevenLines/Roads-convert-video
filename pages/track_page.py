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
from PySide6.QtGui import QPixmap, QPainter, QColor, QFont, QPen
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QFileDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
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

ATTR_RECORD_SIZE = 44
ATTR_HEADER_SIZE = 4
ATTR_COLS = 5
ATTR_X_IDX = 2
ATTR_Y_IDX = 3
ATTR_TYPE_TRAJECTORY = 303
ATTR_COMBO_IDX = 0
ATTR_COMBO_TEXT = "Trajectory"


def decode_image_points(blob):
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
    meters_per_deg_lat = 111320.0
    meters_per_deg_lon = 111320.0 * math.cos(math.radians(base_lat))
    return [
        (base_lat + y / meters_per_deg_lat, base_lon + x / meters_per_deg_lon)
        for x, y in points_xy
    ]


def _add_label_to_pixmap(pixmap, text):
    pm = pixmap.copy()
    p = QPainter(pm)
    p.setRenderHint(QPainter.TextAntialiasing)
    font = QFont("Segoe UI", 13, QFont.Bold)
    p.setFont(font)
    p.setPen(QPen(QColor(255, 255, 255, 220), 2))
    p.drawText(pm.rect().adjusted(1, 1, 0, 0), Qt.AlignTop | Qt.AlignHCenter, text)
    p.setPen(QPen(QColor(0, 0, 0, 200), 2))
    p.drawText(pm.rect(), Qt.AlignTop | Qt.AlignHCenter, text)
    p.end()
    return pm


class _DualFrameWorker(QThread):
    frames_ready = Signal(object, object)
    def __init__(self, video_path, seek_start, seek_end):
        super().__init__()
        self.video_path = video_path
        self.seek_start = seek_start
        self.seek_end = seek_end
    def run(self):
        tmp_s = Path(tempfile.mktemp(suffix=".jpg"))
        tmp_e = Path(tempfile.mktemp(suffix=".jpg"))
        try:
            subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-ss", str(self.seek_start), "-i", str(self.video_path),
                "-vframes", "1", "-q:v", "2", str(tmp_s)], check=True, capture_output=True, timeout=30)
            if self.isInterruptionRequested(): return
            subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-ss", str(self.seek_end), "-i", str(self.video_path),
                "-vframes", "1", "-q:v", "2", str(tmp_e)], check=True, capture_output=True, timeout=30)
            if self.isInterruptionRequested(): return
            sp = QPixmap(str(tmp_s)) if tmp_s.is_file() else None
            ep = QPixmap(str(tmp_e)) if tmp_e.is_file() else None
            if not self.isInterruptionRequested():
                self.frames_ready.emit(sp if sp and not sp.isNull() else None,
                                       ep if ep and not ep.isNull() else None)
        except subprocess.SubprocessError:
            pass
        finally:
            try: tmp_s.unlink(missing_ok=True)
            except OSError: pass
            try: tmp_e.unlink(missing_ok=True)
            except OSError: pass


class _FrameLabel(QLabel):
    """QLabel, который принимает события колёсика мыши."""
    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._track_map = None
        self.setMouseTracking(True)
        # WA_AcceptWheelEvents может отсутствовать в некоторых версиях PySide6
        self.setFocusPolicy(Qt.StrongFocus)
    def wheelEvent(self, event):
        if self._track_map:
            _on_frame_wheel(self, event)
            event.accept()
        else:
            super().wheelEvent(event)
    def enterEvent(self, event):
        self.setFocus()
        super().enterEvent(event)


class _SingleFrameWorker(QThread):
    frame_ready = Signal(object)  # QPixmap or None
    def __init__(self, video_path, seek_time):
        super().__init__()
        self.video_path = video_path
        self.seek_time = seek_time
    def run(self):
        tmp = Path(tempfile.mktemp(suffix=".jpg"))
        try:
            subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-ss", str(self.seek_time), "-i", str(self.video_path),
                "-vframes", "1", "-q:v", "2", str(tmp)], check=True, capture_output=True, timeout=30)
            if self.isInterruptionRequested(): return
            pix = QPixmap(str(tmp)) if tmp.is_file() else None
            if not self.isInterruptionRequested():
                self.frame_ready.emit(pix if pix and not pix.isNull() else None)
        except subprocess.SubprocessError:
            pass
        finally:
            try: tmp.unlink(missing_ok=True)
            except OSError: pass


class TrackMap(QObject):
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
        self._road_id = None
        self._attr_points = []
        self._frame_worker = None
        self._single_worker = None  # для скролла одного кадра
        self._current_video = None
        self._current_duration = 0
        self._current_frame_time_start = 0.001
        self._current_frame_time_end = 0.0

        # Создаём кастомные лейблы с поддержкой колёсика
        self._replace_label(win.lblStartPhoto, "_lbl_start")
        self._replace_label(win.lblEndPhoto, "_lbl_end")

        self._lbl_start.setText("-")
        self._lbl_end.setText("-")
        self._lbl_start._track_map = self
        self._lbl_end._track_map = self
        self.view.setHtml(_PLACEHOLDER.format(text="Select a road in the table"))
        win.btnMapFit.clicked.connect(self.fit)
        win.btnMapExport.clicked.connect(self._export)
        win.trackCombo.currentIndexChanged.connect(self._on_combo)
        self.view.loadFinished.connect(lambda ok: ok and self.fit())
        # Глобальный фильтр для скролла картинок
        win.installEventFilter(self)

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
        _load_frames(self)
        if entries:
            desc, folder, sid = entries[0]
            self.show_track(sid, road_name, desc)
        else:
            self.map_name = None
            self.view.setHtml(_PLACEHOLDER.format(text="No trajectory data"))

    def _on_combo(self, index):
        _load_frames(self)
        if index == ATTR_COMBO_IDX:
            self.show_road_track()
        elif 0 <= index - 1 < len(self._entries):
            desc, folder, sid = self._entries[index - 1]
            self.show_track(sid, self._road_name, desc)

    def show_track(self, survey_id, road_name, desc):
        self.current = (survey_id, road_name, desc)
        with self.engine.connect() as conn:
            stmt_si = select(SurveyItem.Local_Camera_Data, SurveyItem.Latitude, SurveyItem.Longitude
            ).where(SurveyItem.ID_Survey_Item == survey_id)
            si_row = conn.execute(stmt_si).one_or_none()
            if si_row is not None:
                blob, base_lat, base_lon = si_row
            else:
                blob = base_lat = base_lon = None
            self._attr_points = []
            if si_row is not None and base_lat is not None and base_lon is not None:
                stmt_ss = select(SurveySection.ID_High).where(SurveySection.ID_Survey_Item == survey_id)
                id_high_row = conn.execute(stmt_ss).one_or_none()
                if id_high_row is not None:
                    stmt_attr = select(Attribute.Image_Points).where(
                        Attribute.ID_High == id_high_row[0], Attribute.ID_Type_Attr == ATTR_TYPE_TRAJECTORY)
                    attr_row = conn.execute(stmt_attr).one_or_none()
                    if attr_row is not None and attr_row[0]:
                        xy_points = decode_image_points(attr_row[0])
                        if xy_points:
                            self._attr_points = xy_to_latlon(xy_points, base_lat, base_lon)
        rows = decode_track(blob) if blob else []
        rows = [p for p in rows if math.isfinite(p[1]) and math.isfinite(p[2])
                and -90 <= p[1] <= 90 and -180 <= p[2] <= 180 and (p[1] != 0 or p[2] != 0)]
        if len(rows) < 2 and not self._attr_points:
            self.map_name = None
            self.view.setHtml(_PLACEHOLDER.format(text="No trajectory data"))
            return
        MAX_TRACK_POINTS = 3000
        if len(rows) > MAX_TRACK_POINTS:
            stride = math.ceil(len(rows) / MAX_TRACK_POINTS)
            last = rows[-1]
            rows = rows[::stride]
            if rows[-1] != last: rows.append(last)
        if len(self._attr_points) > MAX_TRACK_POINTS:
            stride = math.ceil(len(self._attr_points) / MAX_TRACK_POINTS)
            last = self._attr_points[-1]
            self._attr_points = self._attr_points[::stride]
            if self._attr_points[-1] != last: self._attr_points.append(last)
        self._render_combined_map(rows)

    def _render_combined_map(self, rows):
        all_lats = [r[1] for r in rows] + [p[0] for p in self._attr_points]
        all_lons = [r[2] for r in rows] + [p[1] for p in self._attr_points]
        if all_lats:
            pad = max((max(all_lats) - min(all_lats)) * 0.3, 0.001)
            pad2 = max((max(all_lons) - min(all_lons)) * 0.3, 0.001)
            self.bounds = [[min(all_lats) - pad, min(all_lons) - pad2],
                           [max(all_lats) + pad, max(all_lons) + pad2]]
        else:
            self.bounds = [[50, 50], [52, 52]]
        clat = (min(all_lats) + max(all_lats)) / 2 if all_lats else 51
        clon = (min(all_lons) + max(all_lons)) / 2 if all_lons else 55
        m = folium.Map(location=[clat, clon], tiles="OpenStreetMap", control_scale=True,
                       zoom_control=False, zoom_start=15, zoomAnimation=False,
                       markerZoomAnimation=False, attribution_control=False)
        if len(rows) >= 2:
            line = folium.PolyLine(locations=[(lat, lon) for _, lat, lon in rows],
                                   color="#F0545C", weight=9, opacity=0.5).add_to(m)
            PolyLineTextPath(line, "\u25b6   ", repeat=True, offset=8,
                             attributes={"fill": "#E14B53", "font-size": "16px", "font-weight": "bold"}).add_to(m)
            folium.CircleMarker(location=(rows[0][1], rows[0][2]), radius=7,
                color="#FFFFFF", weight=2, fill=True, fill_color="#256D4F", fill_opacity=1, tooltip="Start").add_to(m)
            folium.CircleMarker(location=(rows[-1][1], rows[-1][2]), radius=7,
                color="#FFFFFF", weight=2, fill=True, fill_color="#E14B53", fill_opacity=1, tooltip="End").add_to(m)
        if len(self._attr_points) >= 2:
            line2 = folium.PolyLine(locations=self._attr_points, color="#3366FF", weight=9, opacity=0.5).add_to(m)
            PolyLineTextPath(line2, "\u25cf   ", repeat=True, offset=8,
                             attributes={"fill": "#3366FF", "font-size": "14px", "font-weight": "bold"}).add_to(m)
            folium.CircleMarker(location=self._attr_points[0], radius=7,
                color="#FFFFFF", weight=2, fill=True, fill_color="#3366FF", fill_opacity=1, tooltip="Attr Start").add_to(m)
            folium.CircleMarker(location=self._attr_points[-1], radius=7,
                color="#FFFFFF", weight=2, fill=True, fill_color="#0033CC", fill_opacity=1, tooltip="Attr End").add_to(m)
        m.fit_bounds(self.bounds)
        self.map_name = m.get_name()
        self.view.setHtml(m.get_root().render(), QUrl("https://www.openstreetmap.org/"))

    def show_road_track(self):
        self.current = None
        self._attr_points = []
        if self._road_id is None:
            self.map_name = None
            self.view.setHtml(_PLACEHOLDER.format(text="No road data"))
            return
        with self.engine.connect() as conn:
            stmt_highs = select(High.ID_High).join(Way, Way.ID_Way == High.ID_Way).where(Way.ID_Road == self._road_id)
            id_highs = [r[0] for r in conn.execute(stmt_highs).all()]
            if not id_highs:
                self.map_name = None
                self.view.setHtml(_PLACEHOLDER.format(text="No trajectory data for road"))
                return
            stmt_base = select(SurveyItem.Latitude, SurveyItem.Longitude).join(
                SurveySection, SurveySection.ID_Survey_Item == SurveyItem.ID_Survey_Item
            ).where(SurveySection.ID_High.in_(id_highs)).limit(1)
            base_row = conn.execute(stmt_base).one_or_none()
            if base_row is None or base_row[0] is None or base_row[1] is None:
                self.map_name = None
                self.view.setHtml(_PLACEHOLDER.format(text="No base station coords"))
                return
            base_lat, base_lon = base_row
            stmt_attr = select(Attribute.Image_Points).where(
                Attribute.ID_High.in_(id_highs), Attribute.ID_Type_Attr == ATTR_TYPE_TRAJECTORY,
                Attribute.Image_Points.isnot(None))
            all_xy = []
            for (blob,) in conn.execute(stmt_attr).all():
                if blob: all_xy.extend(decode_image_points(blob))
            if not all_xy:
                self.map_name = None
                self.view.setHtml(_PLACEHOLDER.format(text="No road trajectory points"))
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
        lats = [p[0] for p in pts]; lons = [p[1] for p in pts]
        pad = max((max(lats) - min(lats)) * 0.3, 0.001)
        pad2 = max((max(lons) - min(lons)) * 0.3, 0.001)
        self.bounds = [[min(lats) - pad, min(lons) - pad2], [max(lats) + pad, max(lons) + pad2]]
        m = folium.Map(location=[(min(lats)+max(lats))/2, (min(lons)+max(lons))/2],
            tiles="OpenStreetMap", control_scale=True, zoom_control=False,
            zoom_start=15, zoomAnimation=False, markerZoomAnimation=False, attribution_control=False)
        line = folium.PolyLine(locations=pts, color="#E67300", weight=9, opacity=0.5).add_to(m)
        PolyLineTextPath(line, "\u25cf   ", repeat=True, offset=8,
            attributes={"fill": "#E67300", "font-size": "14px", "font-weight": "bold"}).add_to(m)
        folium.CircleMarker(location=pts[0], radius=7, color="#FFFFFF", weight=2,
            fill=True, fill_color="#E67300", fill_opacity=1, tooltip="Start").add_to(m)
        folium.CircleMarker(location=pts[-1], radius=7, color="#FFFFFF", weight=2,
            fill=True, fill_color="#B35900", fill_opacity=1, tooltip="End").add_to(m)
        m.fit_bounds(self.bounds)
        self.map_name = m.get_name()
        self.view.setHtml(m.get_root().render(), QUrl("https://www.openstreetmap.org/"))

    def _replace_label(self, old_widget, attr_name):
        """Заменяет QLabel на _FrameLabel, сохраняя положение в layout."""
        layout = old_widget.parent().layout()
        idx = layout.indexOf(old_widget)
        old_widget.hide()
        new_label = _FrameLabel()
        new_label.setMinimumSize(old_widget.minimumSize())
        new_label.setAlignment(old_widget.alignment())
        new_label.setScaledContents(old_widget.hasScaledContents())
        new_label.setText(old_widget.text())
        layout.insertWidget(idx, new_label)
        layout.removeWidget(old_widget)
        old_widget.deleteLater()
        setattr(self, attr_name, new_label)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Wheel:
            # Проверяем, находится ли курсор над одной из наших картинок
            pos = event.position()
            for label in (self._lbl_start, self._lbl_end):
                if label.isVisible():
                    lbl_rect = label.geometry()
                    # Конвертируем глобальные координаты в локальные для label
                    lbl_pos = label.mapFromGlobal(event.globalPosition().toPoint())
                    if lbl_rect.contains(event.globalPosition().toPoint()):
                        _on_frame_wheel(label, event)
                        event.accept()
                        return True
        return super().eventFilter(obj, event)

    def show_folders(self, entries):
        layout = self.win.foldersLayout
        while layout.count():
            w = layout.takeAt(0).widget()
            if w is not None: w.deleteLater()
        for desc, folder, sid in entries:
            btn = QPushButton(desc)
            btn.setObjectName("btnFolder")
            btn.setToolTip("Open: " + str(folder))
            btn.setCursor(Qt.PointingHandCursor)
            btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            btn.clicked.connect(lambda checked=False, path=folder: self._open_folder(path))
            layout.addWidget(btn)

    def _open_folder(self, path):
        try: os.startfile(path)
        except OSError as exc: QMessageBox.warning(self.win, "Error", str(path) + "\n" + str(exc))

    def fit(self):
        if self.map_name:
            self.view.page().runJavaScript(
                f"{self.map_name}.fitBounds({json.dumps(self.bounds)}, {{animate: false}});")

    def _export(self):
        if not self.current:
            QMessageBox.information(self.win, "Export", "Select a road first.")
            return
        sid, rn, desc = self.current
        defpath = f"{rn}_trajectory.txt"
        path, _ = QFileDialog.getSaveFileName(self.win, "Save trajectory", str(Path.home() / defpath), "Text files (*.txt)")
        if not path: return
        try: pts = export_trajectory(self.engine, sid, rn, desc, path)
        except Exception as exc: QMessageBox.critical(self.win, "Export error", str(exc)); return
        QMessageBox.information(self.win, "Exported", f"Saved: {path}\nPoints: {pts}")


# --- Helper functions for frame loading / scrolling ---

def _get_current_folder(track_map):
    combo = track_map.win.trackCombo
    idx = combo.currentIndex()
    if idx == ATTR_COMBO_IDX:
        return track_map._entries[0][1] if track_map._entries else None
    ei = idx - 1
    return track_map._entries[ei][1] if 0 <= ei < len(track_map._entries) else None


def _get_video_path(track_map):
    folder = _get_current_folder(track_map)
    if not folder or not Path(folder).is_dir(): return None
    for cam in ("Cam1.dav", "Cam2.dav", "Cam1.avi", "Cam2.avi"):
        p = Path(folder) / cam
        if p.is_file(): return p
    return None


def _get_video_duration(video_path):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
            "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(video_path)],
            capture_output=True, text=True, timeout=15)
        if r.returncode == 0 and r.stdout.strip(): return float(r.stdout.strip())
    except Exception: pass
    return None


def _update_frame_label(label, pixmap, text):
    if pixmap:
        labeled = _add_label_to_pixmap(pixmap, text)
        label.setPixmap(labeled.scaled(
            label.width() or 200, label.height() or 100,
            Qt.KeepAspectRatio, Qt.SmoothTransformation))
    else:
        label.setText("-")


def _load_frames(track_map):
    video = _get_video_path(track_map)
    if not video:
        track_map._current_video = None
        track_map._lbl_start.setText("-")
        track_map._lbl_end.setText("-")
        return
    track_map._current_video = video
    track_map._lbl_start.setText("...")
    track_map._lbl_end.setText("...")
    if track_map._frame_worker is not None:
        track_map._frame_worker.requestInterruption()
        track_map._frame_worker.quit()
        track_map._frame_worker.wait(2000)
        track_map._frame_worker.deleteLater()
        track_map._frame_worker = None
    d = _get_video_duration(video)
    track_map._current_duration = d or 0
    ss = 0.001
    if d and d > 2.0: se = d - 1.0
    elif d: se = d * 0.8
    else: se = 10.0
    if se <= ss: se = ss + 1.0
    track_map._current_frame_time_start = ss
    track_map._current_frame_time_end = se
    w = _DualFrameWorker(str(video), ss, se)
    w.frames_ready.connect(lambda s, e: _on_frames_ready(track_map, s, e))
    w.finished.connect(lambda: _on_worker_finished(track_map, w))
    track_map._frame_worker = w
    w.start()


def _on_frames_ready(track_map, sp, ep):
    _update_frame_label(track_map._lbl_start, sp, "Start")
    _update_frame_label(track_map._lbl_end, ep, "End")


def _on_worker_finished(track_map, worker):
    if track_map._frame_worker is worker:
        track_map._frame_worker = None
    worker.deleteLater()


# --- Wheel scroll on frame labels ---

def _cancel_single_worker(track_map):
    if track_map._single_worker is not None:
        track_map._single_worker.requestInterruption()
        track_map._single_worker.quit()
        track_map._single_worker.wait(1000)
        track_map._single_worker.deleteLater()
        track_map._single_worker = None


def _on_frame_wheel(label, event):
    print(f"WHEEL: label={label.objectName() or 'unnamed'}, delta={event.angleDelta().y()}")
    track_map = getattr(label, '_track_map', None)
    if track_map is None:
        print("  -> no track_map")
        return
    if track_map._current_video is None:
        print("  -> no video")
        return
    video = track_map._current_video
    d = track_map._current_duration
    if d <= 0: return

    # Определяем какой лейбл (start или end)
    is_end = (label == track_map._lbl_end)
    current_time = track_map._current_frame_time_end if is_end else track_map._current_frame_time_start

    # Шаг скролла: 1 секунда или 5% от длительности для длинных видео
    step = max(1.0, d * 0.05)
    delta = event.angleDelta().y()
    if delta > 0:
        new_time = min(current_time + step, d - 0.1 if d > 0.5 else d * 0.9)
    else:
        new_time = max(current_time - step, 0.001)

    if abs(new_time - current_time) < 0.1:
        return  # слишком маленькое изменение

    # Обновляем время
    if is_end:
        track_map._current_frame_time_end = new_time
    else:
        track_map._current_frame_time_start = new_time

    # Загружаем новый кадр
    _cancel_single_worker(track_map)
    label.setText("...")
    w = _SingleFrameWorker(str(video), new_time)
    tag = "End" if is_end else "Start"
    time_str = f"{new_time:.1f}s"
    w.frame_ready.connect(lambda pix: _on_scroll_frame(label, pix, tag, time_str))
    w.finished.connect(lambda: _on_scroll_worker_finished(track_map, w))
    track_map._single_worker = w
    w.start()


def _on_scroll_frame(label, pixmap, tag, time_str):
    _update_frame_label(label, pixmap, f"{tag} {time_str}")


def _on_scroll_worker_finished(track_map, worker):
    if track_map._single_worker is worker:
        track_map._single_worker = None
    worker.deleteLater()