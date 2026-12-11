from sqlalchemy import Column, Integer, String
from sqlalchemy.orm import relationship

from models.base import Base


class Road(Base):
    """Дорога."""
    __tablename__ = "Road"
    __table_args__ = {"schema": "dbo"}

    ID_Road = Column("ID_ROAD", Integer, primary_key=True)
    Name = Column("Name", String)

    # связи
    ways = relationship("Way", back_populates="road", viewonly=True)