import math

from PySide6.QtCore import QObject, QTimer
# Импорт нужен: он регистрирует QWebEngineView, который грузится из .ui
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
from PySide6.QtWidgets import QApplication

from pages.track_folders import TrackFolderController
from pages.track_map_data import TrackDataLoader
from pages.track_renderer import TrackMapRenderer
from pages.track_routes import TrackRouteState
from services.video_path_service import VideoPathService, VideoSearchController
from utils.geo import GeoMath, Route, TrackAlign
from utils.video import VideoFrameController

# Индекс и текст пункта в trackCombo для траектории по всей дороге
ATTR_COMBO_IDX = 0
ATTR_COMBO_TEXT = "Траектория по дороге"


class TrackMap(QObject):
    """Контроллер карты траектории, кадров видео и навигации по заездам."""
    CAMERA = "camera"
    ATTR = "attr"
    MAX_DRAW_POINTS = TrackMapRenderer.MAX_POINTS
    #: Надпись на месте кадра, если видео в папке съёмки не нашлось
    VIDEO_NOT_FOUND = "— не найден"

    def __init__(self, win, engine):
        super().__init__(win)
        self.win = win
        self.engine = engine
        self.view = win.mapView
        self.renderer = TrackMapRenderer(self.view)
        self.data_loader = TrackDataLoader(engine)
        self.video_paths = VideoPathService(engine)
        self.route_state = TrackRouteState()
        self.folders = TrackFolderController(win, lambda: self.current, lambda: self.engine)
        self.current = None
        self._entries = []
        self._road_name = ""
        self._road_id = None
        self._current_mode = self.CAMERA
        self._cursor_point = None
        self._start_fraction = None
        self._video = VideoFrameController(self)
        self._video.frames_ready.connect(self._on_frames_ready)
        self._video.frame_ready.connect(self._on_frame_ready)
        self._search = VideoSearchController(self.video_paths, self)
        self._search.finished.connect(self._on_search_finished)
        self._searching = False
        self._search_panel = win.videoSearchPanel
        self._lbl_start = win.lblStartPhoto
        self._lbl_start.set_role(VideoFrameController.START)
        self._lbl_start.step_requested.connect(self.step_frame)
        self._show_search(False)
        self._lbl_distance = win.lblFrameDistance
        self._rescale_timer = QTimer(self)
        self._rescale_timer.setSingleShot(True)
        self._rescale_timer.setInterval(120)
        self._rescale_timer.timeout.connect(self._lbl_start.rescale)
        self._lbl_start.resized.connect(self._rescale_timer.start)
        self.renderer.set_placeholder("Выберите дорогу в таблице")
        win.btnMapFit.clicked.connect(self.renderer.fit)
        win.btnMapExport.clicked.connect(self.folders.export)
        win.btnOpenFolder.clicked.connect(self.folders.open_selected)
        win.foldersList.itemActivated.connect(self.folders.open_item)
        win.trackCombo.currentIndexChanged.connect(self._on_combo)
        self.view.loadFinished.connect(self.renderer.on_loaded)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._shutdown_workers)

    @property
    def _camera_route(self):
        return self.route_state.camera

    @_camera_route.setter
    def _camera_route(self, route):
        self.route_state.camera = route

    @property
    def _attr_route(self):
        return self.route_state.attribute

    @_attr_route.setter
    def _attr_route(self, route):
        self.route_state.attribute = route

    @property
    def _attr_points(self):
        return self.route_state.attr_points

    @_attr_points.setter
    def _attr_points(self, points):
        self.route_state.attr_points = points

    @property
    def _route(self):
        self.route_state.mode = self._current_mode
        return self.route_state.route

    def set_engine(self, engine):
        """Переключает карту на соединение с другой базой."""
        if engine is self.engine:
            return
        self.engine = engine
        self.data_loader.set_engine(engine)
        self.video_paths.set_engine(engine)
        self._search.cancel()
        self._show_search(False)
        self.current = None
        self._entries = []
        self._road_name = ""
        self._road_id = None
        self._reset_state()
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
        self._lbl_start.clear_frame()
        self._lbl_distance.setText("Пройдено: —")
        self.renderer.set_placeholder("Выберите дорогу в таблице")

    def _reset_state(self, keep_cursor=False):
        self.route_state.reset()
        self._current_mode = self.CAMERA
        self._start_fraction = None
        if not keep_cursor:
            self._cursor_point = None
        self._video.set_track_span(0.0, 0.0)
        self.renderer.reset()

    @staticmethod
    def _thin(items):
        """Прореживает точки для отрисовки, сохраняя конец маршрута."""
        limit = TrackMap.MAX_DRAW_POINTS
        if len(items) <= limit:
            return items
        stride = math.ceil(len(items) / limit)
        result = items[::stride]
        if result[-1] != items[-1]:
            result.append(items[-1])
        return result

    def _move_cursor(self, video_time):
        self._update_distance_label(video_time)
        point = self._point_for_time(video_time)
        if point is not None:
            self._cursor_point = point
            self.renderer.set_cursor(point)

    def _point_for_time(self, video_time):
        route = self._route
        return None if route.is_empty() else route.point_at_fraction(self._video.position_fraction(video_time))

    def _fraction_at_point(self, lat, lon):
        return None if lat is None or lon is None else self._route.fraction_at_point((lat, lon))

    def set_surveys(self, entries, road_name, road_id=None):
        self._entries, self._road_name, self._road_id = entries, road_name, road_id
        self.show_folders(entries)
        combo = self.win.trackCombo
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(ATTR_COMBO_TEXT)
        combo.addItems([description for description, _, _ in entries])
        road_drawn = self.show_road_track()
        if not road_drawn:
            combo.setCurrentIndex(ATTR_COMBO_IDX + 1 if entries else ATTR_COMBO_IDX)
        combo.blockSignals(False)
        if not road_drawn:
            if entries:
                description, _folder, survey_id = entries[0]
                self.show_track(survey_id, road_name, description)
            else:
                self.renderer.set_placeholder("Нет данных траектории")
        self._load_frames()

    def _on_combo(self, index):
        if index == ATTR_COMBO_IDX:
            self.show_road_track()
        elif 0 <= index - 1 < len(self._entries):
            description, _folder, survey_id = self._entries[index - 1]
            self.show_track(survey_id, self._road_name, description)
        self._load_frames()

    def show_track(self, survey_id, road_name, description):
        """Загружает и показывает трек выбранного заезда."""
        self.current = (survey_id, road_name, description)
        self._reset_state(keep_cursor=True)
        rows, attr_points = self.data_loader.survey_track(survey_id)
        self._attr_points = attr_points
        self._camera_route = Route.from_rows(rows)
        self._current_mode = self.CAMERA
        if rows:
            self._video.set_track_span(rows[0][0], rows[-1][0])
        if len(rows) < 2 and not self._attr_points:
            self.renderer.set_placeholder("Нет данных траектории")
            return
        self._attr_points = self._thin(self._attr_points)
        if self._attr_points and len(rows) > 1:
            self._attr_points = TrackAlign.align(self._attr_points, rows)
        self._update_attr_route()
        self._start_fraction = self._start_fraction_at_cursor()
        self._update_distance_label(self._video.time_start)
        self.renderer.render_combined(self._thin(rows), self._attr_points)

    def show_road_track(self):
        """Рисует главную ось дороги и листает видео вдоль неё."""
        self.current = None
        self._reset_state(keep_cursor=True)
        self._current_mode = self.ATTR
        points = self.data_loader.road_axis(self._road_id)
        if len(points) < 2:
            self.renderer.set_placeholder("Нет главной оси дороги")
            return False
        self._attr_points = points
        self._update_attr_route()
        self._start_fraction = self._start_fraction_at_cursor()
        self._update_distance_label(self._video.time_start)
        self.renderer.render_attr(self._attr_points)
        return True

    def _update_attr_route(self):
        self._attr_route = Route(self._attr_points, uniform=True)

    def _start_fraction_at_cursor(self):
        return None if self._cursor_point is None else self._fraction_at_point(*self._cursor_point)

    def _distance_total(self):
        return self._route.total or self._attr_route.total

    def _done_distance(self, video_time):
        total = self._distance_total()
        return self._video.position_fraction(video_time) * total if total > 0 else None

    def _update_distance_label(self, video_time):
        label = getattr(self, "_lbl_distance", None)
        if label is None:
            return
        distance = self._done_distance(video_time)
        label.setText("Пройдено: —" if distance is None else f"Пройдено: {GeoMath.format_distance(distance)}")

    def show_folders(self, entries):
        """Показывает папки заездов в существующем UI-списке."""
        self.folders.show(entries)

    def _open_selected_folder(self):
        self.folders.open_selected()

    def _open_item(self, item):
        self.folders.open_item(item)

    def _export(self):
        self.folders.export()

    def _selected_entry(self):
        """Папка и идентификатор съёмки выбранного пункта trackCombo."""
        index = self.win.trackCombo.currentIndex()
        entry_index = 0 if index == ATTR_COMBO_IDX else index - 1
        if 0 <= entry_index < len(self._entries):
            _description, folder, survey_id = self._entries[entry_index]
            return folder, survey_id
        return None, None

    def _apply_folder(self, survey_id, folder):
        entries = [
            (description, folder if item_id == survey_id else item_folder, item_id)
            for description, item_folder, item_id in self._entries
        ]
        self._entries = entries
        self.show_folders(entries)

    def _show_search(self, active):
        """Показывает прогресс-бар поиска вместо кадра видео."""
        self._searching = active
        self._search_panel.setVisible(active)
        self._lbl_start.setVisible(not active)

    def _play_folder(self, folder, missing=False):
        """Запускает фоновую загрузку кадра видео из папки.

        ``missing`` — видео не найдено: на месте кадра пишется надпись.
        """
        self._video.set_folder(folder)
        self._video.set_start_fraction(self._start_fraction or 0.0)
        loading = self._video.load()
        self._lbl_start.clear_frame()
        if loading:
            self._lbl_start.setText("…")
        elif missing:
            self._lbl_start.setText(self.VIDEO_NOT_FOUND)
        self._update_distance_label(self._video.time_start)

    def _load_frames(self):
        """Ищет видео (в фоне, с прогресс-баром) и запускает загрузку кадра."""
        folder, survey_id = self._selected_entry()
        self._search.cancel()
        if not folder:
            self._show_search(False)
            self._play_folder(folder)
            return
        if self.video_paths.has_video(folder):
            self.video_paths.commit(survey_id, folder, folder, True)
            self._show_search(False)
            self._play_folder(folder)
            return
        self._show_search(True)
        self._search.start(survey_id, folder)

    def _on_search_finished(self, survey_id, folder, located, found):
        """Применяет результат фонового поиска папки съёмки."""
        if not self._searching:
            return
        self._show_search(False)
        if found:
            self.video_paths.commit(survey_id, folder, located, found)
            if located != folder:
                self._apply_folder(survey_id, located)
        self._play_folder(located, missing=not found)

    def _on_frames_ready(self, start_pix, end_pix, duration, seek_end):
        if self._searching:
            return
        video_time = self._video.time_start
        self._lbl_start.set_frame(start_pix, self._video.frame_label(video_time), video_time,
                                  self._frame_tooltip(video_time))
        self._move_cursor(video_time)

    def _frame_tooltip(self, video_time):
        detail = f"кадр {self._video.frame_label(video_time)}"
        distance = self._done_distance(video_time)
        if distance is not None:
            detail += f" · путь {GeoMath.format_distance(distance)} из {GeoMath.format_distance(self._distance_total())}"
        return ("Колесо мыши — покадровая перемотка, Shift+колесо — по 10 кадров, "
                "Ctrl+колесо — по секундам; левый клик — вперёд, правый — назад\n" + detail)

    def _on_frame_ready(self, role, pixmap, time_text, seek):
        if self._searching:
            return
        video_time = seek if seek is not None else self._video.current_time(role)
        if pixmap is None:
            self._lbl_start.set_frame(None, tooltip=self._frame_tooltip(video_time))
            return
        self._lbl_start.set_frame(pixmap, time_text or self._video.frame_label(video_time),
                                  video_time, self._frame_tooltip(video_time))

    def step_frame(self, role, direction, frames=1, seconds=False):
        """Перематывает видео кадрами либо секундами."""
        try:
            fps = self._video.fps or VideoFrameController.DEFAULT_FPS
            if seconds:
                frames = max(1, int(round(fps * frames)))
            if not self._video.step(role, direction, frames):
                return
        except RuntimeError:
            # C++-объект уже удалён (например, при закрытии окна)
            return
        video_time = self._video.current_time(role)
        self._lbl_start.setToolTip(self._frame_tooltip(video_time))
        self._move_cursor(video_time)

    def _shutdown_workers(self):
        """Останавливает фоновые потоки при выходе из приложения."""
        self._search.shutdown()
        self._video.shutdown()
