"""Карта маршрута на folium: линии, подписи, маркер кадра и вписывание."""

import json

import folium
from PySide6.QtCore import QUrl
from folium.plugins import PolyLineTextPath


class TrackMapRenderer:
    """Рисует маршрут в ``QWebEngineView``.

    Наружу видны только ``view``, ``bounds`` и ``map_name``: всё, что
    касается folium и JavaScript карты, остаётся внутри класса, поэтому
    координатор (``TrackMap``) занимается данными и видео, а не картой.
    """

    # Сколько точек маршрута отдавать карте (больше — тормозит браузер)
    MAX_POINTS = 3000
    # Страница, от имени которой открывается карта (нужна для OSM)
    TILE_URL = "https://www.openstreetmap.org/"
    PLACEHOLDER = (
        "<html><body style='font-family:Segoe UI;background:#F4F7FB;color:#7A8794;"
        "display:flex;align-items:center;justify-content:center;height:100%'>{text}</body></html>"
    )

    # Оформление линий: трек камеры, точки Attribute, ось дороги
    CAMERA_LINE = "#F0545C"
    CAMERA_GLYPH = "#E14B53"
    CAMERA_START = "#256D4F"
    ATTR_LINE = "#3366FF"
    ATTR_END = "#0033CC"
    AXIS_LINE = "#E67300"
    AXIS_END = "#B35900"

    def __init__(self, view):
        self.view = view
        # Имя карты и границы маршрута в JS: по ним работает fit()
        self.map_name = None
        self.bounds = None
        # Маркер текущего кадра: имя JS-объекта и отложенная координата
        self._cursor_js = None
        self._pending_cursor = None

    # ---------- Состояние ----------

    def reset(self):
        """Забывает нарисованную карту и маркер."""
        self.map_name = None
        self.bounds = None
        self._cursor_js = None
        self._pending_cursor = None

    def set_placeholder(self, text):
        """Показывает надпись вместо карты (нет дороги или траектории)."""
        self.reset()
        self.view.setHtml(self.PLACEHOLDER.format(text=text))

    def on_loaded(self, ok):
        """loadFinished: карта готова — вписываем маршрут и ставим маркер."""
        if not ok:
            return
        self.fit()
        if self._pending_cursor is not None:
            lat, lon = self._pending_cursor
            self._update_cursor(lat, lon)

    def fit(self):
        """Вписывает нарисованный маршрут в окно карты."""
        if not self.map_name:
            return
        self.view.page().runJavaScript(
            f"{self.map_name}.fitBounds({json.dumps(self.bounds)}, {{animate: false}});"
        )

    def set_cursor(self, point):
        """Ставит маркер текущего кадра в точку (lat, lon)."""
        if point is None:
            return
        lat, lon = point
        self._pending_cursor = (lat, lon)
        self._update_cursor(lat, lon)

    def _update_cursor(self, lat, lon):
        if not self._cursor_js:
            return
        self.view.page().runJavaScript(
            f"{self._cursor_js}.setLatLng([{lat:.8f}, {lon:.8f}]);"
        )

    # ---------- Рисование ----------

    def render_combined(self, rows, attr_points):
        """Рисует трек камеры ``rows`` [(t, lat, lon)] и точки Attribute."""
        camera = [(lat, lon) for _t, lat, lon in rows]
        self.bounds = self._bounds(camera, attr_points)
        m = self._new_map(self.bounds)

        if len(camera) >= 2:
            self._add_line(m, camera, self.CAMERA_LINE, "▶   ", 16, self.CAMERA_GLYPH)
            self._add_endpoints(m, camera, self.CAMERA_START, self.CAMERA_LINE, "камера")
        if len(attr_points) >= 2:
            self._add_line(m, attr_points, self.ATTR_LINE, "●   ", 14)
            self._add_endpoints(m, attr_points, self.ATTR_LINE, self.ATTR_END, "Attribute")

        if len(camera) >= 2:
            cursor = camera[0]
        elif attr_points:
            cursor = attr_points[0]
        else:
            cursor = None
        self._show(m, cursor)

    def render_attr(self, points):
        """Рисует маршрут по оси дороги (точки Attribute)."""
        if not points:
            return
        self.bounds = self._bounds(points)
        m = self._new_map(self.bounds)
        self._add_line(m, points, self.AXIS_LINE, "●   ", 14)
        self._add_endpoints(m, points, self.AXIS_LINE, self.AXIS_END, "")
        self._show(m, points[0])

    def _bounds(self, *groups):
        """Границы карты с полями вокруг всех точек (``[[lat, lon], ...]``)."""
        points = [point for group in groups for point in group]
        if not points:
            return [[50, 50], [52, 52]]
        lats = [point[0] for point in points]
        lons = [point[1] for point in points]
        pad_lat = max((max(lats) - min(lats)) * 0.3, 0.001)
        pad_lon = max((max(lons) - min(lons)) * 0.3, 0.001)
        return [
            [min(lats) - pad_lat, min(lons) - pad_lon],
            [max(lats) + pad_lat, max(lons) + pad_lon],
        ]

    def _new_map(self, bounds):
        """Пустая карта, отцентрованная по границам маршрута."""
        (lat1, lon1), (lat2, lon2) = bounds
        return folium.Map(
            location=[(lat1 + lat2) / 2, (lon1 + lon2) / 2],
            tiles="OpenStreetMap", control_scale=True,
            zoom_control=False, zoom_start=15, zoomAnimation=False,
            markerZoomAnimation=False, attribution_control=False,
        )

    def _add_line(self, m, locations, color, glyph, font_size, glyph_fill=None):
        """Линия маршрута со стрелками/точками вдоль неё."""
        line = folium.PolyLine(
            locations=locations, color=color, weight=9, opacity=0.5,
        ).add_to(m)
        PolyLineTextPath(
            line, glyph, repeat=True, offset=8,
            attributes={
                "fill": glyph_fill or color,
                "font-size": f"{font_size}px", "font-weight": "bold",
            },
        ).add_to(m)

    def _add_endpoints(self, m, locations, start_color, end_color, subject):
        """Точки начала и конца маршрута (``subject`` — подпись в подсказке)."""
        for point, color, title in (
                (locations[0], start_color, "Начало"),
                (locations[-1], end_color, "Конец"),
        ):
            tooltip = f"{title} ({subject})" if subject else title
            folium.CircleMarker(
                location=point, radius=7, color="#FFFFFF", weight=2,
                fill=True, fill_color=color, fill_opacity=1, tooltip=tooltip,
            ).add_to(m)

    def _add_cursor_marker(self, m, point):
        """Маркер текущего кадра; его имя запоминается для set_cursor()."""
        cursor = folium.CircleMarker(
            location=point, radius=9, color="#FFFFFF", weight=3,
            fill=True, fill_color="#FFC400", fill_opacity=1, tooltip="Текущий кадр",
        )
        cursor.add_to(m)
        self._cursor_js = cursor.get_name()
        self._pending_cursor = point

    def _show(self, m, cursor_point):
        """Вписывает маршрут, ставит маркер и отдаёт страницу в виджет."""
        if cursor_point is not None:
            self._add_cursor_marker(m, cursor_point)
        m.fit_bounds(self.bounds)
        self.map_name = m.get_name()
        self.view.setHtml(m.get_root().render(), QUrl(self.TILE_URL))
