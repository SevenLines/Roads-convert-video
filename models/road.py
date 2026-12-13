import math

from sqlalchemy import Column, Integer, String
from sqlalchemy.orm import relationship, synonym

from models.base import Base
from models.attribute import Attribute
from models.survey_item import SurveyItem
from models.survey_section import SurveySection


class Road(Base):
    """Дорога."""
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
        """Координаты главной оси для карты: [{'lat': ..., 'lng': ...}, ...]."""
        axe = self.get_main_axe(session)
        if axe is None:
            return []
        survey_item = (
            session.query(SurveyItem)
            .join(
                SurveySection,
                SurveySection.ID_Survey_Item == SurveyItem.ID_Survey_Item,
            )
            .filter(SurveySection.ID_High == axe.ID_High)
            .first()
        )
        if survey_item is None:
            return []

        # в Survey_Item координаты хранятся в радианах
        lat = math.degrees(survey_item.latitude)
        lng = math.degrees(survey_item.longitude)
        r_earth = 6371000
        points = []
        for point in axe.points:
            points.append({
                "lat": lat + (point.y / r_earth) * (180 / math.pi),
                "lng": lng + (point.x / r_earth) * (180 / math.pi) / math.cos(lat * math.pi / 180),
            })
        return points
