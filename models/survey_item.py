from sqlalchemy import Column, Integer, String, Float, LargeBinary
from sqlalchemy.orm import relationship

from models.base import Base


class SurveyItem(Base):
    """Съёмка."""
    __tablename__ = "Survey_Item"
    __table_args__ = {"schema": "dbo"}

    ID_Survey_Item = Column("ID_Survey_Item", Integer, primary_key=True)
    Description = Column("Description", String)
    Folder = Column("Folder", String)
    Latitude = Column("Latitude", Float)
    Longitude = Column("Longitude", Float)
    Local_Camera_Data = Column("Local_Camera_Data", LargeBinary)

    # связи
    survey_sections = relationship("SurveySection", back_populates="survey_item", viewonly=True)