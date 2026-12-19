import math
import os
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer
# Импорт нужен: он регистрирует QWebEngineView, который грузится из .ui
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
from PySide6.QtWidgets import QApplication, QFileDialog, QListWidgetItem, QMessageBox
from sqlalchemy import select
from sqlalchemy.orm import Session

from models.attribute import Attribute
from models.road import Road
from models.survey_item import SurveyItem
from models.survey_section import SurveySection
from pages.track_renderer import TrackMapRenderer
from trajectory import Trajectory
from utils.geo import GeoMath, Route, TrackAlign
from utils.video import VideoFrameController

# Тип атрибута с траекторией камеры (линия атрибута на карте)
ATTR_TYPE_TRAJECTORY = 303

# Индекс и текст пункта в trackCombo для траектории по всей дороге
ATTR_COMBO_IDX = 0
ATTR_COMBO_TEXT = "Траектория по дороге"


class TrackMap(QObject):
    """Карта траектории справа от таблицы дорог (OpenStreetMap в QWebEngineView)."""

    #: режимы показа: трек камеры и точки Attribute (ось дороги)
    CAMERA = "camera"
    ATTR = "attr"

    #: сколько точек маршрута отдавать карте (больше — тормозит браузер)
    MAX_DRAW_POINTS = TrackMapRenderer.MAX_POINTS

    def __init__(self, win, engine):
        super().__init__(win)
        self.win = win
        self.engine = engine
        self.view = win.mapView
        # Вся работа с folium и JavaScript карты — в pages.track_renderer
        self.renderer = TrackMapRenderer(self.view)
        self.current = None  # (survey_id, road_name, desc)
        self._entries = []
        self._road_name = ""
        self._road_id = None
        self._attr_points = []
        # Маршруты: трек камеры (движение по пути, а не по времени лога —
        # в логе есть стоянки) и точки Attribute/ось дороги (равномерный шаг)
        self._camera_route = Route()
        self._attr_route = Route(uniform=True)
        self._current_mode = self.CAMERA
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

        # Кадр видео — третий столбец окна: одна метка, которую и листаем.
        # Вид (размер, выравнивание, tooltip) задан в main_window.ui,
        # жесты колеса и кликов приходят сигналом step_requested
        self._lbl_start = win.lblStartPhoto
        self._lbl_start.set_role(VideoFrameController.START)
        self._lbl_start.step_requested.connect(self.step_frame)
        self._lbl_distance = win.lblFrameDistance

        # Перерисовка кадра после resize, слипшаяся по времени: при перетаскивании
        # сплиттера resizeEvent приходит на каждый пиксель и пересчёт картинки
        # на каждый вызов только тормозил бы раскладку
        self._rescale_timer = QTimer(self)
        self._rescale_timer.setSingleShot(True)
        self._rescale_timer.setInterval(120)
        self._rescale_timer.timeout.connect(self._lbl_start.rescale)
        self._lbl_start.resized.connect(self._rescale_timer.start)

        self.renderer.set_placeholder("Выберите дорогу в таблице")
        win.btnMapFit.clicked.connect(self.renderer.fit)
        win.btnMapExport.clicked.connect(self._export)
        win.btnOpenFolder.clicked.connect(self._open_selected_folder)
        win.foldersList.itemActivated.connect(self._open_item)
        win.trackCombo.currentIndexChanged.connect(self._on_combo)
        self.view.loadFinished.connect(self.renderer.on_loaded)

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

    # ---------- Карта ----------

    @property
    def _route(self):
        """Текущий маршрут: трек камеры, а если его нет — точки Attribute."""
        if self._current_mode == self.CAMERA and not self._camera_route.is_empty():
            return self._camera_route
        return self._attr_route

    def _reset_state(self, keep_cursor=False):
        """Сбрасывает загруженный маршрут перед показом нового.

        ``keep_cursor`` — оставить последнюю координату маркера: по ней
        подбирается кадр нового заезда (переключение У1 → У1об).
        """
        self._camera_route = Route()
        self._attr_route = Route(uniform=True)
        self._attr_points = []
        self._current_mode = self.CAMERA
        self._start_fraction = None
        if not keep_cursor:
            self._cursor_point = None
        self._video.set_track_span(0.0, 0.0)
        self.renderer.reset()

    @staticmethod
    def _thin(items):
        """Прореживает точки для отрисовки (конец маршрута сохраняется)."""
        limit = TrackMap.MAX_DRAW_POINTS
        if len(items) <= limit:
            return items
        stride = math.ceil(len(items) / limit)
        last = items[-1]
        result = items[::stride]
        if result[-1] != last:
            result.append(last)
        return result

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
        self.renderer.set_cursor(point)

    def _point_for_time(self, t):
        """Координата (lat, lon) траектории, соответствующая кадру t."""
        if self._route.is_empty():
            return None
        return self._route.point_at_fraction(self._video.position_fraction(t))

    def _fraction_at_point(self, lat, lon):
        """Доля пройденного пути маршрута, ближайшая к координате (lat, lon).

        Нужна при переключении заезда: место, где остановился прежний заезд,
        ищется на новом маршруте — по нему открывается кадр видео вместо
        начала ролика. ``None`` — маршрута нет или он проходит далеко
        (дальше :attr:`Route.DEFAULT_SNAP_M`), тогда видео открывается с начала.
        """
        if lat is None or lon is None:
            return None
        return self._route.fraction_at_point((lat, lon))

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
        # По умолчанию — «Траектория по дороге», если у дороги есть главная
        # ось (show_road_track заодно её рисует); иначе — первый заезд
        road_drawn = self.show_road_track()
        if not road_drawn:
            combo.setCurrentIndex(ATTR_COMBO_IDX + 1 if entries else ATTR_COMBO_IDX)
        combo.blockSignals(False)
        if not road_drawn:
            if entries:
                desc, folder, sid = entries[0]
                self.show_track(sid, road_name, desc)
            else:
                self.renderer.set_placeholder("Нет данных траектории")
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
        # Новый маршрут: прежнюю координату курсора сохраняем — по ней
        # открывается ближайший кадр видео, а не начало ролика
        self._reset_state(keep_cursor=True)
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

            rows = Trajectory.decode(blob) if blob else []
            rows = [
                p for p in rows
                if math.isfinite(p[1]) and math.isfinite(p[2])
                   and -90 <= p[1] <= 90 and -180 <= p[2] <= 180
                   and (p[1] != 0 or p[2] != 0)
            ]

            # Якорь линии атрибута: заголовок трека хранит начало (X0, Y0)
            # в той же системе координат, что и ось дороги, и оно
            # соответствует первой эпохе трека. База Survey_Item может быть
            # в сотнях километров — линейный перевод от неё уводит линию
            # на километры, поэтому откладываем точки от трека
            anchor = Trajectory.anchor(blob, rows)
            if anchor is not None:
                alat, alon, x0, y0 = anchor
            elif base_lat is not None and base_lon is not None:
                alat, alon, x0, y0 = base_lat, base_lon, 0.0, 0.0
            else:
                alat = None

            if alat is not None:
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
                        xy_points = GeoMath.decode_image_points(attr_row[0])
                        if xy_points:
                            self._attr_points = GeoMath.xy_to_latlon(
                                [(x - x0, y - y0) for x, y in xy_points],
                                alat, alon,
                            )
        # Полный трек и расстояния по нему — для позиционирования курсора
        self._camera_route = Route.from_rows(rows)
        self._current_mode = self.CAMERA
        # Домен времени траектории: по нему пересчитывается время кадра
        if rows:
            self._video.set_track_span(rows[0][0], rows[-1][0])

        if len(rows) < 2 and not self._attr_points:
            self.renderer.set_placeholder("Нет данных траектории")
            return

        # Прореживаем точки перед отрисовкой: столько браузер не тянет
        self._attr_points = self._thin(self._attr_points)
        # Тонкая подгонка: если линия всё ещё смещена от трека — сдвигаем
        # её к ближайшим точкам (в пределах TrackAlign.MAX_SHIFT_M)
        if self._attr_points and len(rows) > 1:
            self._attr_points = TrackAlign.align(self._attr_points, rows)
        # Длину маршрута по точкам Attribute считаем после прореживания
        self._update_attr_route()
        # То же место на новом маршруте -> доля пути -> кадр видео
        self._start_fraction = self._start_fraction_at_cursor()
        self._update_distance_label(self._video.time_start)
        self.renderer.render_combined(self._thin(rows), self._attr_points)

    def show_road_track(self):
        """Рисует главную ось дороги (атрибут 0303) и листает видео вдоль неё.

        Раньше ось собиралась вручную из Image_Points всех High дороги, а
        координаты базовой станции из Survey_Item подставлялись как градусы.
        В базе они хранятся в радианах, поэтому маршрут уезжал к (0.9, 1.8) и
        на карте его не было видно. Берём готовые координаты у модели дороги.

        :return: ``True`` — ось нарисована, ``False`` — оси нет (placeholder)
        """
        self.current = None
        # Новый маршрут: прежнюю координату курсора сохраняем — по ней
        # открывается ближайший кадр видео, а не начало ролика
        self._reset_state(keep_cursor=True)
        self._current_mode = self.ATTR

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
            self.renderer.set_placeholder("Нет главной оси дороги")
            return False

        self._attr_points = GeoMath.densify(points)
        self._update_attr_route()
        # То же место на маршруте по дороге -> доля пути -> кадр видео
        self._start_fraction = self._start_fraction_at_cursor()
        self._update_distance_label(self._video.time_start)
        self.renderer.render_attr(self._attr_points)
        return True

    # ---------- Интерфейс ----------

    def _update_attr_route(self):
        """Пересчитывает маршрут по точкам траектории из Attribute."""
        self._attr_route = Route(self._attr_points, uniform=True)

    def _start_fraction_at_cursor(self):
        """Доля пути нового маршрута, ближайшая к прежней координате маркера."""
        if self._cursor_point is None:
            return None
        return self._fraction_at_point(*self._cursor_point)

    def _distance_total(self):
        """Длина маршрута (м), по которой считается пройденный путь."""
        # Трек камеры без длины (стоянка на месте) — берём длину оси дороги
        return self._route.total or self._attr_route.total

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
            label.setText(f"Пройдено: {GeoMath.format_distance(done)}")

    def show_folders(self, entries):
        """Показывает папки заездов выбранной дороги списком в одну строку.

        Элементы списка — это данные (путь папки лежит в ``Qt.UserRole``), а не
        созданные на ходу кнопки: оформление списка задано в style/app.qss,
        папка открывается кнопкой «Открыть папку» или двойным кликом.
        """
        folders = self.win.foldersList
        folders.clear()
        for desc, folder, _sid in entries:
            item = QListWidgetItem(desc)
            item.setData(Qt.UserRole, folder)
            item.setToolTip(f"Открыть папку: {folder}")
            folders.addItem(item)
        self.win.btnOpenFolder.setEnabled(bool(entries))

    def _open_selected_folder(self):
        """Открывает в проводнике папку заезда, выбранного в списке."""
        folders = self.win.foldersList
        item = folders.currentItem()
        if item is None and folders.count() == 1:
            item = folders.item(0)
        if item is not None:
            self._open_item(item)

    def _open_item(self, item):
        """Открывает папку заезда по элементу списка (двойной клик/Enter)."""
        folder = item.data(Qt.UserRole) if item is not None else None
        if folder:
            self._open_folder(folder)

    def _open_folder(self, path):
        try:
            os.startfile(path)
        except OSError as exc:
            QMessageBox.warning(self.win, "Папка не найдена", f"{path}\n{exc}")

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
            points = Trajectory.export(self.engine, survey_id, road_name, desc, path)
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
        loading = self._video.load()
        self._lbl_start.clear_frame()
        if loading:
            self._lbl_start.setText("…")
        # Строка «Пройдено» обновится по готовности кадра; до этого — по нулю
        self._update_distance_label(self._video.time_start)

    def _on_frames_ready(self, start_pix, end_pix, duration, seek_end):
        # Кадр конца не показываем: до него можно домотать колесом, а
        # второй столбик картинки в окне не нужен
        t = self._video.time_start
        self._lbl_start.set_frame(
            start_pix, self._caption(t), t, self._frame_tooltip(t)
        )
        self._move_cursor(t)

    def _caption(self, t):
        """Подпись на кадре: номер кадра и время видео."""
        return self._video.frame_label(t)

    def _track_label(self, t):
        """Положение кадра на траектории: «путь N км M м из …» ('' — нет данных)."""
        done = self._done_distance(t)
        if done is None:
            return ""
        return f"путь {GeoMath.format_distance(done)} из {GeoMath.format_distance(self._distance_total())}"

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
            label.set_frame(None, tooltip=self._frame_tooltip(t))
            return
        label.set_frame(pixmap, text, t, self._frame_tooltip(t))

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
