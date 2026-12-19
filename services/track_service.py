"""Доменная загрузка траекторий и осей дорог из базы."""

import math

from repositories.track_repository import TrackRepository
from trajectory import Trajectory
from utils.geo import GeoMath

# Совместимость со старым именем константы из pages.track_map_data.
ATTR_TYPE_TRAJECTORY = 303


class TrackDataLoader:
    """Загружает точки траектории и главные оси дорог из базы."""

    def __init__(self, engine):
        self.engine = engine
        self.repository = TrackRepository(engine)

    def set_engine(self, engine):
        self.engine = engine
        self.repository = TrackRepository(engine)

    def survey_track(self, survey_id):
        """Возвращает точки трека камеры и соответствующую линию Attribute."""
        attr_points = []
        # Запрос к базе выполняет репозиторий, здесь остаётся разбор blob.
        track = self.repository.survey_track_row(survey_id)
        if track is None:
            blob = base_lat = base_lon = None
        else:
            blob = track.camera_data
            base_lat = math.degrees(track.base_lat) if track.base_lat is not None else None
            base_lon = math.degrees(track.base_lon) if track.base_lon is not None else None
        rows = Trajectory.decode(blob) if blob else []
        rows = [point for point in rows if self._valid_point(point)]

        # Якорь линии атрибута соответствует первой эпохе трека.
        anchor = Trajectory.anchor(blob, rows)
        if anchor is not None:
            anchor_lat, anchor_lon, x0, y0 = anchor
        elif base_lat is not None and base_lon is not None:
            anchor_lat, anchor_lon, x0, y0 = base_lat, base_lon, 0.0, 0.0
        else:
            anchor_lat = None
        if anchor_lat is not None:
            image_points = self.repository.attribute_image_points(survey_id)
            if image_points:
                points = GeoMath.decode_image_points(image_points)
                if points:
                    attr_points = GeoMath.xy_to_latlon(
                        [(x - x0, y - y0) for x, y in points], anchor_lat, anchor_lon,
                    )
        return rows, attr_points

    def road_axis(self, road_id):
        """Возвращает уплотнённую главную ось дороги."""
        points = self.repository.road_main_axis(road_id)
        return GeoMath.densify(points) if len(points) >= 2 else []

    @staticmethod
    def _valid_point(point):
        return (math.isfinite(point[1]) and math.isfinite(point[2])
                and -90 <= point[1] <= 90 and -180 <= point[2] <= 180
                and (point[1] != 0 or point[2] != 0))
