from sqlalchemy import Column, Integer, LargeBinary, ForeignKey
from sqlalchemy.orm import relationship

from models.base import Base


class Attribute(Base):
    """Атрибут съёмки (траектории, дефекты и т.д.)."""
    __tablename__ = "Attribute"
    __table_args__ = {"schema": "dbo"}

    ID_Attribute = Column("ID_Attribute", Integer, primary_key=True)
    ID_High = Column("ID_High", Integer, ForeignKey("dbo.High.ID_High"))
    ID_Type_Attr = Column("ID_Type_Attr", Integer)
    Image_Points = Column("Image_Points", LargeBinary)
    Image_Counts = Column("Image_Counts", Integer)

    # связи
    high = relationship("High", back_populates="attributes", viewonly=True)