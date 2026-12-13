from sqlalchemy import Column, Integer, ForeignKey
from sqlalchemy.orm import relationship, synonym

from models.base import Base


class High(Base):
    """Высота/участок пути."""
    __tablename__ = "High"
    __table_args__ = {"schema": "dbo"}

    ID_High = Column("ID_High", Integer, primary_key=True)
    ID_Way = Column("ID_Way", Integer, ForeignKey("dbo.Way.ID_Way"))

    # имена, которыми пользуются генераторы отчётов
    id = synonym("ID_High")
    way_id = synonym("ID_Way")

    # связи
    way = relationship("Way", back_populates="highs", viewonly=True)
    survey_sections = relationship("SurveySection", back_populates="high", viewonly=True)
    attributes = relationship("Attribute", back_populates="high", viewonly=True)
