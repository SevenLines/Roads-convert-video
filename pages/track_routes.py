"""Состояние маршрутов камеры и дорожных атрибутов."""

from utils.geo import Route


class TrackRouteState:
    """Хранит маршруты и выбирает активную геометрию."""

    def __init__(self):
        self.camera = Route()
        self.attribute = Route(uniform=True)
        self.attr_points = []
        self.mode = "camera"

    @property
    def route(self):
        if self.mode == "camera" and not self.camera.is_empty():
            return self.camera
        return self.attribute

    def reset(self):
        self.camera = Route()
        self.attribute = Route(uniform=True)
        self.attr_points = []
        self.mode = "camera"

    def set_camera_rows(self, rows):
        self.camera = Route.from_rows(rows)

    def set_attribute_points(self, points, mode=None):
        self.attr_points = points
        self.attribute = Route(points, uniform=True)
        if mode is not None:
            self.mode = mode
