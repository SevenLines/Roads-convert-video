from sqlalchemy import Column, Integer, ForeignKey
from sqlalchemy.orm import relationship

from models.base import Base


class Way(Base):
    """Путь."""
    __tablename__ = "Way"
    __table_args__ = {"schema": "dbo"}

    ID_Way = Column("ID_Way", Integer, primary_key=True)
    ID_Road = Column("ID_ROAD", Integer, ForeignKey("dbo.Road.ID_ROAD"))

    # связи
    road = relationship("Road", back_populates="ways", viewonly=True)
    highs = relationship("High", back_populates="way", viewonly=True)