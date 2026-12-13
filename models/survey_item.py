from sqlalchemy import Column, Integer, String, Float, LargeBinary
from sqlalchemy.orm import relationship, synonym

from models.base import Base


class SurveyItem(Base):
    """Съёмка."""
    __tablename__ = "Survey_Item"
    __table_args__ = {"schema": "dbo"}

    ID_Survey_Item = Column("ID_Survey_Item", Integer, primary_key=True)
    Description = Column("Description", String)
    Folder = Column("Folder", String)
    Latitude = Column("latitude", Float)
    Longitude = Column("longitude", Float)
    Height = Column("height", Float)
    Local_Camera_Data = Column("Local_Camera_Data", LargeBinary)

    # имена, которыми пользуются генераторы отчётов
    id = synonym("ID_Survey_Item")
    latitude = synonym("Latitude")
    longitude = synonym("Longitude")
    height = synonym("Height")

    # связи
    survey_sections = relationship("SurveySection", back_populates="survey_item", viewonly=True)
