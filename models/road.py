import math

from sqlalchemy import Column, Integer, String
from sqlalchemy.orm import relationship, synonym

from models.attribute import Attribute
from models.base import Base
from models.survey_item import SurveyItem
from models.survey_section import SurveySection
from trajectory import Trajectory
from utils.geo import GeoMath, TrackAlign


class Road(Base):
    """Дорога (ORM-модель; геометрия оси — в utils/geo.py)."""

    __tablename__ = "Road"
    __table_args__ = {"schema": "dbo"}

    ID_Road = Column("ID_ROAD", Integer, primary_key=True)
    Name = Column("Name", String)

    # имя, которым пользуются генераторы отчётов
    id = synonym("ID_Road")

    # связи
    ways = relationship("Way", back_populates="road", viewonly=True)

    def get_main_axe(self, session):
        """Главная ось дороги (атрибут типа 0303)."""
        return (
            Attribute.query_by_road(session, self.ID_Road)
            .filter(Attribute.ID_Type_Attr == "0303")
            .first()
        )

    def get_length(self, session):
        """Длина дороги в метрах: (0, длина)."""
        axe = self.get_main_axe(session)
        if axe is None:
            return 0, 0
        return 0, axe.L2 - axe.L1

    def get_main_axe_coordinates(self, session):
        """Координаты главной оси для карты: [{'lat': ..., 'lng': ...}, ...].

        Точки оси переводятся из локальных метров съёмки в градусы от общей
        базы проекта (Survey_Item), а затем совмещаются с GPS-треком камеры
        того же заезда — так ось попадает в реальные координаты.
        """
        axe = self.get_main_axe(session)
        if axe is None:
            return []

        surveys = (
            session.query(SurveyItem)
            .join(
                SurveySection,
                SurveySection.ID_Survey_Item == SurveyItem.ID_Survey_Item,
            )
            .filter(SurveySection.ID_High == axe.ID_High)
            .all()
        )
        if not surveys:
            return []

        # База привязки и GPS-трек берутся из одной съёмки: сначала ищем ту,
        # где есть трек камеры, иначе — любую с заполненными координатами
        survey, track = TrackAlign.track_of(surveys)
        if survey is None:
            survey = next(
                (i for i in surveys if i.latitude is not None and i.longitude is not None),
                None,
            )
        if survey is None:
            return []

        anchor = Trajectory.anchor(survey.Local_Camera_Data, track)
        if anchor is not None:
            # Якорь — первая эпоха трека и начало (X0, Y0) из его заголовка:
            # линейный перевод xy от базы Survey_Item верен только рядом с
            # ней, а у импортированных дорог база в сотнях километров
            lat0, lng0, x0, y0 = anchor
            points = GeoMath.xy_to_latlon(
                [(point.x - x0, point.y - y0) for point in axe.points], lat0, lng0
            )
        else:
            # в Survey_Item координаты хранятся в радианах
            lat0 = math.degrees(survey.latitude)
            lng0 = math.degrees(survey.longitude)
            m_per_deg_lng = TrackAlign.M_PER_DEG_LAT * math.cos(math.radians(lat0))

            points = [
                (lat0 + point.y / TrackAlign.M_PER_DEG_LAT, lng0 + point.x / m_per_deg_lng)
                for point in axe.points
            ]
        points = TrackAlign.align(points, track)
        return [{"lat": lat, "lng": lng} for lat, lng in points]
