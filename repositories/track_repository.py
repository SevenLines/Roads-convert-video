"""Запросы по трекам съёмок и главным осям дорог — SQL отдельно от интерфейса."""

from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from models.attribute import Attribute
from models.road import Road
from models.survey_item import SurveyItem
from models.survey_section import SurveySection

ATTR_TYPE_TRAJECTORY = 303


@dataclass(frozen=True)
class SurveyTrackRow:
    """Сырые данные трека съёмки: blob камеры и координаты базовой точки."""

    camera_data: bytes | None
    base_lat: float | None
    base_lon: float | None


class TrackRepository:
    """Чтение точек трека съёмки, атрибута линии и главной оси дороги."""

    def __init__(self, engine):
        self.engine = engine

    def survey_track_row(self, survey_id):
        """Строка Survey_Item съёмки или None: blob камеры и базовая точка."""
        with self.engine.connect() as conn:
            query = select(
                SurveyItem.Local_Camera_Data, SurveyItem.Latitude, SurveyItem.Longitude
            ).where(SurveyItem.ID_Survey_Item == survey_id)
            row = conn.execute(query).one_or_none()
        if row is None:
            return None
        return SurveyTrackRow(row[0], row[1], row[2])

    def survey_camera_file(self, survey_id):
        """Blob трека и папка съёмки: (Local_Camera_Data, Folder)."""
        with self.engine.connect() as conn:
            stmt = select(SurveyItem.Local_Camera_Data, SurveyItem.Folder).where(
                SurveyItem.ID_Survey_Item == survey_id
            )
            row = conn.execute(stmt).one()
        return row[0], row[1]

    def update_survey_folder(self, survey_id, folder):
        """Записывает найденную папку видео в Survey_Item.Folder."""
        with self.engine.begin() as conn:
            conn.execute(
                update(SurveyItem)
                .where(SurveyItem.ID_Survey_Item == survey_id)
                .values(Folder=folder)
            )

    def attribute_image_points(self, survey_id, attr_type=ATTR_TYPE_TRAJECTORY):
        """Blob Image_Points линии Attribute для съёмки или None."""
        with self.engine.connect() as conn:
            section_query = select(SurveySection.ID_High).where(
                SurveySection.ID_Survey_Item == survey_id
            )
            section = conn.execute(section_query).one_or_none()
            if section is None:
                return None
            attribute_query = select(Attribute.Image_Points).where(
                Attribute.ID_High == section[0],
                Attribute.ID_Type_Attr == attr_type,
            )
            attribute = conn.execute(attribute_query).one_or_none()
        if attribute is None or not attribute[0]:
            return None
        return attribute[0]

    def road_main_axis(self, road_id):
        """Точки главной оси дороги [(широта, долгота)] или пустой список."""
        if road_id is None:
            return []
        with Session(self.engine) as session:
            road = session.get(Road, road_id)
            if road is None:
                return []
            return [(point["lat"], point["lng"])
                    for point in road.get_main_axe_coordinates(session)]
