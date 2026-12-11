from sqlalchemy import Column, Integer, ForeignKey
from sqlalchemy.orm import relationship

from models.base import Base


class SurveySection(Base):
    """Секция съёмки — связь Survey_Item с High."""
    __tablename__ = "SurveySection"
    __table_args__ = {"schema": "dbo"}

    ID_SurveySection = Column("ID_SurveySection", Integer, primary_key=True)
    ID_Survey_Item = Column("ID_Survey_Item", Integer, ForeignKey("dbo.Survey_Item.ID_Survey_Item"))
    ID_High = Column("ID_High", Integer, ForeignKey("dbo.High.ID_High"))

    # связи
    survey_item = relationship("SurveyItem", back_populates="survey_sections", viewonly=True)
    high = relationship("High", back_populates="survey_sections", viewonly=True)