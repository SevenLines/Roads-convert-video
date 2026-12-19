"""Построение траекторий из данных SQLAlchemy."""

import math

from sqlalchemy import select
from sqlalchemy.orm import Session

from models.attribute import Attribute
from models.road import Road
from models.survey_item import SurveyItem
from models.survey_section import SurveySection
from trajectory import Trajectory
from utils.geo import GeoMath

ATTR_TYPE_TRAJECTORY = 303


class TrackDataLoader:
    """Загружает точки траектории и главные оси дорог из базы."""

    def __init__(self, engine):
        self.engine = engine

    def set_engine(self, engine):
        self.engine = engine

    def survey_track(self, survey_id):
        """Возвращает точки трека камеры и соответствующую линию Attribute."""
        attr_points = []
        with self.engine.connect() as conn:
            query = select(
                SurveyItem.Local_Camera_Data, SurveyItem.Latitude, SurveyItem.Longitude
            ).where(SurveyItem.ID_Survey_Item == survey_id)
            row = conn.execute(query).one_or_none()
            if row is None:
                blob = base_lat = base_lon = None
            else:
                blob, base_lat, base_lon = row
                base_lat = math.degrees(base_lat) if base_lat is not None else None
                base_lon = math.degrees(base_lon) if base_lon is not None else None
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
                section_query = select(SurveySection.ID_High).where(
                    SurveySection.ID_Survey_Item == survey_id
                )
                section = conn.execute(section_query).one_or_none()
                if section is not None:
                    attribute_query = select(Attribute.Image_Points).where(
                        Attribute.ID_High == section[0],
                        Attribute.ID_Type_Attr == ATTR_TYPE_TRAJECTORY,
                    )
                    attribute = conn.execute(attribute_query).one_or_none()
                    if attribute is not None and attribute[0]:
                        points = GeoMath.decode_image_points(attribute[0])
                        if points:
                            attr_points = GeoMath.xy_to_latlon(
                                [(x - x0, y - y0) for x, y in points], anchor_lat, anchor_lon,
                            )
        return rows, attr_points

    def road_axis(self, road_id):
        """Возвращает уплотнённую главную ось дороги."""
        if road_id is None:
            return []
        with Session(self.engine) as session:
            road = session.get(Road, road_id)
            if road is None:
                return []
            points = [(point["lat"], point["lng"])
                      for point in road.get_main_axe_coordinates(session)]
        return GeoMath.densify(points) if len(points) >= 2 else []

    @staticmethod
    def _valid_point(point):
        return (math.isfinite(point[1]) and math.isfinite(point[2])
                and -90 <= point[1] <= 90 and -180 <= point[2] <= 180
                and (point[1] != 0 or point[2] != 0))
